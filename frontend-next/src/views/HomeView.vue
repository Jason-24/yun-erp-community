<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <section class="home">
    <header class="erp-heading">
      <div class="title"><h1>{{ t('运营概览') }}</h1><span>{{ app.activeStore?.alias || t('全部店铺') }} · {{ today }}</span></div>
      <div class="erp-heading-actions">
        <span v-if="updated" class="last-update">{{ t('{updated} 读取本地数据', { updated }) }}</span>
        <el-button @click="router.push('/tasks')">{{ t('任务中心') }}</el-button>
        <el-button :icon="Refresh" :loading="loading" @click="loadData">{{ t('刷新') }}</el-button>
      </div>
    </header>

    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <BusinessOverview v-if="business && Object.keys(business).length" :data="business" />
    <div v-if="cards.length" v-loading="loading" class="metrics">
      <button v-for="card in cards" :key="card.key" class="metric" :class="card.key"
        @click="router.push(card.to)">
        <span class="metric-label"><el-icon><component :is="card.icon" /></el-icon><span>{{ t(card.label) }}</span></span>
        <span class="metric-number"><b>{{ card.value }}</b><el-icon><TopRight /></el-icon></span>
      </button>
    </div>

    <div class="panels">
      <section class="queue">
        <header class="panel-head">
          <h2>{{ t('待处理事项') }} <span class="counter">{{ todoTotal }}</span></h2>
          <div class="filters">
            <button type="button" :aria-pressed="!attentionOnly" @click="attentionOnly=false">{{ t('全部') }}</button>
            <button type="button" :aria-pressed="attentionOnly" @click="attentionOnly=true; folded.attention=false">{{ t('仅看异常') }}</button>
          </div>
        </header>
        <div class="task-group" v-for="group in groups" :key="group.key">
          <button class="group" :class="{ urgent:group.key === 'attention' }" :aria-expanded="!folded[group.key]"
            @click="folded[group.key] = !folded[group.key]">
            <el-icon><ArrowDown /></el-icon><i class="marker"></i>
            <strong>{{ group.label }}</strong><span class="counter">{{ group.items.length }}</span>
          </button>
          <div v-if="!folded[group.key]">
            <button v-for="item in group.items" :key="item.kind+item.id" class="task" @click="openItem(item)">
              <span class="item-info">
                <ProductThumb :src="item.image" />
                <span class="text-pair">
                  <strong :title="item.title">{{ item.title }}</strong>
                  <small>{{ item.sku || (item.kind === 'record' ? t('上架记录') : t('采集箱')) }}</small>
                </span>
              </span>
              <span class="reason" :class="{ attention: item.status === 'attention' }">
                <span :title="t(item.reason)">{{ t(item.reason) }}</span>
              </span>
              <span class="action">{{ readOnly && item.kind === 'product' ? t('查看详情') : t(item.action) }}<el-icon><ArrowRight /></el-icon></span>
            </button>
          </div>
        </div>
        <p v-if="!loading && !visibleTodos.length" class="empty">{{ error ? t('暂时无法读取待办') : attentionOnly ? t('暂无需要处理的异常') : t('暂无待处理事项') }}</p>
        <footer v-if="todoTotal > todos.length">{{ t('仅展示优先级最高的 {count} 项，更多请查看采集箱和上架记录。', { count: todos.length }) }}</footer>
        <div class="quick-grid">
          <button v-if="session.can('products.read')" @click="router.push('/collect?keyword=')"><el-icon><Box /></el-icon>{{ t('进入采集箱') }}</button>
          <button v-if="session.can('publish.read')" @click="router.push('/publish?keyword=')"><el-icon><Document /></el-icon>{{ t('查看上架记录') }}</button>
        </div>
      </section>

      <section class="history">
        <header class="panel-head">
          <h2>{{ t('最近动态') }}</h2>
          <el-icon class="muted"><Timer /></el-icon>
        </header>
        <div class="events">
          <button v-for="item in activities" :key="item.type+item.id" class="event"
            :class="{ failed:item.type === 'publish' && ['failed','published_with_errors'].includes(item.status), posted:item.type === 'publish' }"
            @click="openItem(item)">
            <span class="event-icon"><el-icon><Box v-if="item.type === 'collect'" /><WarningFilled v-else-if="item.status === 'failed'" /><Upload v-else /></el-icon></span>
            <span class="text-pair">
              <span class="event-heading">
                <strong>{{ item.type === 'collect' ? t('已采集') : item.status === 'failed' ? t('上架失败') : (t(item.statusText) || t('上架记录')) }}</strong>
                <time :title="item.time">{{ displayTime(item.time) }}</time>
              </span>
              <small :title="item.name">{{ item.name }}</small>
            </span>
          </button>
          <div v-if="!loading && !activities.length" class="empty">{{ t('暂无动态') }}</div>
        </div>
      </section>
    </div>
    <section v-if="systems.length" class="systems">
      <h2><el-icon><Monitor /></el-icon>{{ t('服务状态') }}</h2>
      <template v-for="sys in systems" :key="sys.key">
        <button v-if="systemTarget(sys.key)" type="button" class="system is-link"
          @click="router.push(systemTarget(sys.key)!)">
          <span>{{ t(sys.label) }}</span>
          <strong :class="sys.status">{{ systemText(sys.text) }}</strong>
          <el-icon class="sys-arrow"><ArrowRight /></el-icon>
        </button>
        <div v-else class="system">
          <span>{{ t(sys.label) }}</span>
          <strong :class="sys.status">{{ systemText(sys.text) }}</strong>
        </div>
      </template>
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
const metrics = ref<{ key:string; label:string; value:number }[]>([])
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
const systems = ref<{key:string; label:string; text:string; status:string}[]>([])
const todoTotal = ref(0)
const attentionOnly = ref(false)
const visibleTodos = computed(() => attentionOnly.value
  ? todos.value.filter(item => item.status === 'attention') : todos.value)

const folded = ref<Record<string, boolean>>({})
const groups = computed(() => [
  { key:'attention', label:t('需要关注'), items:visibleTodos.value.filter(row => row.status === 'attention') },
  { key:'pending', label:t('待跟进'), items:visibleTodos.value.filter(row => row.status !== 'attention') },
].filter(group => group.items.length))

const definitions = [
  { key:'todayCollected', label:'今日采集', icon:TakeawayBox, to:'/collect?createdDate=today' },
  { key:'pendingPublish', label:'待上架', icon:Clock, to:'/collect?view=pending' },
  { key:'published', label:'已上架', icon:Goods, to:'/online-products?keyword=' },
  { key:'failedPublish', label:'发布异常', icon:Warning, to:'/publish?status=attention' },
]
const cards = computed(() => definitions.filter(card => session.canVisit(router.resolve(card.to).meta)).map(card => {
  const m = metrics.value.find(item => item.key === card.key)
  return { ...card, value:m ? m.value.toLocaleString(locale.value) : '—' }
}))

async function loadData() {
  const id = ++version
  if (!active || app.activeStorePk===null) return
  loading.value = true
  error.value = ''
  try {
    const res = await erpApi.getDashboardStats(app.activeStorePk)
    if (version!==id) return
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
    if (version===id) error.value = t('无法连接工作台，请稍后刷新')
  } finally {
    if (version===id) loading.value = false
  }
}

function openItem(item: WorkItem) {
  if (item.kind === 'record' || item.type === 'publish') {
    router.push({ path:'/publish', query:{ keyword:String(item.id) } })
  } else if (readOnly.value) {
    router.push({ path:'/collect', query:{ product:String(item.id), keyword:'' } })
  } else {
    router.push('/collect/edit/' + encodeURIComponent(item.id))
  }
}
watch(()=>app.activeStorePk,()=>{
  business.value=undefined
  metrics.value=[]; todos.value=[]; activities.value=[]; systems.value=[]
  todoTotal.value=0; loadedAt.value=undefined
  loadData()
})
onActivated(()=>{active=true; loadData()})
onDeactivated(()=>{active=false; version++; loading.value=false})
</script>

<style scoped>
.home { max-width:1650px; padding:clamp(22px,2.2vw,38px) clamp(22px,2.8vw,48px) 18px; margin:auto; }
.home :where(button:not(.el-button)) { color:inherit; font:inherit; cursor:pointer; background:none; border:0; }
.title,.metric-label,.metric-number,.item-info,.reason,.action,.panel-head,.group,.event-heading,.systems,.system,.system strong,h2,.quick-grid,.quick-grid button {
  display:flex; align-items:center;
}
.title { gap:15px; }
.title h1 { font-size:22px; }
.title span,.last-update,time,.muted,small,.empty,footer { color:var(--erp-text-muted); font-size:12px; }
.erp-heading { margin-bottom:22px; }
.erp-heading-actions .el-button { font-size:12px; min-height:27px; color:var(--erp-text-secondary); }
.metrics {
  display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); border-radius:10px;
  border:1px solid var(--erp-border); overflow:hidden; margin-bottom:30px;
}
.home .metric { text-align:left; padding:17px 23px 16px; min-width:0; --tone:var(--erp-blue); }
.home .metric + .metric { border-left:1px solid var(--erp-border); }
.home .metric:hover { background:var(--erp-surface-subtle); }
.metric-label { gap:8px; color:var(--erp-text-secondary); font-size:13px; }
.metric-label .el-icon { font-size:16px; color:var(--tone); }
.metric-number { justify-content:space-between; margin-top:8px; }
.metric-number b { font:600 28px/1.2 'Segoe UI',sans-serif; font-variant-numeric:tabular-nums; letter-spacing:-.04em; }
.metric-number .el-icon { color:var(--erp-text-muted); transition:transform .15s; }
.metric:hover .metric-number .el-icon { color:var(--erp-blue); transform:translate(2px,-2px); }
.home .pendingPublish { --tone:var(--erp-yellow); }
.home .published { --tone:var(--erp-green); }
.home .failedPublish { --tone:var(--erp-red); }
.panels { display:grid; grid-template-columns:minmax(0,2.12fr) minmax(280px,1fr); gap:clamp(20px,2.2vw,38px); }
.queue,.history { min-width:0; }
.history { border-left:1px solid var(--erp-border); padding-left:clamp(18px,2.1vw,36px); }
.panel-head,.event-heading { justify-content:space-between; gap:10px; }
.panel-head { min-height:30px; margin-bottom:14px; }
h2 { margin:0; font-size:15px; font-weight:620; gap:8px; white-space:nowrap; }
.counter { font-size:13px; font-weight:400; color:var(--erp-text-muted); }
.filters { display:flex; align-items:center; gap:2px; }
.home .filters button { border-radius:5px; color:var(--erp-text-muted); padding:5px 10px; font-size:12px; }
.home .filters button[aria-pressed=true] { background:var(--erp-hover); color:var(--erp-text); font-weight:550; }
.home .filters button:hover,.home .quick-grid button:hover { color:var(--erp-blue); }
.home .group { gap:8px; background:var(--erp-surface-subtle); padding:9px 11px; width:100%; border-radius:6px; text-align:left; }
.group strong { font-size:12.5px; font-weight:600; }
.group .el-icon { font-size:11px; color:var(--erp-text-muted); }
.group[aria-expanded=false] .el-icon { transform:rotate(-90deg); }
.group .counter { font-size:12px; }
.marker { width:12px; height:12px; border:1.6px solid #9d9da8; border-radius:50%; flex:none; }
.urgent .marker { background:var(--erp-red); border:none; position:relative; }
.urgent .marker::after { content:'!'; position:absolute; inset:0; color:var(--erp-surface); text-align:center; font:bold 9px/12px sans-serif; }
.task-group + .task-group { margin-top:9px; }
.home .task { display:grid; width:100%; grid-template-columns:minmax(0,1.25fr) minmax(0,1fr) 82px; gap:12px; align-items:center; text-align:left; padding:11px 11px; min-height:64px; }
.home .task + .task { border-top:1px solid var(--erp-border-light); }
.home .task:hover,.home .event:hover { background:var(--erp-surface-subtle); }
.item-info { min-width:0; gap:12px; --thumb-size:38px; }
.item-info :deep(.thumbnail) { border-radius:6px; }
.text-pair { flex:1; display:grid; min-width:0; gap:4px; }
.text-pair strong,.text-pair small,.reason span { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.text-pair strong { font-size:13.5px; font-weight:550; }
.item-info small { font-size:11.5px; letter-spacing:.02em; font-variant-numeric:tabular-nums; }
.reason { gap:7px; min-width:0; font-size:12.5px; color:var(--erp-text-secondary); }
.reason.attention { color:var(--erp-red); }
.action { gap:5px; justify-content:flex-end; font-size:12px; color:var(--erp-text-muted); }
.action .el-icon { font-size:10px; }
.task:hover .action { color:var(--erp-blue); }
.quick-grid { justify-content:flex-start; padding-top:12px; gap:17px; margin-top:6px; border-top:1px solid var(--erp-border-light); }
.home .quick-grid button { gap:6px; font-size:12px; color:var(--erp-text-secondary); padding:5px; }
.quick-grid .el-icon { font-size:15px; }
.empty,footer { text-align:center; padding:22px; }
.muted { font-size:16px; }
.events { margin:0 -8px; }
.home .event { display:flex; align-items:flex-start; text-align:left; width:100%; border-radius:6px; gap:11px; padding:10px 8px; position:relative; min-height:63px; }
.event-icon { width:19px; height:19px; display:grid; place-items:center; flex:none; font-size:15px; color:var(--erp-text-muted); }
.event:not(:last-child)::after { content:''; position:absolute; left:17px; top:34px; bottom:-5px; border-left:1px solid var(--erp-border); }
.event-heading strong { font-weight:500; font-size:13px; }
.event.failed strong,.failed .event-icon { color:var(--erp-red); }
.event .text-pair small { font-size:12.5px; }
.event:hover small { color:var(--erp-blue); }
time { font-size:11.5px; font-variant-numeric:tabular-nums; }
.systems { flex-wrap:wrap; padding-block:18px 6px; gap:16px; margin-top:24px; border-top:1px solid var(--erp-border); justify-content:space-between; }
.systems h2 { font-size:13px; color:var(--erp-text-secondary); font-weight:500; }
.systems h2 .el-icon { font-size:16px; }
.system { font-size:12px; color:var(--erp-text-muted); gap:9px; padding:4px 8px; margin:-4px -8px; border-radius:6px; transition:background .12s, color .12s; }
.system.is-link:hover { background:var(--erp-hover); color:var(--erp-text); }
.system strong { font-size:12px; color:var(--erp-text-secondary); font-weight:400; gap:5px; }
.system.is-link:hover strong { color:var(--erp-text); }
.sys-arrow { font-size:11px; color:var(--erp-text-muted); opacity:.65; transition:transform .14s, color .14s; }
.system.is-link:hover .sys-arrow { color:var(--erp-blue); opacity:1; transform:translateX(2px); }
.system strong::before { content:''; width:6px; height:6px; background:var(--erp-yellow); border-radius:50%; }
.system strong.ok::before { background:var(--erp-green); }
.system strong.error::before { background:var(--erp-red); }
@media(max-width:1240px){
  .home { padding:22px; }
  .home .task { grid-template-columns:minmax(0,1.15fr) minmax(0,1fr) 72px; gap:7px; padding-inline:6px; }
  .item-info { gap:9px; }
}
@media(max-width:1100px){
  .panels { grid-template-columns:1fr; }
  .history { border:0; padding:0; }
  .events { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); }
  .event::after { display:none; }
  .home .metric { padding:14px 18px; }
  .systems { gap:12px; }
}
@media(max-width:680px){
  .home { padding:17px 14px; }
  .title span,.last-update { display:none; }
  .title h1 { font-size:19px; }
  .erp-heading { margin-bottom:13px; }
  .metrics { grid-template-columns:1fr 1fr; margin-bottom:18px; }
  .home .metric:nth-child(3) { border-left:0; }
  .home .metric:nth-child(n+3) { border-top:1px solid var(--erp-border); }
  .home .metric { padding:12px 15px; }
  .metric-number { margin-top:4px; }
  .metric-number b { font-size:23px; }
  .panel-head { margin-bottom:8px; }
  .home .task { grid-template-columns:minmax(0,1fr) auto; padding-block:10px; gap:4px; }
  .item-info { --thumb-size:36px; }
  .task small { display:none; }
  .reason { grid-row:2; grid-column:1/-1; padding-left:45px; margin-top:-10px; font-size:12px; }
  .action { font-size:12px; }
  .events { grid-template-columns:1fr; }
  .systems { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(175px,100%),1fr)); }
  .systems h2 { grid-column:1/-1; }
}
</style>
