<template>
  <section class="erp-page erp-page--scroll">
    <header class="erp-heading">
      <div class="tasks-head-title">
        <h1>{{ t('任务中心') }}</h1>
        <el-tag v-if="runningCount" size="small" type="primary" effect="light">{{ t('{count} 个进行中', { count: runningCount }) }}</el-tag>
      </div>
      <div class="erp-heading-actions">
        <el-button :loading="loading" @click="load">{{ t('刷新') }}</el-button>
      </div>
    </header>

    <div class="erp-card tasks-card">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <div class="task-pills" role="radiogroup" :aria-label="t('任务类型')">
            <button v-for="k in kinds" :key="k" type="button" role="radio" class="task-pill"
              :class="{ 'is-active': kind === k }" :aria-checked="kind === k" @click="kind = k">
              {{ t(k) }}
            </button>
          </div>
          <el-select v-model="view" size="small" style="width:130px">
            <el-option v-for="v in ['全部状态','进行中','需处理','已完成']" :key="v" :value="v" :label="t(v)" />
          </el-select>
        </div>
        <span class="hint">{{ t('每类显示最近 100 条 · 每 5 秒读取本机进度。') }}{{ session.canManage && app.activeStoreId ? t('切换到全部店铺可查看计划任务。') : '' }}</span>
      </div>
      <el-alert v-if="error" type="error" :title="error" :closable="false" style="margin:10px 14px" />
      <el-table :data="filtered" :empty-text="t('当前筛选下暂无任务')">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="task-expand">
              <div class="task-expand-id">{{ t('任务编号 {id}', { id: row.id }) }}</div>
              <ul v-if="row.details?.length" class="task-log-list">
                <li v-for="(msg,i) in row.details" :key="i">{{ msg }}</li>
              </ul>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="t('任务')" min-width="185">
          <template #default="{ row }"><strong>{{ row.kind === '上架' ? row.title : t(row.title) }}</strong><div class="hint">{{ t(row.kind) }} · {{ row.shop || t('本机') }}</div></template>
        </el-table-column>
        <el-table-column :label="t('状态')" width="125">
          <template #default="{ row }">
            <el-tag :type="group(row)==='进行中' ? 'primary' : group(row)==='已完成' ? 'success' : 'warning'" size="small" effect="light">{{ t(labels[row.status]) || row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('进度与反馈')" min-width="260">
          <template #default="{ row }">
            <div v-if="row.total" class="progress-cell">
              <div class="progress-meta">
                <span>{{ row.batch ? t('处理项') : row.kind==='上架' ? t('图片') : t('商品') }} {{ row.done || 0 }} / {{ row.total }}</span>
                <span class="mono">{{ progressPercent(row) }}%</span>
              </div>
              <el-progress :percentage="progressPercent(row)" :stroke-width="5" :show-text="false"
                :status="group(row)==='已完成' ? 'success' : group(row)==='需处理' ? 'warning' : undefined" />
            </div>
            <div class="progress-msg">{{ t(row.message) || '—' }}</div>
            <div v-if="row.retryAt > now" class="hint">{{ t('限流等待 {value} 秒', { value: Math.ceil(row.retryAt-now) }) }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('时间')" width="170"><template #default="{ row }">{{ displayTime(row.at) }}</template></el-table-column>
        <el-table-column :label="t('操作')" width="188">
          <template #default="{ row }">
            <template v-if="row.batch">
              <el-button type="primary" link @click="showDetails(row)">{{ t('明细') }}</el-button>
              <el-button v-for="action in actions(row)" :key="action" link :type="action==='cancel'?'danger':'primary'"
                :disabled="busy" @click="control(row,action)">{{ t(actionNames[action]) }}</el-button>
            </template>
            <template v-else>
            <el-button v-if="row.canStop || (row.retry && session.can('publish.submit'))" link type="primary" :disabled="busy" @click="act(row)">{{ row.canStop ? t('停止') : t('重试') }}</el-button>
            <el-button type="primary" link @click="$router.push(row.kind==='同步' ? '/online-products' : row.kind==='计划' ? '/jobs' : '/publish')">{{ t('查看') }}</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <el-dialog v-model="detailOpen" :title="t(detail?.title)+' · '+detail?.shop" width="min(800px,94vw)">
      <div class="erp-toolbar">
        <el-select v-model="lineFilter" style="width:150px" @change="linePage=1;readDetails()">
          <el-option :label="t('全部明细')" value="" />
          <el-option v-for="s in ['queued','running','success','failed','uncertain']" :key="s" :value="s" :label="t(labels[s])" />
        </el-select>
        <el-button @click="readDetails">{{ t('刷新') }}</el-button>
      </div>
      <p class="hint">{{ detail?.message }}</p>
      <el-alert v-if="detail?.uncertain" :title="t('待核对项不会再次推送，请到在线商品同步并核对平台结果。')" type="warning" :closable="false" />
      <el-table :data="detail?.lines || []" max-height="420">
        <el-table-column :label="t('序号')" prop="seq" width="65" />
        <el-table-column :label="t('操作内容')" prop="label" min-width="205" />
        <el-table-column :label="t('状态')" width="100"><template #default="{row}">{{ row.status==='queued' && detail.status==='cancelled'?t('未执行'):t(labels[row.status]) }}</template></el-table-column>
        <el-table-column :label="t('结果')" prop="message" min-width="185" />
      </el-table>
      <el-pagination v-if="detail?.count>100" v-model:current-page="linePage" :total="detail.count" :page-size="100" layout="prev,pager,next" @current-change="readDetails" />
      <template #footer>
        <el-button @click="detailOpen=false">{{ t('关闭') }}</el-button>
        <el-button type="primary" @click="openResult">{{ t('查看业务数据') }}</el-button>
      </template>
    </el-dialog>
  </section>
</template>
<script setup lang="ts">
import { t } from '@/i18n'
import { ref, computed, onActivated, onDeactivated, onBeforeUnmount, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'
import { apiRequest } from '@/api/client'
import { erpApi } from '@/api/erp'
import { displayTime } from '@/composables/workbenchTime'
import { useRoute, useRouter } from 'vue-router'
defineOptions({ name: 'Tasks' })
const app = useAppStore(), session = useSessionStore()
const kind = ref('全部'), view = ref('全部状态'), rows = ref<any[]>([]), error = ref('')
const kinds = computed(() => ['全部', ...new Set(rows.value.map(r => r.kind))])
const loading = ref(false), busy = ref(false), now = ref(Date.now()/1000)
const labels: Record<string,string> = { queued:'排队中', running:'执行中', pending:'排队中', processing:'处理中', published:'已上架', success:'已完成', partial:'部分失败', failed:'失败', error:'失败', interrupted:'已中断', rate_limited:'限流', published_with_errors:'审核异常', cancelled:'已取消', skipped:'已跳过', missed:'错过执行' }
const group = (r: any) => ['queued','running','processing','pending'].includes(r.status) ? '进行中' : ['published','success'].includes(r.status) ? '已完成' : '需处理'
Object.assign(labels,{paused:'已暂停',uncertain:'待核对',partial:'需复核'})
const router=useRouter()
const route=useRoute()
const detail=ref<any>(), detailOpen=ref(false), lineFilter=ref(''), linePage=ref(1)
const actionNames:Record<string,string>={reconcile:'回读核对',pause:'暂停',resume:'继续',cancel:'取消',retry:'重试失败项'}
function actions(job:any) {
  const verify = job.uncertain ? ['reconcile'] : []
  if (job.status==='paused') return [...verify,'resume','cancel']
  if (['running','queued'].includes(job.status)) return ['pause','cancel']
  return job.failures ? [...verify,'retry'] : verify
}
function openResult() {
  detailOpen.value=false
  const page=detail.value.batch
  router.push(['finance','orders'].includes(page)?'/'+page:'/online-products')
}
let detailVersion=0
async function readDetails() {
  const id=++detailVersion
  const res=await apiRequest('/api/tasks/batches/'+detail.value.id+'?page='+linePage.value+'&status='+lineFilter.value)
  if (!detailOpen.value || id!==detailVersion) return
  if (res.code!==200) return ElMessage.error(res.msg)
  detail.value=res.data
}
function showDetails(row:any) {
  detail.value=row
  detailOpen.value=true
  lineFilter.value=''
  linePage.value=1
  readDetails()
}
async function control(row:any, action:string) {
  const tip=action==='reconcile'?t('只回读线上数据，不会重复提交。'):action==='retry'?t('只重试明确失败项，已成功和待核对项不会重复提交。'):
    action==='resume'?t('继续处理未完成项。同步任务会从第一页重新读取，已确认的商品不会重发。'):
    t('当前请求可能仍会完成，已经提交的结果不会撤销。')
  if (!await ElMessageBox.confirm(tip,t(actionNames[action])+' · '+row.shop+' · '+row.title).catch(()=>false)) return
  busy.value=true
  const res=await apiRequest('/api/tasks/batches/'+row.id+'/'+action,{method:'POST'})
  busy.value=false
  ElMessage({type:res.code===200?'success':'error',message:res.msg})
  load()
}
const filtered = computed(() => rows.value.filter(r => (kind.value==='全部' || r.kind===kind.value) && (view.value==='全部状态' || group(r)===view.value)))
const runningCount = computed(() => rows.value.filter(r => group(r) === '进行中').length)
function progressPercent(row: any) {
  const total = Number(row.total || 0)
  if (total <= 0) return 0
  return Math.max(0, Math.min(100, Math.round((Number(row.done || 0) / total) * 100)))
}
let timer = 0, version = 0
async function load() {
  const id = ++version
  if (app.activeStorePk === null) return
  loading.value = true
  const res = await apiRequest('/api/tasks?storeId=' + encodeURIComponent(app.activeStorePk))
  if (id !== version) return
  loading.value = false
  error.value = res.code === 200 ? '' : res.msg
  rows.value = Array.isArray(res.data) ? res.data : []
  if (res.code === 200) app.runningTasks = runningCount.value
}
async function act(row: any) {
  const ok = await ElMessageBox.confirm(row.canStop ? t('请求停止 {title}？', { title: row.title }) : t('重新向 {shop} 提交商品 {title}？', { shop: row.shop, title: row.title }), t('确认操作')).catch(() => false)
  if (!ok) return
  busy.value = true
  const result = row.canStop ? await erpApi.stopJob(row.id) : await apiRequest('/api/publish/' + encodeURIComponent(row.id) + '/retry', { method:'POST' })
  busy.value = false
  ElMessage({ type:result.code===200 ? 'success' : 'error', message:result.msg })
  load()
}
function fromInbox(){
  if(route.path==='/tasks' && typeof route.query.batch==='string' && /^[a-f0-9]{32}$/.test(route.query.batch)){
    showDetails({id:route.query.batch,title:t('任务明细'),shop:''})
    router.replace({path:'/tasks'})
  }
}
watch(()=>route.query.batch,()=>{if(timer) fromInbox()})
watch(() => app.activeStorePk, () => { detailOpen.value=false; rows.value=[]; kind.value='全部'; if (timer) load() })
onActivated(() => {
  load()
  fromInbox()
  let ticks=0
  timer=window.setInterval(() => {
    now.value=Date.now()/1000
    if (++ticks%5===0 && !loading.value && !document.hidden) {
      load()
      if (detailOpen.value) readDetails()
    }
  },1000)
})
function stop() { window.clearInterval(timer); timer=0; version++; loading.value=false; detailOpen.value=false }
onDeactivated(stop)
onBeforeUnmount(stop)
</script>
<style scoped>
.tasks-head-title { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.tasks-card { padding:0; overflow:hidden; }
.task-pills { display:flex; flex-wrap:wrap; gap:4px; }
.task-pill {
  padding:4px 10px; border-radius:6px; border:1px solid var(--erp-border);
  background:var(--erp-surface); color:var(--erp-text-secondary); font:inherit; font-size:12.5px; cursor:pointer;
}
.task-pill:hover { background:var(--erp-hover); color:var(--erp-text); }
.task-pill.is-active { background:var(--erp-hover); border-color:color-mix(in srgb, var(--erp-blue) 45%, var(--erp-border)); color:var(--erp-text); font-weight:550; }
.hint { color:var(--erp-text-muted); font-size:12px; }
.progress-cell { display:flex; flex-direction:column; gap:4px; margin-bottom:4px; max-width:240px; }
.progress-meta { display:flex; justify-content:space-between; font-size:11.5px; color:var(--erp-text-secondary); }
.progress-msg { font-size:12.5px; color:var(--erp-text); line-height:1.45; }
.task-expand { padding:10px 28px; background:var(--erp-surface-subtle); overflow-wrap:anywhere; }
.task-expand-id { font-size:12px; color:var(--erp-text-muted); font-family:ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom:6px; }
.task-log-list { margin:0; padding-left:18px; display:flex; flex-direction:column; gap:4px; font-size:12.5px; color:var(--erp-text-secondary); }
</style>
