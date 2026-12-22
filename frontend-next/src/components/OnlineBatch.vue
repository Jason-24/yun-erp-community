<template>
  <el-button type="primary" plain @click="open">批量操作 ({{ items.length }})</el-button>
  <el-dialog v-model="visible" width="min(840px,95vw)" :title="'批量操作 · '+app.activeStore?.alias"
    :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" append-to-body>
    <el-form v-if="!finished" :disabled="busy" label-width="95px">
      <el-form-item label="商品范围">
        <el-radio-group v-model="all">
          <el-radio :value="false" :disabled="!items.length">跨页勾选的 {{ items.length }} 件</el-radio>
          <el-radio :value="true">全部筛选结果</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="操作">
        <el-radio-group v-model="field">
          <el-radio v-if="session.can('online.price')" value="price">售价 ({{ app.activeStore?.currency }})</el-radio>
          <el-radio v-if="session.can('online.stock')" value="stock">指定仓库库存</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="field==='stock'" label="目标仓库">
        <el-select v-model="warehouse" placeholder="请选择目标仓库">
          <el-option v-for="w in warehouses" :key="w.warehouseId" :value="w.warehouseId" :label="w.name+' · '+w.warehouseId" :disabled="w.disabled" />
        </el-select>
      </el-form-item>
      <el-form-item label="调整方式">
        <el-select v-model="rule" style="width:155px;margin-right:10px">
          <el-option value="set" label="统一设置为" />
          <el-option value="add" label="增加或减少" />
          <el-option v-if="field==='price'" value="percent" label="调整百分比 (%)" />
        </el-select>
        <el-input-number v-model="amount" :precision="field==='price'?2:0" />
        <span v-if="rule!=='set'" style="margin-left:10px">负数表示减少</span>
      </el-form-item>
    </el-form>
    <p v-if="field==='stock'">按所选仓库的回读值预览。目标为 0 将清空该仓库存。</p>
    <el-alert v-if="message" type="info" :closable="false" :title="message" />
    <el-table v-if="plan.length" :data="plan" max-height="300">
      <el-table-column label="商品 / 货号" min-width="190"><template #default="{row}">{{ row.item.title }} · {{ row.item.ozonOfferId || row.item.sku }}</template></el-table-column>
      <el-table-column prop="before" label="原值" width="95" />
      <el-table-column prop="after" label="目标值" width="95" />
      <el-table-column prop="result" label="处理结果" min-width="165" />
    </el-table>
    <template #footer>
      <el-button v-if="busy" @click="cancel=true">停止后续操作</el-button>
      <template v-else>
        <el-button @click="visible=false">关闭</el-button>
        <el-button v-if="!finished" @click="preview">预览差异</el-button>
        <el-button v-if="!finished" type="primary" :disabled="!count" @click="execute">确认推送 {{ count }} 件</el-button>
      </template>
    </template>
  </el-dialog>
</template>
<script setup lang="ts">
import { computed, onDeactivated, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { erpApi } from '@/api/erp'
import { useSessionStore } from '@/stores/session'
import { useAppStore } from '@/stores/app'
type Item = {id:string; title:string; currency:string; price:number; storeId:string|number; ozonOfferId:string; sku:string}
type Line = {item:Item; before:number; after:number; result:string}
const props=defineProps<{items:Item[];query:{keyword:string;status:string}}>()
const emit=defineEmits(['refresh'])
const app=useAppStore(), session=useSessionStore()
const visible=ref(false), busy=ref(false), finished=ref(false), cancel=ref(false), all=ref(false)
const field=ref('price'), rule=ref('set'), amount=ref<number>(), warehouse=ref(''), warehouses=ref<any[]>([])
const plan=ref<Line[]>([]), message=ref('')
const count=computed(()=>plan.value.filter(r=>r.result==='待提交').length)
function open() {
  if (!app.activeStorePk) return ElMessage.warning('批量操作前请先选择一家具体店铺')
  all.value=!props.items.length
  field.value=session.can('online.price')?'price':'stock'
  amount.value=undefined
  rule.value='set'
  warehouse.value=''
  finished.value=false
  message.value=''
  plan.value=[]
  visible.value=true
}
watch([visible,field], async()=>{
  if (!visible.value || field.value!=='stock') return
  warehouse.value=''
  warehouses.value=[]
  rule.value='set'
  const first=await erpApi.getOnlineProducts({...props.query,storeId:app.activeStorePk,page:1,pageSize:1})
  const item=first.data?.list?.[0]
  if (!item) return ElMessage.warning('没有可调整的商品')
  const res=await erpApi.getWarehouseStocks(item.id)
  if (res.code!==200) return ElMessage.error(res.msg)
  warehouses.value=res.data.warehouses
})
watch([all,field,rule,amount,warehouse],()=>{plan.value=[];message.value=''})
function stop() { cancel.value=true;visible.value=false }
onDeactivated(stop)
watch(()=>app.activeStorePk,stop)
async function selection(shop:string) {
  if (!all.value) return [...props.items]
  const rows=new Map<string,Item>()
  for (let page=1; !cancel.value; page++) {
    const res=await erpApi.getOnlineProducts({...props.query,page,pageSize:100,storeId:shop})
    if (res.code!==200) throw Error(res.msg)
    const previous=rows.size
    for (const item of res.data.list) rows.set(item.id,item)
    if (rows.size===res.data.total) break
    if (previous===rows.size) throw Error('商品范围发生变化，请刷新后重试')
  }
  return Array.from(rows.values())
}
async function preview() {
  const shop=app.activeStorePk, delta=amount.value
  if (!shop || delta==null || (field.value==='stock' && !warehouse.value)) return ElMessage.warning('请填写完整规则')
  busy.value=true
  cancel.value=false
  plan.value=[]
  message.value='正在生成预览'
  try {
    const rows=await selection(shop)
    for (const item of rows) {
      if (cancel.value) break
      if (String(item.storeId)!==shop || item.currency!==app.activeStore?.currency) throw Error('店铺或币种不一致，请重新选择')
      let before=Number(item.price)
      if (field.value==='stock') {
        const res=await erpApi.getWarehouseStocks(item.id)
        const found=res.data?.warehouses?.find((w:any)=>w.warehouseId===warehouse.value && !w.disabled)
        if (!found || found.present==null) throw Error(res.msg || '仓库库存不明确')
        before=Number(found.present)
      }
      const raw=rule.value==='set'?delta:rule.value==='add'?before+delta:before*(1+delta/100)
      const after=field.value==='price'?Math.round((raw+Number.EPSILON)*100)/100:raw
      const valid=Number.isFinite(after) && (field.value==='price'?after>0:after>=0 && Number.isSafeInteger(after))
      plan.value.push({item,before,after,result:!valid?'无效，跳过':before===after?'未变化':'待提交'})
      message.value='已核对 '+plan.value.length+' / '+rows.length
    }
    if (cancel.value) plan.value=[]
    message.value=cancel.value?'已停止预览':'可提交 '+count.value+' 件，其他商品将跳过'
  } catch (e:any) { plan.value=[];message.value=e.message }
  finally { busy.value=false }
}
async function execute() {
  const targets=plan.value.filter(r=>r.result==='待提交')
  const desc=field.value==='price'?'价格':'库存 · 仓库 '+warehouse.value
  const ok=await ElMessageBox.confirm('将修改 '+app.activeStore?.alias+' 的 '+targets.length+' 件线上商品'+desc+'，请确认已核对差异。','确认批量操作',{type:'warning'}).catch(()=>false)
  if (!ok || !visible.value || busy.value) return
  busy.value=true
  cancel.value=false
  let verified=0, done=0
  try {
    for (const line of targets) {
      if (cancel.value) { line.result='未提交'; continue }
      const {item,after,before}=line
      line.result='提交中'
      const price=field.value==='price'
      const res=price ? await erpApi.updateOnlineProductPrice(item.id,{price:after,currency:item.currency,expectedPrice:before})
        : await erpApi.updateOnlineProductStock(item.id,{stock:after,warehouseId:warehouse.value,expectedStock:before})
      if (res.code===200 && (price ? res.data?.priceStatus : res.data?.stockUpdate?.status)==='verified') {
        verified++
        line.result='回读已确认'
      } else {
        line.result=res.code<0?'待核对，勿重复提交':res.data?.stockUpdate?.message || res.msg
        if ([401,403,429].includes(res.code) || res.code<0) cancel.value=true
      }
      message.value='已处理 '+(++done)+' / '+targets.length+'，确认 '+verified+' 件，需复核 '+(done-verified)+' 件'
    }
    if (cancel.value) message.value+='，未提交 '+(targets.length-done)+' 件'
    finished.value=true
    emit('refresh')
  } finally {busy.value=false}
}
</script>
