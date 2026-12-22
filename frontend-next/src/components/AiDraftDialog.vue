<template>
  <el-dialog v-model="visible" :title="field === 'title' ? t('商品标题') : t('商品简介')"
    width="min(640px, 95vw)" append-to-body :close-on-click-modal="false" @closed="emit('close')">
    <div class="draft-actions">
      <AiLanguageSelect v-model="language" :disabled="busy" />
      <el-button type="primary" plain :loading="busy" @click="generate">{{ t('开始生成') }}</el-button>
    </div>
    <p>{{ t('将发送下方商品资料，请核对生成结果后再应用。') }}</p>
    <el-input v-model="source" type="textarea" :rows="4" :aria-label="t('源商品信息')" :disabled="busy" />
    <p>{{ t('生成结果') }} <small v-if="model">{{ model }}</small></p>
    <el-input v-model="suggestion" type="textarea" :rows="field === 'title' ? 3 : 7"
      :aria-label="t('生成结果')" :disabled="busy" />
    <div class="count" :class="{ over: suggestion.length > limit }">{{ suggestion.length }} / {{ limit }}</div>
    <el-alert v-if="error" type="error" :closable="false" :title="error" />
    <template #footer>
      <el-button @click="visible = false">{{ t('取消') }}</el-button>
      <el-button type="primary" :disabled="busy || !suggestion.trim() || suggestion.length > limit"
        @click="apply">{{ t('应用到草稿') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { t } from '@/i18n'
import { erpApi } from '@/api/erp'
import AiLanguageSelect from './AiLanguageSelect.vue'

const props = defineProps<{ field: 'title' | 'description'; title: string; description: string }>()
const emit = defineEmits<{ close: []; apply: [field: 'title' | 'description', text: string] }>()
const visible = ref(true)
const language = defineModel<string>({ required: true })
const limit = props.field === 'title' ? 200 : 6000
const source = ref([props.title.trim(), props.description.trim()].filter(Boolean).join('\n\n'))
const suggestion = ref('')
const busy = ref(false)
const error = ref('')
const model = ref('')

async function generate() {
  if (busy.value) return
  if (!source.value.trim()) {
    error.value = t('请先输入商品信息或待处理文本')
    return
  }
  error.value = ''
  busy.value = true
  try {
    const res = await erpApi.aiGenerate({ type: props.field, text: source.value.trim(), language: language.value })
    if (res.code !== 200 || !res.data?.text?.trim()) {
      error.value = res.code === 200 ? t('AI 未返回有效内容') : res.msg
      return
    }
    suggestion.value = res.data.text.trim()
    model.value = res.data.model
  } finally {
    busy.value = false
  }
}

function apply() {
  emit('apply', props.field, suggestion.value.trim())
  visible.value = false
}
</script>

<style scoped>
.draft-actions { display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
p { margin:16px 0 8px; color:var(--erp-text-secondary); }
.count { margin-top:5px; text-align:right; font-size:12px; color:var(--erp-text-muted); }
.over { color:var(--erp-red); }
</style>
