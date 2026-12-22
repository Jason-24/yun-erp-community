<template>
  <section class="erp-page erp-page--scroll">
    <div v-if="finance" class="kpis">
      <div v-for="(value, title) in metrics" :key="title" class="erp-card"><small>{{ title }}</small><strong>{{ value }}</strong></div>
    </div>
    <div class="erp-card">
      <div class="controls">
        <strong>{{ finance ? '按包裹核对利润' : '订单管理' }}</strong>
        <el-input v-model="keyword" clearable placeholder="单号 / 货号 / 商品 / 备注" style="width:220px" @keyup.enter="search" @clear="search" />
        <el-select v-model="status" clearable placeholder="订单状态" style="width:135px" @change="search">
          <el-option v-for="(label,key) in labels" :key="key" :value="key" :label="label" />
        </el-select>
        <el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" start-placeholder="下单日期起" end-placeholder="下单日期止" style="max-width:255px" @change="search" />
        <el-button @click="search">查询本地</el-button>
        <el-button v-if="canSync" type="primary" :loading="syncing" @click="openSync">{{ finance ? '同步结算流水' : '同步订单' }}</el-button>
      </div>
      <p v-if="finance" class="hint">按下单日期筛选，汇总该包裹已同步的全部流水。仅计入手动核对过的成本与汇率。当前店铺范围内另有 {{ data.unmatched || 0 }} 笔未匹配流水，未计入利润。</p>
      <p v-else class="hint">按包裹展示 FBS、rFBS 和 FBO 订单。展开查看商品与物流。发货和取消请在 Ozon 后台办理。</p>
      <details v-if="finance && data.shops?.length > 1">
        <summary>按店铺查看利润</summary>
        <el-table :data="data.shops">
          <el-table-column prop="name" label="店铺" />
          <el-table-column prop="total" label="包裹" />
          <el-table-column prop="confirmed" label="已核对" />
          <el-table-column prop="loss" label="亏损" />
          <el-table-column label="利润 (CNY)"><template #default="{row}">{{ row.profit ?? '—' }}</template></el-table-column>
        </el-table>
      </details>
      <details v-if="finance && data.unmatched">
        <summary>查看最近 {{ data.exceptions.length }} 笔未匹配流水</summary>
        <el-table :data="data.exceptions" max-height="275">
          <el-table-column prop="alias" label="店铺" />
          <el-table-column prop="occurred" label="发生时间" min-width="160" />
          <el-table-column prop="operation" label="流水号" />
          <el-table-column prop="posting" label="包裹号" />
          <el-table-column prop="name" label="类型" />
          <el-table-column label="金额"><template #default="{row}">{{ row.amount }} {{ row.currency }}</template></el-table-column>
        </el-table>
      </details>
      <el-alert v-if="error" type="error" :title="error" :closable="false" />
      <el-table v-loading="loading" :data="data.list || []" empty-text="暂无匹配的包裹，请选择店铺同步或调整筛选">
        <el-table-column type="expand">
          <template #default="{row}">
            <div class="detail">
              <template v-if="finance">
                <p v-for="t in row.ledger" :key="t.operation">{{ t.occurred }}　{{ t.name }}　{{ t.amount }} {{ t.currency }}　#{{ t.operation }}</p>
                <p v-if="!row.ledger.length">没有匹配流水。结算日可能晚于下单日期，请检查同步区间。</p>
                <p v-if="row.expense">折合人民币 ¥{{ row.received }}　额外成本 ¥{{ row.expense }}　换算率 {{ row.costs.rate }}</p>
              </template>
              <template v-else>
                <p v-for="p in row.products" :key="p.sku">{{ p.offer_id }}　{{ p.name }}　× {{ p.quantity }}　{{ p.price }} {{ p.currency_code }}</p>
                <p>物流单号 {{ row.tracking || '—' }}　发货期限 {{ displayTime(row.deadline) || '—' }}　同步于 {{ displayTime(row.synced) }}</p>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="店铺 / 订单" min-width="160"><template #default="{row}">{{ row.alias }} · {{ row.scheme }}<div class="hint">{{ row.order_no }}</div></template></el-table-column>
        <el-table-column label="包裹 / 下单时间" min-width="192"><template #default="{row}"><strong>{{ row.posting }}</strong><div class="hint">{{ displayTime(row.placed) }}</div></template></el-table-column>
        <el-table-column label="状态" min-width="115"><template #default="{row}"><el-tag :type="overdue(row) ? 'danger' : 'info'">{{ labels[row.status] || row.status }}</el-tag><div v-if="overdue(row)" class="loss">已过发货期限</div></template></el-table-column>
        <template v-if="finance">
          <el-table-column label="平台净额" min-width="115"><template #default="{row}">{{ row.net ?? '—' }} {{ row.currency }}</template></el-table-column>
          <el-table-column label="核对状态" prop="state" min-width="150" />
          <el-table-column label="利润 (CNY)" min-width="108"><template #default="{row}"><strong :class="{loss:Number(row.profit)<0}">{{ row.profit ?? '—' }}</strong></template></el-table-column>
          <el-table-column v-if="session.can('finance.write')" width="88"><template #default="{row}"><el-button link type="primary" :disabled="!row.currency" @click="edit(row)">核对成本</el-button></template></el-table-column>
        </template>
        <template v-else>
          <el-table-column label="商品" min-width="165"><template #default="{row}">{{ row.products[0]?.name || '—' }} · {{ row.products.reduce((n:number,p:any)=>n+Number(p.quantity),0) }} 件</template></el-table-column>
          <el-table-column prop="note" label="备注" min-width="130" />
          <el-table-column v-if="session.can('orders.write')" width="80"><template #default="{row}"><el-button link type="primary" @click="edit(row)">备注</el-button></template></el-table-column>
        </template>
      </el-table>
      <el-pagination v-model:current-page="page" :total="data.total || 0" :page-size="30" layout="total,prev,pager,next" @current-change="load" />
    </div>
    <el-dialog v-model="syncDialog" :title="finance ? '同步结算流水' : '同步订单'" width="min(475px,95vw)">
      <el-form label-position="top">
        <el-form-item label="目标店铺">{{ app.activeStore?.alias }}</el-form-item>
        <el-form-item label="同步区间（UTC，最多 31 天）"><el-date-picker v-model="period" type="daterange" value-format="YYYY-MM-DD" :clearable="false" /></el-form-item>
        <el-form-item v-if="finance" label="请按账单确认流水原币，未标币种的流水将采用此值">
          <el-select v-model="currency"><el-option v-for="code in ['RUB','CNY','USD','EUR','KZT','BYN']" :key="code" :value="code" /></el-select>
        </el-form-item>
        <el-radio-group v-else v-model="scheme"><el-radio value="FBS">FBS / rFBS</el-radio><el-radio value="FBO">FBO</el-radio></el-radio-group>
      </el-form>
      <template #footer><el-button @click="syncDialog=false">取消</el-button><el-button type="primary" :disabled="!app.activeStorePk || (finance && !currency)" @click="sync">开始同步</el-button></template>
    </el-dialog>
    <el-dialog v-model="editing" width="min(490px,95vw)" :title="(finance?'核对包裹成本 · ':'订单备注 · ')+current?.posting">
      <el-form v-if="finance" label-width="170px">
        <p>平台净额 {{ current?.net }} {{ current?.currency }}。仅填写未包含在平台流水中的实际支出，避免重复扣费。无支出填 0。</p>
        <el-form-item :label="'1 '+current?.currency+' 折合人民币'"><el-input-number v-model="costs.rate" :min="0.000001" :precision="6" :disabled="current?.currency==='CNY'" /></el-form-item>
        <el-form-item v-for="(label,key) in costLabels" :key="key" :label="label+' (CNY)'"><el-input-number v-model="costs[key]" :min="0" :precision="2" /></el-form-item>
        <el-checkbox v-model="checked">我已核对该包裹的流水完整性、币种及成本</el-checkbox>
      </el-form>
      <el-input v-else v-model="note" type="textarea" :rows="4" maxlength="500" show-word-limit />
      <template #footer><el-button @click="editing=false">取消</el-button><el-button type="primary" :loading="saving" :disabled="finance && !checked" @click="save">确认保存</el-button></template>
    </el-dialog>
  </section>
</template>
<script setup lang="ts">
import { computed, ref, watch, onActivated, onDeactivated } from 'vue'
import { ElMessage } from 'element-plus'
import { apiRequest } from '@/api/client'
import { useSessionStore } from '@/stores/session'
import { useAppStore } from '@/stores/app'
import { displayTime } from '@/composables/workbenchTime'
const props=defineProps<{finance?:boolean}>()
const base=props.finance ? '/api/finance' : '/api/orders'
const app=useAppStore(), session=useSessionStore()
const labels: Record<string,string>={awaiting_approve:'待确认',awaiting_verification:'待核实',awaiting_packaging:'待打包',awaiting_deliver:'待发货',delivering:'运输中',driver_pickup:'待揽收',delivered:'已送达',cancelled:'已取消',arbitration:'仲裁中'}
const costLabels={purchase:'采购',freight:'物流',ads:'广告',other:'其他'}
const data=ref<any>({}), page=ref(1), keyword=ref(''), status=ref(''), range=ref<string[]>()
const loading=ref(false), syncing=ref(false), saving=ref(false), error=ref('')
const syncDialog=ref(false), editing=ref(false), checked=ref(false)
const utcDay=(before:number)=>new Date(Date.now()-before*86400000).toISOString().slice(0,10)
const period=ref([utcDay(6),utcDay(0)]), scheme=ref('FBS'), currency=ref('')
const current=ref<any>(), costs=ref<Record<string,number>>({}), note=ref('')
const canSync=computed(()=>session.can(props.finance ? 'finance.write' : 'orders.sync'))
const metrics=computed(()=>({'已核对利润 (CNY)':data.value.profit ?? '—','已核对包裹':data.value.confirmed ?? '—','待核对':(data.value.total||0)-(data.value.confirmed||0),'亏损包裹':data.value.loss ?? '—'}))
const overdue=(row:any)=>['awaiting_packaging','awaiting_deliver'].includes(row.status) && Date.parse(row.deadline)<Date.now()
let active=false, version=0
async function load() {
  if (!active || app.activeStorePk===null) return
  const id=++version
  loading.value=true
  const params=new URLSearchParams({storeId:app.activeStorePk,page:String(page.value),keyword:keyword.value,status:status.value,dateFrom:range.value?.[0]||'',dateTo:range.value?.[1]||''})
  const result=await apiRequest(base+'?'+params)
  if (id!==version) return
  loading.value=false
  error.value=result.code===200?'':result.msg
  data.value=result.code===200?result.data:{}
}
function search() { page.value=1; load() }
function openSync() {
  if (!app.activeStorePk) return ElMessage.warning('请先在顶部选择一家店铺')
  currency.value=''
  syncDialog.value=true
}
async function sync() {
  const shop=app.activeStorePk
  syncing.value=true
  syncDialog.value=false
  const res=await apiRequest(base+'/sync',{method:'POST',timeout:180000,body:JSON.stringify({storeId:shop,dateFrom:period.value[0],dateTo:period.value[1],scheme:scheme.value,currency:currency.value})})
  syncing.value=false
  if (shop!==app.activeStorePk || !active) return
  if (res.code!==200) return ElMessage.error(res.msg)
  ElMessage.success(res.msg)
  search()
}
function edit(row:any) {
  current.value=row
  note.value=row.note
  const prior=row.costs || {}
  costs.value=Object.fromEntries(['purchase','freight','ads','other','rate'].map(k=>[k,prior[k]!=null?Number(prior[k]):undefined]))
  if (row.currency==='CNY') costs.value.rate=1
  checked.value=false
  editing.value=true
}
async function save() {
  const row=current.value
  const body=props.finance ? {...costs.value,orderStatus:row.status,ledger:row.ledger.map((t:any)=>[t.operation,t.currency,t.amount]).sort((a:string[],b:string[])=>a[0]<b[0]?-1:1)} : {note:note.value}
  saving.value=true
  const res=await apiRequest('/api/orders/'+row.id+(props.finance?'/cost':'/note'),{method:'PUT',body:JSON.stringify(body)})
  saving.value=false
  if (res.code!==200) return ElMessage.error(res.msg)
  editing.value=false
  load()
}
function close() { version++; editing.value=false; syncDialog.value=false; data.value={} }
watch(()=>app.activeStorePk,()=>{ close(); search() })
onActivated(()=>{active=true;load()})
onDeactivated(()=>{active=false;close()})
</script>
<style scoped>
.controls,.kpis { display:flex; flex-wrap:wrap; gap:12px; align-items:center }
.kpis .erp-card { flex:1; min-width:120px }
.kpis strong { display:block; font-size:23px; margin-top:8px; font-variant-numeric:tabular-nums }
.hint,small { color:var(--erp-text-muted); font-size:12px; line-height:1.8 }
.detail { padding:0 30px }
summary { cursor:pointer; color:var(--el-color-primary); font-size:13px; padding:6px 0 }
.loss { color:var(--el-color-danger) }
.el-pagination { margin-top:18px; justify-content:flex-end }
</style>
