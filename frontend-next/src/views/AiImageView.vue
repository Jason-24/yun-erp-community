<template>
  <div class="erp-page erp-page--scroll">
    <div class="ai-img-grid">
      <div class="erp-card">
        <strong style="font-size: 14px; display: block; margin-bottom: 12px">AI 商品图生成</strong>
        <el-form label-width="90px" size="small">
          <el-form-item label="画面提示词" required>
            <el-input
              v-model="prompt"
              type="textarea"
              :rows="5"
              placeholder="描述你想要生成的电商主图 / 场景图，如：极简纯白背景无线蓝牙耳机，柔和棚拍光..."
            />
          </el-form-item>
          <el-form-item label="画幅尺寸">
            <el-select v-model="size" style="width: 180px">
              <el-option label="1024 × 1024 (1:1 主图)" value="1024x1024" />
              <el-option label="900 × 1200 (3:4 竖图)" value="900x1200" />
              <el-option label="1200 × 900 (4:3 横图)" value="1200x900" />
            </el-select>
          </el-form-item>
          <el-form-item label="参考图 URL">
            <el-input v-model="referenceUrl" placeholder="可选：粘贴商品原图链接用于重绘/换背景" />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="generating" @click="runGenerate">生成图片并存入图库</el-button>
          </el-form-item>
        </el-form>
      </div>

      <div class="erp-card">
        <strong style="font-size: 14px; display: block; margin-bottom: 12px">生成结果预览</strong>
        <el-empty v-if="!results.length" description="生成的图片会展示在此处，并自动入库「图片库」" :image-size="64" />
        <div v-else class="gen-grid">
          <div v-for="(item, idx) in results" :key="idx" class="gen-card">
            <img :src="imagePreviewUrl(item.url || item)" alt="" />
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { erpApi } from '@/api/erp'
import { imagePreviewUrl } from '@/api/client'

defineOptions({ name: 'AiImage' })

const prompt = ref('')
const size = ref('1024x1024')
const referenceUrl = ref('')
const generating = ref(false)
const results = ref<any[]>([])

async function runGenerate() {
  if (!prompt.value.trim()) {
    ElMessage.warning('请输入提示词')
    return
  }
  generating.value = true
  try {
    const res = await erpApi.generateAiImage({
      prompt: prompt.value.trim(),
      size: size.value,
      referenceUrl: referenceUrl.value.trim() || undefined,
    })
    if (res.code === 200 && res.data) {
      const list = Array.isArray(res.data.images)
        ? res.data.images
        : res.data.url
          ? [res.data]
          : []
      results.value = [...list, ...results.value]
      ElMessage.success('图片生成成功')
    } else {
      ElMessage.error(res.msg || '生成失败，请先在「AI 模型配置」中配置支持生图的模型')
    }
  } finally {
    generating.value = false
  }
}
</script>

<style scoped>
.ai-img-grid {
  display: grid;
  grid-template-columns: 1fr 1.2fr;
  gap: 10px;
}

.gen-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 10px;
}

.gen-card {
  border: 1px solid var(--erp-border);
  border-radius: 6px;
  overflow: hidden;
  background: var(--erp-surface-subtle);
}

.gen-card img {
  width: 100%;
  aspect-ratio: 1;
  object-fit: contain;
  display: block;
}

@media (max-width: 1024px) {
  .ai-img-grid {
    grid-template-columns: 1fr;
  }
}
</style>
