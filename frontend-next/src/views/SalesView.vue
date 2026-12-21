<template>
  <div class="erp-page">
    <!-- Filter & Sync Bar -->
    <div class="erp-card" style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px">
      <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
        <el-radio-group v-model="preset" size="small" @change="applyPreset">
          <el-radio-button value="7">近 7 天</el-radio-button>
          <el-radio-button value="30">近 30 天</el-radio-button>
          <el-radio-button value="90">近 90 天</el-radio-button>
        </el-radio-group>
        <el-date-picker
          v-model="dateRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          range-separator="至"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          style="width: 240px"
          @change="loadStats"
        />
        <el-button type="primary" plain @click="loadStats">查询本地快照</el-button>
      </div>
      <div style="display: flex; align-items: center; gap: 8px">
        <el-button v-if="session.can('sales.sync')" type="primary" :loading="syncing" :icon="Refresh" @click="syncSales">
          从 Ozon 同步销量
        </el-button>
      </div>
    </div>

    <div v-if="appStore.activeStoreId" class="sales-kpi-grid" v-loading="loading">
      <div class="erp-card"><div class="kpi-lbl">区间下单件数</div><div class="kpi-val mono">{{ summary.orderedUnits ?? '—' }}</div></div>
      <div class="erp-card"><div class="kpi-lbl">销售额 (RUB)</div><div class="kpi-val mono">{{ summary.revenue?.toLocaleString() ?? '—' }}</div></div>
      <div class="erp-card"><div class="kpi-lbl">估算销售额 (CNY)</div><div class="kpi-val mono">{{ asCny(summary) }}</div></div>
      <div class="erp-card"><div class="kpi-lbl">已同步天数 / 区间天数</div><div class="kpi-val mono">{{ coverage.savedDays ?? 0 }} / {{ coverage.totalDays ?? '—' }}</div></div>
    </div>

    <div class="erp-card erp-card--table">
      <div class="erp-toolbar">
        <strong>{{ appStore.activeStoreId ? '每日销售明细' : '各店铺销售概览' }}</strong>
        <span style="font-size: 12px; color: var(--erp-text-muted)">
          店铺 {{ appStore.activeStore?.alias || '全部店铺' }} · 仅读取本地已同步快照
        </span>
      </div>
      <div class="erp-table-wrap" v-loading="loading">
        <el-table :data="dailyRows" border stripe height="100%">
          <el-table-column v-if="!appStore.activeStoreId" prop="storeName" label="店铺" min-width="180" />
          <el-table-column v-else prop="date" label="日期" width="130">
            <template #default="{ row }"><span class="mono">{{ row.date }}</span></template>
          </el-table-column>
          <el-table-column prop="orderedUnits" label="下单件数" width="110" align="right">
            <template #default="{ row }"><span class="mono">{{ row.orderedUnits ?? '—' }}</span></template>
          </el-table-column>
          <el-table-column label="销售额 (RUB)" width="140" align="right">
            <template #default="{ row }"><span class="mono">{{ row.revenue?.toLocaleString() ?? '—' }}</span></template>
          </el-table-column>
          <el-table-column label="折合 CNY" width="140" align="right">
            <template #default="{ row }">
              <span class="mono">{{ asCny(row) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="数据状态" min-width="140">
            <template #default="{ row }">
              <el-tag v-if="row.coverage" :type="row.coverage.complete ? 'success' : 'warning'" size="small">
                已同步 {{ row.coverage.savedDays }} / {{ row.coverage.totalDays }} 天
              </el-tag>
              <el-tag v-else :type="row.saved ? 'success' : 'warning'" size="small">{{ row.saved ? '已同步' : '未同步' }}</el-tag>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onActivated, onDeactivated, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'

defineOptions({ name: 'Sales' })

const appStore = useAppStore()
const session = useSessionStore()
const loading = ref(false)
const syncing = ref(false)
const preset = ref('30')

function fmtDate(d: Date) {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Moscow' }).format(d)
}
function rangeDays(days: number): [string, string] {
  const end = new Date()
  const start = new Date()
  start.setTime(end.getTime() - (days - 1) * 86400000)
  return [fmtDate(start), fmtDate(end)]
}

const dateRange = ref<[string, string]>(rangeDays(30))
const summary = ref<Record<string, any>>({})
const dailyRows = ref<any[]>([])

function applyPreset() {
  dateRange.value = rangeDays(Number(preset.value) || 30)
  loadStats()
}

const coverage = ref<{ savedDays?: number; totalDays?: number }>({})
function asCny(row: any) {
  if (row.revenue == null || !row.exchangeRateCnyToRub) return '—'
  return '¥' + (row.revenue / row.exchangeRateCnyToRub).toLocaleString(undefined, { maximumFractionDigits: 2 })
}

let active = false
let request = 0
async function loadStats() {
  if (!active) return
  const current = ++request
  const store = appStore.activeStorePk
  summary.value = {}
  coverage.value = {}
  dailyRows.value = []
  loading.value = store !== null
  if (store === null) return
  try {
    const [dateFrom, dateTo] = dateRange.value || rangeDays(30)
    const res = await erpApi.getSalesStats({ dateFrom, dateTo, storeId: store || 'all' })
    if (current !== request || store !== appStore.activeStorePk) return
    if (res.code !== 200 || !res.data) {
      ElMessage.error(res.msg || '读取销售快照失败')
      return
    }
    const data = res.data
    if (data.scope === 'all') {
      dailyRows.value = data.snapshots.map((item: any) => ({
        ...item.snapshot, storeName: item.store.name, coverage: item.coverage,
      }))
    } else {
      summary.value = data.snapshot || {}
      coverage.value = data.coverage || {}
      dailyRows.value = (data.snapshot?.daily || []).map((day: any) => ({
        ...day, exchangeRateCnyToRub: data.snapshot.exchangeRateCnyToRub,
      }))
    }
  } finally {
    if (current === request) loading.value = false
  }
}

async function syncSales() {
  if (!appStore.activeStorePk) {
    ElMessage.warning('请先在顶部选择一家已授权店铺再同步销量')
    return
  }
  syncing.value = true
  try {
    const [dateFrom, dateTo] = dateRange.value || rangeDays(30)
    const res = await erpApi.syncSalesStats({ storeId: appStore.activeStorePk, dateFrom, dateTo })
    if (res.code === 200) {
      ElMessage.success('销量同步完成')
      loadStats()
    } else {
      ElMessage.error(res.msg || '同步失败')
    }
  } finally {
    syncing.value = false
  }
}

watch(() => appStore.activeStorePk, loadStats)
onActivated(() => { active = true; loadStats() })
onDeactivated(() => { active = false })
</script>

<style scoped>
.sales-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.kpi-lbl {
  font-size: 12px;
  color: var(--erp-text-muted);
}

.kpi-val {
  margin-top: 6px;
  font-size: 22px;
  font-weight: 700;
  color: var(--erp-text);
}
</style>
