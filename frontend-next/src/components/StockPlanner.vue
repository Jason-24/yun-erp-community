<template>
  <div class="merchant-tools">
    <el-input v-model="search" :placeholder="t('货号')" clearable/>
    <el-radio-group v-model="filter">
      <el-radio-button value="all">{{ t('全部') }}</el-radio-button>
      <el-radio-button value="low">{{ t('待补货') }}</el-radio-button>
      <el-radio-button value="slow">{{ t('30 天无销量') }}</el-radio-button>
      <el-radio-button value="risk">{{ t('价格或运费异常') }}</el-radio-button>
    </el-radio-group>
    <el-button @click="$router.push('/online-products')">{{ t('在线商品') }}</el-button>
  </div>
  <p class="merchant-help">{{ t('取近 7 天和 30 天日均销量的较高值。建议量为目标天数需求加安全库存减现存量，未计在途。请先同步完整订单。') }}</p>
  <el-table :data="filtered.slice((page-1)*50,page*50)" stripe>
    <el-table-column prop="offer" :label="t('货号')" min-width="155">
      <template #default="{row}"><strong>{{ row.offer }}</strong><div class="merchant-help">{{ row.title }}</div></template>
    </el-table-column>
    <el-table-column :label="t('日均销量')+' 7 / 30'" min-width="120"><template #default="{row}">{{ row.avg7 }} / {{ row.avg30 }}</template></el-table-column>
    <el-table-column prop="stock" :label="t('库存')" sortable width="88"/>
    <el-table-column prop="cover" :label="t('可售天数')" min-width="94"><template #default="{row}">{{ row.cover ?? '—' }}</template></el-table-column>
    <el-table-column prop="replenish" :label="t('建议补货')" min-width="100">
      <template #default="{row}"><el-tag :type="row.low?'danger':'info'">{{ row.replenish }}</el-tag></template>
    </el-table-column>
    <el-table-column :label="t('售价 / 最低价')" min-width="145">
      <template #default="{row}"><span :style="{color:row.below||row.loss?'var(--el-color-danger)':''}">{{ row.price }} / {{ row.minimum ?? '—' }}</span>
        <div>{{ row.error }}</div>
        <el-tag v-if="row.loss" type="danger">{{ t('低于保本价') }} {{ row.breakeven }}</el-tag>
        <div v-if="row.previous_freight!=null">{{ t('运费') }} ¥{{ row.previous_freight }} → {{ row.freight }}</div>
      </template>
    </el-table-column>
    <el-table-column width="112" fixed="right">
      <template #default="{row}"><el-button type="primary" link :disabled="!row.offer" @click="open(row)">{{ t('设置规则') }}</el-button></template>
    </el-table-column>
  </el-table>
  <el-pagination v-model:current-page="page" :page-size="50" :total="filtered.length" layout="total,prev,pager,next"/>
  <el-dialog v-model="show" :title="form.offer" width="min(500px,94vw)">
    <el-form label-width="45%">
      <el-form-item v-for="(label,k) in labels" :key="k" :label="t(label)">
        <el-input-number v-model="form[k]" :min="k==='days'?1:0" :precision="['days','threshold'].includes(k)?0:2" :controls="false"/>
      </el-form-item>
      <el-form-item :label="t('关联编码')"><el-input v-model="form.link" maxlength="120"/></el-form-item>
      <el-checkbox v-if="form.previous_freight!=null" v-model="form.ack">{{ t('已核对运费变化') }}</el-checkbox>
    </el-form>
    <p class="merchant-help">{{ t('最低价按采购和运费之和除以（1 − 费率 − 利润率）计算。清空利润率停用保护。相同关联编码用于跨店比较。') }}</p>
    <template #footer><el-button type="primary" :loading="busy" @click="save">{{ t('保存') }}</el-button></template>
  </el-dialog>
</template>
<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {submit} from '@/api/merchant'
import {t} from '@/i18n'
const props=defineProps<{items:any[];shop:string}>()
const emit=defineEmits(['saved'])
const labels={threshold:'预警库存',days:'目标天数',purchase:'采购单价 (¥)',freight:'物流单价 (¥)',fee:'综合费率 (%)',margin:'最低利润率 (%)'}
const filter=ref('all'),search=ref(''),page=ref(1),form=ref<any>({}),show=ref(false),busy=ref(false)
const filtered=computed(()=>props.items.filter(r=>String(r.offer).toLowerCase().includes(search.value.toLowerCase()) &&
  (filter.value==='low'?r.low:filter.value==='slow'?r.units===0:filter.value==='risk'?r.loss||r.below||r.previous_freight!=null:true)))
watch([filter,search],()=>{page.value=1})
function open(row:any){
  form.value={...row}
  for(const k of Object.keys(labels))form.value[k]=row[k]!=null?Number(row[k]):undefined
  show.value=true
}
async function save(){
  busy.value=true
  const res=await submit('stock',{...form.value,storeId:props.shop})
  busy.value=false
  if(res){show.value=false;emit('saved')}
}
</script>
