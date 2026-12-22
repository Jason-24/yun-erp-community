<template>
  <div class="fulfill">
    <span>FBS · {{ t('已选') }} {{ rows.length }}</span>
    <el-button v-for="(title,key) in actions" :key="key" :disabled="!rows.length||busy" :type="key==='cancel'?'danger':'primary'" plain size="small" @click="run(key)">{{ t(title) }}</el-button>
    <el-button size="small" :disabled="!app.activeStorePk||busy" @click="showCarriage">{{ t('发运单') }}</el-button>
    <el-button size="small" @click="$router.push('/merchant?tab=returns')">{{ t('退货退款') }}</el-button>
  </div>
  <p class="fulfill-note">{{ t('接单会核对平台状态并在本机标记。打包按每单一个包裹提交。发运单按配送方式创建，范围可能包含未勾选的包裹。') }}</p>
  <el-dialog v-model="dialog" :title="t('履约结果')" width="min(670px,95vw)">
    <div v-for="item in tasks" :key="item.id" class="fulfill">
      #{{ item.id }} <el-button :loading="item.busy" @click="getLabel(item)">{{ t('获取面单') }}</el-button>
      <a v-if="item.url" :href="item.url" target="_blank" rel="noopener noreferrer">{{ t('打开 PDF 打印') }}</a>
      <span v-else>{{ item.status }}</span>
    </div>
    <el-table v-if="results.length" :data="results" max-height="400">
      <el-table-column prop="posting" :label="t('包裹号')" />
      <el-table-column :label="t('结果')"><template #default="{row}">{{ row.result==='accepted'?t('已提交，请同步订单核对'):row.result }}</template></el-table-column>
    </el-table>
  </el-dialog>
  <el-dialog v-model="carriage" :title="t('发运单')+' · '+app.activeStore?.alias" width="min(580px,95vw)">
    <p>{{ t('按配送方式和日期创建发运单，核对平台范围后用返回的编号确认发货。') }}</p>
    <div class="fulfill">
      <el-input v-model.trim="method" :placeholder="t('配送方式 ID')" />
      <el-date-picker v-model="depart" type="date" value-format="YYYY-MM-DD" :clearable="false" />
      <el-button :disabled="!method||busy" @click="ship('create')">{{ t('创建发运单') }}</el-button>
    </div>
    <div class="fulfill">
      <el-input v-model.trim="carriageId" :placeholder="t('发运单号')" />
      <el-button type="primary" :disabled="!carriageId||busy" @click="ship('approve')">{{ t('确认发货') }}</el-button>
    </div>
    <el-table :data="history" max-height="220">
      <el-table-column prop="posting" :label="t('编号')" />
      <el-table-column prop="action" :label="t('操作')" />
      <el-table-column prop="outcome" :label="t('回执')" />
      <el-table-column prop="updated" label="UTC" width="155"/>
    </el-table>
  </el-dialog>
</template>
<script setup lang="ts">
import {ref} from 'vue'
import {ElMessageBox,ElMessage} from 'element-plus'
import {useAppStore} from '@/stores/app'
import {t} from '@/i18n'
import {submit} from '@/api/merchant'
import {apiRequest} from '@/api/client'
const props=defineProps<{rows:any[]}>(), emit=defineEmits(['refresh']), app=useAppStore()
const dialog=ref(false), busy=ref(false), carriage=ref(false),method=ref(''), carriageId=ref('')
const depart=ref(new Date().toISOString().slice(0,10)), history=ref<any[]>([])
const tasks=ref<any[]>([]),results=ref<any[]>([])
const actions={confirm:'确认接单',pack:'批量打包',labels:'打印面单',cancel:'取消订单'}
async function run(action:keyof typeof actions){
  const rows=[...props.rows], storeId=rows[0].store_id
  if(rows.some(r=>r.store_id!==storeId))return ElMessage.warning(t('请选择同店包裹'))
  const data:any={ids:rows.map(r=>r.id),action,storeId}
  if(action==='cancel'){
    const reason=await ElMessageBox.prompt(t('填写 Ozon 取消原因 ID'),t('取消订单'),{inputPattern:/^[1-9]\d*$/}).catch(()=>null)
    if(!reason)return
    const detail=await ElMessageBox.prompt(t('填写取消说明'),t('取消订单')).catch(()=>null)
    if(!detail)return
    data.reason=reason.value;data.message=detail.value
  }
  if(!await ElMessageBox.confirm(rows.map(r=>r.posting).join(', '),t(actions[action])+' · '+rows[0].alias,{type:'warning'}).catch(()=>false))return
  busy.value=true
  const r=await submit('fulfillment',data)
  busy.value=false
  if(!r)return
  results.value=r.results||[]
  if(r.skipped)ElMessage.warning(t('未处理')+' '+r.skipped)
  tasks.value=(r.tasks||[]).map((id:string)=>({id,storeId}))
  dialog.value=true
  emit('refresh')
}
async function getLabel(item:any){
  item.busy=true
  const r=await submit('fulfillment',{action:'labelFile',storeId:item.storeId,task:item.id})
  item.busy=false
  if(r){item.status=r.error||r.status;item.url=r.url}
}
async function showCarriage(){
  carriage.value=true
  const r=await apiRequest('/api/merchant/fulfillment?storeId='+app.activeStorePk)
  history.value=r.data||[]
}
async function ship(action:string){
  const number=action==='create'?method.value:carriageId.value,storeId=app.activeStorePk
  if(!await ElMessageBox.confirm(app.activeStore?.alias+' · '+number+' · '+(action==='create'?depart.value:''),
    action==='create'?t('创建发运单'):t('确认发货'),{type:'warning'}).catch(()=>false))return
  busy.value=true
  const r=await submit('fulfillment',{action,number,date:depart.value,storeId})
  busy.value=false
  if(r){
    if(action==='create')carriageId.value=r.result
    ElMessage.success(t('已提交，请同步订单核对'))
    await showCarriage()
  }
}
</script>
<style scoped>
.fulfill{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:10px 16px;background:var(--erp-surface-subtle);border-bottom:1px solid var(--erp-border-light);font-size:12.5px;font-weight:500}
.fulfill .el-button{margin:0}
.fulfill>.el-input{max-width:180px}
.fulfill-note{font-size:12px;color:var(--erp-text-muted);margin:0;padding:8px 16px;border-bottom:1px solid var(--erp-border-light)}
</style>
