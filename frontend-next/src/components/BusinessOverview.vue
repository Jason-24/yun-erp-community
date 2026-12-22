<template>
  <div class="business">
    <article v-if="today" class="biz-card profit">
      <header>
        <div class="card-head-left">
          <strong>{{ t('今日已核对利润') }}</strong>
          <span class="unit-pill">{{ t('人民币') }}</span>
        </div>
        <button type="button" class="card-link" @click="finance(today.day)">
          {{ t('核对流水') }} <el-icon><ArrowRight /></el-icon>
        </button>
      </header>
      <b class="amount" :class="{ negative: Number(today.profit) < 0 }">{{ amount(today.profit) }}</b>
      <div class="caption">
        {{ t('已核对 {confirmed} 个包裹 · {pending} 个待核对', { confirmed: today.confirmed, pending: today.pending }) }}
      </div>
      <div class="chart-head">
        <span>{{ t('近 7 日利润') }}</span>
        <span class="mono">{{ focus ? focus.label + ' · ' + focus.formattedValue : '' }}</span>
      </div>
      <div class="series">
        <SvgTrendChart
          :items="chartItems"
          mode="bar"
          unit-prefix="¥"
          :height="146"
          :aria-label="t('近 7 日利润')"
          @hover="focus = $event"
          @select="item => finance(item.key)"
        />
      </div>
      <footer>{{ t('按末笔入账日（北京）归集，退款后需复核') }}</footer>
    </article>

    <article v-if="data.orders" class="biz-card">
      <header>
        <strong>{{ t('待处理订单') }}</strong>
        <button type="button" class="card-link" @click="router.push('/orders?actionable=1')">
          {{ t('查看全部') }} <el-icon><ArrowRight /></el-icon>
        </button>
      </header>
      <div class="stat">
        <b>{{ data.orders.total }}</b>
        <span class="stat-unit">{{ t('个包裹') }}</span>
        <span class="stat-pill" :class="{ alert: data.orders.overdue }">
          {{ t('{overdue} 个已逾期', { overdue: data.orders.overdue }) }}
        </span>
      </div>
      <div class="line-list">
        <button
          v-for="item in data.orders.list"
          :key="item.alias + item.posting"
          type="button"
          class="line"
          @click="router.push({ path: '/orders', query: { keyword: item.posting } })"
        >
          <span class="line-main">
            <strong class="mono">{{ item.posting }}</strong>
            <small>{{ item.alias }} · {{ t(labels[item.status]) }}</small>
          </span>
          <span class="line-end" :class="{ alert: item.overdue }">
            {{ item.deadline ? displayTime(item.deadline) : t('未设期限') }}
          </span>
        </button>
        <div v-if="!data.orders.total" class="quiet">
          <span>{{ t('暂无待处理包裹') }}</span>
          <button type="button" class="card-link" @click="router.push('/orders')">{{ t('查看订单同步') }}</button>
        </div>
      </div>
      <footer>{{ t('FBS / rFBS · 按发货期限排序') }}</footer>
    </article>

    <article v-if="data.stock" class="biz-card">
      <header>
        <strong>{{ t('待补货商品') }}</strong>
        <button type="button" class="card-link" @click="router.push('/online-products?status=low_stock')">
          {{ t('查看全部') }} <el-icon><ArrowRight /></el-icon>
        </button>
      </header>
      <div class="stat">
        <b>{{ data.stock.total }}</b>
        <span class="stat-unit">{{ t('个商品') }}</span>
        <span class="stat-pill" :class="{ alert: data.stock.empty }">
          {{ t('{empty} 个缺货', { empty: data.stock.empty }) }}
        </span>
      </div>
      <div class="line-list">
        <button
          v-for="item in data.stock.list"
          :key="item.id"
          type="button"
          class="line"
          :title="item.title + t(' · 同步于 ') + displayTime(item.synced)"
          @click="router.push({ path: '/online-products', query: { keyword: item.code || item.title, status: 'low_stock' } })"
        >
          <span class="line-main">
            <strong>{{ item.title || item.code }}</strong>
            <small>{{ item.alias }} · {{ item.code }}</small>
          </span>
          <span class="line-end" :class="{ alert: !item.stock }">
            {{ item.stock ? t('余 ') + item.stock + t(' 件') : t('缺货') }}
          </span>
        </button>
        <div v-if="!data.stock.total" class="quiet">
          <span>{{ t('未发现低库存商品') }}</span>
          <button type="button" class="card-link" @click="router.push('/online-products')">{{ t('查看在线商品') }}</button>
        </div>
      </div>
      <footer>{{ t('在售及待售 · 按货号预警阈值') }}</footer>
    </article>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight } from '@element-plus/icons-vue'
import { displayTime } from '@/composables/workbenchTime'
import SvgTrendChart, { type ChartPointInput } from '@/components/SvgTrendChart.vue'

type Day = { day: string; confirmed: number; pending: number; profit: string | null }
type Order = { posting: string; alias: string; status: string; overdue: number; deadline: string }
type Stock = { id: number; title: string; code: string; stock: number; alias: string; synced: string }
export type Business = {
  earnings?: Day[]
  orders?: { total: number; overdue: number; list: Order[] }
  stock?: { total: number; empty: number; list: Stock[] }
}

const props = defineProps<{ data: Business }>()
const router = useRouter()
const today = computed(() => props.data.earnings?.[6])
const focus = ref<ChartPointInput>()
const labels: Record<string, string> = {
  awaiting_approve: '待确认',
  awaiting_verification: '待核实',
  awaiting_packaging: '待打包',
  awaiting_deliver: '待发货',
  arbitration: '仲裁中',
}
const finance = (day: string) => router.push({ path: '/finance', query: { settledOn: day } })
const cash = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' })
const amount = (value: string | null) => (value == null ? '—' : cash.format(Number(value)))

const chartItems = computed<ChartPointInput[]>(() =>
  (props.data.earnings || []).map((day, idx) => ({
    key: day.day,
    label: day.day.slice(5),
    shortLabel: idx === 6 ? t('今日') : day.day.slice(5).replace('-', '/'),
    value: day.profit != null ? Number(day.profit) : null,
    formattedValue: amount(day.profit),
    ariaLabel: day.day + t(' 已核对利润 ') + amount(day.profit),
  }))
)
</script>

<style scoped>
.business {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
  gap: 14px;
  margin-bottom: 18px;
  font-variant-numeric: tabular-nums;
}
.biz-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 18px 20px 14px;
  border-radius: 11px;
  background: var(--erp-surface);
  border: 1px solid var(--erp-border);
  box-shadow: var(--erp-shadow-xs);
}
.biz-card.profit {
  border-top: 2px solid var(--erp-blue);
}
header,
.card-head-left,
.stat,
.line,
.chart-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
header strong {
  font-size: 14px;
  font-weight: 600;
  color: var(--erp-text);
}
.unit-pill {
  font-size: 11px;
  font-weight: 500;
  color: var(--erp-text-muted);
  background: var(--erp-surface-muted);
  padding: 1px 7px;
  border-radius: 999px;
}
.card-link {
  background: transparent;
  border: 0;
  color: var(--erp-text-muted);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 5px;
  transition: color 0.12s ease, background-color 0.12s ease;
}
.card-link:hover {
  color: var(--erp-blue);
  background: var(--erp-blue-soft);
}
.amount {
  display: block;
  margin: 10px 0 2px;
  font-size: clamp(24px, 2.2vw, 30px);
  font-weight: 600;
  line-height: 1.2;
  letter-spacing: -0.03em;
  color: var(--erp-text);
  overflow-wrap: anywhere;
}
.amount.negative {
  color: var(--erp-red);
}
.caption {
  font-size: 12px;
  color: var(--erp-text-muted);
}
.chart-head {
  margin-top: 14px;
  margin-bottom: 4px;
  font-size: 11.5px;
  color: var(--erp-text-muted);
}
.series {
  margin: 4px -4px 4px;
  flex: 1;
}
.stat {
  justify-content: flex-start;
  align-items: baseline;
  margin: 10px 0 12px;
}
.stat b {
  font-size: 28px;
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -0.03em;
  color: var(--erp-text);
}
.stat-unit {
  font-size: 12px;
  color: var(--erp-text-muted);
}
.stat-pill {
  margin-left: auto;
  font-size: 11.5px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--erp-surface-muted);
  color: var(--erp-text-secondary);
}
.stat-pill.alert {
  background: var(--erp-red-soft);
  color: var(--erp-red);
}
.line-list {
  flex: 1;
  display: flex;
  flex-direction: column;
}
.line {
  padding: 8px 6px;
  margin: 0 -6px;
  width: calc(100% + 12px);
  border: 0;
  border-top: 1px solid var(--erp-border-light);
  border-radius: 6px;
  background: transparent;
  color: var(--erp-text-secondary);
  text-align: left;
  cursor: pointer;
  transition: background-color 0.12s ease, color 0.12s ease;
}
.line:hover {
  background: var(--erp-surface-subtle);
  color: var(--erp-text);
}
.line-main {
  min-width: 0;
  flex: 1;
}
.line-end {
  white-space: nowrap;
  font-size: 12px;
  font-weight: 500;
  color: var(--erp-text-muted);
}
.line-end.alert {
  color: var(--erp-red);
}
.line strong,
.line small {
  display: block;
  text-overflow: ellipsis;
  white-space: nowrap;
  overflow: hidden;
}
.line strong {
  font-size: 13px;
  font-weight: 500;
  color: var(--erp-text);
}
.line small {
  color: var(--erp-text-muted);
  font-size: 11.5px;
  margin-top: 2px;
}
.quiet {
  flex: 1;
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 8px;
  min-height: 110px;
  color: var(--erp-text-muted);
  font-size: 12.5px;
  border-top: 1px solid var(--erp-border-light);
}
footer {
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px solid var(--erp-border-light);
  color: var(--erp-text-muted);
  font-size: 11.5px;
}
</style>
