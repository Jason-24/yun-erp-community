<template>
  <div class="erp-page erp-page--scroll">
    <div class="ai-grid">
      <!-- Left: Generation Workspace -->
      <div class="erp-card">
        <strong style="font-size: 14px; display: block; margin-bottom: 12px">AI 文案生成（Ozon 俄语 / 多语言）</strong>
        <el-form label-width="90px" size="small">
          <el-form-item label="生成类型">
            <el-radio-group v-model="genType">
              <el-radio-button value="title">商品标题</el-radio-button>
              <el-radio-button value="description">商品描述</el-radio-button>
              <el-radio-button value="keywords">搜索关键词</el-radio-button>
              <el-radio-button value="translate">文本翻译</el-radio-button>
              <el-radio-button value="custom">自定义</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-form-item label="目标语言">
            <el-select v-model="language" style="width: 180px">
              <el-option label="俄语 (ru)" value="ru" />
              <el-option label="中文 (zh)" value="zh" />
              <el-option label="英语 (en)" value="en" />
            </el-select>
          </el-form-item>

          <el-form-item label="源商品信息">
            <el-input
              v-model="inputText"
              type="textarea"
              :rows="6"
              placeholder="粘贴 1688/淘宝商品标题、卖点、材质或规格..."
            />
          </el-form-item>

          <el-form-item>
            <el-button type="primary" :loading="generating" @click="generate">开始生成</el-button>
            <el-button @click="inputText = ''; outputText = ''">清空</el-button>
          </el-form-item>
        </el-form>
      </div>

      <!-- Right: Result -->
      <div class="erp-card" style="display: flex; flex-direction: column">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px">
          <strong style="font-size: 14px">生成结果</strong>
          <el-button size="small" :disabled="!outputText" @click="copyResult">一键复制</el-button>
        </div>
        <el-input
          v-model="outputText"
          type="textarea"
          :rows="12"
          placeholder="生成的 Ozon 文案将显示在这里..."
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { erpApi } from '@/api/erp'

defineOptions({ name: 'AiWrite' })

const genType = ref('title')
const language = ref('ru')
const inputText = ref('')
const outputText = ref('')
const generating = ref(false)

async function generate() {
  if (!inputText.value.trim()) {
    ElMessage.warning('请先输入商品信息或待处理文本')
    return
  }
  generating.value = true
  try {
    const res = await erpApi.aiGenerate({
      type: genType.value,
      text: inputText.value.trim(),
      platform: 'ozon',
      language: language.value,
    })
    if (res.code === 200 && res.data) {
      outputText.value = res.data.result || res.data.text || ''
      ElMessage.success('生成完成')
    } else {
      ElMessage.error(res.msg || '生成失败，请先在「AI 模型配置」中启用并配置大模型')
    }
  } finally {
    generating.value = false
  }
}

async function copyResult() {
  try {
    await navigator.clipboard.writeText(outputText.value)
    ElMessage.success('已复制到剪贴板')
  } catch {
    ElMessage.warning('复制失败，请手动选中复制')
  }
}
</script>

<style scoped>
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
