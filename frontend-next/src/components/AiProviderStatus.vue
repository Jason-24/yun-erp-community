<template>
  <div class="provider-status">
    <span v-if="error" role="alert">{{ error }}</span>
    <span v-else-if="status?.has_key && status.base_url && (images || status.model)">
      {{ t('当前服务商') }} · {{ t(status.name) }}<template v-if="!images"> / {{ status.model }}</template>
    </span>
    <span v-else-if="status" role="status">{{ t('请先配置 AI 服务商和密钥') }}</span>
    <router-link to="/model-manage">{{ t('AI 模型配置') }} →</router-link>
  </div>
</template>

<script setup lang="ts">
import { onActivated, ref } from 'vue'
import { erpApi } from '@/api/erp'
import { t } from '@/i18n'

defineProps<{ images?: boolean }>()
const status = ref<Awaited<ReturnType<typeof erpApi.getAIStatus>>['data']>()
const error = ref('')
onActivated(async () => {
  const res = await erpApi.getAIStatus()
  error.value = res.code === 200 ? '' : res.msg
  status.value = res.data
})
</script>

<style scoped>
.provider-status { display:flex; align-items:center; flex-wrap:wrap; gap:8px 14px; color:var(--erp-text-secondary); }
.provider-status a { color:var(--erp-blue); text-decoration:none; }
.provider-status a:hover { text-decoration:underline; }
</style>
