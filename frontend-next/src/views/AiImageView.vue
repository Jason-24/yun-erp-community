<template>
  <div class="erp-page erp-page--scroll">
    <header class="erp-heading">
      <h1>{{ t('AI 图片') }}</h1>
    </header>
    <AiProviderStatus images />
    <div class="ai-img-grid">
      <div class="erp-card">
        <strong style="font-size: 14px; display: block; margin-bottom: 12px">{{ t('AI 商品图生成') }}</strong>
        <el-form label-position="top" size="small" :disabled="generating">
          <el-form-item :label="t('图片模型')" required>
            <el-input v-model.trim="model" placeholder="gpt-image-1" />
          </el-form-item>
          <el-form-item :label="t('处理方式')">
            <el-select v-model="mode">
              <el-option v-for="(label,k) in modes" :key="k" :value="k" :label="t(label)"/>
            </el-select>
          </el-form-item>
          <el-form-item :label="t('画面提示词')" :required="['create','background'].includes(mode)">
            <el-input
              v-model="prompt"
              type="textarea"
              :rows="5"
              :placeholder="t('描述你想要生成的电商主图 / 场景图，如：极简纯白背景无线蓝牙耳机，柔和棚拍光...')"
            />
          </el-form-item>
          <el-form-item :label="t('画幅尺寸')">
            <el-select v-model="size" style="width: min(280px, 100%)">
              <el-option :label="t('1024 × 1024 (1:1 主图)')" value="1024x1024" />
              <el-option :label="t('1024 × 1536 (2:3 竖图)')" value="1024x1536" />
              <el-option :label="t('1536 × 1024 (3:2 横图)')" value="1536x1024" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('生成数量')">
            <el-input-number v-model="count" :min="1" :max="4" :precision="0" />
          </el-form-item>
          <el-form-item :label="t('参考图 URL')">
            <el-input v-model="referenceUrl" type="textarea" :rows="3" :placeholder="t('可选：粘贴商品原图链接用于重绘/换背景')" />
          </el-form-item>
          <p class="hint">{{ t('每行一个公网参考图，最多 20 行。每张按所选数量分别生成。') }} {{ progress }}</p>
          <p class="hint">{{ referenceUrl.trim() ? t('参考图将发送至当前服务商的 /images/edits 接口，请使用有权处理的公网图片。') : t('图片模型需支持 /images/generations 接口。') }}</p>
          <p class="hint">{{ t('输入内容将发送给当前服务商，生成可能产生费用。') }}</p>
          <el-form-item>
            <el-button type="primary" :loading="generating" @click="runGenerate">{{ t('生成图片并存入图库') }}</el-button>
          </el-form-item>
        </el-form>
      </div>

      <div class="erp-card">
        <div class="preview-heading">
          <strong>{{ t('生成结果预览') }}</strong>
          <router-link to="/gallery">{{ t('图片库') }} →</router-link>
        </div>
        <p v-if="generating" role="status" class="hint">{{ t('正在生成并保存图片，请勿重复提交') }}</p>
        <el-empty v-else-if="!results.length" :description="t('生成的图片会展示在此处，并自动入库「图片库」')" :image-size="64" />
        <div class="gen-grid">
          <div v-for="(item, idx) in results" :key="item.id" class="gen-card">
            <el-image :src="item.url" :preview-src-list="urls" :initial-index="idx" preview-teleported fit="contain"
              :alt="t('AI 商品图生成')" />
            <a :href="item.url" download>{{ t('下载图片') }}</a>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { ref, computed } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { erpApi } from '@/api/erp'
import AiProviderStatus from '@/components/AiProviderStatus.vue'

defineOptions({ name: 'AiImage' })

const prompt = ref('')
const size = ref('1024x1024')
const referenceUrl = ref('')
const mode=ref('create'),progress=ref('')
const modes={create:'生成主图',cutout:'透明抠图',background:'替换背景',translate:'图片翻译为俄文'}
const instructions:Record<string,string>={
  create:'', cutout:'Remove the background. Preserve the product exactly. Transparent PNG. ',
  background:'Keep the product unchanged. Replace the background only. ',
  translate:'Translate all marketing text into Russian. Preserve product, layout, brands, numbers and units. '
}
const generating = ref(false)
const model = ref('gpt-image-1')
const count = ref(1)
const results = ref<Array<{ id: string; url: string }>>([])
const urls = computed(() => results.value.map(item => item.url))

async function runGenerate() {
  if (generating.value) return
  if (['create','background'].includes(mode.value) && !prompt.value.trim()) return ElMessage.warning(t('请输入提示词'))
  if (!model.value) return ElMessage.warning(t('请输入图片模型名称'))
  if (!count.value) return ElMessage.warning(t('每次可生成 1 至 4 张图片'))
  const inputs=referenceUrl.value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean)
  if(!inputs.length && mode.value!=='create')return ElMessage.warning(t('请填写参考图'))
  if(inputs.length>20)return ElMessage.warning(t('最多 20 行'))
  if(!inputs.length)inputs.push('')
  if(inputs.length>1 && !await ElMessageBox.confirm(t('确认生成图片，可能产生费用。')+' × '+inputs.length*count.value,t('生成主图')).catch(()=>false))return
  generating.value = true
  try {
    for(const [index,url] of inputs.entries()){
    progress.value=(index+1)+' / '+inputs.length
    const res = await erpApi.generateAiImage({
      prompt: instructions[mode.value]+prompt.value.trim(), model: model.value, count: count.value, size: size.value,
      referenceUrl: url || undefined, transparent: mode.value==='cutout'||undefined,
    })
    if (res.code !== 200) return ElMessage.error(res.msg || t('AI 生成失败'))
    const saved = res.data?.assets?.filter(item => item.url) || []
    if (!saved.length) return ElMessage.error(t('模型未返回可保存的图片'))
    results.value = [...saved, ...results.value]
    const message = t('已保存 {saved} / {count} 张图片', { saved: saved.length, count: count.value })
    if (saved.length < count.value) ElMessage.warning(message)
    else ElMessage.success(message)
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

a { color: var(--erp-blue); text-decoration:none; }
.preview-heading { display:flex; justify-content:space-between; gap:12px; margin-bottom:14px; font-size:14px; }
.hint { font-size:12px; color:var(--erp-text-secondary); overflow-wrap:anywhere; line-height:1.6; }
.ai-img-grid > div { min-width:0; }
.gen-card a { display:block; text-align:center; padding:8px; }
.gen-card .el-image {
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
