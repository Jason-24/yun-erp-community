<template>
  <div class="erp-page">
    <header class="erp-heading">
      <div class="page-head-title">
        <h1>{{ t('销售统计') }}</h1>
        <span class="head-sub">{{ appStore.activeStore?.alias || t('全部店铺') }} · {{ t('仅读取本地已同步快照') }}</span>
      </div>
      <div class="erp-heading-actions">
        <el-button v-if="session.can('sales.sync')" type="primary" :loading="syncing" :icon="Refresh" @click="syncSales">
          {{ t('从 Ozon 同步销量') }}
        </el-button>
      </div>
    </header>

    <!-- Summary KPI Grid (Single store + All stores) -->
    <div class="sales-kpi-grid" v-loading="loading">
      <div class="erp-card kpi-card">
        <div class="kpi-lbl">{{ t('区间下单件数') }}</div>
        <div class="kpi-val mono">{{ kpiSummary.units }}</div>
      </div>
      <div class="erp-card kpi-card">
        <div class="kpi-lbl">{{ t('销售额 (RUB)') }}</div>
        <div class="kpi-val mono">{{ kpiSummary.revenue }}</div>
      </div>
      <div class="erp-card kpi-card">
        <div class="kpi-lbl">{{ t('估算销售额 (CNY)') }}</div>
        <div class="kpi-val mono">{{ kpiSummary.cny }}</div>
      </div>
      <div class="erp-card kpi-card">
        <div class="kpi-lbl">{{ appStore.activeStoreId ? t('已同步天数 / 区间天数') : t('已同步店铺数') }}</div>
        <div class="kpi-val mono">{{ kpiSummary.coverage }}</div>
      </div>
    </div>

    <!-- Precision Interactive SVG Trend Chart -->
    <div v-if="appStore.activeStoreId && trendPoints.length" class="erp-card trend-card">
      <div class="trend-head">
        <div class="trend-title-row">
          <strong>{{ trendMetric === 'revenue' ? t('每日销售额趋势 (RUB)') : t('下单件数') }}</strong>
          <span class="head-sub mono">
            {{ focusedDay ? dayLabel(focusedDay) : `${trendPoints[0]?.label} ~ ${trendPoints[trendPoints.length - 1]?.label}` }}
          </span>
        </div>
        <div class="trend-switch">
          <button type="button" :class="{ 'is-active': trendMetric === 'revenue' }" @click="trendMetric = 'revenue'">{{ t('销售额 (RUB)') }}</button>
          <button type="button" :class="{ 'is-active': trendMetric === 'units' }" @click="trendMetric = 'units'">{{ t('下单件数') }}</button>
        </div>
      </div>
      <SvgTrendChart
        :items="trendPoints"
        mode="area"
        :unit-prefix="trendMetric === 'revenue' ? '₽' : ''"
        :height="168"
        :aria-label="t('每日销售额趋势 (RUB)')"
        @hover="onChartHover"
      />
    </div>

    <div class="erp-card erp-card--table">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <div class="preset-pills" role="radiogroup" :aria-label="t('统计周期')">
            <button v-for="p in presets" :key="p.value" type="button" role="radio" class="preset-pill"
              :class="{ 'is-active': preset === p.value }" :aria-checked="preset === p.value"
              @click="preset = p.value; applyPreset()">
              {{ t(p.label) }}
            </button>
          </div>
          <el-date-picker
            v-model="dateRange"
            type="daterange"
            value-format="YYYY-MM-DD"
            :range-separator="t('至')"
            :start-placeholder="t('开始日期')"
            :end-placeholder="t('结束日期')"
            style="width: 240px; max-width: 100%"
            @change="preset = ''; loadStats()"
          />
          <el-button @click="loadStats">{{ t('查询本地快照') }}</el-button>
        </div>
        <strong class="table-title">{{ appStore.activeStoreId ? t('每日销售明细') : t('各店铺销售概览') }}</strong>
      </div>
      <div class="erp-table-wrap" v-loading="loading">
        <el-table :data="dailyRows" height="100%" :row-class-name="!appStore.activeStoreId ? 'is-clickable-row' : ''" @row-click="onRowClick">
          <el-table-column v-if="!appStore.activeStoreId" prop="storeName" :label="t('店铺')" min-width="180">
            <template #default="{ row }">
              <span class="store-drill">{{ row.storeName }}</span>
            </template>
          </el-table-column>
          <el-table-column v-else prop="date" :label="t('日期')" width="130">
            <template #default="{ row }"><span class="mono">{{ row.date }}</span></template>
          </el-table-column>
          <el-table-column prop="orderedUnits" :label="t('下单件数')" width="110" align="right">
            <template #default="{ row }"><span class="mono">{{ row.orderedUnits ?? '—' }}</span></template>
          </el-table-column>
          <el-table-column :label="t('销售额 (RUB)')" width="140" align="right">
            <template #default="{ row }"><span class="mono">{{ row.revenue?.toLocaleString(locale) ?? '—' }}</span></template>
          </el-table-column>
          <el-table-column :label="t('折合 CNY')" width="140" align="right">
            <template #default="{ row }">
              <span class="mono">{{ asCny(row) }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('数据状态')" min-width="140">
            <template #default="{ row }">
              <el-tag v-if="row.coverage" :type="row.coverage.complete ? 'success' : 'warning'" size="small" effect="light">
                {{ t('已同步 {savedDays} / {totalDays} 天', { savedDays: row.coverage.savedDays, totalDays: row.coverage.totalDays }) }}
              </el-tag>
              <el-tag v-else :type="row.saved ? 'success' : 'warning'" size="small" effect="light">{{ row.saved ? t('已同步') : t('未同步') }}</el-tag>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <el-dialog v-if="session.can('sales.sync')" v-model="syncPickVisible" :title="t('选择要同步的店铺')" width="min(420px, 94vw)" destroy-on-close>
      <el-form label-position="top">
        <el-form-item :label="t('目标店铺')">
          <el-select v-model="syncStorePk" :placeholder="t('请选择目标店铺')" style="width: 100%">
            <el-option v-for="s in appStore.stores" :key="s.id" :value="String(s.id)"
              :label="s.alias + ' (' + (s.currency || 'CNY') + ')'" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="syncPickVisible = false">{{ t('取消') }}</el-button>
        <el-button type="primary" :loading="syncing" :disabled="!syncStorePk" @click="confirmSyncStore">{{ t('开始同步') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { locale, t } from '@/i18n'
import { computed, onActivated, onDeactivated, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'
import SvgTrendChart, { type ChartPointInput } from '@/components/SvgTrendChart.vue'

defineOptions({ name: 'Sales' })

const appStore = useAppStore()
const session = useSessionStore()
const loading = ref(false)
const syncing = ref(false)
const syncPickVisible = ref(false)
const syncStorePk = ref('')
const preset = ref('30')
const presets = [
  { value: '7', label: '近 7 天' },
  { value: '30', label: '近 30 天' },
  { value: '90', label: '近 90 天' },
]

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
const focusedDay = ref<any>()
const trendMetric = ref<'revenue' | 'units'>('revenue')

function applyPreset() {
  dateRange.value = rangeDays(Number(preset.value) || 30)
  loadStats()
}

const coverage = ref<{ savedDays?: number; totalDays?: number }>({})
function asCny(row: any) {
  if (row.revenue == null || !row.exchangeRateCnyToRub) return '—'
  return '¥' + (row.revenue / row.exchangeRateCnyToRub).toLocaleString(locale.value, { maximumFractionDigits: 2 })
}

const kpiSummary = computed(() => {
  if (appStore.activeStoreId) {
    return {
      units: summary.value.orderedUnits != null ? Number(summary.value.orderedUnits).toLocaleString(locale.value) : '—',
      revenue: summary.value.revenue != null ? Number(summary.value.revenue).toLocaleString(locale.value) : '—',
      cny: asCny(summary.value),
      coverage: `${coverage.value.savedDays ?? 0} / ${coverage.value.totalDays ?? '—'}`,
    }
  }
  const rows = dailyRows.value
  const syncedStores = rows.filter((r) => r.coverage?.savedDays > 0).length
  if (!syncedStores) return { units: '—', revenue: '—', cny: '—', coverage: `0 / ${rows.length}` }
  const units = rows.reduce((sum, r) => sum + Number(r.orderedUnits || 0), 0)
  const revenue = rows.reduce((sum, r) => sum + Number(r.revenue || 0), 0)
  let cnyTotal = 0
  let hasCny = false
  for (const r of rows) {
    if (r.revenue != null && r.exchangeRateCnyToRub) {
      cnyTotal += Number(r.revenue) / Number(r.exchangeRateCnyToRub)
      hasCny = true
    }
  }
  return {
    units: units.toLocaleString(locale.value),
    revenue: revenue.toLocaleString(locale.value),
    cny: hasCny ? '¥' + cnyTotal.toLocaleString(locale.value, { maximumFractionDigits: 2 }) : '—',
    coverage: `${syncedStores} / ${rows.length}`,
  }
})

function dayLabel(day: any) {
  if (day.revenue == null) return `${day.date} · ${t('未同步')}`
  return `${day.date} · ${day.orderedUnits} ${t('件')} · ₽${Number(day.revenue).toLocaleString(locale.value)}`
}

const orderedDays = computed(() => {
  if (!appStore.activeStoreId || !dailyRows.value.length) return []
  return [...dailyRows.value].sort((a, b) => String(a.date).localeCompare(String(b.date)))
})

const trendPoints = computed<ChartPointInput[]>(() =>
  orderedDays.value.map((r) => {
    const val = trendMetric.value === 'revenue'
      ? (r.revenue != null ? Number(r.revenue) : null)
      : (r.orderedUnits != null ? Number(r.orderedUnits) : null)
    return {
      key: String(r.date),
      label: String(r.date),
      shortLabel: String(r.date).slice(5),
      value: val,
      formattedValue: val == null
        ? t('未同步')
        : trendMetric.value === 'revenue'
          ? '₽' + val.toLocaleString(locale.value)
          : val.toLocaleString(locale.value) + ' ' + t('件'),
      subLabel: trendMetric.value === 'revenue' && r.orderedUnits != null
        ? `${r.orderedUnits} ${t('件')}`
        : r.revenue != null
          ? `₽${Number(r.revenue).toLocaleString(locale.value)}`
          : '',
      ariaLabel: dayLabel(r),
    }
  })
)

function onChartHover(item: ChartPointInput | undefined) {
  focusedDay.value = item ? orderedDays.value.find((d) => String(d.date) === item.key) : undefined
}

function onRowClick(row: any) {
  if (appStore.activeStoreId || !row?.storeKey) return
  appStore.setActiveStore(String(row.storeKey))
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
  focusedDay.value = undefined
  loading.value = store !== null
  if (store === null) return
  try {
    const [dateFrom, dateTo] = dateRange.value || rangeDays(30)
    const res = await erpApi.getSalesStats({ dateFrom, dateTo, storeId: store || 'all' })
    if (current !== request || store !== appStore.activeStorePk) return
    if (res.code !== 200 || !res.data) {
      ElMessage.error(res.msg || t('读取销售快照失败'))
      return
    }
    const data = res.data
    if (data.scope === 'all') {
      dailyRows.value = data.snapshots.map((item: any) => ({
        ...item.snapshot,
        storeName: item.store.name,
        storeKey: item.store.storeId || item.store.id,
        coverage: item.coverage,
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
    if (!appStore.stores.length) {
      ElMessage.warning(t('请先在顶部选择一家已授权店铺再同步销量'))
      return
    }
    syncStorePk.value = String(appStore.stores[0].id)
    syncPickVisible.value = true
    return
  }
  await runSyncForStore(appStore.activeStorePk)
}

async function confirmSyncStore() {
  if (!syncStorePk.value) return
  const target = syncStorePk.value
  syncPickVisible.value = false
  await runSyncForStore(target)
}

async function runSyncForStore(storeId: string) {
  syncing.value = true
  try {
    const [dateFrom, dateTo] = dateRange.value || rangeDays(30)
    const res = await erpApi.syncSalesStats({ storeId, dateFrom, dateTo })
    if (res.code === 200) {
      ElMessage.success(t('销量同步完成'))
      loadStats()
    } else {
      ElMessage.error(res.msg || t('同步失败'))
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
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 10px;
}

.kpi-card {
  padding: 13px 15px;
}

.kpi-lbl {
  font-size: 12px;
  color: var(--erp-text-muted);
}

.kpi-val {
  margin-top: 6px;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.025em;
  color: var(--erp-text);
}

.trend-card {
  padding: 14px 16px 10px;
  flex-shrink: 0;
}

.trend-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  font-size: 13px;
}

.trend-title-row {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.trend-switch {
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  border-radius: 7px;
  background: var(--erp-surface-muted);
}

.trend-switch button {
  border: 0;
  background: transparent;
  color: var(--erp-text-muted);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  padding: 4px 10px;
  border-radius: 5px;
  cursor: pointer;
}

.trend-switch button.is-active {
  background: var(--erp-surface);
  color: var(--erp-text);
  font-weight: 600;
  box-shadow: var(--erp-shadow-xs);
}

.preset-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 3px;
  padding: 2px;
  border-radius: 7px;
  background: var(--erp-surface-muted);
}

.preset-pill {
  padding: 4px 10px;
  border-radius: 5px;
  border: 0;
  background: transparent;
  color: var(--erp-text-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.preset-pill:hover {
  color: var(--erp-text);
}

.preset-pill.is-active {
  background: var(--erp-surface);
  color: var(--erp-text);
  font-weight: 600;
  box-shadow: var(--erp-shadow-xs);
}

.table-title {
  font-size: 13px;
  color: var(--erp-text-secondary);
}

:deep(.is-clickable-row) {
  cursor: pointer;
}

.store-drill {
  color: var(--erp-blue);
  font-weight: 500;
}
</style>
