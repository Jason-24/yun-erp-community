<template>
  <div class="erp-page">
    <div class="erp-card erp-card--table">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <strong style="font-size: 14px">{{ t('素材图片库') }}</strong>
          <el-input v-model="keyword" :placeholder="t('搜索文件名 / 标签')" clearable style="width: 220px" @keyup.enter="loadAssets" @clear="loadAssets" />
          <el-button type="primary" plain @click="loadAssets">{{ t('查询') }}</el-button>
        </div>
        <div class="erp-toolbar-right">
          <label class="el-button el-button--primary el-button--small" style="cursor: pointer">
            {{ t('上传本地图片') }}
            <input type="file" accept="image/*" multiple style="display: none" @change="handleUpload" />
          </label>
          <el-button :icon="Refresh" @click="loadAssets">{{ t('刷新') }}</el-button>
        </div>
      </div>

      <div class="gallery-scroll" v-loading="loading">
        <el-empty v-if="!assets.length && !loading" :description="t('图片库为空，点击右上角上传图片')" />
        <div v-else class="gallery-grid">
          <div v-for="item in assets" :key="item.id || item.url" class="gallery-card">
            <div class="gallery-img-wrap">
              <img :src="imagePreviewUrl(item.url || item.previewUrl)" alt="" loading="lazy" />
            </div>
            <div class="gallery-meta">
              <div class="gallery-name" :title="item.filename || item.name || item.url">
                {{ item.filename || item.name || t('图片素材') }}
              </div>
              <div class="gallery-ops">
                <el-button link type="primary" size="small" @click="copyUrl(item.url)">{{ t('复制链接') }}</el-button>
                <el-popconfirm v-if="item.id" :title="t('确定删除该图片？')" @confirm="removeAsset(item.id)">
                  <template #reference>
                    <el-button link type="danger" size="small">{{ t('删除') }}</el-button>
                  </template>
                </el-popconfirm>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { onActivated, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import { imagePreviewUrl } from '@/api/client'

defineOptions({ name: 'Gallery' })

const loading = ref(false)
const keyword = ref('')
const assets = ref<any[]>([])

async function loadAssets() {
  loading.value = true
  try {
    const res = await erpApi.getImageLibrary({ keyword: keyword.value, page: 1, pageSize: 100 })
    if (res.code === 200 && res.data) {
      assets.value = res.data.list || res.data.items || []
    }
  } finally {
    loading.value = false
  }
}

async function handleUpload(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  if (!files.length) return
  loading.value = true
  try {
    const res = await erpApi.uploadGallery(files)
    if (res.code === 200) {
      ElMessage.success(t('成功上传 {count} 张图片', { count: files.length }))
      loadAssets()
    } else {
      ElMessage.error(res.msg || t('上传失败'))
    }
  } finally {
    loading.value = false
  }
}

async function copyUrl(url: string) {
  try {
    await navigator.clipboard.writeText(url)
    ElMessage.success(t('图片链接已复制'))
  } catch {
    ElMessage.warning(t('复制失败'))
  }
}

async function removeAsset(id: number) {
  const res = await erpApi.deleteGalleryAsset(id)
  if (res.code === 200) {
    ElMessage.success(t('已删除'))
    loadAssets()
  } else {
    ElMessage.error(res.msg || t('删除失败'))
  }
}

onActivated(loadAssets)
</script>

<style scoped>
.gallery-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 14px;
}

.gallery-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(165px, 1fr));
  gap: 12px;
}

.gallery-card {
  border: 1px solid var(--erp-border);
  border-radius: 6px;
  overflow: hidden;
  background: var(--erp-surface);
}

.gallery-img-wrap {
  height: 150px;
  background: var(--erp-surface-subtle);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}

.gallery-img-wrap img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.gallery-meta {
  padding: 8px;
  border-top: 1px solid var(--erp-border-light);
}

.gallery-name {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  margin-bottom: 4px;
}

.gallery-ops {
  display: flex;
  justify-content: space-between;
}
</style>
