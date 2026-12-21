<template>
  <div class="erp-page erp-page--scroll" v-loading="loading">
    <div class="erp-card">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px">
        <div>
          <strong style="font-size: 14px">AI 模型提供商配置</strong>
          <span style="margin-left: 10px; font-size: 12px; color: var(--erp-text-muted)">
            当前生效：<strong>{{ activeProvider || '未选择' }}</strong>
          </span>
        </div>
        <el-button size="small" :icon="Refresh" @click="loadAll">刷新</el-button>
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
              <strong>{{ p.name || p.key }}</strong>
              <div class="provider-desc">{{ p.description || p.base_url }}</div>
            </div>
            <el-tag v-if="activeProvider === p.key" type="success" size="small">当前使用</el-tag>
            <el-tag v-else-if="p.has_api_key || p.api_key" type="info" size="small">已配置</el-tag>
            <el-tag v-else type="warning" size="small" effect="plain">未配置</el-tag>
          </div>
          <div class="provider-meta mono">Model: {{ p.model || '-' }}</div>
          <div class="provider-actions">
            <el-button size="small" type="primary" plain @click="openEdit(p)">配置密钥</el-button>
            <el-button
              v-if="activeProvider !== p.key"
              size="small"
              type="success"
              plain
              @click="activateProvider(p.key)"
            >
              设为默认
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <!-- Prompt Templates Card -->
    <div class="erp-card">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px">
        <strong style="font-size: 14px">AI 提示词模板管理</strong>
        <div style="display: flex; gap: 8px">
          <el-button size="small" @click="resetPrompts">恢复默认提示词</el-button>
          <el-button size="small" type="primary" :loading="savingPrompts" @click="savePrompts">保存全部提示词</el-button>
        </div>
      </div>
      <el-tabs v-model="activePromptKey">
        <el-tab-pane v-for="(label, key) in contentTypes" :key="key" :label="label" :name="String(key)">
          <el-form v-if="prompts[key]" label-width="100px" size="small">
            <el-form-item label="系统提示词">
              <el-input v-model="prompts[key].system" type="textarea" :rows="3" />
            </el-form-item>
            <el-form-item label="用户提示词">
              <el-input v-model="prompts[key].user" type="textarea" :rows="4" />
              <div style="font-size: 11.5px; color: var(--erp-text-muted); margin-top: 4px">
                可用占位符：<code>{text}</code>（必填）、<code>{platform}</code>、<code>{language}</code>、<code>{lang_name}</code>
              </div>
            </el-form-item>
          </el-form>
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- Edit Provider Dialog -->
    <el-dialog v-model="editVisible" :title="`配置 ${editForm.name || editForm.key}`" width="500px">
      <el-form :model="editForm" label-width="95px" size="small">
        <el-form-item label="API Base URL" required>
          <el-input v-model="editForm.base_url" />
        </el-form-item>
        <el-form-item label="模型名称" required>
          <el-input v-model="editForm.model" />
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="editForm.api_key" type="password" show-password placeholder="留空表示保持原有密钥不变" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :loading="testing" @click="testConnection">测试连接</el-button>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingProvider" @click="saveProvider">保存配置</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'

defineOptions({ name: 'ModelManage' })

const loading = ref(false)
const activeProvider = ref('')
const presets = ref<any[]>([])
const savedProviders = ref<Record<string, any>>({})

const contentTypes = ref<Record<string, string>>({})
const prompts = reactive<Record<string, any>>({})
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

async function loadAll() {
  loading.value = true
  try {
    const [mRes, pRes, prRes] = await Promise.all([
      erpApi.getAIModels(),
      erpApi.getAIModelPresets(),
      erpApi.getAiPrompts(),
    ])
    if (mRes.code === 200 && mRes.data) {
      activeProvider.value = mRes.data.active_provider || ''
      savedProviders.value = mRes.data.providers || {}
    }
    if (pRes.code === 200) presets.value = pRes.data || []
    if (prRes.code === 200 && prRes.data) {
      contentTypes.value = prRes.data.contentTypes || {}
      const pr = prRes.data.prompts || {}
      Object.keys(pr).forEach((k) => {
        prompts[k] = { ...pr[k] }
      })
      const firstKey = Object.keys(contentTypes.value)[0]
      if (firstKey && !prompts[activePromptKey.value]) activePromptKey.value = firstKey
    }
  } finally {
    loading.value = false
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

async function testConnection() {
  testing.value = true
  try {
    const res = await erpApi.testAIModelConnection({
      provider: editForm.key,
      base_url: editForm.base_url,
      model: editForm.model,
      api_key: editForm.api_key || undefined,
    })
    if (res.code === 200) ElMessage.success(res.msg || '连接测试成功')
    else ElMessage.error(res.msg || '连接失败')
  } finally {
    testing.value = false
  }
}

async function saveProvider() {
  savingProvider.value = true
  try {
    const payload: any = { name: editForm.name, base_url: editForm.base_url, model: editForm.model }
    if (editForm.api_key.trim()) payload.api_key = editForm.api_key.trim()
    const res = await erpApi.updateAIModel(editForm.key, payload)
    if (res.code === 200) {
      ElMessage.success('模型配置已保存')
      editVisible.value = false
      loadAll()
    } else {
      ElMessage.error(res.msg || '保存失败')
    }
  } finally {
    savingProvider.value = false
  }
}

async function activateProvider(key: string) {
  const res = await erpApi.setActiveAIModel(key)
  if (res.code === 200) {
    ElMessage.success(`已切换默认 AI 模型为 ${key}`)
    loadAll()
  } else {
    ElMessage.error(res.msg || '切换失败')
  }
}

async function savePrompts() {
  savingPrompts.value = true
  try {
    const res = await erpApi.updateAiPrompts(prompts)
    if (res.code === 200) ElMessage.success('提示词已保存')
    else ElMessage.error(res.msg || '保存失败')
  } finally {
    savingPrompts.value = false
  }
}

async function resetPrompts() {
  const res = await erpApi.resetAiPrompts()
  if (res.code === 200) {
    ElMessage.success('已恢复默认提示词')
    loadAll()
  }
}

onMounted(loadAll)
</script>

<style scoped>
.provider-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(270px, 1fr));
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

.provider-actions {
  display: flex;
  gap: 8px;
}
</style>
