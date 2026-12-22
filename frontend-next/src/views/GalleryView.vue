<template>
  <div class="erp-page">
    <header class="erp-heading">
      <div class="page-head-title">
        <h1>{{ t('素材图片库') }}</h1>
        <span class="head-count">{{ total }}</span>
      </div>
      <div class="erp-heading-actions">
        <input ref="fileInput" type="file" accept="image/*" multiple style="display: none" @change="handleUpload" />
        <el-button :icon="Refresh" :loading="loading" @click="loadAssets">{{ t('刷新') }}</el-button>
        <el-button type="primary" :loading="uploading" @click="fileInput?.click()">{{ t('上传本地图片') }}</el-button>
      </div>
    </header>

    <div
      class="erp-card erp-card--table gallery-shell"
      :class="{ 'is-dragging': dragging }"
      @dragenter.prevent="onDragEnter"
      @dragover.prevent
      @dragleave.prevent="onDragLeave"
      @drop.prevent="onDrop"
    >
      <div v-if="dragging" class="drop-overlay">
        <strong>{{ t('松开即可上传图片到素材库') }}</strong>
      </div>

      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <el-input v-model="keyword" :placeholder="t('搜索文件名 / 标签')" clearable style="width: 240px; max-width: 100%" @keyup.enter="handleSearch" @clear="handleSearch" />
          <el-button @click="handleSearch">{{ t('查询') }}</el-button>
        </div>
        <span class="head-sub">{{ t('支持拖拽图片到此区域上传，点击缩略图可放大预览') }}</span>
      </div>

      <div class="gallery-scroll" v-loading="loading">
        <div v-if="!assets.length && !loading" class="empty-guide">
          <p>{{ keyword ? t('没有匹配的图片素材') : t('图片库为空，点击右上角或直接拖拽图片上传') }}</p>
          <div class="empty-guide-actions">
            <el-button v-if="keyword" size="small" @click="keyword = ''; handleSearch()">{{ t('重置') }}</el-button>
            <el-button v-else type="primary" size="small" :loading="uploading" @click="fileInput?.click()">{{ t('上传本地图片') }}</el-button>
          </div>
        </div>
        <div v-else class="gallery-grid">
          <div v-for="(item, idx) in assets" :key="item.id || item.url" class="gallery-card">
            <div class="gallery-img-wrap">
              <el-image
                :src="imagePreviewUrl(item.url || item.previewUrl)"
                :preview-src-list="previewUrls"
                :initial-index="idx"
                preview-teleported
                fit="contain"
                loading="lazy"
                class="gallery-image"
              />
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

      <div v-if="total > pageSize" class="erp-pagination">
        <span class="head-sub">{{ t('共 {total} 张图片', { total }) }}</span>
        <el-pagination
          v-model:current-page="page"
          :page-size="pageSize"
          :total="total"
          layout="prev, pager, next"
          background
          @current-change="loadAssets"
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onActivated, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import { imagePreviewUrl } from '@/api/client'

defineOptions({ name: 'Gallery' })

const loading = ref(false)
const uploading = ref(false)
const dragging = ref(false)
let dragDepth = 0
const fileInput = ref<HTMLInputElement>()
const keyword = ref('')
const page = ref(1)
const pageSize = 40
const total = ref(0)
const assets = ref<any[]>([])
const previewUrls = computed(() => assets.value.map((item) => imagePreviewUrl(item.url || item.previewUrl)))

function handleSearch() {
  page.value = 1
  loadAssets()
}

let requestVersion = 0
async function loadAssets() {
  const version = ++requestVersion
  loading.value = true
  try {
    const res = await erpApi.getImageLibrary({ keyword: keyword.value, page: page.value, pageSize })
    if (version !== requestVersion) return
    if (res.code === 200 && res.data) {
      assets.value = res.data.list || res.data.items || []
      total.value = Number(res.data.total ?? assets.value.length)
      page.value = res.data.page ?? page.value
    }
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

async function uploadFiles(files: File[]) {
  const images = files.filter((f) => f.type.startsWith('image/'))
  if (!images.length || uploading.value) return
  uploading.value = true
  try {
    const res = await erpApi.uploadGallery(images)
    if (res.code === 200) {
      ElMessage.success(t('成功上传 {count} 张图片', { count: images.length }))
      page.value = 1
      await loadAssets()
    } else {
      ElMessage.error(res.msg || t('上传失败'))
    }
  } finally {
    uploading.value = false
  }
}

async function handleUpload(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  await uploadFiles(files)
}

function onDragEnter(e: DragEvent) {
  if (!e.dataTransfer?.types?.includes('Files')) return
  dragDepth++
  dragging.value = true
}

function onDragLeave() {
  dragDepth = Math.max(0, dragDepth - 1)
  if (dragDepth === 0) dragging.value = false
}

async function onDrop(e: DragEvent) {
  dragDepth = 0
  dragging.value = false
  const files = Array.from(e.dataTransfer?.files || [])
  await uploadFiles(files)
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
.gallery-shell { position: relative; }
.gallery-shell.is-dragging { border-color: var(--erp-blue); }
.drop-overlay {
  position: absolute;
  inset: 0;
  z-index: 10;
  display: grid;
  place-items: center;
  background: color-mix(in srgb, var(--erp-blue) 10%, var(--erp-surface) 88%);
  border: 2px dashed var(--erp-blue);
  border-radius: var(--erp-radius);
  color: var(--erp-blue);
  font-size: 15px;
  pointer-events: none;
}

.gallery-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 14px;
}

.gallery-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 12px;
}

.gallery-card {
  border: 1px solid var(--erp-border);
  border-radius: 8px;
  overflow: hidden;
  background: var(--erp-surface);
  transition: border-color .14s, box-shadow .14s;
}
.gallery-card:hover {
  border-color: color-mix(in srgb, var(--erp-blue) 45%, var(--erp-border));
  box-shadow: 0 2px 10px rgba(17, 18, 39, 0.05);
}

.gallery-img-wrap {
  height: 154px;
  background: var(--erp-surface-subtle);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}

.gallery-image {
  width: 100%;
  height: 100%;
  cursor: zoom-in;
}

.gallery-meta {
  padding: 8px 10px;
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
