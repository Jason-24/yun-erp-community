<template>
  <button class="tool header-notices" type="button" :aria-label="session.demo?t('系统公告'):t('消息中心')" :title="session.demo?t('系统公告'):t('消息中心')" @click="open()">
    <el-icon><Bell /></el-icon>
    <span v-if="unread" class="inbox-count">{{ unread>99?'99+':unread }}</span>
  </button>
  <el-drawer v-model="visible" :title="session.demo?t('系统公告'):t('消息中心')" size="min(476px,100vw)" append-to-body destroy-on-close>
    <div class="center">
      <header v-if="!session.demo">
        <el-radio-group v-model="view" size="small" @change="reset">
          <el-radio-button value="all">{{ t('全部') }}</el-radio-button>
          <el-radio-button value="unread">{{ t('未读 {unread}', { unread }) }}</el-radio-button>
          <el-radio-button value="archive">{{ t('已归档') }}</el-radio-button>
          <el-radio-button value="notices">{{ t('系统公告') }}</el-radio-button>
        </el-radio-group>
        <el-button link :loading="loading" @click="load()">{{ t('刷新') }}</el-button>
      </header>
      <div v-if="view!=='notices'" class="filters">
        <el-select v-model="kind" size="small" :empty-values="[null,undefined]" style="width:128px" @change="reset">
          <el-option v-for="(name,key) in categories" :key="key" :value="key" :label="t(name)" />
        </el-select>
        <small>{{ app.activeStore?.alias || t('全部店铺') }}</small>
        <el-button v-if="view!=='archive'" link type="primary" :disabled="!unread || busy || !total" @click="mark('readAll')">{{ t('全部已读') }}</el-button>
      </div>
      <el-alert v-if="error" type="error" :title="error" :closable="false"/>
      <el-empty v-if="!rows.length && !loading && !error" :description="view==='notices'?t('暂无公告'):t('暂无匹配的消息')" />
      <template v-if="view==='notices'">
        <article v-for="n in rows" :key="n.id"><strong>{{ n.title }}</strong><p>{{ n.content || n.summary }}</p><small>{{ displayTime(n.publishedAt) }}</small></article>
      </template>
      <template v-else>
        <article v-for="n in rows" :key="n.key" :class="{fresh:!n.seen}">
          <button type="button" class="entry" @click="openItem(n)">
            <span class="dot"></span>
            <span class="content">
              <strong>{{ t(n.title) }}</strong>
              <p>{{ n.kind === 'sync' ? t(n.body) : n.body }}</p>
              <small>{{ n.alias }} · {{ n.kind==='orders'?t('发货期限 '):'' }}{{ displayTime(n.stamp) }}</small>
            </span>
            <el-icon><ArrowRight /></el-icon>
          </button>
          <div class="actions">
            <el-button v-if="!n.archived" link size="small" :disabled="busy" @click="mark(n.seen?'unread':'read',n)">{{ n.seen?t('标为未读'):t('标为已读') }}</el-button>
            <el-button link size="small" :disabled="busy" @click="mark(n.archived?'restore':'archive',n)">{{ n.archived?t('移回收件箱'):t('归档') }}</el-button>
          </div>
        </article>
      </template>
      <el-pagination v-if="total>20" v-model:current-page="page" :page-size="20" :total="total" layout="prev,pager,next" @current-change="load()" />
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowRight, Bell } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'
import { apiRequest } from '@/api/client'
import { erpApi } from '@/api/erp'
import { displayTime } from '@/composables/workbenchTime'
const app=useAppStore(), session=useSessionStore(), router=useRouter()
const rows=ref<any[]>([]), unread=ref(0), total=ref(0), page=ref(1)
const view=ref('all'),kind=ref(''),error=ref('')
const categories={'':'全部类型',orders:'发货提醒',stock:'库存提醒',publish:'上架异常',sync:'同步异常',tasks:'后台任务'}
const visible=ref(false), busy=ref(false), loading=ref(false)
let timer=0, version=0
async function load(countOnly=false){
  const store=app.activeStorePk
  if ((countOnly && session.demo) || (store===null && view.value!=='notices')) return
  const id=++version
  loading.value=!countOnly
  const params=new URLSearchParams({storeId:store||'',kind:kind.value,view:countOnly?'all':view.value,page:String(page.value),countOnly:countOnly?'1':'0'})
  const notices=!countOnly && view.value==='notices'
  const res=notices ? await erpApi.getNotices({page:page.value,pageSize:20}) : await apiRequest('/api/messages?'+params)
  if(id!==version) return
  loading.value=false
  if(res.code!==200) { if(!countOnly) error.value=res.msg; return }
  if(!notices) {
    unread.value=res.data.unread
    if (res.data.runningTasks != null) app.runningTasks = Number(res.data.runningTasks || 0)
  }
  if(countOnly) return
  error.value=''
  total.value=res.data.total
  rows.value=res.data.list
  if (page.value>1 && !rows.value.length) {page.value=Math.max(1,Math.ceil(total.value/20)); void load()}
}
function reset(){ page.value=1;rows.value=[];total.value=0;error.value='';void load() }
function open(notices=false){
  visible.value=true
  view.value=notices||session.demo?'notices':'all'
  kind.value=''
  reset()
}
defineExpose({open})
async function mark(action:string,item?:any){
  if(busy.value || app.activeStorePk===null) return false
  const store=app.activeStorePk
  busy.value=true
  const res=await apiRequest('/api/messages',{method:'POST',body:JSON.stringify({action,key:item?.key,storeId:store,kind:kind.value})})
  busy.value=false
  if(store!==app.activeStorePk)return false
  if(res.code!==200) ElMessage.warning(res.msg)
  await load(!visible.value)
  return res.code===200
}
async function openItem(item:any){
  if(!item.seen && !await mark('read',item)) return
  visible.value=false
  const keyword=String(item.target||'')
  if(item.kind==='stock') router.push({path:'/online-products',query:{keyword,status:'low_stock'}})
  else if(item.kind==='publish') router.push({path:'/publish',query:{keyword}})
  else if(item.kind==='orders') router.push({path:'/orders',query:{keyword}})
  else if(item.kind==='sync' && keyword==='orders') router.push('/orders')
  else router.push({path:'/tasks',query:item.kind==='tasks'?{batch:keyword}:{}})
}
function refresh(){
  if(!document.hidden && !loading.value && !busy.value && (!visible.value || view.value!=='notices')) void load(!visible.value)
}
watch(()=>app.activeStorePk,()=>{
  version++;rows.value=[];unread.value=0;app.runningTasks=0;page.value=1;loading.value=false
  if (visible.value) reset()
  else void load(true)
})
onMounted(()=>{
  void load(true)
  if (!session.demo) {
    timer=window.setInterval(refresh,30000)
    document.addEventListener('visibilitychange',refresh)
  }
})
onBeforeUnmount(()=>{version++;window.clearInterval(timer);document.removeEventListener('visibilitychange',refresh)})
</script>

<style scoped>
.header-notices{position:relative;cursor:pointer;display:flex;align-items:center;justify-content:center;flex:none;background:none;border:0;color:var(--erp-text-secondary);font-size:16px;width:30px;height:30px;border-radius:7px;transition:background-color .12s ease,color .12s ease}
.header-notices:hover{background:var(--erp-hover);color:var(--erp-text)}
.inbox-count{position:absolute;top:-4px;right:-4px;font:600 10px/16px system-ui;background:var(--erp-red);color:#fff;min-width:16px;border-radius:999px;padding:0 4px;text-align:center}
header,.filters,.actions,.entry{display:flex;gap:10px;align-items:center}
header,.filters{justify-content:space-between;margin-bottom:12px;flex-wrap:wrap}
.actions{justify-content:flex-end;margin-top:6px}
article{border-top:1px solid var(--erp-border-light);padding:12px 0 10px}
.entry{width:100%;padding:6px 8px;margin:0 -8px;border-radius:8px;background:none;border:none;cursor:pointer;text-align:left;color:inherit;transition:background-color .12s ease}
.entry:hover{background:var(--erp-surface-subtle)}
.content{flex:1;min-width:0;overflow-wrap:anywhere}
.dot{width:7px;height:7px;border-radius:100%;flex-shrink:0}
.fresh .dot{background:var(--erp-blue)}
strong{font-size:13.5px;font-weight:600}
.entry:hover strong{color:var(--erp-blue)}
p{color:var(--erp-text-secondary);font-size:12.5px;line-height:1.5;margin:5px 0}
small{font-size:11.5px;color:var(--erp-text-muted);max-width:190px;overflow-wrap:anywhere}
</style>
