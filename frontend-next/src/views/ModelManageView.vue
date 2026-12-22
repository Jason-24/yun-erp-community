<template>
  <div class="erp-page erp-page--scroll">
    <header class="erp-heading">
      <div class="page-head-title">
        <h1>{{ t('AI 模型配置') }}</h1>
        <span class="head-sub">{{ t('当前生效：') }}<strong>{{ activeProvider || t('未选择') }}</strong></span>
      </div>
      <div class="erp-heading-actions">
        <el-button :icon="Refresh" :loading="loadingProviders" @click="loadAll(false)">{{ t('刷新') }}</el-button>
      </div>
    </header>
    <div class="erp-card" v-loading="loadingProviders">
      <div class="card-head-row">
        <strong style="font-size: 14px">{{ t('AI 模型提供商配置') }}</strong>
      </div>

      <div class="provider-grid">
        <div
          v-for="p in mergedProviders"
          :key="p.key"
          class="provider-card"
          :class="{ 'is-active': activeProvider === p.key }"
        >
          <div class="provider-head">
            <div>
              <strong>{{ t(p.name) || p.key }}</strong>
              <div class="provider-desc">{{ t(p.description) || p.base_url }}</div>
            </div>
            <el-tag v-if="activeProvider === p.key" type="success" size="small">{{ t('当前使用') }}</el-tag>
            <el-tag v-else-if="p.has_key" type="info" size="small">{{ t('已配置') }}</el-tag>
            <el-tag v-else type="warning" size="small" effect="plain">{{ t('未配置') }}</el-tag>
          </div>
          <div class="provider-meta mono">Model: {{ p.model || '-' }}</div>
          <div class="provider-actions">
            <el-button size="small" type="primary" plain @click="openEdit(p)">{{ t('配置密钥') }}</el-button>
            <el-button
              v-if="activeProvider !== p.key && p.has_key && p.model && p.base_url"
              size="small"
              type="success"
              plain
              @click="activateProvider(p.key)"
            >
              {{ t('设为默认') }}
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <!-- Prompt Templates Card -->
    <div class="erp-card" v-loading="loadingPrompts">
      <div class="prompt-actions">
        <div class="page-head-title">
          <strong style="font-size: 14px">{{ t('AI 提示词模板管理') }}</strong>
          <el-tag v-if="promptsDirty" type="warning" size="small" effect="light">{{ t('有未保存修改') }}</el-tag>
        </div>
        <div class="prompt-buttons">
          <el-button size="small" :disabled="!prompts[activePromptKey]" @click="openPreview">{{ t('本地预览') }}</el-button>
          <el-button size="small" :disabled="!prompts[activePromptKey] || savingPrompts" @click="resetPrompt">{{ t('重置当前模板') }}</el-button>
          <el-button size="small" type="primary" :loading="savingPrompts" :disabled="!prompts[activePromptKey]" @click="savePrompts">{{ t('保存全部提示词') }}</el-button>
        </div>
      </div>
      <el-tabs v-model="activePromptKey">
        <el-tab-pane v-for="(label, key) in contentTypes" :key="key" :label="t(label)" :name="String(key)">
          <el-form v-if="prompts[key]" label-position="top" size="small" :disabled="savingPrompts">
            <el-form-item :label="t('使用自定义模板')">
              <el-switch v-model="prompts[key].enabled" />
              <span class="prompt-hint">{{ t('关闭后使用内置模板，保留已编辑的内容') }}</span>
            </el-form-item>
            <el-form-item :label="t('系统提示词')">
              <el-input v-model="prompts[key].system" type="textarea" :rows="3" />
            </el-form-item>
            <el-form-item :label="t('用户提示词')">
              <el-input v-model="prompts[key].user" type="textarea" :rows="4" />
              <div style="font-size: 11.5px; color: var(--erp-text-muted); margin-top: 4px">
                {{ t('可用占位符：') }}<code>{text}</code>{{ t('（必填）、') }}<code>{platform}</code>、<code>{language}</code>、<code>{lang_name}</code>
              </div>
            </el-form-item>
          </el-form>
        </el-tab-pane>
      </el-tabs>
    </div>

    <el-dialog v-model="previewVisible" :title="t('本地预览')" width="min(640px, 95vw)">
      <p>{{ t('只替换模板变量，不调用 AI 服务') }}</p>
      <AiLanguageSelect v-model="previewLanguage" />
      <el-input v-model="sampleText" type="textarea" :rows="3" :placeholder="t('输入一段示例商品资料')" class="sample" />
      <el-button :loading="previewing" @click="previewPrompt">{{ t('预览提示词') }}</el-button>
      <template v-if="preview">
        <h4>{{ t('系统提示词') }}</h4><pre>{{ preview.system }}</pre>
        <h4>{{ t('用户提示词') }}</h4><pre>{{ preview.user }}</pre>
      </template>
    </el-dialog>

    <!-- Edit Provider Dialog -->
    <el-dialog v-model="editVisible" :title="t('配置 {name}', { name: t(editForm.name) || editForm.key })" width="min(500px, 95vw)" @closed="editForm.api_key = ''">
      <el-form :model="editForm" label-position="top" size="small">
        <el-form-item label="API Base URL" required>
          <el-input v-model="editForm.base_url" />
        </el-form-item>
        <el-form-item :label="t('模型名称')" required>
          <el-input v-model="editForm.model" />
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="editForm.api_key" type="password" show-password :placeholder="t('留空表示保持原有密钥不变')" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :loading="testing" :disabled="savingProvider" @click="testConnection">{{ t('测试连接') }}</el-button>
        <el-button @click="editVisible = false">{{ t('取消') }}</el-button>
        <el-button type="primary" :loading="savingProvider" :disabled="testing" @click="saveProvider">{{ t('保存配置') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import AiLanguageSelect from '@/components/AiLanguageSelect.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'

defineOptions({ name: 'ModelManage' })

const loadingProviders = ref(false)
const loadingPrompts = ref(false)
const activeProvider = ref('')
const presets = ref<any[]>([])
const savedProviders = ref<Record<string, any>>({})

const contentTypes = ref<Record<string, string>>({})
const prompts = reactive<Record<string, any>>({})
const promptSnapshot = ref('')
const promptsDirty = computed(() => Boolean(promptSnapshot.value) && JSON.stringify(prompts) !== promptSnapshot.value)
const activePromptKey = ref('title')
const savingPrompts = ref(false)

const editVisible = ref(false)
const testing = ref(false)
const savingProvider = ref(false)
const editForm = reactive({ key: '', name: '', base_url: '', model: '', api_key: '' })

const mergedProviders = computed(() => {
  const map = new Map<string, any>()
  presets.value.forEach((p) => map.set(p.key, { ...p }))
  Object.entries(savedProviders.value || {}).forEach(([k, v]) => {
    map.set(k, { ...(map.get(k) || { key: k, name: k }), ...(v || {}), key: k })
  })
  return Array.from(map.values())
})

async function loadAll(includePrompts = true) {
  loadingProviders.value = true
  if (includePrompts) loadingPrompts.value = true
  try {
    const [mRes, pRes, prRes] = await Promise.all([
      erpApi.getAIModels(),
      erpApi.getAIModelPresets(),
      includePrompts ? erpApi.getAiPrompts() : null,
    ])
    if (mRes.code === 200 && mRes.data) {
      activeProvider.value = mRes.data.active_provider || ''
      savedProviders.value = mRes.data.providers || {}
    }
    if (pRes.code === 200) presets.value = pRes.data || []
    if (prRes && prRes.code !== 200) ElMessage.error(prRes.msg)
    if (prRes?.code === 200 && prRes.data) {
      contentTypes.value = prRes.data.contentTypes || {}
      const pr = prRes.data.prompts || {}
      Object.keys(pr).forEach((k) => {
        prompts[k] = { ...pr[k] }
      })
      promptSnapshot.value = JSON.stringify(prompts)
      const firstKey = Object.keys(contentTypes.value)[0]
      if (firstKey && !prompts[activePromptKey.value]) activePromptKey.value = firstKey
    }
  } finally {
    loadingProviders.value = false
    if (includePrompts) loadingPrompts.value = false
  }
}

function openEdit(p: any) {
  editForm.key = p.key
  editForm.name = p.name || p.key
  editForm.base_url = p.base_url || ''
  editForm.model = p.model || ''
  editForm.api_key = ''
  editVisible.value = true
}

function checkProvider() {
  if (!editForm.model.trim() || !editForm.base_url.trim()) {
    ElMessage.warning(t('请填写服务地址和模型名称'))
    return false
  }
  if (!editForm.api_key.trim() && !savedProviders.value[editForm.key]?.has_key) {
    ElMessage.warning(t('API Key 未配置'))
    return false
  }
  return true
}

async function testConnection() {
  if (testing.value || savingProvider.value || !checkProvider()) return
  testing.value = true
  try {
    const res = await erpApi.testAIModelConnection({
      provider: editForm.key,
      base_url: editForm.base_url,
      model: editForm.model,
      api_key: editForm.api_key || undefined,
    })
    if (res.code === 200) ElMessage.success(t('连接测试成功') + ' · ' + res.data.latency_ms + ' ms')
    else ElMessage.error(res.msg || t('连接失败'))
  } finally {
    testing.value = false
  }
}

async function saveProvider() {
  if (testing.value || savingProvider.value || !checkProvider()) return
  savingProvider.value = true
  try {
    const payload: any = { name: editForm.name, base_url: editForm.base_url, model: editForm.model, enabled: true }
    if (editForm.api_key.trim()) payload.api_key = editForm.api_key.trim()
    const res = await erpApi.updateAIModel(editForm.key, payload)
    if (res.code === 200) {
      ElMessage.success(t('模型配置已保存'))
      editVisible.value = false
      loadAll(false)
    } else {
      ElMessage.error(res.msg || t('保存失败'))
    }
  } finally {
    savingProvider.value = false
  }
}

async function activateProvider(key: string) {
  const res = await erpApi.setActiveAIModel(key)
  if (res.code === 200) {
    ElMessage.success(t('已切换默认 AI 模型为 {key}', { key }))
    loadAll(false)
  } else {
    ElMessage.error(res.msg || t('切换失败'))
  }
}

async function savePrompts() {
  savingPrompts.value = true
  try {
    const res = await erpApi.updateAiPrompts(prompts)
    if (res.code === 200) {
      promptSnapshot.value = JSON.stringify(prompts)
      ElMessage.success(t('提示词已保存'))
    } else ElMessage.error(res.msg || t('保存失败'))
  } finally {
    savingPrompts.value = false
  }
}

async function resetPrompt() {
  const type = activePromptKey.value
  const confirmed = await ElMessageBox.confirm(
    t('将恢复当前类型的内置模板并立即保存，其他类型不受影响。'), t('重置当前模板')
  ).catch(() => false)
  if (!confirmed) return
  savingPrompts.value = true
  try {
    const res = await erpApi.resetAiPrompts(type)
    if (res.code !== 200) return ElMessage.error(res.msg)
    prompts[type] = res.data.prompts[type]
    // Reset saves only this template. Keep the saved baseline for all other drafts.
    const saved = JSON.parse(promptSnapshot.value)
    saved[type] = prompts[type]
    promptSnapshot.value = JSON.stringify(saved)
    ElMessage.success(t('已恢复默认提示词'))
  } finally {
    savingPrompts.value = false
  }
}

const previewVisible = ref(false)
const previewLanguage = ref('ru')
const sampleText = ref('')
const previewing = ref(false)
const preview = ref<{ system: string; user: string }>()
watch([sampleText, previewLanguage], () => { preview.value = undefined })

function openPreview() {
  preview.value = undefined
  previewVisible.value = true
  previewPrompt()
}
async function previewPrompt() {
  const contentType = activePromptKey.value
  const { system, user, enabled } = prompts[contentType]
  const sample = sampleText.value.trim() || t('示例商品：不锈钢保温杯，容量 500 ml')
  const language = previewLanguage.value
  previewing.value = true
  try {
    const res = await erpApi.previewAiPrompt({ contentType, system, user, enabled, sampleText: sample, language })
    if (res.code !== 200) return ElMessage.error(res.msg)
    if (language === previewLanguage.value && (sampleText.value.trim() || t('示例商品：不锈钢保温杯，容量 500 ml')) === sample) {
      preview.value = res.data
    }
  } finally {
    previewing.value = false
  }
}

onMounted(() => loadAll())
</script>

<style scoped>
.card-head-row { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:12px; }
.prompt-actions, .prompt-buttons, .provider-actions { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
.prompt-actions { justify-content:space-between; margin-bottom:10px; }
.prompt-buttons .el-button, .provider-actions .el-button { margin:0; }
.provider-card { overflow-wrap:anywhere; }
.prompt-hint { font-size:12px; color:var(--erp-text-secondary); margin-left:8px; }
.sample { margin:12px 0; }
pre { background:var(--erp-surface-subtle); padding:12px; white-space:pre-wrap; overflow-wrap:anywhere; }
.provider-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(270px, 100%), 1fr));
  gap: 10px;
}

.provider-card {
  border: 1px solid var(--erp-border);
  border-radius: 6px;
  padding: 12px;
  background: var(--erp-surface-subtle);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.provider-card.is-active {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}

.provider-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.provider-desc {
  font-size: 11.5px;
  color: var(--erp-text-muted);
  margin-top: 2px;
}

.provider-meta {
  font-size: 12px;
  color: var(--erp-text-secondary);
}

</style>
