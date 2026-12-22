<template>
  <el-dialog v-model="visible" :title="t('上架前检查')" width="min(760px, 95vw)" :close-on-click-modal="false"
    :show-close="!sending" :close-on-press-escape="!sending" @open="reset">
    <div class="options">
      <el-select v-model="store" :placeholder="t('请选择目标店铺')" :disabled="sending" @change="check">
        <el-option v-for="s in app.stores" :key="s.id" :value="String(s.store_id)" :label="s.alias + ' · ' + s.currency" />
      </el-select>
      <el-radio-group v-model="mode" :disabled="sending">
        <el-radio value="auto">{{ t('智能拆分') }}</el-radio><el-radio value="split">{{ t('按 SKU 拆分') }}</el-radio><el-radio value="merge">{{ t('合并卡片') }}</el-radio>
      </el-radio-group>
    </div>
    <el-checkbox v-if="session.canManage" v-model="estimate" :disabled="sending" @change="check">{{ t('货源价为人民币，按系统汇率及 FBO 费率预估利润，低于 10% 时提醒') }}</el-checkbox>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-loading="checking" style="min-height:90px">
      <template v-if="report">
        <p>{{ t('{store} · {currency}　共 {count} 件，{blocked} 件需修改。只检查本地数据，平台审核及图片访问以实际回执为准。', { store: report.store, currency: report.currency, count: report.rows.length, blocked }) }}</p>
        <el-alert v-if="!report.authorized" type="warning" :title="t('店铺尚未通过本地验权，请检查授权状态')" :closable="false" />
        <el-table :data="report.rows" max-height="335">
          <el-table-column :label="t('商品')" min-width="145"><template #default="{ row }">{{ row.title || row.id }} · {{ row.count }} SKU</template></el-table-column>
          <el-table-column :label="t('检查结果')" min-width="225">
            <template #default="{ row }">
              <strong v-if="row.quantities?.length">{{ t('目标库存') }} · {{ row.quantities.join(' / ') }}</strong>
              <div v-if="row.margin">{{ t('已测 SKU 最低预估利润率 {margin}', { margin: row.margin }) }}</div>
              <div v-for="(m,i) in row.errors" :key="'error'+i" class="bad">{{ t(m) }}</div>
              <div v-for="m in row.warnings" :key="m" class="warn">{{ t(m) }}</div>
              <span v-if="!row.errors.length && !row.warnings.length">{{ t('本地检查通过') }}</span>
            </template>
          </el-table-column>
          <el-table-column v-if="session.can('products.write')" width="65">
            <template #default="{ row }"><el-button link type="primary" :disabled="sending" @click="edit(row.id)">{{ t('修改') }}</el-button></template>
          </el-table-column>
        </el-table>
        <template v-if="hasStock">
          <el-select v-model="warehouse" :disabled="sending" :placeholder="t('选择库存仓库，或仅上架')" @change="confirmed=false">
            <el-option value="skip" :label="t('仅上架，不改库存')" />
            <el-option v-for="(name,id) in report.warehouses" :key="id" :value="String(id)" :label="name+' #'+id" />
          </el-select>
          <el-checkbox v-if="warehouse && warehouse!=='skip'" v-model="confirmed">{{ t('已核对仓库和库存，0 将清空该仓库存') }}</el-checkbox>
        </template>
      </template>
      <p v-else-if="!store">{{ t('多店铺时请明确选择一家店铺，检查不会提交商品。') }}</p>
    </div>
    <template #footer>
      <el-button :disabled="sending" @click="visible = false">{{ t('取消') }}</el-button>
      <el-button :disabled="!store || checking || sending" @click="check">{{ t('重新检查') }}</el-button>
      <el-button type="primary" :loading="sending" :disabled="!report || checking || !!blocked || !stockReady" @click="publish">{{ t('确认提交 {count} 件至 Ozon', { count: ids.length }) }}</el-button>
    </template>
  </el-dialog>
</template>
<script setup lang="ts">
import { t } from '@/i18n'
import { computed, ref, onDeactivated } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { apiRequest } from '@/api/client'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'
import { erpApi } from '@/api/erp'

const visible = defineModel<boolean>()
const props = defineProps<{ ids: string[] }>()
const emit = defineEmits(['submitted'])
const app = useAppStore(), session = useSessionStore(), router = useRouter()
const store = ref(''), mode = ref('auto'), error = ref('')
const checking = ref(false), sending = ref(false)
const estimate = ref(false)
type CheckRow = { quantities?: string[]; id: string; errors: string[]; warnings: string[]; updatedAt: string; title: string }
const report = ref<{ warehouses: Record<string,string>; rows: CheckRow[]; currency: string; store: string; authorized: boolean }>()
const blocked = computed(() => report.value?.rows.filter(r => r.errors.length).length || 0)
const warehouse = ref(''), confirmed = ref(false)
const hasStock = computed(() => report.value?.rows.some(row => row.quantities?.length))
const stockReady = computed(() => !hasStock.value || warehouse.value === 'skip' || (!!warehouse.value && confirmed.value))
let request = 0
function reset() {
  store.value = app.activeStoreId || (app.stores.length === 1 ? String(app.stores[0].store_id) : '')
  mode.value = 'auto'
  estimate.value = false
  check()
}
async function check() {
  const id = ++request
  report.value = undefined
  warehouse.value = ''
  confirmed.value = false
  error.value = ''
  checking.value = !!store.value
  if (!store.value) return
  const result = await apiRequest('/api/publish/preflight', {
    method: 'POST', body: JSON.stringify({ storeId: store.value, productIds: props.ids, estimate:estimate.value }),
  })
  if (id !== request) return
  checking.value = false
  if (result.code === 200) report.value = result.data
  else error.value = result.msg
}
function edit(id: string) {
  visible.value = false
  router.push('/collect/edit/' + encodeURIComponent(id))
}
async function publish() {
  if (!report.value || blocked.value || sending.value || !stockReady.value) return
  sending.value = true
  const reviewed = report.value.rows
  const res = await erpApi.submitPublish({
    productIds: props.ids, storeId: store.value, publishMode: mode.value,
    inventoryTarget: hasStock.value ? warehouse.value : 'skip',
    reviewed: Object.fromEntries(reviewed.map(r => [r.id, r.updatedAt])),
  })
  sending.value = false
  if (!res.data?.tasks) {
    error.value = res.code < 0 ? t('提交结果待确认，请先查看任务中心，避免重复提交') : res.msg
    if (res.code < 0) report.value = undefined
    return
  }
  const failed = res.data.tasks.filter((r: any) => r.status === 'failed')
  const reused = res.data.tasks.filter((r: any) => r.reused).length
  const skipped: string[] = res.data.skipped || []
  const message = t('新提交 {sent} 件，进行中 {active} 件，失败 {failed} 件，跳过 {skipped} 件', {
    sent: res.data.tasks.length - failed.length - reused, active: reused, failed: failed.length, skipped: skipped.length,
  })
  visible.value = false
  if (failed.length || skipped.length) {
    const reasons = [...failed.map((t: any) => t.productId + ' ' + t.error), ...skipped.map(id => id + t(' 商品不存在'))]
    await ElMessageBox.alert([message, ...reasons].join('；'), t('上架结果'), { type: 'warning' }).catch(() => {})
  } else ElMessage.success(message + t('，请在任务中心核对审核结果'))
  if (res.code === 200) emit('submitted')
}
onDeactivated(() => { request++; visible.value = false })
</script>
<style scoped>
.options { display:flex; gap:16px; flex-wrap:wrap; margin-bottom:12px }
.options .el-select { width:230px }
.bad { color:var(--el-color-danger) }
.warn { color:var(--el-color-warning) }
</style>
