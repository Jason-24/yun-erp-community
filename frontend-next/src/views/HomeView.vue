<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <section class="home">
    <header class="erp-heading">
      <div class="title">
        <h1>{{ t('运营概览') }}</h1>
        <span class="title-meta">{{ app.activeStore?.alias || t('全部店铺') }} · {{ today }}</span>
      </div>
      <div class="erp-heading-actions">
        <span v-if="updated" class="last-update">{{ t('{updated} 读取本地数据', { updated }) }}</span>
        <el-button @click="router.push('/tasks')">{{ t('任务中心') }}</el-button>
        <el-button :icon="Refresh" :loading="loading" @click="loadData">{{ t('刷新') }}</el-button>
      </div>
    </header>

    <el-alert v-if="error" type="error" :title="error" :closable="false" class="home-alert" />

    <!-- Collapsible 4-Step Cold-Start Onboarding Checklist (formal mode only) -->
    <section v-if="showOnboarding" class="onboarding-card">
      <div class="onboarding-head">
        <div class="onboarding-title">
          <span class="onboarding-pill">{{ completedSteps }} / {{ onboardingSteps.length }}</span>
          <strong>{{ t('开店上手引导') }}</strong>
        </div>
        <button type="button" class="onboarding-dismiss" @click="dismissOnboarding">{{ t('暂时收起') }}</button>
      </div>
      <div class="onboarding-steps">
        <button
          v-for="(step, idx) in onboardingSteps"
          :key="step.key"
          type="button"
          class="onboarding-step"
          :class="{ 'is-done': step.done }"
          @click="router.push(step.to)"
        >
          <span class="step-idx">{{ step.done ? '✓' : idx + 1 }}</span>
          <span class="step-label">{{ t(step.label) }}</span>
          <el-icon class="step-go"><ArrowRight /></el-icon>
        </button>
      </div>
    </section>

    <!-- Business Overview Cards + SVG Profit Chart -->
    <BusinessOverview v-if="business && Object.keys(business).length" :data="business" />

    <!-- Pipeline Metrics Strip -->
    <SkeletonBlock v-if="loading && !loadedAt && cards.length" variant="metrics" :count="cards.length" class="home-sk" />
    <div v-else-if="cards.length" class="metrics">
      <button
        v-for="card in cards"
        :key="card.key"
        type="button"
        class="metric"
        :class="card.key"
        @click="router.push(card.to)"
      >
        <span class="metric-label">
          <span class="metric-icon"><el-icon><component :is="card.icon" /></el-icon></span>
          <span>{{ t(card.label) }}</span>
        </span>
        <span class="metric-number">
          <b>{{ card.value }}</b>
          <el-icon class="metric-arrow"><TopRight /></el-icon>
        </span>
      </button>
    </div>

    <!-- Main 2-Column Workspace Panels -->
    <div class="panels">
      <section class="panel-card queue">
        <header class="panel-head">
          <h2>
            {{ t('待处理事项') }}
            <span class="counter">{{ todoTotal }}</span>
          </h2>
          <div class="filters">
            <button type="button" :aria-pressed="!attentionOnly" @click="attentionOnly = false">{{ t('全部') }}</button>
            <button type="button" :aria-pressed="attentionOnly" @click="attentionOnly = true; folded.attention = false">
              {{ t('仅看异常') }}
            </button>
          </div>
        </header>

        <div class="queue-body">
          <SkeletonBlock v-if="loading && !loadedAt" variant="rows" :count="3" />
          <div class="task-group" v-for="group in groups" :key="group.key">
            <button
              type="button"
              class="group"
              :class="{ urgent: group.key === 'attention' }"
              :aria-expanded="!folded[group.key]"
              @click="folded[group.key] = !folded[group.key]"
            >
              <el-icon><ArrowDown /></el-icon>
              <i class="marker" />
              <strong>{{ group.label }}</strong>
              <span class="counter">{{ group.items.length }}</span>
            </button>
            <div v-if="!folded[group.key]" class="group-items">
              <button
                v-for="item in group.items"
                :key="item.kind + item.id"
                type="button"
                class="task"
                :class="{ 'is-urgent': item.status === 'attention' }"
                @click="openItem(item)"
              >
                <span class="item-info">
                  <ProductThumb :src="item.image" />
                  <span class="text-pair">
                    <strong :title="item.title">{{ item.title }}</strong>
                    <small>{{ item.sku || (item.kind === 'record' ? t('上架记录') : t('采集箱')) }}</small>
                  </span>
                </span>
                <span class="reason" :class="{ attention: item.status === 'attention' }">
                  <span :title="t(item.reason || '')">{{ t(item.reason || '') }}</span>
                </span>
                <span class="action">
                  {{ readOnly && item.kind === 'product' ? t('查看详情') : t(item.action || '') }}
                  <el-icon><ArrowRight /></el-icon>
                </span>
              </button>
            </div>
          </div>

          <p v-if="!loading && !visibleTodos.length" class="empty">
            {{ error ? t('暂时无法读取待办') : attentionOnly ? t('暂无需要处理的异常') : t('暂无待处理事项') }}
          </p>
          <footer v-if="todoTotal > todos.length" class="queue-note">
            {{ t('仅展示优先级最高的 {count} 项，更多请查看采集箱和上架记录。', { count: todos.length }) }}
          </footer>
        </div>

        <div class="quick-grid">
          <button v-if="session.can('products.read')" type="button" @click="router.push('/collect?keyword=')">
            <el-icon><Box /></el-icon>{{ t('进入采集箱') }}
          </button>
          <button v-if="session.can('publish.read')" type="button" @click="router.push('/publish?keyword=')">
            <el-icon><Document /></el-icon>{{ t('查看上架记录') }}
          </button>
        </div>
      </section>

      <section class="panel-card history">
        <header class="panel-head">
          <h2>{{ t('最近动态') }}</h2>
          <el-icon class="muted"><Timer /></el-icon>
        </header>
        <div class="events">
          <button
            v-for="item in activities"
            :key="item.type + item.id"
            type="button"
            class="event"
            :class="{
              failed: item.type === 'publish' && ['failed', 'published_with_errors'].includes(item.status),
              posted: item.type === 'publish',
            }"
            @click="openItem(item)"
          >
            <span class="event-icon">
              <el-icon>
                <Box v-if="item.type === 'collect'" />
                <WarningFilled v-else-if="item.status === 'failed'" />
                <Upload v-else />
              </el-icon>
            </span>
            <span class="text-pair">
              <span class="event-heading">
                <strong>{{ item.type === 'collect' ? t('已采集') : item.status === 'failed' ? t('上架失败') : (t(item.statusText || '') || t('上架记录')) }}</strong>
                <time :title="item.time">{{ displayTime(item.time) }}</time>
              </span>
              <small :title="item.name">{{ item.name }}</small>
            </span>
          </button>
          <div v-if="!loading && !activities.length" class="empty">{{ t('暂无动态') }}</div>
        </div>
      </section>
    </div>

    <!-- System Health Footer Strip -->
    <section v-if="systems.length" class="systems">
      <h2><el-icon><Monitor /></el-icon>{{ t('服务状态') }}</h2>
      <div class="system-items">
        <template v-for="sys in systems" :key="sys.key">
          <button
            v-if="systemTarget(sys.key)"
            type="button"
            class="system is-link"
            @click="router.push(systemTarget(sys.key)!)"
          >
            <span>{{ t(sys.label) }}</span>
            <strong :class="sys.status">{{ systemText(sys.text) }}</strong>
            <el-icon class="sys-arrow"><ArrowRight /></el-icon>
          </button>
          <div v-else class="system">
            <span>{{ t(sys.label) }}</span>
            <strong :class="sys.status">{{ systemText(sys.text) }}</strong>
          </div>
        </template>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { locale, t } from '@/i18n'
import { computed, onActivated, onDeactivated, ref, watch } from 'vue'
import BusinessOverview, { type Business } from '@/components/BusinessOverview.vue'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'
import { useRouter } from 'vue-router'
import {
  ArrowRight, ArrowDown, TopRight, Box, Clock, Document, Goods, Monitor, Refresh, TakeawayBox,
  Timer, Upload, Warning, WarningFilled,
} from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import ProductThumb from '@/components/ProductThumb.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import { displayTime } from '@/composables/workbenchTime'

defineOptions({ name: 'Home' })

const router = useRouter()
const app = useAppStore()
const business = ref<Business>()
let active = false, version = 0
const session = useSessionStore()
const readOnly = computed(() => !session.can('products.write'))
const loading = ref(false)
const error = ref('')
const loadedAt = ref<Date>()
const today = computed(() => loadedAt.value?.toLocaleDateString(locale.value, {
  timeZone: 'Asia/Shanghai', month: 'long', day: 'numeric', weekday: 'long',
}).replace('星期', ' · 星期'))
const updated = computed(() => loadedAt.value?.toLocaleTimeString(locale.value, {
  timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false,
}))

function systemText(text: string) {
  const stores = text.match(/^(\d+\/\d+) 家已授权$/)
  return stores ? t('{count} 家已授权', { count: stores[1] }) : t(text)
}
const systemLinks: Record<string, string> = {
  stores: '/store-manage',
  ai: '/model-manage',
  database: '/database-settings',
  collector: '/collect',
}
function systemTarget(key: string) {
  const to = systemLinks[key]
  return to && session.canVisit(router.resolve(to).meta) ? to : ''
}
const metrics = ref<{ key: string; label: string; value: number }[]>([])
interface WorkItem {
  id: string
  kind?: string
  type?: string
  title?: string
  name?: string
  status: string
  statusText?: string
  image?: string
  sku?: string
  reason?: string
  action?: string
  time?: string
}
const todos = ref<WorkItem[]>([])
const activities = ref<WorkItem[]>([])
const systems = ref<{ key: string; label: string; text: string; status: string }[]>([])
const todoTotal = ref(0)
const attentionOnly = ref(false)
const visibleTodos = computed(() =>
  attentionOnly.value ? todos.value.filter(item => item.status === 'attention') : todos.value
)

const folded = ref<Record<string, boolean>>({})
const groups = computed(() => [
  { key: 'attention', label: t('需要关注'), items: visibleTodos.value.filter(row => row.status === 'attention') },
  { key: 'pending', label: t('待跟进'), items: visibleTodos.value.filter(row => row.status !== 'attention') },
].filter(group => group.items.length))

const definitions = [
  { key: 'todayCollected', label: '今日采集', icon: TakeawayBox, to: '/collect?createdDate=today' },
  { key: 'pendingPublish', label: '待上架', icon: Clock, to: '/collect?view=pending' },
  { key: 'published', label: '已上架', icon: Goods, to: '/online-products?keyword=' },
  { key: 'failedPublish', label: '发布异常', icon: Warning, to: '/publish?status=attention' },
]
const cards = computed(() =>
  definitions.filter(card => session.canVisit(router.resolve(card.to).meta)).map(card => {
    const m = metrics.value.find(item => item.key === card.key)
    return { ...card, value: m ? m.value.toLocaleString(locale.value) : '—' }
  })
)

const onboardingDismissed = ref(localStorage.getItem('yunerp_onboarding_dismissed') === '1')
function dismissOnboarding() {
  onboardingDismissed.value = true
  localStorage.setItem('yunerp_onboarding_dismissed', '1')
}
const metricVal = (key: string) => Number(metrics.value.find(m => m.key === key)?.value || 0)
const onboardingSteps = computed(() => {
  const storeOk = systems.value.some(s => s.key === 'stores' && s.status === 'ok')
  const hasDraft = metricVal('todayCollected') > 0 || metricVal('pendingPublish') > 0 || metricVal('published') > 0 || todos.value.length > 0
  const hasPublished = metricVal('published') > 0
  return [
    { key: 'store', label: '连接并授权 Ozon 店铺', done: storeOk, to: '/store-manage' },
    { key: 'cat', label: '同步类目与仓库资料', done: storeOk && hasDraft, to: '/ozon-data' },
    { key: 'draft', label: '采集或新建首款商品', done: hasDraft, to: '/collect/new' },
    { key: 'pub', label: '完善缺项并首次上架', done: hasPublished, to: '/collect?view=pending' },
  ]
})
const completedSteps = computed(() => onboardingSteps.value.filter(s => s.done).length)
const showOnboarding = computed(() =>
  !session.demo &&
  !readOnly.value &&
  !onboardingDismissed.value &&
  Boolean(loadedAt.value) &&
  completedSteps.value < onboardingSteps.value.length &&
  metricVal('published') === 0
)

async function loadData() {
  const id = ++version
  if (!active || app.activeStorePk === null) return
  loading.value = true
  error.value = ''
  try {
    const res = await erpApi.getDashboardStats(app.activeStorePk)
    if (version !== id) return
    if (res.code !== 200 || !res.data) {
      error.value = res.msg || t('工作台加载失败，请刷新重试')
      return
    }
    business.value = res.data.business
    metrics.value = res.data.metrics || []
    todos.value = res.data.todos || []
    todoTotal.value = res.data.todoTotal ?? todos.value.length
    activities.value = res.data.activities || []
    systems.value = res.data.systemStatus || []
    loadedAt.value = new Date()
  } catch {
    if (version === id) error.value = t('无法连接工作台，请稍后刷新')
  } finally {
    if (version === id) loading.value = false
  }
}

function openItem(item: WorkItem) {
  if (item.kind === 'record' || item.type === 'publish') {
    router.push({ path: '/publish', query: { keyword: String(item.id) } })
  } else if (readOnly.value) {
    router.push({ path: '/collect', query: { product: String(item.id), keyword: '' } })
  } else {
    router.push('/collect/edit/' + encodeURIComponent(item.id))
  }
}
watch(() => app.activeStorePk, () => {
  business.value = undefined
  metrics.value = []; todos.value = []; activities.value = []; systems.value = []
  todoTotal.value = 0; loadedAt.value = undefined
  loadData()
})
onActivated(() => { active = true; loadData() })
onDeactivated(() => { active = false; version++; loading.value = false })
</script>

<style scoped>
.home {
  max-width: 1580px;
  padding: clamp(20px, 2vw, 32px) clamp(20px, 2.4vw, 38px) 22px;
  margin: auto;
}
.home :where(button:not(.el-button)) {
  color: inherit;
  font: inherit;
  cursor: pointer;
  background: none;
  border: 0;
}
.title,
.metric-label,
.metric-number,
.item-info,
.reason,
.action,
.panel-head,
.group,
.event-heading,
.systems,
.system-items,
.system,
.system strong,
h2,
.quick-grid,
.quick-grid button {
  display: flex;
  align-items: center;
}
.title {
  gap: 12px;
  flex-wrap: wrap;
}
.title h1 {
  font-size: 21px;
  font-weight: 600;
}
.title-meta,
.last-update,
time,
.muted,
small,
.empty,
.queue-note {
  color: var(--erp-text-muted);
  font-size: 12px;
}
.erp-heading {
  margin-bottom: 18px;
}
.home-alert {
  margin-bottom: 16px;
}
.home-sk {
  margin-bottom: 18px;
}

/* Cold-Start Onboarding Checklist */
.onboarding-card {
  margin-bottom: 18px;
  padding: 14px 16px;
  border-radius: 11px;
  background: var(--erp-surface-subtle);
  border: 1px solid var(--erp-border);
}
.onboarding-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
}
.onboarding-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
}
.onboarding-pill {
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--erp-blue-soft);
  color: var(--erp-blue);
  font-variant-numeric: tabular-nums;
}
.onboarding-dismiss {
  font-size: 12px;
  color: var(--erp-text-muted);
  padding: 2px 6px;
  border-radius: 5px;
}
.onboarding-dismiss:hover {
  color: var(--erp-text);
  background: var(--erp-hover);
}
.onboarding-steps {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.onboarding-step {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--erp-border);
  background: var(--erp-surface);
  text-align: left;
  transition: border-color 0.14s ease, background-color 0.14s ease;
}
.onboarding-step:hover {
  border-color: var(--erp-blue);
}
.onboarding-step.is-done {
  opacity: 0.76;
}
.step-idx {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  flex: none;
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 600;
  background: var(--erp-surface-muted);
  color: var(--erp-text-secondary);
}
.onboarding-step.is-done .step-idx {
  background: var(--erp-green-soft);
  color: var(--erp-green);
}
.step-label {
  flex: 1;
  min-width: 0;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--erp-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.step-go {
  font-size: 11px;
  color: var(--erp-text-muted);
}
@media (max-width: 960px) {
  .onboarding-steps {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 560px) {
  .onboarding-steps {
    grid-template-columns: 1fr;
  }
}

/* Precision 4-up Pipeline Strip */
.metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 18px;
}
.home .metric {
  text-align: left;
  padding: 14px 16px;
  min-width: 0;
  border-radius: 10px;
  background: var(--erp-surface);
  border: 1px solid var(--erp-border);
  box-shadow: var(--erp-shadow-xs);
  --tone: var(--erp-blue);
  --tone-soft: var(--erp-blue-soft);
  transition: border-color 0.14s ease, background-color 0.14s ease, transform 0.14s ease;
}
.home .metric:hover {
  border-color: var(--erp-border-strong);
  background: var(--erp-surface-subtle);
}
.metric-label {
  gap: 8px;
  color: var(--erp-text-secondary);
  font-size: 12.5px;
  font-weight: 500;
}
.metric-icon {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  display: grid;
  place-items: center;
  background: var(--tone-soft);
  color: var(--tone);
  font-size: 14px;
}
.metric-number {
  justify-content: space-between;
  margin-top: 10px;
}
.metric-number b {
  font-size: 26px;
  font-weight: 600;
  line-height: 1.15;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.03em;
  color: var(--erp-text);
}
.metric-arrow {
  color: var(--erp-text-muted);
  transition: transform 0.14s ease, color 0.14s ease;
}
.metric:hover .metric-arrow {
  color: var(--erp-text);
  transform: translate(2px, -2px);
}
.home .pendingPublish {
  --tone: var(--erp-yellow);
  --tone-soft: var(--erp-yellow-soft);
}
.home .published {
  --tone: var(--erp-green);
  --tone-soft: var(--erp-green-soft);
}
.home .failedPublish {
  --tone: var(--erp-red);
  --tone-soft: var(--erp-red-soft);
}

/* Panels */
.panels {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(290px, 1fr);
  gap: 14px;
  align-items: start;
}
.panel-card {
  min-width: 0;
  background: var(--erp-surface);
  border: 1px solid var(--erp-border);
  border-radius: 11px;
  box-shadow: var(--erp-shadow-xs);
  overflow: hidden;
}
.panel-head {
  justify-content: space-between;
  gap: 10px;
  padding: 13px 16px;
  border-bottom: 1px solid var(--erp-border-light);
}
.event-heading {
  justify-content: space-between;
  gap: 10px;
}
h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  gap: 8px;
  white-space: nowrap;
}
.counter {
  font-size: 11.5px;
  font-weight: 500;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--erp-surface-muted);
  color: var(--erp-text-secondary);
  font-variant-numeric: tabular-nums;
}
.filters {
  display: flex;
  align-items: center;
  gap: 3px;
  padding: 2px;
  border-radius: 7px;
  background: var(--erp-surface-muted);
}
.home .filters button {
  border-radius: 5px;
  color: var(--erp-text-muted);
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 500;
  transition: background-color 0.12s ease, color 0.12s ease;
}
.home .filters button[aria-pressed='true'] {
  background: var(--erp-surface);
  color: var(--erp-text);
  font-weight: 600;
  box-shadow: var(--erp-shadow-xs);
}
.queue-body {
  padding: 12px 14px;
}
.home .group {
  gap: 8px;
  background: var(--erp-surface-subtle);
  border: 1px solid var(--erp-border-light);
  padding: 7px 10px;
  width: 100%;
  border-radius: 7px;
  text-align: left;
}
.group strong {
  font-size: 12.5px;
  font-weight: 600;
}
.group .el-icon {
  font-size: 11px;
  color: var(--erp-text-muted);
  transition: transform 0.14s ease;
}
.group[aria-expanded='false'] .el-icon {
  transform: rotate(-90deg);
}
.marker {
  width: 10px;
  height: 10px;
  border: 1.6px solid var(--erp-text-muted);
  border-radius: 50%;
  flex: none;
}
.urgent .marker {
  background: var(--erp-red);
  border: none;
  position: relative;
}
.urgent .marker::after {
  content: '!';
  position: absolute;
  inset: 0;
  color: #fff;
  text-align: center;
  font: 700 8px/10px sans-serif;
}
.task-group + .task-group {
  margin-top: 10px;
}
.group-items {
  margin-top: 4px;
}
.home .task {
  display: grid;
  width: 100%;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr) 86px;
  gap: 12px;
  align-items: center;
  text-align: left;
  padding: 10px;
  min-height: 58px;
  border-radius: 7px;
  transition: background-color 0.12s ease;
}
.home .task + .task {
  border-top: 1px solid var(--erp-border-light);
}
.home .task.is-urgent {
  background: var(--erp-red-soft);
}
.home .task:hover,
.home .event:hover {
  background: var(--erp-surface-subtle);
}
.home .task.is-urgent:hover {
  background: color-mix(in srgb, var(--erp-red) 13%, var(--erp-surface));
}
.item-info {
  min-width: 0;
  gap: 11px;
  --thumb-size: 36px;
}
.item-info :deep(.thumbnail) {
  border-radius: 6px;
}
.text-pair {
  flex: 1;
  display: grid;
  min-width: 0;
  gap: 3px;
}
.text-pair strong,
.text-pair small,
.reason span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.text-pair strong {
  font-size: 13px;
  font-weight: 600;
}
.item-info small {
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}
.reason {
  gap: 7px;
  min-width: 0;
  font-size: 12.5px;
  color: var(--erp-text-secondary);
}
.reason.attention {
  color: var(--erp-red);
  font-weight: 500;
}
.action {
  gap: 4px;
  justify-content: flex-end;
  font-size: 12px;
  font-weight: 500;
  color: var(--erp-text-muted);
}
.action .el-icon {
  font-size: 10px;
}
.task:hover .action {
  color: var(--erp-blue);
}
.quick-grid {
  justify-content: flex-start;
  padding: 10px 16px;
  gap: 16px;
  border-top: 1px solid var(--erp-border-light);
  background: var(--erp-surface-subtle);
}
.home .quick-grid button {
  gap: 6px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--erp-text-secondary);
  padding: 4px 8px;
  border-radius: 6px;
  transition: background-color 0.12s ease, color 0.12s ease;
}
.home .quick-grid button:hover {
  background: var(--erp-hover);
  color: var(--erp-text);
}
.quick-grid .el-icon {
  font-size: 14px;
}
.empty,
.queue-note {
  text-align: center;
  padding: 20px;
  margin: 0;
}
.muted {
  font-size: 15px;
}

/* Recent Feed */
.events {
  padding: 8px 10px;
}
.home .event {
  display: flex;
  align-items: flex-start;
  text-align: left;
  width: 100%;
  border-radius: 7px;
  gap: 10px;
  padding: 9px 8px;
  position: relative;
  min-height: 54px;
}
.event-icon {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: var(--erp-surface-muted);
  display: grid;
  place-items: center;
  flex: none;
  font-size: 13px;
  color: var(--erp-text-secondary);
}
.event.failed .event-icon {
  background: var(--erp-red-soft);
  color: var(--erp-red);
}
.event-heading strong {
  font-weight: 600;
  font-size: 12.5px;
}
.event.failed strong {
  color: var(--erp-red);
}
.event .text-pair small {
  font-size: 12px;
}
.event:hover small {
  color: var(--erp-blue);
}
time {
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

/* System Status Strip */
.systems {
  flex-wrap: wrap;
  padding: 12px 16px;
  gap: 14px;
  margin-top: 16px;
  border-radius: 10px;
  background: var(--erp-surface-subtle);
  border: 1px solid var(--erp-border);
  justify-content: space-between;
}
.systems h2 {
  font-size: 12.5px;
  color: var(--erp-text-secondary);
  font-weight: 600;
}
.systems h2 .el-icon {
  font-size: 15px;
  color: var(--erp-text-muted);
}
.system-items {
  flex-wrap: wrap;
  gap: 10px 18px;
}
.system {
  font-size: 12px;
  color: var(--erp-text-muted);
  gap: 8px;
  padding: 4px 8px;
  margin: -4px -8px;
  border-radius: 6px;
  transition: background 0.12s ease, color 0.12s ease;
}
.system.is-link:hover {
  background: var(--erp-hover);
  color: var(--erp-text);
}
.system strong {
  font-size: 12px;
  color: var(--erp-text-secondary);
  font-weight: 500;
  gap: 5px;
}
.system.is-link:hover strong {
  color: var(--erp-text);
}
.sys-arrow {
  font-size: 11px;
  color: var(--erp-text-muted);
  opacity: 0.65;
  transition: transform 0.14s ease, color 0.14s ease;
}
.system.is-link:hover .sys-arrow {
  color: var(--erp-blue);
  opacity: 1;
  transform: translateX(2px);
}
.system strong::before {
  content: '';
  width: 6px;
  height: 6px;
  background: var(--erp-yellow);
  border-radius: 50%;
}
.system strong.ok::before {
  background: var(--erp-green);
}
.system strong.error::before {
  background: var(--erp-red);
}

@media (max-width: 1240px) {
  .home {
    padding: 20px;
  }
  .home .task {
    grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr) 74px;
    gap: 8px;
    padding-inline: 8px;
  }
}
@media (max-width: 1100px) {
  .panels {
    grid-template-columns: 1fr;
  }
  .events {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 680px) {
  .home {
    padding: 16px 14px;
  }
  .title-meta,
  .last-update {
    display: none;
  }
  .title h1 {
    font-size: 19px;
  }
  .metrics {
    grid-template-columns: 1fr 1fr;
  }
  .metric-number b {
    font-size: 22px;
  }
  .home .task {
    grid-template-columns: minmax(0, 1fr) auto;
    padding-block: 10px;
    gap: 4px;
  }
  .item-info {
    --thumb-size: 34px;
  }
  .task small {
    display: none;
  }
  .reason {
    grid-row: 2;
    grid-column: 1 / -1;
    padding-left: 45px;
    margin-top: -6px;
    font-size: 12px;
  }
  .events {
    grid-template-columns: 1fr;
  }
}
</style>
