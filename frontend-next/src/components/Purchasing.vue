<template>
  <div class="merchant-tools">
    <el-button type="primary" :disabled="!data.suppliers.length" @click="open('order')">{{ t('新建采购单') }}</el-button>
    <el-button @click="open('supplier')">{{ t('维护供应商') }}</el-button>
    <small>{{ t('到货只记入本机，更新线上库存需另行确认。') }}</small>
  </div>
  <el-table :data="data.orders" max-height="400">
    <el-table-column prop="id" label="#" width="70"/>
    <el-table-column prop="name" :label="t('供应商')" min-width="120"/>
    <el-table-column prop="offer" :label="t('货号')" min-width="120"/>
    <el-table-column :label="t('采购单价 (¥)')" min-width="140"><template #default="{row}">{{ row.prior!=null?row.prior+' → ':'' }}{{ row.purchase }}</template></el-table-column>
    <el-table-column prop="freight" :label="t('物流单价 (¥)')" min-width="100"/>
    <el-table-column :label="t('已到 / 采购')" min-width="100"><template #default="{row}">{{ row.received }} / {{ row.quantity }}</template></el-table-column>
    <el-table-column width="100"><template #default="{row}"><el-button type="primary" link :disabled="row.received===row.quantity" @click="open('receipt',row)">{{ t('登记到货') }}</el-button></template></el-table-column>
  </el-table>
  <div class="merchant-grid">
    <div><h3>{{ t('到货记录') }}</h3><el-table :data="data.receipts" max-height="300">
      <el-table-column prop="po" label="#" width="65"/><el-table-column prop="offer" :label="t('货号')"/>
      <el-table-column prop="quantity" :label="t('件数')"/><el-table-column prop="received_at" label="UTC" min-width="155"/>
    </el-table></div>
    <div><h3>{{ t('供应商') }}</h3><el-table :data="data.suppliers" max-height="300">
      <el-table-column prop="name" :label="t('名称')"/><el-table-column prop="contact" :label="t('联系方式')"/>
      <el-table-column width="78"><template #default="{row}"><el-button link @click="open('supplier',row)">{{ t('编辑') }}</el-button></template></el-table-column>
    </el-table></div>
  </div>
  <el-dialog v-model="show" :title="t(titles[action])" width="min(460px,95vw)">
    <el-form label-position="top">
      <template v-if="action==='supplier'">
        <el-form-item :label="t('名称')"><el-input v-model="form.name" :disabled="!!form.id"/></el-form-item>
        <el-form-item :label="t('联系方式')"><el-input v-model="form.contact"/></el-form-item>
      </template>
      <template v-else>
        <template v-if="action==='order'">
          <el-form-item :label="t('供应商')"><el-select v-model="form.supplier"><el-option v-for="s in data.suppliers" :key="s.id" :value="s.id" :label="s.name"/></el-select></el-form-item>
          <el-form-item :label="t('货号')"><el-input v-model="form.offer"/></el-form-item>
          <el-form-item :label="t('采购单价 (¥)')"><el-input-number v-model="form.purchase" :precision="2" :min="0"/></el-form-item>
          <el-form-item :label="t('物流单价 (¥)')"><el-input-number v-model="form.freight" :precision="2" :min="0"/></el-form-item>
        </template>
        <p v-else>#{{ form.id }} · {{ form.offer }} · ¥{{ form.purchase }} + ¥{{ form.freight }}</p>
        <el-form-item :label="t('件数')"><el-input-number v-model="form.quantity" :precision="0" :min="1"/></el-form-item>
        <el-checkbox v-if="action==='receipt'" v-model="form.updateCost">{{ t('同时更新 SKU 成本档案') }}</el-checkbox>
      </template>
    </el-form>
    <template #footer><el-button type="primary" :loading="busy" @click="save">{{ t('保存') }}</el-button></template>
  </el-dialog>
</template>
<script setup lang="ts">
import {ref} from 'vue'
import {t} from '@/i18n'
import {submit} from '@/api/merchant'
const props=defineProps<{data:any; shop:string}>(),emit=defineEmits(['saved'])
const titles:Record<string,string>={supplier:'维护供应商',order:'新建采购单',receipt:'登记到货'}
const action=ref(''),form=ref<any>({}),show=ref(false),busy=ref(false)
function open(type:string,row:any={}){
  action.value=type
  form.value={...row,expected:row.received,quantity:row.quantity?row.quantity-row.received:1}
  show.value=true
}
async function save(){
  busy.value=true
  const ok=await submit('purchase',{...form.value,action:action.value,storeId:props.shop})
  busy.value=false
  if(ok){show.value=false;emit('saved')}
}
</script>
