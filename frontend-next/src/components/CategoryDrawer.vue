<template>
  <el-drawer
    :model-value="modelValue"
    :title="t('选择 Ozon 商品类目')"
    size="620px"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <div class="cat-drawer-body" v-loading="loading">
      <div class="cat-search-bar">
        <el-input
          v-model="keyword"
          :placeholder="t('搜索一级 / 二级 / 三级类目名称（支持中俄文）')"
          clearable
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button @click="loadTree(true)">{{ t('刷新类目树') }}</el-button>
      </div>

      <el-alert v-if="loadError" :title="loadError" type="warning" :closable="false" show-icon>
        <template v-if="credentialsRequired && session.canManage" #default>
          <el-button link type="primary" @click="openStores">{{ t('前往店铺管理') }}</el-button>
        </template>
      </el-alert>

      <!-- Flat search results when typing keyword -->
      <div v-if="keyword.trim() && (tree.length || !loadError)" class="cat-flat-list">
        <el-empty v-if="!filteredFlat.length" :description="t('未找到匹配类目')" :image-size="60" />
        <div
          v-for="item in filteredFlat.slice(0, 120)"
          :key="`${item.description_category_id}_${item.type_id}`"
          class="cat-flat-item"
          @click="choose(item)"
        >
          <div class="cat-flat-path">{{ item.label }}</div>
          <span class="mono cat-flat-ids">Cat {{ item.description_category_id }} / Type {{ item.type_id }}</span>
        </div>
      </div>

      <!-- 3-Level Cascade Columns -->
      <div v-else-if="tree.length || !loadError" class="cat-columns">
        <div class="cat-col">
          <div class="cat-col-title">{{ t('一级类目 ({count})', { count: tree.length }) }}</div>
          <div class="cat-col-list">
            <div
              v-for="l1 in tree"
              :key="l1.description_category_id || l1.category_name"
              class="cat-col-item"
              :class="{ 'is-active': selectedL1 === l1 }"
              @click="selectL1(l1)"
            >
              {{ l1.category_name || l1.name_zh || l1.name }}
            </div>
          </div>
        </div>

        <div class="cat-col">
          <div class="cat-col-title">{{ t('二级类目 ({count})', { count: l2List.length }) }}</div>
          <div class="cat-col-list">
            <div
              v-for="l2 in l2List"
              :key="l2.description_category_id || l2.category_name"
              class="cat-col-item"
              :class="{ 'is-active': selectedL2 === l2 }"
              @click="selectL2(l2)"
            >
              {{ l2.category_name || l2.name_zh || l2.name }}
            </div>
          </div>
        </div>

        <div class="cat-col">
          <div class="cat-col-title">{{ t('三级商品类型 ({count})', { count: l3List.length }) }}</div>
          <div class="cat-col-list">
            <div
              v-for="l3 in l3List"
              :key="l3.type_id || l3.type_name"
              class="cat-col-item"
              @click="chooseL3(l3)"
            >
              {{ l3.type_name || l3.name_zh || l3.name }}
            </div>
          </div>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useSessionStore } from '@/stores/session'
import { Search } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{
  (e: 'update:modelValue', v: boolean): void
  (e: 'select', payload: { description_category_id: number; type_id: number; label: string; typeName: string }): void
}>()

const router = useRouter()
const session = useSessionStore()
const loadError = ref('')
const credentialsRequired = ref(false)
const loading = ref(false)
const keyword = ref('')
const tree = ref<any[]>([])
const selectedL1 = ref<any>(null)
const selectedL2 = ref<any>(null)

const l2List = computed(() => selectedL1.value?.children || [])
const l3List = computed(() => selectedL2.value?.children || [])

const flatItems = computed(() => {
  const out: Array<{ description_category_id: number; type_id: number; label: string; typeName: string; search: string }> = []
  for (const l1 of tree.value) {
    const n1 = l1.category_name || l1.name_zh || l1.name || ''
    for (const l2 of l1.children || []) {
      const n2 = l2.category_name || l2.name_zh || l2.name || ''
      const catId = Number(l2.description_category_id || l1.description_category_id || 0)
      for (const l3 of l2.children || []) {
        const n3 = l3.type_name || l3.name_zh || l3.name || ''
        const typeId = Number(l3.type_id || 0)
        if (!catId || !typeId) continue
        const label = [n1, n2, n3].filter(Boolean).join(' / ')
        out.push({
          description_category_id: catId,
          type_id: typeId,
          label,
          typeName: n3,
          search: `${label} ${l3.name_ru || ''} ${l2.name_ru || ''} ${catId} ${typeId}`.toLowerCase(),
        })
      }
    }
  }
  return out
})

const filteredFlat = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return []
  return flatItems.value.filter((i) => i.search.includes(kw))
})

function openStores() {
  emit('update:modelValue', false)
  router.push('/store-manage')
}

async function loadTree(refresh = false) {
  if (loading.value || (tree.value.length && !refresh)) return
  loading.value = true
  loadError.value = ''
  credentialsRequired.value = false
  try {
    const res = await erpApi.getCategories(refresh)
    if (res.code === 200) {
      tree.value = res.data?.tree || res.data?.categories || res.data || []
      if (tree.value.length && !selectedL1.value) {
        selectedL1.value = tree.value[0]
        selectedL2.value = selectedL1.value?.children?.[0] || null
      }
    } else {
      credentialsRequired.value = res.code === 409 || res.code === 401
      loadError.value = credentialsRequired.value && !session.canManage
        ? t('无法读取 Ozon 类目，请联系管理员检查店铺 API 凭证。')
        : res.msg || t('加载类目树失败')
    }
  } finally {
    loading.value = false
  }
}

function selectL1(l1: any) {
  selectedL1.value = l1
  selectedL2.value = l1?.children?.[0] || null
}

function selectL2(l2: any) {
  selectedL2.value = l2
}

function chooseL3(l3: any) {
  const n1 = selectedL1.value?.category_name || selectedL1.value?.name_zh || ''
  const n2 = selectedL2.value?.category_name || selectedL2.value?.name_zh || ''
  const n3 = l3.type_name || l3.name_zh || l3.name || ''
  const catId = Number(selectedL2.value?.description_category_id || selectedL1.value?.description_category_id || l3.description_category_id || 0)
  const typeId = Number(l3.type_id || 0)
  choose({
    description_category_id: catId,
    type_id: typeId,
    label: [n1, n2, n3].filter(Boolean).join(' / '),
    typeName: n3,
  })
}

function choose(item: { description_category_id: number; type_id: number; label: string; typeName: string }) {
  emit('select', item)
  emit('update:modelValue', false)
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) loadTree(false)
  }
)
</script>

<style scoped>
.cat-drawer-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
}

.cat-search-bar {
  display: flex;
  gap: 8px;
}

.cat-flat-list {
  flex: 1;
  overflow-y: auto;
  border: 1px solid var(--erp-border);
  border-radius: 6px;
}

.cat-flat-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 9px 12px;
  border-bottom: 1px solid var(--erp-border-light);
  cursor: pointer;
}

.cat-flat-item:hover {
  background: var(--el-color-primary-light-9);
}

.cat-flat-path {
  font-size: 13px;
  color: var(--erp-text);
}

.cat-flat-ids {
  font-size: 11px;
  color: var(--erp-text-muted);
}

.cat-columns {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border: 1px solid var(--erp-border);
  border-radius: 6px;
  overflow: hidden;
}

.cat-col {
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-right: 1px solid var(--erp-border-light);
}

.cat-col:last-child {
  border-right: none;
}

.cat-col-title {
  padding: 8px 10px;
  font-size: 12px;
  font-weight: 600;
  background: var(--erp-surface-subtle);
  border-bottom: 1px solid var(--erp-border-light);
  color: var(--erp-text-secondary);
}

.cat-col-list {
  flex: 1;
  overflow-y: auto;
}

.cat-col-item {
  padding: 8px 10px;
  font-size: 12.5px;
  cursor: pointer;
  border-bottom: 1px solid var(--erp-border-light);
}

.cat-col-item:hover {
  background: var(--erp-surface-subtle);
}

.cat-col-item.is-active {
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-weight: 600;
}
</style>
