<template>
  <div class="erp-page erp-page--scroll">
    <div class="erp-card" style="max-width: 760px" v-loading="loading">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px">
        <div>
          <strong style="font-size: 15px">{{ t('系统汇率设置（CNY → RUB）') }}</strong>
          <div style="font-size: 12px; color: var(--erp-text-muted); margin-top: 2px">
            {{ t('全局共享于商品定价计算器、SKU 建议售价与销售统计人民币折算') }}
          </div>
        </div>
        <el-button :loading="syncing" :icon="Refresh" @click="syncOnlineRate">{{ t('在线获取最新汇率') }}</el-button>
      </div>

      <el-descriptions :column="2" border size="small" style="margin-bottom: 18px">
        <el-descriptions-item :label="t('当前汇率')">
          <strong class="mono" style="font-size: 15px; color: var(--el-color-primary)">
            1 CNY = {{ rate }} RUB
          </strong>
        </el-descriptions-item>
        <el-descriptions-item :label="t('反向汇率')">
          <span class="mono">1 RUB ≈ {{ inverseRate }} CNY</span>
        </el-descriptions-item>
        <el-descriptions-item :label="t('数据来源')">{{ source || 'system' }}</el-descriptions-item>
        <el-descriptions-item :label="t('最近更新')">
          <span class="mono">{{ updatedAt ? updatedAt.replace('T', ' ').slice(0, 19) : '—' }}</span>
        </el-descriptions-item>
      </el-descriptions>

      <el-form label-width="auto" style="max-width: 460px">
        <el-form-item :label="t('手动设定汇率')">
          <el-input-number v-model="editRate" :min="0.01" :max="1000" :precision="6" :step="0.1" style="width: 220px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="saving" @click="saveRate">{{ t('保存汇率') }}</el-button>
          <el-button @click="loadRate">{{ t('还原') }}</el-button>
        </el-form-item>
      </el-form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'

defineOptions({ name: 'ExchangeRate' })

const loading = ref(false)
const saving = ref(false)
const syncing = ref(false)
const rate = ref(12.5)
const editRate = ref(12.5)
const revision = ref<number | undefined>(undefined)
const source = ref('')
const updatedAt = ref('')

const inverseRate = computed(() => (rate.value > 0 ? (1 / rate.value).toFixed(6) : '—'))

async function loadRate() {
  loading.value = true
  try {
    const res = await erpApi.getExchangeRate()
    if (res.code === 200 && res.data) {
      rate.value = Number(res.data.rate || 12.5)
      editRate.value = rate.value
      revision.value = res.data.revision
      source.value = res.data.source || ''
      updatedAt.value = res.data.updatedAt || ''
    }
  } finally {
    loading.value = false
  }
}

async function saveRate() {
  saving.value = true
  try {
    const res = await erpApi.updateExchangeRate({ rate: editRate.value, revision: revision.value })
    if (res.code === 200) {
      ElMessage.success(t('系统汇率已保存'))
      loadRate()
    } else {
      ElMessage.error(res.msg || t('保存失败'))
    }
  } finally {
    saving.value = false
  }
}

async function syncOnlineRate() {
  syncing.value = true
  try {
    const res = await erpApi.runJobNow('exchange_rate_sync')
    if (res.code === 200) {
      ElMessage.success(t('已触发在线汇率刷新，稍候自动更新'))
      setTimeout(loadRate, 1500)
    } else {
      ElMessage.error(res.msg || t('刷新失败'))
    }
  } finally {
    syncing.value = false
  }
}

onMounted(loadRate)
</script>
