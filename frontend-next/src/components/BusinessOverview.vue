<template>
  <div class="business">
    <article v-if="today" class="profit">
      <header>
        <strong>{{ t('今日已核对利润') }}</strong>
        <button @click="finance(today.day)">{{ t('核对流水') }} <el-icon><ArrowRight /></el-icon></button>
      </header>
      <b class="amount" :class="{negative:Number(today.profit)<0}">{{ amount(today.profit) }}</b>
      <div class="caption">{{ t('已核对 {confirmed} 个包裹 · {pending} 个待核对', { confirmed: today.confirmed, pending: today.pending }) }}</div>
      <div class="chart-head">
        <span>{{ t('近 7 日利润') }}</span>
        <span>{{ focus ? focus.day.slice(5)+'　'+amount(focus.profit) : t('人民币') }}</span>
      </div>
      <div class="series" @mouseleave="focus=undefined">
        <button v-for="day in data.earnings" :key="day.day" :aria-label="day.day+t(' 已核对利润 ')+amount(day.profit)"
          @mouseenter="focus=day" @focus="focus=day" @blur="focus=undefined" @click="finance(day.day)">
          <span class="plot">
            <i v-if="day.profit!=null" :style="bar(day.profit)" :class="{loss:Number(day.profit)<0}" />
            <em v-else>·</em>
          </span>
          <small>{{ day===today ? t('今日') : day.day.slice(5).replace('-', '/') }}</small>
        </button>
      </div>
      <footer>{{ t('按末笔入账日（北京）归集，退款后需复核') }}</footer>
    </article>
    <article v-if="data.orders">
      <header>
        <strong>{{ t('待处理订单') }}</strong>
        <button @click="router.push('/orders?actionable=1')">{{ t('查看全部') }} <el-icon><ArrowRight /></el-icon></button>
      </header>
      <div class="stat"><b>{{ data.orders.total }}</b> {{ t('个包裹') }} <span :class="{alert:data.orders.overdue}">{{ t('{overdue} 个已逾期', { overdue: data.orders.overdue }) }}</span></div>
      <button class="line" v-for="item in data.orders.list" :key="item.alias+item.posting"
        @click="router.push({path:'/orders', query:{keyword:item.posting}})">
        <span><strong>{{ item.posting }}</strong><small>{{ item.alias }} · {{ t(labels[item.status]) }}</small></span>
        <span :class="{alert:item.overdue}">{{ item.deadline ? displayTime(item.deadline) : t('未设期限') }}</span>
      </button>
      <div v-if="!data.orders.total" class="quiet">{{ t('暂无待处理包裹') }}<button @click="router.push('/orders')">{{ t('查看订单同步') }}</button></div>
      <footer>{{ t('FBS / rFBS · 按发货期限排序') }}</footer>
    </article>
    <article v-if="data.stock">
      <header>
        <strong>{{ t('待补货商品') }}</strong>
        <button @click="router.push('/online-products?status=low_stock')">{{ t('查看全部') }} <el-icon><ArrowRight /></el-icon></button>
      </header>
      <div class="stat"><b>{{ data.stock.total }}</b> {{ t('个商品') }} <span :class="{alert:data.stock.empty}">{{ t('{empty} 个缺货', { empty: data.stock.empty }) }}</span></div>
      <button class="line" v-for="item in data.stock.list" :key="item.id" :title="item.title+t(' · 同步于 ')+displayTime(item.synced)"
        @click="router.push({path:'/online-products',query:{keyword:item.code || item.title,status:'low_stock'}})">
        <span><strong>{{ item.title || item.code }}</strong><small>{{ item.alias }} · {{ item.code }}</small></span>
        <span :class="{alert:!item.stock}">{{ item.stock ? t('余 ')+item.stock+t(' 件') : t('缺货') }}</span>
      </button>
      <div v-if="!data.stock.total" class="quiet">{{ t('未发现低库存商品') }}<button @click="router.push('/online-products')">{{ t('查看在线商品') }}</button></div>
      <footer>{{ t('在售及待售 · 本地总库存 ≤ 5 件') }}</footer>
    </article>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight } from '@element-plus/icons-vue'
import { displayTime } from '@/composables/workbenchTime'
type Day = { day:string; confirmed:number; pending:number; profit:string|null }
type Order = { posting:string; alias:string; status:string; overdue:number; deadline:string }
type Stock = { id:number; title:string; code:string; stock:number; alias:string; synced:string }
export type Business = { earnings?:Day[]; orders?:{total:number;overdue:number;list:Order[]}; stock?:{total:number;empty:number;list:Stock[]} }
const props = defineProps<{data:Business}>()
const router = useRouter()
const today = computed(()=>props.data.earnings?.[6])
const focus = ref<Day>()
const labels:Record<string,string> = {awaiting_approve:'待确认', awaiting_verification:'待核实', awaiting_packaging:'待打包', awaiting_deliver:'待发货', arbitration:'仲裁中'}
const finance = (day:string)=>router.push({path:'/finance',query:{settledOn:day}})
const cash = new Intl.NumberFormat('zh-CN',{style:'currency',currency:'CNY'})
const amount = (value:string|null)=>value==null?'—':cash.format(Number(value))
const scale = computed(()=>{
  const values = (props.data.earnings || []).map(d=>Number(d.profit))
  const top = Math.max(...values,0), bottom = -Math.min(...values,0)
  return {zero:bottom/(top+bottom||1)*100, span:top+bottom||1}
})
const baseline = computed(()=>scale.value.zero+'%')
function bar(value:string) {
  const size=Number(value)/scale.value.span*100
  return {bottom:Math.max(0,scale.value.zero+Math.min(0,size))+'%',height:Math.abs(size)+'%'}
}
</script>

<style scoped>
.business{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:16px;margin-bottom:18px;font-variant-numeric:tabular-nums}
article{display:flex;flex-direction:column;min-width:0;padding:19px 20px 14px;border-radius:13px;background:var(--erp-surface);border:1px solid var(--erp-border)}
header,.stat,.line,.chart-head{display:flex;align-items:center;justify-content:space-between;gap:8px}
header strong{font-size:15px}
button{background:transparent;border:0;color:var(--erp-blue);font:inherit;font-size:12px;display:flex;align-items:center;gap:4px;cursor:pointer;padding:0}
button:hover{text-decoration:underline}
.stat{justify-content:flex-start;font-size:12px;color:var(--erp-text-muted);margin:9px 0}
.stat b,.amount{font:650 32px/1.25 'Segoe UI',sans-serif;letter-spacing:-.025em;color:var(--erp-text)}
.stat span{margin-left:auto}
.line{padding:7px 0;width:100%;color:var(--erp-text-secondary);text-align:left;border-top:1px solid var(--erp-border-light)}
.line:hover{color:var(--erp-blue);text-decoration:none}
.line span:first-child{min-width:0}
.line span:last-child{white-space:nowrap}
.line strong,.line small{font-size:13px;font-weight:520;display:block;text-overflow:ellipsis;white-space:nowrap;overflow:hidden}
.line small,footer{color:var(--erp-text-muted);font-size:11.5px;font-weight:400;margin-top:3px}
.alert{color:var(--erp-red)}
footer{margin-top:auto;padding-top:12px}
.quiet{flex:1;display:grid;place-content:center;justify-items:center;gap:10px;min-height:100px;color:var(--erp-text-muted);font-size:13px}
.profit{background:linear-gradient(145deg,#163955,#11283d);border-color:transparent;color:#fff}
.profit button,.profit footer,.caption,.chart-head{color:#bcd1df;font-size:12px}
.amount{display:block;color:white;margin:14px 0 3px;overflow-wrap:anywhere;font-size:clamp(26px,2.4vw,36px)}
.negative{color:#ffb3a6}
.chart-head{margin-top:22px}
.series{display:flex;flex:1;min-height:90px;margin:16px 0 4px}
.series button{flex:1;flex-direction:column;gap:10px;min-width:0;justify-content:flex-end}
.series button:hover,.series button:focus-visible{color:white;text-decoration:none;background:#ffffff0e}
.plot{position:relative;flex:1;width:100%}
.plot::after{content:'';position:absolute;left:0;right:0;bottom:v-bind(baseline);height:1px;background:#ffffff30}
.plot i,.plot em{position:absolute;bottom:v-bind(baseline);left:50%;transform:translateX(-50%);background:#64d7bd;width:42%;max-width:24px;min-height:2px;border-radius:3px}
.plot i.loss{background:#ffab93}
.plot em{background:transparent;line-height:5px;font-size:20px}
.series small{font-size:11px}
</style>
