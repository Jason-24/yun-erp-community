<template>
  <section class="erp-page erp-page--scroll merchant">
    <header class="erp-heading">
      <h1>{{ t('运营中心') }}</h1>
      <div class="erp-heading-actions">
        <el-select v-model="shop" style="width:190px" :disabled="busy">
          <el-option value="" :label="t('全部店铺')" />
          <el-option v-for="s in app.stores" :key="s.id" :value="String(s.id)" :label="s.alias" />
        </el-select>
        <el-button :loading="loading" @click="load">{{ t('刷新') }}</el-button>
      </div>
    </header>
    <div class="erp-card merchant-panel" v-loading="loading">
      <el-tabs v-model="tab">
        <el-tab-pane v-for="(title,k) in tabs" :key="k" :name="k" :label="t(title)" :disabled="busy"/>
      </el-tabs>
      <el-alert v-if="error" type="error" :closable="false" :title="error" />
      <el-empty v-else-if="!shop && tab!=='summary'" :description="t('请选择目标店铺')" />
      <template v-else>
        <div v-if="['summary','returns'].includes(tab)" class="merchant-tools">
          <el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" :clearable="false" style="max-width:320px" @change="load" />
          <el-button v-if="shop" :loading="busy" @click="sync">{{ tab==='summary'?t('同步广告'):t('同步退货与退款') }}</el-button>
          <el-button v-if="tab==='summary'" @click="$router.push('/sales')">{{ t('销售趋势') }}</el-button>
          <el-button v-else @click="$router.push('/orders')">{{ t('订单管理') }}</el-button>
        </div>
        <template v-if="data">
          <template v-if="tab==='summary'">
            <p class="merchant-help">{{ t('按 UTC 下单日统计。广告为报表日期，金额为卢布。利润仅包含已核对包裹。') }}</p>
            <el-table :data="data.reports" stripe @row-click="(row:any)=>focus=row">
              <el-table-column prop="alias" :label="t('店铺')" min-width="130" />
              <el-table-column prop="count" :label="t('包裹')" sortable />
              <el-table-column prop="units" :label="t('件数')" sortable />
              <el-table-column prop="verified" :label="t('已核对')" />
              <el-table-column :label="t('利润 (CNY)')" min-width="120"><template #default="{row}">{{ row.profit ?? '—' }}</template></el-table-column>
              <el-table-column :label="t('广告费')+' ₽'" min-width="115"><template #default="{row}">{{ row.spend ?? '—' }}</template></el-table-column>
              <el-table-column label="ROAS"><template #default="{row}">{{ row.roas ?? '—' }}</template></el-table-column>
              <el-table-column width="85"><template #default="{row}"><el-button link type="primary" @click="focus=row">{{ t('明细') }}</el-button></template></el-table-column>
            </el-table>
            <template v-if="focus">
              <h3>{{ focus.alias }} · {{ t('经营日报') }}</h3>
              <div class="merchant-grid">
                <el-table :data="focus.days" max-height="300" border>
                  <el-table-column prop="day" :label="t('日期')" min-width="110" />
                  <el-table-column prop="count" :label="t('包裹')" />
                  <el-table-column prop="units" :label="t('件数')" />
                  <el-table-column prop="profit" :label="t('利润 (CNY)')" min-width="120"/>
                </el-table>
                <el-table :data="focus.best" max-height="300" border>
                  <el-table-column type="index" width="48"/>
                  <el-table-column prop="offer" :label="t('热销货号')" min-width="130" />
                  <el-table-column prop="units" :label="t('件数')" width="100"/>
                </el-table>
              </div>
              <h3>{{ t('广告分析') }}</h3>
              <div v-if="focus.spend!=null" class="merchant-tools">
                <span>{{ t('广告成交额') }} ₽{{ focus.revenue }}</span>
                <span>1 ₽ =</span><el-input-number v-model="rate" :precision="6" :min="0.000001" :controls="false" placeholder="CNY" />
                <el-checkbox v-model="adOnly">{{ t('报表广告费未在平台净额扣除') }}</el-checkbox>
                <strong>{{ t('广告后利润估算') }} ¥{{ adjusted }}</strong>
              </div>
              <p class="merchant-help">{{ t('估算用同步广告费替换包裹手填广告费，仅在全部包裹已核对时显示。') }}</p>
              <el-table :data="focus.ads" max-height="240">
                <el-table-column prop="day" :label="t('日期')" width="120"/>
                <el-table-column prop="title" :label="t('广告活动')" min-width="150"/>
                <el-table-column prop="spend" :label="t('广告费')+' ₽'"/>
                <el-table-column prop="revenue" :label="t('广告成交额')+' ₽'"/>
              </el-table>
            </template>
            <h3>{{ t('跨店关联') }}</h3>
            <el-table :data="data.links" max-height="300">
              <el-table-column prop="link" :label="t('关联编码')"/>
              <el-table-column prop="shop" :label="t('店铺')"/>
              <el-table-column prop="offer" :label="t('货号')"/>
              <el-table-column prop="stock" :label="t('库存')"/>
            </el-table>
          </template>
          <template v-else-if="tab==='returns'">
            <p class="merchant-help">{{ t('日期用于同步。以下为本店历史记录。退货按包裹去重统计已核对亏损，退款以结算流水为准。') }}</p>
            <div class="merchant-tools">
              <strong>{{ t('售后亏损') }} ¥{{ data.loss }}</strong>
              <el-tag v-for="r in data.reasons" :key="r.name" type="info">{{ r.name }} × {{ r.count }}</el-tag>
            </div>
            <el-table :data="data.returns" max-height="390">
              <el-table-column prop="posting" :label="t('包裹号')" min-width="140"/>
              <el-table-column prop="offer" :label="t('货号')"/>
              <el-table-column prop="reason" :label="t('退货原因')" min-width="180"/>
              <el-table-column prop="state" :label="t('状态')"/>
              <el-table-column prop="profit" :label="t('利润 (CNY)')"/>
            </el-table>
            <h3>{{ t('退款流水') }}</h3>
            <el-table :data="data.refunds" max-height="310">
              <el-table-column prop="occurred" :label="t('发生时间')" min-width="145"/>
              <el-table-column prop="posting" :label="t('包裹号')" min-width="135"/>
              <el-table-column prop="name" :label="t('类型')"/>
              <el-table-column prop="amount" :label="t('金额')"/>
              <el-table-column prop="currency" :label="t('币种')"/>
            </el-table>
          </template>
          <StockPlanner v-else-if="tab==='stock'" :items="data" :shop="shop" @saved="load"/>
          <Purchasing v-else-if="tab==='purchase'" :data="data" :shop="shop" @saved="load"/>
          <ShopPlan v-else-if="tab==='plan'" :plan="data" :shop="shop" @saved="load"/>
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
defineOptions({name:'Merchant'})
const app=useAppStore(), route=useRoute()
const tabs={summary:'经营与广告',stock:'补货与定价',purchase:'采购管理',returns:'退货退款',plan:'同步与通知'}
const tab=ref('summary'),shop=ref(''),loading=ref(false),busy=ref(false),error=ref('')
const data=ref<any>(),focus=ref<any>(),rate=ref<number>(),adOnly=ref(false)
const day=(ago:number)=>new Date(Date.now()-86400000*ago).toISOString().slice(0,10)
const range=ref([day(6),day(0)])
const adjusted=computed(()=>{
  const f=focus.value
  return adOnly.value && rate.value && f.profit!=null && f.count===f.verified
    ? (Number(f.profit)+Number(f.expense)-Number(f.spend)*rate.value).toFixed(2) : '—'
})
let version=0,active=false
async function load(){
  if(!active)return
  const n=++version
  data.value=undefined;focus.value=undefined;error.value='';adOnly.value=false
  loading.value=false
  if(!shop.value && tab.value!=='summary')return
  loading.value=true
  const params=new URLSearchParams({storeId:shop.value,dateFrom:range.value[0],dateTo:range.value[1]})
  const result=await apiRequest('/api/merchant/'+tab.value+'?'+params)
  if(n!==version)return
  loading.value=false
  if(result.code!==200){error.value=result.msg;return}
  data.value=result.data
  focus.value=result.data.reports?.[0]
}
async function sync(){
  const returns=tab.value==='returns', storeId=shop.value
  const dates={storeId,dateFrom:range.value[0],dateTo:range.value[1]}
  let currency=''
  if(returns){
    const confirm=await ElMessageBox.prompt(t('输入账单币种，同步退货和结算流水'),t('同步退货与退款'),
       {inputPattern:/^(RUB|CNY|USD|EUR|KZT|BYN)$/, inputPlaceholder:'RUB / CNY / USD / EUR / KZT / BYN'}).catch(()=>null)
    if(!confirm)return
    currency=confirm.value
  }
  busy.value=true
  try{
    const r=await submit('sync',{...dates,action:returns?'returns':'ads'})
    if(!r)return
    if(returns){
      const ledger=await apiRequest('/api/finance/sync',{method:'POST',body:JSON.stringify({...dates,currency}),timeout:240000})
      if(ledger.code!==200){ElMessage.warning(ledger.msg);await load();return}
    }
    ElMessage.success(t('同步完成')+' · '+r.count)
    await load()
  }finally{busy.value=false}
}
watch([tab,shop],load)
watch(()=>app.activeStorePk,pk=>{if(active)shop.value=pk||''})
watch(focus,()=>{adOnly.value=false})
onActivated(()=>{
  active=true
  const requested=String(route.query.tab||'')
  if(Object.hasOwn(tabs,requested))tab.value=requested
  shop.value=app.activeStorePk||''
  load()
})
onDeactivated(()=>{active=false;version++})
</script>
<style>
.merchant-panel{padding:12px 20px 28px;min-width:0}
.merchant-panel h3{font-size:15px;margin:24px 0 12px}
.merchant-tools{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:12px 0}
.merchant-help{font-size:13px;line-height:1.7;color:var(--erp-text-secondary);margin:10px 0}
.merchant-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.merchant-tools>.el-input,.merchant-tools>.el-select{width:190px}
@media(max-width:960px){.merchant-grid{grid-template-columns:minmax(0,1fr)}.merchant-panel{padding:8px 12px}}
</style>
