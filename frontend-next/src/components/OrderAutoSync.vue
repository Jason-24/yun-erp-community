<template>
  <el-button @click="open">{{ t('自动同步') }}</el-button>
  <el-dialog v-model="visible" width="min(590px,94vw)" :title="t('订单自动同步 · ')+app.activeStore?.alias">
    <div v-loading="busy">
      <el-alert v-if="error" :title="error" type="error" :closable="false"/>
      <template v-if="settings">
        <div class="schedule">
          <strong>{{ t('全局订单计划') }}</strong>
          <el-tag :type="settings.running?'success':'info'">{{ settings.running?t('已启用'):t('已暂停') }}</el-tag>
          <code>{{ settings.cron }}</code>
          <el-button link type="primary" @click="visible=false;router.push('/jobs')">{{ t('管理执行时间') }}</el-button>
        </div>
        <p>{{ t('选择本店的履约方式') }}</p>
        <el-checkbox-group v-model="schemes">
          <el-checkbox value="FBS" label="FBS / rFBS" border />
          <el-checkbox value="FBO" label="FBO" border />
        </el-checkbox-group>
        <p class="hint">{{ t('首次读取最近 7 天，以后每次重叠 15 分钟，每日回查最近 7 天。停机或失败后从上次成功位置补拉。取消勾选并保存可停用本店同步。') }}</p>
        <el-checkbox v-if="!settings.running && schemes.length" v-model="startSchedule">
          {{ t('同时启用全局订单计划（影响所有已配置的店铺）') }}
        </el-checkbox>
        <p v-if="!settings.running && !startSchedule" class="hint">{{ t('全局计划已暂停。只保存本店设置不会启动自动同步。') }}</p>
        <section v-for="p in settings.plans.filter((p:Plan)=>p.enabled)" :key="p.scheme">
          <strong>{{ p.scheme }}</strong>
          <span>{{ t('已同步至 {value}', { value: displayTime(p.through) }) }}</span>
          <small>{{ p.last_check?t('上次读取 ')+p.last_count+t(' 条'):t('等待首次执行') }}</small>
          <small v-if="p.changed || p.last_error" class="error">{{ p.changed?t('授权主体已变化，确认店铺后重新保存'):p.last_error }}</small>
        </section>
      </template>
    </div>
    <template #footer>
      <el-button @click="visible=false">{{ t('取消') }}</el-button>
      <el-button type="primary" :disabled="busy || !settings" @click="save">{{ t('保存同步设置') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { ref, watch, onDeactivated } from 'vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { apiRequest } from '@/api/client'
import { erpApi } from '@/api/erp'
import { displayTime } from '@/composables/workbenchTime'

type Plan={scheme:string;enabled:number;through?:string;last_error?:string;last_count:number;last_check?:string;changed:boolean}
type Settings={plans:Plan[];running:boolean;cron:string}
const app=useAppStore(), router=useRouter()
const visible=ref(false), busy=ref(false), startSchedule=ref(false), error=ref('')
const schemes=ref<string[]>([]), settings=ref<Settings>()
const endpoint='/api/orders/auto-sync'
let version=0
function close(){visible.value=false; version++}
watch(()=>app.activeStorePk,close)
onDeactivated(close)
async function open(){
  const shop=app.activeStorePk
  if (!shop) return ElMessage.warning(t('请先在顶部选择一家店铺'))
  const id=++version
  busy.value=true; visible.value=true; error.value=''; settings.value=undefined; startSchedule.value=false
  const res=await apiRequest<Settings>(endpoint+'?storeId='+shop)
  if (version!==id) return
  busy.value=false
  if (res.code!==200) {error.value=res.msg;return}
  settings.value=res.data
  schemes.value=res.data.plans.filter(p=>p.enabled).map(p=>p.scheme)
}
async function save(){
  const id=version
  const start=!settings.value?.running && schemes.value.length>0 && startSchedule.value
  busy.value=true;error.value=''
  const res=await apiRequest(endpoint,{method:'PUT',body:JSON.stringify({storeId:app.activeStorePk,schemes:schemes.value})})
  if (version!==id) return
  if (res.code!==200) {busy.value=false; error.value=res.msg; return}
  if (start) {
    const reply=await erpApi.toggleJob('orders_sync',true)
    if (version!==id) return
    if (reply.code!==200) {busy.value=false; error.value=t('店铺设置已保存，计划未启用。')+reply.msg;return}
  }
  busy.value=false; visible.value=false
  ElMessage.success(!schemes.value.length?t('本店自动同步已停用'):start || res.data.running?t('自动同步设置已保存，将按计划运行'):t('已保存本店设置，全局计划仍暂停'))
}
</script>

<style scoped>
.schedule,section {display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.schedule{border-bottom:1px solid var(--erp-border);padding-bottom:16px}
.schedule button{margin-left:auto}
section{padding:13px 0;border-top:1px solid var(--erp-border-light);margin-top:12px}
.hint,small,code{font-size:12px;color:var(--erp-text-muted);line-height:1.8}
.error{color:var(--erp-red);width:100%}
</style>
