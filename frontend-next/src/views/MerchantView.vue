<template>
  <section class="erp-page erp-page--scroll merchant">
    <header class="erp-heading">
      <div class="page-head-title">
        <h1>{{ t('运营中心') }}</h1>
        <span class="head-sub">{{ app.activeStore?.alias || t('全部店铺') }}</span>
      </div>
      <div class="erp-heading-actions">
        <el-select v-if="!app.activeStorePk" v-model="shop" style="width: 184px" :disabled="busy">
          <el-option value="" :label="t('全部店铺')" />
          <el-option v-for="s in app.stores" :key="s.id" :value="String(s.id)" :label="s.alias" />
        </el-select>
        <el-button :loading="loading" @click="load">{{ t('刷新') }}</el-button>
      </div>
    </header>

    <div class="erp-card merchant-panel" v-loading="loading">
      <el-tabs v-model="tab" class="merchant-tabs">
        <el-tab-pane v-for="(title, k) in tabs" :key="k" :name="k" :label="t(title)" :disabled="busy" />
      </el-tabs>

      <el-alert v-if="error" type="error" :closable="false" :title="error" />
      <el-empty v-else-if="!shop && tab !== 'summary'" :description="t('请选择目标店铺')" />

      <template v-else>
        <div v-if="['summary', 'returns'].includes(tab)" class="merchant-tools">
          <el-date-picker
            v-model="range"
            type="daterange"
            value-format="YYYY-MM-DD"
            :clearable="false"
            style="max-width: 280px"
            @change="load"
          />
          <el-button v-if="shop" type="primary" :loading="busy" @click="sync">
            {{ tab === 'summary' ? t('同步广告') : t('同步退货与退款') }}
          </el-button>
          <div class="merchant-tools-right">
            <el-button v-if="tab === 'summary'" @click="$router.push('/sales')">{{ t('销售趋势') }}</el-button>
            <el-button v-else @click="$router.push('/orders')">{{ t('订单管理') }}</el-button>
          </div>
        </div>

        <template v-if="data">
          <template v-if="tab === 'summary'">
            <!-- Executive Summary KPI Strip -->
            <div v-if="summaryKpis" class="erp-kpi-grid merchant-kpis">
              <div class="erp-kpi">
                <span class="erp-kpi-label">{{ t('包裹') }} / {{ t('件数') }}</span>
                <strong class="erp-kpi-value">{{ summaryKpis.count }} <small class="kpi-sub">/ {{ summaryKpis.units }}</small></strong>
              </div>
              <div class="erp-kpi">
                <span class="erp-kpi-label">{{ t('已核对') }}</span>
                <strong class="erp-kpi-value">{{ summaryKpis.verified }}</strong>
              </div>
              <div class="erp-kpi">
                <span class="erp-kpi-label">{{ t('利润 (CNY)') }}</span>
                <strong class="erp-kpi-value" :class="{ 'is-pos': summaryKpis.profit > 0, 'is-neg': summaryKpis.profit < 0 }">
                  {{ summaryKpis.hasProfit ? '¥' + summaryKpis.profit.toFixed(2) : '—' }}
                </strong>
              </div>
              <div class="erp-kpi">
                <span class="erp-kpi-label">{{ t('广告费') }} ₽</span>
                <strong class="erp-kpi-value">{{ summaryKpis.hasSpend ? '₽' + summaryKpis.spend.toFixed(2) : '—' }}</strong>
              </div>
            </div>

            <div class="section-block">
              <div class="section-head">
                <h3>{{ t('店铺') }}</h3>
                <span class="section-note">{{ t('按 UTC 下单日统计。广告为报表日期，金额为卢布。利润仅包含已核对包裹。') }}</span>
              </div>
              <el-table :data="data.reports" highlight-current-row @row-click="(row: any) => (focus = row)">
                <el-table-column prop="alias" :label="t('店铺')" min-width="140">
                  <template #default="{ row }">
                    <strong class="shop-name" :class="{ 'is-focused': focus?.alias === row.alias }">{{ row.alias }}</strong>
                  </template>
                </el-table-column>
                <el-table-column prop="count" :label="t('包裹')" sortable align="right" width="90" />
                <el-table-column prop="units" :label="t('件数')" sortable align="right" width="90" />
                <el-table-column prop="verified" :label="t('已核对')" align="right" width="95" />
                <el-table-column :label="t('利润 (CNY)')" min-width="120" align="right">
                  <template #default="{ row }">
                    <span class="mono" :class="{ 'is-pos': Number(row.profit) > 0, 'is-neg': Number(row.profit) < 0 }">
                      {{ row.profit ?? '—' }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column :label="t('广告费') + ' ₽'" min-width="115" align="right">
                  <template #default="{ row }"><span class="mono">{{ row.spend ?? '—' }}</span></template>
                </el-table-column>
                <el-table-column label="ROAS" align="right" width="90">
                  <template #default="{ row }"><span class="mono">{{ row.roas ?? '—' }}</span></template>
                </el-table-column>
                <el-table-column width="85" align="center">
                  <template #default="{ row }">
                    <el-button link type="primary" @click.stop="focus = row">{{ t('明细') }}</el-button>
                  </template>
                </el-table-column>
              </el-table>
            </div>

            <template v-if="focus">
              <div class="section-block">
                <div class="section-head">
                  <h3>{{ focus.alias }} · {{ t('经营日报') }}</h3>
                </div>
                <div v-if="dailyChartItems.length > 1" class="merchant-chart-box">
                  <SvgTrendChart :items="dailyChartItems" mode="bar" unit-prefix="¥" :height="150" :aria-label="t('经营日报')" />
                </div>
                <div class="merchant-grid">
                  <el-table :data="focus.days" max-height="290" border>
                    <el-table-column prop="day" :label="t('日期')" min-width="110">
                      <template #default="{ row }"><span class="mono">{{ row.day }}</span></template>
                    </el-table-column>
                    <el-table-column prop="count" :label="t('包裹')" align="right" />
                    <el-table-column prop="units" :label="t('件数')" align="right" />
                    <el-table-column prop="profit" :label="t('利润 (CNY)')" min-width="120" align="right">
                      <template #default="{ row }"><span class="mono">{{ row.profit ?? '—' }}</span></template>
                    </el-table-column>
                  </el-table>
                  <el-table :data="focus.best" max-height="290" border>
                    <el-table-column type="index" width="46" align="center" />
                    <el-table-column prop="offer" :label="t('热销货号')" min-width="130">
                      <template #default="{ row }"><CopyChip :text="row.offer" /></template>
                    </el-table-column>
                    <el-table-column prop="units" :label="t('件数')" width="96" align="right" />
                  </el-table>
                </div>
              </div>

              <div class="section-block">
                <div class="section-head">
                  <h3>{{ t('广告分析') }}</h3>
                  <span class="section-note">{{ t('估算用同步广告费替换包裹手填广告费，仅在全部包裹已核对时显示。') }}</span>
                </div>
                <div v-if="focus.spend != null" class="ad-calc-bar">
                  <span>{{ t('广告成交额') }} <strong class="mono">₽{{ focus.revenue }}</strong></span>
                  <span class="ad-calc-pair">
                    <span>1 ₽ =</span>
                    <el-input-number v-model="rate" :precision="6" :min="0.000001" :controls="false" placeholder="CNY" style="width: 112px" />
                  </span>
                  <el-checkbox v-model="adOnly">{{ t('报表广告费未在平台净额扣除') }}</el-checkbox>
                  <strong class="ad-adjusted">{{ t('广告后利润估算') }} <span class="mono">¥{{ adjusted }}</span></strong>
                </div>
                <el-table :data="focus.ads" max-height="240">
                  <el-table-column prop="day" :label="t('日期')" width="120">
                    <template #default="{ row }"><span class="mono">{{ row.day }}</span></template>
                  </el-table-column>
                  <el-table-column prop="title" :label="t('广告活动')" min-width="160" />
                  <el-table-column prop="spend" :label="t('广告费') + ' ₽'" align="right" />
                  <el-table-column prop="revenue" :label="t('广告成交额') + ' ₽'" align="right" />
                </el-table>
              </div>
            </template>

            <div v-if="data.links?.length" class="section-block">
              <div class="section-head">
                <h3>{{ t('跨店关联') }}</h3>
              </div>
              <el-table :data="data.links" max-height="280">
                <el-table-column prop="link" :label="t('关联编码')" />
                <el-table-column prop="shop" :label="t('店铺')" />
                <el-table-column prop="offer" :label="t('货号')">
                  <template #default="{ row }"><CopyChip :text="row.offer" /></template>
                </el-table-column>
                <el-table-column prop="stock" :label="t('库存')" align="right" width="100" />
              </el-table>
            </div>
          </template>

          <template v-else-if="tab === 'returns'">
            <div class="returns-banner">
              <div class="returns-loss">
                <span class="erp-kpi-label">{{ t('售后亏损') }}</span>
                <strong class="mono is-neg">¥{{ data.loss }}</strong>
              </div>
              <div class="returns-tags">
                <el-tag v-for="r in data.reasons" :key="r.name" type="info">{{ r.name }} × {{ r.count }}</el-tag>
              </div>
              <p class="section-note" style="margin: 0">
                {{ t('日期用于同步。以下为本店历史记录。退货按包裹去重统计已核对亏损，退款以结算流水为准。') }}
              </p>
            </div>

            <div class="section-block">
              <el-table :data="data.returns" max-height="360">
                <el-table-column prop="posting" :label="t('包裹号')" min-width="150">
                  <template #default="{ row }"><CopyChip :text="row.posting" /></template>
                </el-table-column>
                <el-table-column prop="offer" :label="t('货号')">
                  <template #default="{ row }"><CopyChip :text="row.offer" /></template>
                </el-table-column>
                <el-table-column prop="reason" :label="t('退货原因')" min-width="180" />
                <el-table-column prop="state" :label="t('状态')" width="110" />
                <el-table-column prop="profit" :label="t('利润 (CNY)')" align="right" width="120" />
              </el-table>
            </div>

            <div class="section-block">
              <div class="section-head"><h3>{{ t('退款流水') }}</h3></div>
              <el-table :data="data.refunds" max-height="300">
                <el-table-column prop="occurred" :label="t('发生时间')" min-width="145" />
                <el-table-column prop="posting" :label="t('包裹号')" min-width="145">
                  <template #default="{ row }"><CopyChip :text="row.posting" /></template>
                </el-table-column>
                <el-table-column prop="name" :label="t('类型')" />
                <el-table-column prop="amount" :label="t('金额')" align="right" />
                <el-table-column prop="currency" :label="t('币种')" width="84" />
              </el-table>
            </div>
          </template>

          <StockPlanner v-else-if="tab === 'stock'" :items="data" :shop="shop" @saved="load" />
          <Purchasing v-else-if="tab === 'purchase'" :data="data" :shop="shop" @saved="load" />
          <ShopPlan v-else-if="tab === 'plan'" :plan="data" :shop="shop" @saved="load" />
        </template>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref, computed, watch, onActivated, onDeactivated } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute } from 'vue-router'
import { t } from '@/i18n'
import { apiRequest } from '@/api/client'
import { submit } from '@/api/merchant'
import { useAppStore } from '@/stores/app'
import StockPlanner from '@/components/StockPlanner.vue'
import Purchasing from '@/components/Purchasing.vue'
import ShopPlan from '@/components/ShopPlan.vue'
import SvgTrendChart, { type ChartPointInput } from '@/components/SvgTrendChart.vue'
import CopyChip from '@/components/CopyChip.vue'

defineOptions({ name: 'Merchant' })

const app = useAppStore()
const route = useRoute()
const tabs = { summary: '经营与广告', stock: '补货与定价', purchase: '采购管理', returns: '退货退款', plan: '同步与通知' }
const tab = ref('summary')
const shop = ref('')
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const data = ref<any>()
const focus = ref<any>()
const rate = ref<number>()
const adOnly = ref(false)
const day = (ago: number) => new Date(Date.now() - 86400000 * ago).toISOString().slice(0, 10)
const range = ref([day(6), day(0)])

const summaryKpis = computed(() => {
  const reports: any[] = data.value?.reports || []
  if (!reports.length) return null
  let count = 0, units = 0, verified = 0, profit = 0, spend = 0
  let hasProfit = false, hasSpend = false
  for (const r of reports) {
    count += Number(r.count || 0)
    units += Number(r.units || 0)
    verified += Number(r.verified || 0)
    if (r.profit != null) { profit += Number(r.profit); hasProfit = true }
    if (r.spend != null) { spend += Number(r.spend); hasSpend = true }
  }
  return { count, units, verified, profit, spend, hasProfit, hasSpend }
})

const dailyChartItems = computed<ChartPointInput[]>(() =>
  (focus.value?.days || []).map((d: any) => ({
    key: String(d.day),
    label: String(d.day),
    shortLabel: String(d.day).slice(5),
    value: d.profit != null ? Number(d.profit) : null,
    formattedValue: d.profit != null ? '¥' + Number(d.profit).toFixed(2) : '—',
    subLabel: `${d.count ?? 0} ${t('包裹')} · ${d.units ?? 0} ${t('件')}`,
  }))
)

const adjusted = computed(() => {
  const f = focus.value
  return adOnly.value && rate.value && f.profit != null && f.count === f.verified
    ? (Number(f.profit) + Number(f.expense) - Number(f.spend) * rate.value).toFixed(2)
    : '—'
})

let version = 0, active = false
async function load() {
  if (!active) return
  const n = ++version
  data.value = undefined; focus.value = undefined; error.value = ''; adOnly.value = false
  loading.value = false
  if (!shop.value && tab.value !== 'summary') return
  loading.value = true
  const params = new URLSearchParams({ storeId: shop.value, dateFrom: range.value[0], dateTo: range.value[1] })
  const result = await apiRequest('/api/merchant/' + tab.value + '?' + params)
  if (n !== version) return
  loading.value = false
  if (result.code !== 200) { error.value = result.msg; return }
  data.value = result.data
  focus.value = result.data.reports?.[0]
}

async function sync() {
  const returns = tab.value === 'returns', storeId = shop.value
  const dates = { storeId, dateFrom: range.value[0], dateTo: range.value[1] }
  let currency = ''
  if (returns) {
    const confirm = await ElMessageBox.prompt(
      t('输入账单币种，同步退货和结算流水'),
      t('同步退货与退款'),
      { inputPattern: /^(RUB|CNY|USD|EUR|KZT|BYN)$/, inputPlaceholder: 'RUB / CNY / USD / EUR / KZT / BYN' }
    ).catch(() => null)
    if (!confirm) return
    currency = confirm.value
  }
  busy.value = true
  try {
    const r = await submit('sync', { ...dates, action: returns ? 'returns' : 'ads' })
    if (!r) return
    if (returns) {
      const ledger = await apiRequest('/api/finance/sync', { method: 'POST', body: JSON.stringify({ ...dates, currency }), timeout: 240000 })
      if (ledger.code !== 200) { ElMessage.warning(ledger.msg); await load(); return }
    }
    ElMessage.success(t('同步完成') + ' · ' + r.count)
    await load()
  } finally {
    busy.value = false
  }
}

watch([tab, shop], load)
watch(() => app.activeStorePk, pk => { if (active) shop.value = pk || '' })
watch(focus, () => { adOnly.value = false })
onActivated(() => {
  active = true
  const requested = String(route.query.tab || '')
  if (Object.hasOwn(tabs, requested)) tab.value = requested
  shop.value = app.activeStorePk || ''
  load()
})
onDeactivated(() => { active = false; version++ })
</script>

<style>
.merchant-panel {
  padding: 12px 20px 24px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.merchant-tabs .el-tabs__header {
  margin-bottom: 4px;
}
.merchant-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin: 4px 0;
}
.merchant-tools-right {
  margin-left: auto;
  display: flex;
  gap: 8px;
}
.merchant-tools > .el-input,
.merchant-tools > .el-select {
  width: 190px;
}
.merchant-kpis {
  margin-bottom: 2px;
}
.kpi-sub {
  font-size: 13px;
  font-weight: 400;
  color: var(--erp-text-muted);
}
.is-pos {
  color: var(--erp-green);
}
.is-neg {
  color: var(--erp-red);
}
.section-block {
  border: 1px solid var(--erp-border-light);
  border-radius: 10px;
  background: var(--erp-surface);
  overflow: hidden;
}
.section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 11px 14px;
  border-bottom: 1px solid var(--erp-border-light);
  background: var(--erp-surface-subtle);
}
.section-head h3,
.merchant-panel h3 {
  font-size: 14px;
  font-weight: 600;
  margin: 0;
  color: var(--erp-text);
}
.section-note,
.merchant-help {
  font-size: 12px;
  line-height: 1.6;
  color: var(--erp-text-muted);
  margin: 6px 0;
}
.shop-name {
  font-weight: 500;
}
.shop-name.is-focused {
  color: var(--erp-blue);
  font-weight: 600;
}
.merchant-chart-box {
  padding: 12px 16px 6px;
  border-bottom: 1px solid var(--erp-border-light);
}
.merchant-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  padding: 12px 14px;
}
.ad-calc-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px 18px;
  padding: 10px 14px;
  font-size: 12.5px;
  background: var(--erp-surface-subtle);
  border-bottom: 1px solid var(--erp-border-light);
}
.ad-calc-pair {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.ad-adjusted {
  margin-left: auto;
  font-size: 13px;
}
.returns-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px 18px;
  padding: 12px 16px;
  border-radius: 10px;
  border: 1px solid var(--erp-border);
  background: var(--erp-surface-subtle);
}
.returns-loss {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.returns-loss strong {
  font-size: 20px;
  font-weight: 600;
}
.returns-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
@media (max-width: 960px) {
  .merchant-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .merchant-panel {
    padding: 10px 12px;
  }
}
</style>
