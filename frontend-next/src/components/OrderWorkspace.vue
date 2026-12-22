<template>
  <section class="erp-page erp-page--scroll workspace-page">
    <header class="erp-heading">
      <div class="ws-title">
        <h1>{{ finance ? t('按包裹核对利润') : t('订单管理') }}</h1>
        <el-tag v-if="actionable || settledOn" size="small" closable @close="clearFocus">
          {{ actionable ? t('仅待处理订单') : t('末笔入账日（北京） ') + settledOn }}
        </el-tag>
      </div>
      <div class="erp-heading-actions">
        <el-button v-if="finance" @click="downloadSheet('/api/finance?'+params()+'&report=export','profit')">{{ t('导出利润') }}</el-button>
        <el-button v-if="finance && session.can('finance.write')" :disabled="!selected.length" @click="reconcile">{{ t('批量核对') }}</el-button>
        <el-button v-if="finance" @click="showReport">{{ t('SKU 盈亏') }}</el-button>
        <OrderAutoSync v-if="!finance && session.canManage" />
        <el-button @click="$router.push('/tasks')">{{ t('任务进度') }}</el-button>
        <el-button v-if="canSync" type="primary" :loading="syncing" @click="openSync">{{ finance ? t('同步结算流水') : t('同步订单') }}</el-button>
      </div>
    </header>

    <div v-if="finance" class="kpis">
      <div v-for="(value, title) in metrics" :key="title" class="erp-card kpi-card">
        <small>{{ t(title) }}</small>
        <strong :class="{ loss: title === '亏损包裹' && Number(value) > 0 || (title === '已核对利润 (CNY)' && Number(value) < 0), gain: title === '已核对利润 (CNY)' && Number(value) > 0 }">{{ value }}</strong>
      </div>
    </div>

    <div class="erp-card ws-card">
      <div class="erp-toolbar ws-toolbar">
        <div class="erp-toolbar-left">
          <el-input v-model="keyword" clearable :placeholder="t('单号 / 货号 / 商品 / 备注')" style="width:230px" @keyup.enter="search" @clear="search" />
          <el-select v-model="status" clearable :placeholder="t('订单状态')" style="width:140px" @change="search">
            <el-option v-for="(label,key) in labels" :key="key" :value="key" :label="t(label)" />
          </el-select>
          <el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" :start-placeholder="t('下单日期起')" :end-placeholder="t('下单日期止')" style="max-width:255px" @change="search" />
          <el-button @click="search">{{ t('查询本地') }}</el-button>
        </div>
      </div>

      <p v-if="finance" class="ws-hint">{{ t('按下单日期筛选，汇总该包裹已同步的全部流水。仅计入手动核对过的成本与汇率。当前店铺范围内另有 {unmatched} 笔未匹配流水，未计入利润。', { unmatched: data.unmatched || 0 }) }}</p>
      <FulfillmentPanel v-else-if="session.canManage" :key="app.activeStorePk||''" :rows="selected" @refresh="load"/>
      <p v-else class="ws-hint">{{ t('按包裹展示 FBS、rFBS 和 FBO 订单。展开查看商品与物流。发货和取消请在 Ozon 后台办理。') }}</p>

      <details v-if="finance && data.shops?.length > 1" class="collapse-box">
        <summary>{{ t('按店铺查看利润') }}</summary>
        <div class="collapse-body">
          <el-table :data="data.shops" size="small">
            <el-table-column prop="name" :label="t('店铺')" />
            <el-table-column prop="total" :label="t('包裹')" align="right" />
            <el-table-column prop="confirmed" :label="t('已核对')" align="right" />
            <el-table-column prop="loss" :label="t('亏损')" align="right" />
            <el-table-column :label="t('利润 (CNY)')" align="right"><template #default="{row}"><strong class="mono" :class="{ loss: Number(row.profit) < 0 }">{{ row.profit ?? '—' }}</strong></template></el-table-column>
          </el-table>
        </div>
      </details>

      <details v-if="finance && data.unmatched" class="collapse-box">
        <summary>{{ t('查看最近 {count} 笔未匹配流水', { count: data.exceptions.length }) }}</summary>
        <div class="collapse-body">
          <el-table :data="data.exceptions" max-height="275" size="small">
            <el-table-column prop="alias" :label="t('店铺')" />
            <el-table-column prop="occurred" :label="t('发生时间')" min-width="160" />
            <el-table-column prop="operation" :label="t('流水号')" />
            <el-table-column v-if="session.can('finance.write')" width="115"><template #default="{row}">
              <el-button link type="primary" @click="matchLedger(row)">{{ t('匹配包裹') }}</el-button>
            </template></el-table-column>
            <el-table-column prop="posting" :label="t('包裹号')" />
            <el-table-column prop="name" :label="t('类型')" />
            <el-table-column :label="t('金额')" align="right"><template #default="{row}"><span class="mono">{{ row.amount }} {{ row.currency }}</span></template></el-table-column>
          </el-table>
          <el-pagination v-if="data.unmatched>100" v-model:current-page="exceptionsPage" layout="prev,pager,next" :total="data.unmatched" :page-size="100" @current-change="load"/>
        </div>
      </details>

      <el-alert v-if="error" type="error" :title="error" :closable="false" style="margin: 0 14px 10px" />
      <el-table v-loading="loading" @selection-change="(v:any[])=>selected=v" :data="data.list || []" :empty-text="t('暂无匹配的包裹，请选择店铺同步或调整筛选')">
        <el-table-column v-if="finance?session.can('finance.write'):session.canManage" type="selection" width="42" :selectable="selectable"/>
        <el-table-column type="expand">
          <template #default="{row}">
            <div class="expand-panel">
              <template v-if="finance">
                <div v-if="row.expense || (row.profit != null && row.lines.length > 1 && session.can('finance.write'))" class="expand-head">
                  <div v-if="row.expense" class="expand-meta">
                    <span>{{ t('折合人民币 ¥{received}　额外成本 ¥{expense}　换算率 {rate}', { received: row.received, expense: row.expense, rate: row.costs.rate }) }}</span>
                  </div>
                  <el-button v-if="row.profit!=null && row.lines.length>1 && session.can('finance.write')" size="small"
                    :disabled="!row.lines.every((p:any)=>p.key)" @click="openActuals(row)">{{ t('逐项核对') }}</el-button>
                </div>
                <el-table v-if="row.items.length" :data="row.items" size="small" border style="margin-bottom: 10px">
                  <el-table-column prop="code" :label="t('货号')" /><el-table-column prop="quantity" :label="t('件数')" align="right" />
                  <el-table-column prop="basis" :formatter="row => t(row.basis)" :label="t('核算方式')" /><el-table-column prop="received" :label="t('净额 (¥)')" align="right" />
                  <el-table-column prop="expense" :label="t('成本 (¥)')" align="right" /><el-table-column prop="profit" :label="t('利润 (¥)')" align="right" />
                </el-table>
                <div v-if="row.lines.length" class="expand-list">
                  <div v-for="line in row.lines" :key="line.key" class="expand-row">
                    <span><strong>{{ line.name }}</strong> · <span class="mono">{{ line.code }}</span> × {{ line.quantity ?? t('未知') }}</span>
                    <small v-if="row.costs.units?.[line.key]">{{ t('核对时档案单价（采购 / 物流）¥{value} / ¥{value2}', { value: row.costs.units[line.key].purchase, value2: row.costs.units[line.key].freight }) }}</small>
                  </div>
                </div>
                <div v-if="row.ledger.length" class="expand-list is-ledger">
                  <div v-for="item in row.ledger" :key="item.operation" class="expand-row">
                    <span class="mono muted">{{ item.occurred }}</span>
                    <span>{{ item.name }}</span>
                    <span class="mono">#{{ item.operation }}</span>
                    <strong class="mono">{{ item.amount }} {{ item.currency }}</strong>
                  </div>
                </div>
                <p v-else class="hint">{{ t('没有匹配流水。结算日可能晚于下单日期，请检查同步区间。') }}</p>
              </template>
              <template v-else>
                <div class="expand-list">
                  <div v-for="p in row.products" :key="p.sku" class="expand-row">
                    <span><span class="mono muted">{{ p.offer_id }}</span> · <strong>{{ p.name }}</strong></span>
                    <span class="mono">× {{ p.quantity }} · {{ p.price }} {{ p.currency_code }}</span>
                  </div>
                </div>
                <div class="expand-meta">
                  <span>{{ t('物流单号 {tracking}　发货期限 {value2}　同步于 {value3}', { tracking: row.tracking || '—', value2: displayTime(row.deadline) || '—', value3: displayTime(row.synced) }) }}</span>
                </div>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="t('店铺 / 订单')" min-width="160"><template #default="{row}">{{ row.alias }} · {{ row.scheme }}<div class="hint">{{ row.order_no }}</div></template></el-table-column>
        <el-table-column :label="t('包裹 / 下单时间')" min-width="192"><template #default="{row}"><strong>{{ row.posting }}</strong><div class="hint">{{ displayTime(row.placed) }}</div></template></el-table-column>
        <el-table-column :label="t('状态')" min-width="115"><template #default="{row}"><el-tag :type="overdue(row) ? 'danger' : 'info'">{{ t(labels[row.status] || row.status) }}</el-tag><div v-if="row.acknowledged">{{ t('已接单') }}</div><div v-if="overdue(row)" class="loss">{{ t('已过发货期限') }}</div></template></el-table-column>
        <template v-if="finance">
          <el-table-column :label="t('平台净额')" min-width="115"><template #default="{row}">{{ row.net ?? '—' }} {{ row.currency }}</template></el-table-column>
          <el-table-column :label="t('核对状态')" prop="state" :formatter="row => t(row.state)" min-width="150" />
          <el-table-column :label="t('利润 (CNY)')" min-width="108"><template #default="{row}"><strong :class="{loss:Number(row.profit)<0}">{{ row.profit ?? '—' }}</strong></template></el-table-column>
          <el-table-column :label="t('货号 / 成本')" min-width="158"><template #default="{row}">
            {{ row.lines[0]?.code || '—' }}{{ row.lines.length>1?t(' 等 ')+row.lines.length+t(' 项'):'' }}
            <div class="hint">{{ row.suggested?t('单价齐全'):t('单价待补充') }}</div>
          </template></el-table-column>
          <el-table-column v-if="session.can('finance.write')" :label="t('操作')" width="174"><template #default="{row}">
            <el-button link type="primary" :disabled="!row.lines.length" @click="openUnits(row)">{{ t('成本档案') }}</el-button>
            <el-button link type="primary" :disabled="!row.currency" @click="edit(row)">{{ t('核对成本') }}</el-button>
          </template></el-table-column>
        </template>
        <template v-else>
          <el-table-column :label="t('商品')" min-width="165"><template #default="{row}">{{ t('{value} · {value2} 件', { value: row.products[0]?.name || '—', value2: row.products.reduce((n:number,p:any)=>n+Number(p.quantity),0) }) }}</template></el-table-column>
          <el-table-column prop="note" :label="t('备注')" min-width="130" />
          <el-table-column v-if="session.can('orders.write')" width="80"><template #default="{row}"><el-button link type="primary" @click="edit(row)">{{ t('备注') }}</el-button></template></el-table-column>
        </template>
      </el-table>
      <div class="erp-pagination">
        <span class="hint">{{ t('共 {total} 个包裹', { total: data.total || 0 }) }}</span>
        <el-pagination v-model:current-page="page" :total="data.total || 0" :page-size="30" layout="prev,pager,next" background @current-change="load" />
      </div>
    </div>
    <el-dialog v-model="reportOpen" :title="t('SKU 盈亏 · 人民币')" width="min(970px,95vw)">
      <p class="hint">{{ t('仅汇总当前筛选的已核对包裹，亏损优先。单品直接归集，多品按货值分摊，货值不可比时按数量分摊。与档案一致的采购、物流成本按实际件数归属。含分摊的结果为估算。') }}</p>
      <el-alert v-if="report.unallocated" :title="report.unallocated+t(' 个包裹明细不足，未归入 SKU 汇总')" type="warning" :closable="false" />
      <el-table v-loading="reportBusy" :data="report.skuReport || []" max-height="460" :empty-text="t('暂无已核对的商品')">
        <el-table-column :label="t('店铺 / 货号')" min-width="180"><template #default="{row}">{{ row.alias }} · {{ row.code }}<div class="hint">{{ row.name }}</div></template></el-table-column>
        <el-table-column prop="parcels" :label="t('包裹数')" /><el-table-column prop="allocated" :label="t('含分摊')" />
        <el-table-column prop="quantity" :label="t('件数')" /><el-table-column prop="received" :label="t('到账净额')" />
        <el-table-column prop="expense" :label="t('额外成本')" />
        <el-table-column :label="t('利润')"><template #default="{row}"><strong :class="{loss:Number(row.profit)<0}">{{ row.profit }}</strong></template></el-table-column>
      </el-table>
    </el-dialog>
    <el-dialog v-model="actualOpen" :title="t('逐项核对 · ')+current?.posting" width="min(770px,95vw)">
      <p class="hint">{{ t('请按实际账单填写各货号的人民币总额，退款可填负净额。保存后替代分摊估算，包裹总利润不变。') }}</p>
      <el-table :data="actuals" max-height="390">
        <el-table-column :label="t('货号 / 件数')" min-width="154"><template #default="{row}">{{ t('{code} · {value2} 件', { code: row.code, value2: row.quantity ?? '—' }) }}</template></el-table-column>
        <el-table-column :label="t('实际净额 (¥)')" min-width="158"><template #default="{row}">
          <el-input-number v-model="row.received" :controls="false" :precision="2" style="width:134px" />
        </template></el-table-column>
        <el-table-column :label="t('实际成本 (¥)')" min-width="158"><template #default="{row}">
          <el-input-number v-model="row.expense" :controls="false" :min="0" :precision="2" style="width:134px" />
        </template></el-table-column>
        <el-table-column :label="t('利润 (¥)')" min-width="95"><template #default="{row}">
          {{ row.received!=null && row.expense!=null ? ((cents(row.received)-cents(row.expense))/100).toFixed(2) : '—' }}
        </template></el-table-column>
      </el-table>
      <p>{{ t('包裹净额 ¥{received}，待分配 ¥{value2}　包裹成本 ¥{expense}，待分配 ¥{value4}', { received: current?.received, value2: remainder('received'), expense: current?.expense, value4: remainder('expense') }) }}</p>
      <template #footer>
        <el-button @click="actualOpen=false">{{ t('取消') }}</el-button>
        <el-button type="primary" :loading="saving" :disabled="!balanced" @click="saveActuals">{{ t('保存实际金额') }}</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="unitsOpen" :title="t('成本档案 · ')+current?.alias" width="min(740px,95vw)">
      <p class="hint">{{ t('按店铺与货号保存每件人民币成本。同货号的新核对自动带入，已核对的包裹保留原成本。平台已扣费用请勿重复记录，无额外费用填 0。') }}</p>
      <el-table :data="units" max-height="370">
        <el-table-column :label="t('货号 / 商品')" min-width="160"><template #default="{row}">{{ row.code }}<div class="hint">{{ row.name }}</div></template></el-table-column>
        <el-table-column v-for="(name,key) in unitLabels" :key="key" :label="t(name)" min-width="172"><template #default="{row}">
          <el-input-number :disabled="!row.key" v-model="row[key]" :controls="false" :min="0" :precision="2" style="width:140px" />
        </template></el-table-column>
      </el-table>
      <template #footer><el-button @click="unitsOpen=false">{{ t('取消') }}</el-button><el-button type="primary" :loading="saving" @click="saveUnits">{{ t('保存单价') }}</el-button></template>
    </el-dialog>
    <el-dialog v-model="syncDialog" :title="finance ? t('同步结算流水') : t('同步订单')" width="min(475px,95vw)">
      <el-form label-position="top">
        <el-form-item :label="t('目标店铺')">
          <span v-if="app.activeStore">{{ app.activeStore.alias }}</span>
          <el-select v-else v-model="syncStoreId" :placeholder="t('请选择目标店铺')" style="width:100%">
            <el-option v-for="s in app.stores" :key="s.id" :value="String(s.id)" :label="s.alias + ' (' + (s.currency || 'CNY') + ')'" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('同步区间（UTC，最多 31 天）')"><el-date-picker v-model="period" type="daterange" value-format="YYYY-MM-DD" :clearable="false" /></el-form-item>
        <el-form-item v-if="finance" :label="t('请按账单确认流水原币，未标币种的流水将采用此值')">
          <el-select v-model="currency"><el-option v-for="code in ['RUB','CNY','USD','EUR','KZT','BYN']" :key="code" :value="code" /></el-select>
        </el-form-item>
        <el-radio-group v-else v-model="scheme"><el-radio value="FBS">FBS / rFBS</el-radio><el-radio value="FBO">FBO</el-radio></el-radio-group>
      </el-form>
      <template #footer><el-button @click="syncDialog=false">{{ t('取消') }}</el-button><el-button type="primary" :disabled="!(app.activeStorePk || syncStoreId) || (finance && !currency)" @click="sync">{{ t('开始同步') }}</el-button></template>
    </el-dialog>
    <el-dialog v-model="editing" width="min(490px,95vw)" :title="(finance?t('核对包裹成本 · '):t('订单备注 · '))+current?.posting">
      <el-form v-if="finance" label-width="170px">
        <p>{{ t('平台净额 {net} {currency}。仅填写未包含在平台流水中的实际支出，避免重复扣费。无支出填 0。', { net: current?.net, currency: current?.currency }) }}</p>
        <el-alert v-if="current?.costs.actual" type="warning" :closable="false" :title="t('重新保存包裹成本将清除逐项核对结果，请按新总额重新核对各货号。')" />
        <p class="hint" v-if="current?.suggested">{{ t('按档案和件数合计，采购 ¥{purchase}，物流 ¥{freight}。', { purchase: current.suggested.purchase, freight: current.suggested.freight }) }}
          <el-button link type="primary" @click="applyUnits">{{ t('使用当前档案') }}</el-button>
        </p>
        <p v-else class="hint">{{ t('单价或数量不完整，请手填总成本，或先完善成本档案。') }}</p>
        <el-form-item :label="'1 '+current?.currency+t(' 折合人民币')"><el-input-number v-model="costs.rate" :min="0.000001" :precision="6" :disabled="current?.currency==='CNY'" /></el-form-item>
        <el-form-item v-for="(label,key) in costLabels" :key="key" :label="t(label)+' (CNY)'"><el-input-number v-model="costs[key]" :min="0" :precision="2" /></el-form-item>
        <el-checkbox v-model="checked">{{ t('我已核对该包裹的流水完整性、币种及成本') }}</el-checkbox>
      </el-form>
      <el-input v-else v-model="note" type="textarea" :rows="4" maxlength="500" show-word-limit />
      <template #footer><el-button @click="editing=false">{{ t('取消') }}</el-button><el-button type="primary" :loading="saving" :disabled="finance && !checked" @click="save">{{ t('确认保存') }}</el-button></template>
    </el-dialog>
  </section>
</template>
<script setup lang="ts">
import { t } from '@/i18n'
import { computed, ref, watch, onActivated, onDeactivated } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { downloadSheet } from '@/api/merchant'
import FulfillmentPanel from '@/components/FulfillmentPanel.vue'
import { useRoute, useRouter } from 'vue-router'
import { apiRequest } from '@/api/client'
import { useSessionStore } from '@/stores/session'
import { useAppStore } from '@/stores/app'
import { displayTime } from '@/composables/workbenchTime'
import OrderAutoSync from '@/components/OrderAutoSync.vue'
const props=defineProps<{finance?:boolean}>()
const base=props.finance ? '/api/finance' : '/api/orders'
const route=useRoute(), router=useRouter()
const unitLabels={purchase:'采购单价 (¥)',freight:'物流单价 (¥)'}
const units=ref<any[]>([]), unitsOpen=ref(false), reportOpen=ref(false), report=ref<any>({}), reportBusy=ref(false)
const actionable=ref(false), settledOn=ref('')
function clearFocus(){ router.replace({path:route.path}) }
const app=useAppStore(), session=useSessionStore()
const labels: Record<string,string>={awaiting_approve:'待确认',awaiting_verification:'待核实',awaiting_packaging:'待打包',awaiting_deliver:'待发货',delivering:'运输中',driver_pickup:'待揽收',delivered:'已送达',cancelled:'已取消',arbitration:'仲裁中'}
const costLabels={purchase:'采购',freight:'物流',ads:'广告',other:'其他'}
const data=ref<any>({}), page=ref(1), keyword=ref(''), status=ref(''), range=ref<string[]>()
const loading=ref(false), syncing=ref(false), saving=ref(false), error=ref('')
const syncDialog=ref(false), editing=ref(false), checked=ref(false)
const utcDay=(before:number)=>new Date(Date.now()-before*86400000).toISOString().slice(0,10)
const period=ref([utcDay(6),utcDay(0)]), scheme=ref('FBS'), currency=ref(''), syncStoreId=ref('')
const current=ref<any>(), costs=ref<Record<string,number>>({}), note=ref('')
const actualOpen=ref(false), actuals=ref<any[]>([])
const cents=(n:number)=>Math.round(n*100)
function remainder(key:'received'|'expense') {
  const filled=actuals.value.reduce((sum,p)=>sum+cents(p[key]??0),0)
  return ((cents(Number(current.value?.[key]))-filled)/100).toFixed(2)
}
const balanced=computed(()=>actuals.value.every(p=>p.received!=null && p.expense!=null)
  && remainder('received')==='0.00' && remainder('expense')==='0.00')
function openActuals(row:any) {
  current.value=row
  actuals.value=row.lines.map((line:any)=>{
    const entry=row.costs.actual?.[line.key]
    return {...line,received:entry?Number(entry.received):undefined,expense:entry?Number(entry.expense):undefined}
  })
  actualOpen.value=true
}
async function saveActuals() {
  const row=current.value
  const actual=Object.fromEntries(actuals.value.map(p=>[p.key,{received:p.received,expense:p.expense}]))
  saving.value=true
  const res=await apiRequest('/api/orders/'+row.id+'/actuals',{method:'PUT',body:JSON.stringify({actual,previous:row.costs})})
  saving.value=false
  if (res.code!==200) return ElMessage.error(res.msg)
  actualOpen.value=false; ElMessage.success(res.msg); load()
}
const canSync=computed(()=>session.can(props.finance ? 'finance.write' : 'orders.sync'))
const metrics=computed(()=>({'已核对利润 (CNY)':data.value.profit ?? '—','已核对包裹':data.value.confirmed ?? '—','待核对':(data.value.total||0)-(data.value.confirmed||0),'亏损包裹':data.value.loss ?? '—'}))
const overdue=(row:any)=>['awaiting_packaging','awaiting_deliver'].includes(row.status) && Date.parse(row.deadline)<Date.now()
const selected=ref<any[]>([]),exceptionsPage=ref(1)
function selectable(row:any){
  return props.finance?!!row.suggested && !!row.currency && !Object.keys(row.costs||{}).length:row.scheme==='FBS'
}
async function reconcile(){
  const rows=[...selected.value]
  const {currency,store_id:storeId}=rows[0]
  if(rows.some(r=>r.currency!==currency || r.store_id!==storeId))return ElMessage.warning(t('请选择同店同币种包裹'))
  const prompt=await ElMessageBox.prompt(t('确认流水齐全、采用档案成本且额外广告及其他费用均为零。请输入每单位原币折合人民币金额。'),
    t('批量核对')+' · '+rows.length+' · '+currency,{inputValue:currency==='CNY'?'1':'',inputPattern:/^\d+(\.\d{1,6})?$/}).catch(()=>null)
  if(!prompt)return
  const res=await apiRequest('/api/finance/reconcile',{method:'POST',body:JSON.stringify({storeId,currency,rows,confirmed:true,rate:prompt.value})})
  if(res.code!==200)return ElMessage.error(res.msg)
  ElMessage.success(res.msg);load()
}
async function matchLedger(row:any){
  const confirm=await ElMessageBox.prompt(t('请输入同店完整包裹号。关联后需重新核对利润。'),row.alias+' · '+row.operation+' · '+row.amount+' '+row.currency).catch(()=>null)
  if(!confirm)return
  const res=await apiRequest('/api/finance/assign',{method:'POST',body:JSON.stringify({...row,target:confirm.value})})
  if(res.code!==200)return ElMessage.error(res.msg)
  ElMessage.success(res.msg);load()
}
let active=false, version=0
function params() {
  return new URLSearchParams({exceptionsPage:String(exceptionsPage.value),storeId:app.activeStorePk||'',page:String(page.value),keyword:keyword.value,status:status.value,dateFrom:range.value?.[0]||'',dateTo:range.value?.[1]||'',actionable:actionable.value?'1':'',settledOn:settledOn.value})
}
async function load() {
  if (!active || app.activeStorePk===null) return
  const id=++version
  loading.value=true
  const result=await apiRequest(base+'?'+params())
  if (id!==version) return
  loading.value=false
  error.value=result.code===200?'':result.msg
  data.value=result.code===200?result.data:{}
}
function search() { page.value=1; exceptionsPage.value=1; load() }
async function showReport() {
  if (app.activeStorePk===null) return
  const id=version
  report.value={}; reportOpen.value=true; reportBusy.value=true
  const res=await apiRequest(base+'?'+params()+'&report=sku',{timeout:90000})
  reportBusy.value=false
  if (id!==version || !reportOpen.value) return
  if (res.code!==200) return ElMessage.error(res.msg)
  report.value=res.data
}
function openUnits(row:any) {
  current.value=row
  units.value=row.lines.map((p:any)=>{
    const unit=row.profiles[p.key]
    return {...p,purchase:unit?Number(unit.purchase):undefined,freight:unit?Number(unit.freight):undefined}
  })
  unitsOpen.value=true
}
async function saveUnits() {
  const row=current.value
  const entries=units.value.filter(p=>p.key && (p.purchase!=null || p.freight!=null))
  if (!entries.length || entries.some(p=>p.purchase==null || p.freight==null)) return ElMessage.warning(t('请填写完整单价，无支出填 0'))
  const values=Object.fromEntries(entries.map(p=>[p.key,{purchase:p.purchase,freight:p.freight}]))
  saving.value=true
  const res=await apiRequest('/api/finance/sku-costs',{method:'PUT',body:JSON.stringify({storeId:row.store_id,orderId:row.id,units:values,profiles:row.profiles})})
  saving.value=false
  if (res.code!==200) return ElMessage.error(res.msg)
  unitsOpen.value=false; ElMessage.success(res.msg); load()
}
function applyUnits() {
  costs.value.purchase=Number(current.value.suggested.purchase)
  costs.value.freight=Number(current.value.suggested.freight)
  checked.value=false
}
function openSync() {
  if (!app.activeStorePk && !app.stores.length) return ElMessage.warning(t('请先在顶部选择一家店铺'))
  syncStoreId.value = app.activeStorePk || String(app.stores[0]?.id || '')
  currency.value=''
  syncDialog.value=true
}
async function sync() {
  const selection=app.activeStorePk
  const shop=selection || syncStoreId.value
  if (!shop) return
  syncing.value=true
  syncDialog.value=false
  const res=await apiRequest(base+'/batches',{method:'POST',body:JSON.stringify({requestKey:crypto.randomUUID(),storeId:shop,dateFrom:period.value[0],dateTo:period.value[1],scheme:scheme.value,currency:currency.value})})
  syncing.value=false
  if (!active || selection!==app.activeStorePk) return
  if (res.code!==200) return ElMessage.error(res.msg)
  ElMessage.success(res.msg)
  router.push('/tasks')
}
function edit(row:any) {
  current.value=row
  note.value=row.note
  const prior=row.costs || {}
  costs.value=Object.fromEntries(['purchase','freight','ads','other','rate'].map(k=>[k,prior[k]!=null?Number(prior[k]):undefined]))
  if (row.currency==='CNY') costs.value.rate=1
  if (row.suggested && prior.purchase==null) applyUnits()
  checked.value=false
  editing.value=true
}
async function save() {
  const row=current.value
  const body=props.finance ? {...costs.value,products:row.products,profiles:row.profiles,previous:row.costs,orderStatus:row.status,ledger:row.ledger.map((t:any)=>[t.operation,t.currency,t.amount]).sort((a:string[],b:string[])=>a[0]<b[0]?-1:1)} : {note:note.value}
  saving.value=true
  const res=await apiRequest('/api/orders/'+row.id+(props.finance?'/cost':'/note'),{method:'PUT',body:JSON.stringify(body)})
  saving.value=false
  if (res.code!==200) return ElMessage.error(res.msg)
  editing.value=false
  load()
}
function close() { version++; editing.value=false; syncDialog.value=false; unitsOpen.value=false; reportOpen.value=false; actualOpen.value=false; data.value={} }
function fromRoute() {
  if (!active || route.path!==base.slice(4)) return
  actionable.value=!props.finance && route.query.actionable==='1'
  settledOn.value=props.finance ? String(route.query.settledOn||'') : ''
  keyword.value=String(route.query.keyword||'')
  status.value=''; range.value=undefined
  search()
}
watch(()=>app.activeStorePk,()=>{ close(); search() })
watch(()=>route.fullPath,fromRoute)
onActivated(()=>{active=true;fromRoute()})
onDeactivated(()=>{active=false;close()})
</script>
<style scoped>
.ws-title { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.kpis { display:grid; grid-template-columns:repeat(auto-fit, minmax(160px, 1fr)); gap:12px; }
.kpi-card { padding:14px 16px; }
.kpi-card small { font-size:12px; font-weight:500; color:var(--erp-text-muted); }
.kpi-card strong { display:block; font-size:23px; font-weight:600; margin-top:6px; font-variant-numeric:tabular-nums; letter-spacing:-.025em; }
.ws-card { padding:0; overflow:hidden; }
.ws-toolbar { padding:12px 16px; }
.ws-hint { margin:0; padding:9px 16px; color:var(--erp-text-muted); font-size:12px; line-height:1.6; border-bottom:1px solid var(--erp-border-light); background:var(--erp-surface-subtle); }
.hint,small { color:var(--erp-text-muted); font-size:12px; line-height:1.65; }
.collapse-box { margin:10px 16px; border:1px solid var(--erp-border); border-radius:9px; background:var(--erp-surface-subtle); overflow:hidden; }
.collapse-box summary {
  list-style:none; cursor:pointer; display:flex; align-items:center; gap:8px; padding:9px 14px;
  font-size:12.5px; font-weight:600; color:var(--erp-text); user-select:none;
}
.collapse-box summary::-webkit-details-marker { display:none; }
.collapse-box summary::before { content:'▸'; color:var(--erp-text-muted); transition:transform .14s; font-size:11px; }
.collapse-box[open] summary::before { transform:rotate(90deg); }
.collapse-box[open] summary { border-bottom:1px solid var(--erp-border-light); }
.collapse-body { padding:10px 14px 14px; background:var(--erp-surface); }
.expand-panel { padding:12px 22px; background:var(--erp-surface-subtle); display:flex; flex-direction:column; gap:10px; }
.expand-head { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px; }
.expand-meta { font-size:12px; color:var(--erp-text-secondary); padding:7px 11px; border-radius:7px; background:var(--erp-surface); border:1px solid var(--erp-border-light); }
.expand-list { display:flex; flex-direction:column; border:1px solid var(--erp-border-light); border-radius:8px; background:var(--erp-surface); overflow:hidden; }
.expand-row { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px 14px; padding:8px 12px; font-size:12.5px; }
.expand-row + .expand-row { border-top:1px solid var(--erp-border-light); }
.expand-list.is-ledger .expand-row { display:grid; grid-template-columns:145px minmax(0,1fr) auto auto; align-items:center; }
.muted { color:var(--erp-text-muted); }
.loss { color:var(--erp-red); }
.gain { color:var(--erp-green); }
@media (max-width: 720px) {
  .expand-panel { padding:10px 12px; }
  .expand-list.is-ledger .expand-row { grid-template-columns:1fr; gap:3px; }
}
</style>
