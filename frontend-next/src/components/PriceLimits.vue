<template>
  <el-button @click="open">{{ t('调价保护') }}</el-button>
  <el-dialog v-model="visible" :title="t('调价保护 · ')+app.activeStore?.alias" width="min(495px,94vw)">
    <el-form v-loading="loading" label-position="top" :disabled="!session.canManage || loading">
      <el-alert v-if="error" :title="error" :closable="false" type="error" />
      <el-alert v-if="changed" :title="t('原规则币种为 ')+changed+t('，请按当前币种重新填写。')" :closable="false" type="warning" />
      <p>{{ t('本店的单笔、批量调价和商品发布共用以下规则。') }}</p>
      <el-form-item :label="t('最低售价（{currency}）', { currency: app.activeStore?.currency })">
        <el-input-number v-model="minimum" :min="0.01" :precision="2" :controls="false" :placeholder="t('不限制')" />
        <el-button link @click="minimum=undefined">{{ t('清空') }}</el-button>
      </el-form-item>
      <el-form-item :label="t('单次最大降幅（%）')">
        <el-input-number v-model="drop" :min="0" :max="99.99" :precision="2" :controls="false" :placeholder="t('不限制')" />
        <el-button link @click="drop=undefined">{{ t('清空') }}</el-button>
      </el-form-item>
      <p class="hint">{{ t('按平台当前售价计算降幅，填 0 禁止降价。首次发布的新货号只检查最低售价。留空表示不设置该项。修改后的规则也适用于队列中的待执行商品。') }}</p>
    </el-form>
    <template #footer>
      <el-button @click="visible=false">{{ t('关闭') }}</el-button>
      <el-button v-if="session.canManage" type="primary" :disabled="loading || !loaded" @click="save">{{ t('保存保护规则') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { ref, watch, onDeactivated } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'
import { apiRequest } from '@/api/client'
const app=useAppStore(), session=useSessionStore()
const endpoint='/api/online-products/price-limits'
const visible=ref(false), loading=ref(false), loaded=ref(false), changed=ref(''), error=ref('')
const minimum=ref<number>(), drop=ref<number>()
let version=0
function close(){visible.value=false;version++}
watch(()=>app.activeStorePk,close)
onDeactivated(close)
async function open(){
  const shop=app.activeStorePk
  if(!shop) return ElMessage.warning(t('请先在顶部选择一家店铺'))
  const id=++version
  loading.value=true;visible.value=true;loaded.value=false;error.value='';changed.value=''
  minimum.value=undefined;drop.value=undefined
  const res=await apiRequest(endpoint+'?storeId='+shop)
  if(id!==version) return
  loading.value=false
  if(res.code!==200) {error.value=res.msg;return}
  loaded.value=true
  if (!res.data) return
  if (res.data.currency!==app.activeStore?.currency) {changed.value=res.data.currency;return}
  if (res.data.minimum!=null) minimum.value=Number(res.data.minimum)
  if (res.data.max_drop!=null) drop.value=Number(res.data.max_drop)
}
async function save(){
  const id=version
  if (minimum.value==null && drop.value==null &&
      !await ElMessageBox.confirm(t('将移除本店的最低售价和降幅限制。'),t('关闭调价保护'),{type:'warning'}).catch(()=>false)) return
  if(id!==version || !visible.value) return
  loading.value=true
  const res=await apiRequest(endpoint,{method:'PUT',body:JSON.stringify({storeId:app.activeStorePk,
    currency:app.activeStore?.currency,minimum:minimum.value??null,max_drop:drop.value??null})})
  if(id!==version)return
  loading.value=false
  if(res.code!==200) {error.value=res.msg;return}
  visible.value=false
  ElMessage.success(res.msg)
}
</script>

<style scoped>
.hint{color:var(--erp-text-muted);font-size:12px;line-height:1.8}
.el-input-number{margin-right:12px}
</style>
