<template>
  <div class="erp-page erp-page--scroll">
    <div class="calc-grid">
      <!-- Left: Input Form -->
      <div class="erp-card">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px">
          <strong style="font-size: 14px">{{ t('Ozon 定价与利润测算') }}</strong>
          <el-tag size="small" type="info" effect="light" class="mono">
            {{ t('系统汇率 1 CNY = {value} RUB', { value: exchangeRate ?? '—' }) }}
          </el-tag>
        </div>

        <el-form label-position="top" size="small">
          <el-form-item :label="t('测算模式')">
            <el-radio-group v-model="mode">
              <el-radio-button value="price">{{ t('按目标利润率反推售价') }}</el-radio-button>
              <el-radio-button value="profit">{{ t('按给定售价核算利润') }}</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-row :gutter="12">
            <el-col :span="12">
              <el-form-item :label="t('采购成本 (CNY)')" required>
                <el-input-number v-model="form.costCny" :min="0" :precision="2" style="width: 100%" />
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item :label="t('重量 (g)')" required>
                <el-input-number v-model="form.weightG" :min="1" :step="50" style="width: 100%" />
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="12">
            <el-col :span="12">
              <el-form-item :label="t('国内运费 (CNY)')">
                <el-input-number v-model="form.domesticShippingCny" :min="0" :precision="2" style="width: 100%" />
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item :label="t('平台佣金 (%)')">
                <el-input-number v-model="form.commissionRate" :min="0" :max="80" :precision="1" style="width: 100%" />
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="12">
            <el-col :span="12">
              <el-form-item v-if="mode === 'price'" :label="t('目标利润率 (%)')">
                <el-input-number v-model="form.targetProfitRate" :min="0" :max="90" :precision="1" style="width: 100%" />
              </el-form-item>
              <el-form-item v-else :label="t('设定售价 (RUB)')">
                <el-input-number v-model="form.sellingPriceRub" :min="1" :precision="2" style="width: 100%" />
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item :label="t('广告/其他 (%)')">
                <el-input-number v-model="form.adRate" :min="0" :max="60" :precision="1" style="width: 100%" />
              </el-form-item>
            </el-col>
          </el-row>

          <el-form-item>
            <el-button type="primary" :loading="calculating" @click="runCalc">{{ t('立即测算') }}</el-button>
            <el-button @click="resetForm">{{ t('重置') }}</el-button>
          </el-form-item>
        </el-form>
      </div>

      <!-- Right: Result Breakdown + CEL Tariff Manager -->
      <div style="display: flex; flex-direction: column; gap: 10px">
        <div class="erp-card">
          <strong style="font-size: 14px; display: block; margin-bottom: 12px">{{ t('测算结果明细') }}</strong>
          <el-empty v-if="!result" :description="t('在左侧输入成本与重量后点击「立即测算」')" :image-size="60" />
          <el-descriptions v-else :column="2" border size="small">
            <el-descriptions-item :label="t('建议/设定售价')">
              <strong class="mono" style="font-size: 16px; color: var(--el-color-primary)">
                ₽{{ result.price.toLocaleString(locale, { minimumFractionDigits: 2 }) }}
              </strong>
            </el-descriptions-item>
            <el-descriptions-item :label="t('折合人民币')">
              <strong class="mono">
                ¥{{ (result.price / result.exchange_rate).toFixed(2) }}
              </strong>
            </el-descriptions-item>
            <el-descriptions-item :label="t('预估净利润 (CNY)')">
              <strong
                class="mono"
                :style="{ color: result.profit >= 0 ? '#16a34a' : '#dc2626' }"
              >
                ¥{{ (result.profit / result.exchange_rate).toFixed(2) }}
              </strong>
            </el-descriptions-item>
            <el-descriptions-item :label="t('净利润率')">
              <span class="mono">{{ (result.profit_rate * 100).toFixed(2) }}%</span>
            </el-descriptions-item>
            <el-descriptions-item :label="t('平台佣金 (CNY)')">
              <span class="mono">¥{{ (result.commission_fee / result.exchange_rate).toFixed(2) }}</span>
            </el-descriptions-item>
            <el-descriptions-item :label="t('跨境物流费 (CNY)')">
              <span class="mono">¥{{ (result.shipping_fee / result.exchange_rate).toFixed(2) }}</span>
            </el-descriptions-item>
            <el-descriptions-item :label="t('国内运费 (CNY)')">
              ¥{{ (result.domestic_fee / result.exchange_rate).toFixed(2) }}
            </el-descriptions-item>
            <el-descriptions-item :label="t('广告/其他 (CNY)')">
              ¥{{ (result.acquisition_fee / result.exchange_rate).toFixed(2) }}
            </el-descriptions-item>
          </el-descriptions>
          <p class="calc-note">{{ t('按系统汇率与 FBO 运费配置估算。下方 CEL 资费表供扩展定价使用，不参与本次测算。') }}</p>
        </div>

        <div class="erp-card">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px">
            <strong style="font-size: 14px">{{ t('CEL 跨境运费表版本 ({count})', { count: celVersions.length }) }}</strong>
            <label class="el-button el-button--small" style="cursor: pointer">
              {{ t('导入 CEL 运费表 (.xlsx)') }}
              <input type="file" accept=".xlsx" style="display: none" @change="importCel" />
            </label>
          </div>
          <el-empty v-if="!celVersions.length" :description="t('尚未导入 CEL 运费版本')" :image-size="48" />
          <el-table v-else :data="celVersions" border size="small">
            <el-table-column prop="label" :label="t('版本名称')" />
            <el-table-column prop="status" :label="t('状态')" width="90" align="center">
              <template #default="{ row }">
                <el-tag :type="row.status === 'active' ? 'success' : 'info'" size="small">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column :label="t('操作')" width="90" align="center">
              <template #default="{ row }">
                <el-button v-if="row.status !== 'active'" link type="primary" @click="previewCel(row.id)">{{ t('核对并启用') }}</el-button>
                <span v-else style="color: #16a34a; font-size: 12px">{{ t('生效中') }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </div>
    </div>
    <el-dialog v-model="showDiff" :title="t('核对 CEL 资费变更')" width="640px" destroy-on-close>
      <template v-if="preview">
        <p>{{ t('{label} · 变更 {count} 条线路', { label: preview.version.label, count: preview.diff.changes.length }) }}</p>
        <el-table :data="preview.diff.changes" max-height="220" size="small" :empty-text="t('没有线路变化')">
          <el-table-column prop="name" :label="t('线路')" />
          <el-table-column prop="kind" :label="t('变更类型')" width="110" />
          <el-table-column prop="source" :label="t('来源')" />
        </el-table>
        <template v-if="preview.diff.exclusions.length">
          <p>{{ t('未纳入报价的线路和页签') }}</p>
          <el-table :data="preview.diff.exclusions" max-height="180" size="small">
            <el-table-column prop="source" :label="t('来源')" />
            <el-table-column prop="reason" :label="t('原因')" />
          </el-table>
          <el-checkbox v-model="acknowledged">{{ t('已核对排除项，仅启用可用线路') }}</el-checkbox>
        </template>
      </template>
      <template #footer>
        <el-button @click="showDiff = false">{{ t('取消') }}</el-button>
        <el-button type="primary" :loading="activating" :disabled="preview?.diff.exclusions.length && !acknowledged"
          @click="activateCel">{{ t('确认启用') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { locale, t } from '@/i18n'
import { onActivated, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { erpApi } from '@/api/erp'

defineOptions({ name: 'Calculator' })

const mode = ref<'price' | 'profit'>('price')
const exchangeRate = ref<number>()
const rateRevision = ref<number>()
let inputVersion = 0
const calculating = ref(false)
const result = ref<any>(null)
const celVersions = ref<any[]>([])

const form = reactive({
  costCny: 35,
  weightG: 300,
  domesticShippingCny: 5,
  commissionRate: 15,
  targetProfitRate: 25,
  sellingPriceRub: 1299,
  adRate: 5,
})

function resetForm() {
  form.costCny = 35
  form.weightG = 300
  form.domesticShippingCny = 5
  form.commissionRate = 15
  form.targetProfitRate = 25
  form.sellingPriceRub = 1299
  form.adRate = 5
  result.value = null
}

watch([form, mode], () => {
  inputVersion++
  result.value = null
}, { flush: 'sync' })

async function refreshRate() {
  const r = await erpApi.getExchangeRate()
  if (rateRevision.value !== r.data?.revision) result.value = null
  exchangeRate.value = r.data?.rate
  rateRevision.value = r.data?.revision
}

async function runCalc() {
  if (calculating.value) return
  const fields = [form.costCny, form.weightG, form.domesticShippingCny, form.commissionRate,
    form.adRate, mode.value === 'price' ? form.targetProfitRate : form.sellingPriceRub]
  if (!fields.every(Number.isFinite) || form.costCny <= 0 || form.weightG <= 0) {
    ElMessage.warning(t('请填写所有测算项，采购成本和重量须大于 0'))
    return
  }
  const version = inputVersion
  result.value = null
  calculating.value = true
  try {
    if (!exchangeRate.value) await refreshRate()
    if (version !== inputVersion) return
    if (!exchangeRate.value) {
      ElMessage.error(t('请先在汇率设置中配置有效汇率'))
      return
    }
    const payload = {
      costCny: form.costCny,
      weightG: form.weightG,
      storeCurrency: 'RUB',
      exchangeRateRevision: rateRevision.value,
      overrides: {
        domestic_shipping_cny: form.domesticShippingCny,
        commission_rate: form.commissionRate / 100,
        acquisition_rate: form.adRate / 100,
      },
    }
    const res = mode.value === 'price'
      ? await erpApi.calculatePrice({ ...payload, targetMargin: form.targetProfitRate / 100 })
      : await erpApi.calculateProfit({ ...payload, sellPriceRub: form.sellingPriceRub })
    if (version !== inputVersion) return
    if (res.code === 200 && res.data && payload.exchangeRateRevision === rateRevision.value) {
      result.value = { ...res.data, price: res.data.suggested_price ?? res.data.sell_price }
    } else {
      ElMessage.error(res.code === 200 ? t('汇率已更新，请重新测算') : res.msg || t('测算失败'))
      await refreshRate()
    }
  } finally {
    calculating.value = false
  }
}

async function loadCelVersions() {
  const res = await erpApi.getCelVersions()
  if (res.code === 200) celVersions.value = Array.isArray(res.data) ? res.data : res.data?.list || []
}

async function importCel(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  const res = await erpApi.importCelVersion(file)
  if (res.code === 200) {
    ElMessage.success(t('CEL 运费表导入成功'))
    loadCelVersions()
  } else {
    ElMessage.error(res.msg || t('导入失败'))
  }
}

const preview = ref<any>()
const showDiff = ref(false)
const activating = ref(false)
const acknowledged = ref(false)
let previewRequest = 0

async function previewCel(id: string) {
  const request = ++previewRequest
  const res = await erpApi.getCelVersion(id)
  if (request !== previewRequest) return
  if (res.code !== 200) return ElMessage.error(res.msg || t('读取差异失败'))
  preview.value = res.data
  acknowledged.value = false
  showDiff.value = true
}

async function activateCel() {
  if (activating.value || !preview.value) return
  activating.value = true
  const res = await erpApi.activateCelVersion(preview.value.version.id, {
    baseVersionId: preview.value.diff.baseVersionId,
    acknowledgeExclusions: acknowledged.value,
  })
  activating.value = false
  if (res.code === 200) {
    showDiff.value = false
    ElMessage.success(t('已启用该运费表版本'))
    loadCelVersions()
  } else {
    ElMessage.error(res.msg || t('启用失败'))
  }
}

onActivated(() => {
  refreshRate()
  loadCelVersions()
})
</script>

<style scoped>
.calc-note {
  color: var(--erp-text-secondary);
  font-size: 12px;
  margin: 12px 0 0;
}
.calc-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

@media (max-width: 1024px) {
  .calc-grid {
    grid-template-columns: 1fr;
  }
}
</style>
