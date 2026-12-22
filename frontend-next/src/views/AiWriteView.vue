<template>
  <div class="erp-page erp-page--scroll">
    <header class="erp-heading">
      <h1>{{ t('AI 文案') }}</h1>
    </header>
    <AiProviderStatus />
    <div class="ai-grid">
      <!-- Left: Generation Workspace -->
      <div class="erp-card">
        <strong style="font-size: 14px; display: block; margin-bottom: 12px">{{ t('AI 文案生成（Ozon 俄语 / 多语言）') }}</strong>
        <el-form label-position="top" size="small" :disabled="generating">
          <el-form-item :label="t('生成类型')">
            <div class="type-pills" role="radiogroup" :aria-label="t('生成类型')">
              <button
                v-for="item in genTypes"
                :key="item.value"
                type="button"
                role="radio"
                class="type-pill"
                :class="{ 'is-active': genType === item.value }"
                :aria-checked="genType === item.value"
                :disabled="generating"
                @click="genType = item.value"
              >
                {{ t(item.label) }}
              </button>
            </div>
          </el-form-item>

          <el-form-item :label="t('目标语言')">
            <AiLanguageSelect v-model="language" />
          </el-form-item>

          <el-form-item v-if="genType === 'custom'" :label="t('自定义指令')" required>
            <el-input v-model="instruction" type="textarea" :rows="3"
              :placeholder="t('例如，按三个要点写卖点，保留原有尺寸和单位')" />
          </el-form-item>

          <el-form-item :label="t('源商品信息')">
            <el-input
              v-model="inputText"
              type="textarea"
              :rows="6"
              :placeholder="t('粘贴 1688/淘宝商品标题、卖点、材质或规格...')"
            />
          </el-form-item>

          <el-form-item>
            <el-button type="primary" :loading="generating" @click="generate">{{ t('开始生成') }}</el-button>
            <el-button @click="clearText">{{ t('清空') }}</el-button>
          </el-form-item>
        </el-form>
        <p class="note">{{ t('输入内容将发送给当前服务商，生成可能产生费用。') }}</p>
      </div>

      <!-- Right: Result -->
      <div class="erp-card" style="display: flex; flex-direction: column">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px">
          <strong style="font-size: 14px">{{ t('生成结果') }}</strong>
          <el-button size="small" :disabled="!outputText" @click="copyResult">{{ t('一键复制') }}</el-button>
        </div>
        <el-input
          v-model="outputText"
          :readonly="generating"
          type="textarea"
          :rows="12"
          :placeholder="t('生成的 Ozon 文案将显示在这里...')"
        />
        <p v-if="resultInfo" class="note">{{ resultInfo }} · {{ t('发布前请核对商品参数和单位') }}</p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import AiLanguageSelect from '@/components/AiLanguageSelect.vue'
import AiProviderStatus from '@/components/AiProviderStatus.vue'
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { erpApi } from '@/api/erp'

defineOptions({ name: 'AiWrite' })

const genTypes = [
  { value: 'title', label: '商品标题' },
  { value: 'description', label: '商品描述' },
  { value: 'keywords', label: '搜索关键词' },
  { value: 'translate', label: '文本翻译' },
  { value: 'custom', label: '自定义' },
]
const genType = ref('title')
const language = ref('ru')
const instruction = ref('')
const resultInfo = ref('')
const inputText = ref('')
const outputText = ref('')
const generating = ref(false)

function clearText() {
  instruction.value = inputText.value = outputText.value = resultInfo.value = ''
}

async function generate() {
  if (generating.value) return
  const custom = genType.value === 'custom'
  const text = inputText.value.trim()
  const prompt = custom ? instruction.value.trim() : undefined
  if (custom && !prompt) return ElMessage.warning(t('请输入自定义指令'))
  if (!custom && !text) return ElMessage.warning(t('请先输入商品信息或待处理文本'))
  generating.value = true
  try {
    const res = await erpApi.aiGenerate({ type: genType.value, text, prompt, language: language.value })
    if (res.code !== 200) return ElMessage.error(res.msg || t('AI 生成失败'))
    if (!res.data?.text?.trim()) return ElMessage.error(t('AI 未返回有效内容'))
    outputText.value = res.data.text.trim()
    resultInfo.value = [res.data.model, res.data.language].filter(Boolean).join(' · ')
    ElMessage.success(t('生成完成'))
  } finally {
    generating.value = false
  }
}

async function copyResult() {
  try {
    await navigator.clipboard.writeText(outputText.value)
    ElMessage.success(t('已复制到剪贴板'))
  } catch {
    ElMessage.warning(t('复制失败，请手动选中复制'))
  }
}
</script>

<style scoped>
.type-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.type-pill {
  padding: 5px 11px;
  border-radius: 6px;
  border: 1px solid var(--erp-border);
  background: var(--erp-surface);
  color: var(--erp-text-secondary);
  font: inherit;
  font-size: 12.5px;
  line-height: 1.3;
  cursor: pointer;
  transition: background .12s, border-color .12s, color .12s;
}
.type-pill:hover:not(:disabled) {
  background: var(--erp-hover);
  color: var(--erp-text);
}
.type-pill.is-active {
  background: var(--erp-blue);
  border-color: var(--erp-blue);
  color: #fff;
  font-weight: 500;
}
.type-pill:disabled {
  opacity: .55;
  cursor: not-allowed;
}
.note { font-size:12px; color:var(--erp-text-muted); margin:8px 0 0; line-height:1.6; }
.ai-grid > div { min-width:0; }
.ai-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

@media (max-width: 1024px) {
  .ai-grid {
    grid-template-columns: 1fr;
  }
}
</style>
