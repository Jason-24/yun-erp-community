<template>
  <div class="erp-page">
    <div class="erp-card erp-card--table">
      <div class="erp-status-bar">
        <div class="erp-status-tabs">
          <button type="button" class="erp-status-tab" :class="{ 'is-active': tab === 'categories' }" @click="switchTab('categories')">
            {{ t('Ozon 类目库') }}
          </button>
          <button type="button" class="erp-status-tab" :class="{ 'is-active': tab === 'attributes' }" @click="switchTab('attributes')">
            {{ t('类目属性库') }}
          </button>
        </div>
        <div style="display: flex; gap: 8px">
          <el-button size="small" @click="triggerSync('category_tree_sync')">{{ t('同步类目树') }}</el-button>
          <el-button size="small" type="primary" plain @click="triggerSync('category_attrs_sync')">{{ t('同步在用属性') }}</el-button>
        </div>
      </div>

      <!-- Categories Tab -->
      <template v-if="tab === 'categories'">
        <div class="erp-toolbar">
          <div class="erp-toolbar-left">
            <el-input v-model="catQuery.keyword" :placeholder="t('搜索中/俄文类目名或 ID')" clearable style="width: 240px" @keyup.enter="loadCategories(1)" />
            <el-select v-model="catQuery.level" :placeholder="t('全部层级')" clearable style="width: 120px" @change="loadCategories(1)">
              <el-option :label="t('一级类目')" value="1" />
              <el-option :label="t('二级类目')" value="2" />
              <el-option :label="t('三级类型')" value="3" />
            </el-select>
            <el-button type="primary" plain @click="loadCategories(1)">{{ t('查询') }}</el-button>
          </div>
          <span style="font-size: 12px; color: var(--erp-text-muted)">{{ t('共 {catTotal} 条本地类目', { catTotal }) }}</span>
        </div>

        <div class="erp-table-wrap" v-loading="loading">
          <el-table :data="catRows" border stripe height="100%">
            <el-table-column prop="level" :label="t('层级')" width="75" align="center">
              <template #default="{ row }"><el-tag size="small" effect="plain">L{{ row.level }}</el-tag></template>
            </el-table-column>
            <el-table-column prop="description_category_id" label="Category ID" width="130">
              <template #default="{ row }"><span class="mono">{{ row.description_category_id || '—' }}</span></template>
            </el-table-column>
            <el-table-column prop="type_id" label="Type ID" width="110">
              <template #default="{ row }"><span class="mono">{{ row.type_id || '—' }}</span></template>
            </el-table-column>
            <el-table-column prop="category_name_zh" :label="t('中文名称')" min-width="180" />
            <el-table-column prop="category_name_ru" :label="t('俄文名称')" min-width="200" />
          </el-table>
        </div>

        <div class="erp-pagination">
          <span />
          <el-pagination
            v-model:current-page="catQuery.page"
            v-model:page-size="catQuery.pageSize"
            :page-sizes="[30, 50, 100]"
            :total="catTotal"
            layout="sizes, prev, pager, next"
            background
            @current-change="loadCategories()"
            @size-change="loadCategories(1)"
          />
        </div>
      </template>

      <!-- Attributes Tab -->
      <template v-else>
        <div class="erp-toolbar">
          <div class="erp-toolbar-left">
            <el-select v-model="attrQuery.typeId" :placeholder="t('按类目筛选')" clearable filterable style="width: 220px" @change="loadAttributes(1)">
              <el-option v-for="t in typeIds" :key="t.type_id" :label="`${t.category_name} (${t.attr_count})`" :value="String(t.type_id)" />
            </el-select>
            <el-input v-model="attrQuery.keyword" :placeholder="t('搜索属性名 / ID')" clearable style="width: 210px" @keyup.enter="loadAttributes(1)" />
            <el-checkbox v-model="attrQuery.requiredOnly" @change="loadAttributes(1)">{{ t('仅必填') }}</el-checkbox>
            <el-checkbox v-model="attrQuery.dictionaryOnly" @change="loadAttributes(1)">{{ t('仅字典') }}</el-checkbox>
            <el-button type="primary" plain @click="loadAttributes(1)">{{ t('查询') }}</el-button>
          </div>
          <span style="font-size: 12px; color: var(--erp-text-muted)">{{ t('共 {attrTotal} 条属性定义', { attrTotal }) }}</span>
        </div>

        <div class="erp-table-wrap" v-loading="loading">
          <el-table :data="attrRows" border stripe height="100%">
            <el-table-column prop="attribute_id" :label="t('属性 ID')" width="95">
              <template #default="{ row }"><span class="mono">{{ row.attribute_id }}</span></template>
            </el-table-column>
            <el-table-column prop="name" :label="t('属性名称')" min-width="220" />
            <el-table-column prop="category_name" :label="t('所属类目')" min-width="170" />
            <el-table-column prop="attr_type" :label="t('类型')" width="95" align="center" />
            <el-table-column :label="t('必填')" width="75" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.is_required" type="danger" size="small">{{ t('必填') }}</el-tag>
                <span v-else style="color: var(--erp-text-muted)">{{ t('选填') }}</span>
              </template>
            </el-table-column>
            <el-table-column :label="t('字典值')" width="120" align="center">
              <template #default="{ row }">
                <el-button v-if="row.dictionary_id" link type="primary" @click="openDictDrawer(row)">
                  {{ t('查看字典 ({dictionary_id})', { dictionary_id: row.dictionary_id }) }}
                </el-button>
                <span v-else style="color: var(--erp-text-muted)">—</span>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div class="erp-pagination">
          <span />
          <el-pagination
            v-model:current-page="attrQuery.page"
            v-model:page-size="attrQuery.pageSize"
            :page-sizes="[30, 50, 100]"
            :total="attrTotal"
            layout="sizes, prev, pager, next"
            background
            @current-change="loadAttributes()"
            @size-change="loadAttributes(1)"
          />
        </div>
      </template>
    </div>

    <!-- Dictionary Values Drawer -->
    <el-drawer v-model="dictVisible" :title="t('字典可选值 · {name}', { name: activeAttr?.name || '' })" size="520px">
      <div style="display: flex; gap: 8px; margin-bottom: 10px">
        <el-input v-model="dictKeyword" :placeholder="t('搜索字典值...')" clearable @keyup.enter="loadDictValues(1)" />
        <el-button type="primary" plain @click="loadDictValues(1)">{{ t('搜索') }}</el-button>
      </div>
      <el-table :data="dictRows" border size="small" v-loading="dictLoading" height="calc(100vh - 180px)">
        <el-table-column prop="value_id" label="Value ID" width="110">
          <template #default="{ row }"><span class="mono">{{ row.value_id }}</span></template>
        </el-table-column>
        <el-table-column prop="value_zh" :label="t('中文')" />
        <el-table-column prop="value_ru" :label="t('俄文')" />
      </el-table>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { erpApi } from '@/api/erp'

defineOptions({ name: 'OzonData' })

const tab = ref<'categories' | 'attributes'>('categories')
const loading = ref(false)

const catQuery = reactive({ page: 1, pageSize: 50, keyword: '', level: '' })
const catRows = ref<any[]>([])
const catTotal = ref(0)

const typeIds = ref<any[]>([])
const attrQuery = reactive({ page: 1, pageSize: 50, keyword: '', typeId: '', requiredOnly: false, dictionaryOnly: false })
const attrRows = ref<any[]>([])
const attrTotal = ref(0)

const dictVisible = ref(false)
const dictLoading = ref(false)
const activeAttr = ref<any>(null)
const dictKeyword = ref('')
const dictRows = ref<any[]>([])

function switchTab(next: 'categories' | 'attributes') {
  tab.value = next
  if (next === 'categories') loadCategories()
  else loadAttributes()
}

async function loadCategories(page?: number) {
  if (page) catQuery.page = page
  loading.value = true
  try {
    const res = await erpApi.browseOzonCategories(catQuery)
    if (res.code === 200 && res.data) {
      catRows.value = res.data.list || []
      catTotal.value = Number(res.data.total || 0)
    }
  } finally {
    loading.value = false
  }
}

async function loadAttributes(page?: number) {
  if (page) attrQuery.page = page
  loading.value = true
  try {
    const res = await erpApi.browseOzonAttributes(attrQuery)
    if (res.code === 200 && res.data) {
      attrRows.value = res.data.list || []
      attrTotal.value = Number(res.data.total || 0)
    }
  } finally {
    loading.value = false
  }
}

async function openDictDrawer(row: any) {
  activeAttr.value = row
  dictKeyword.value = ''
  dictVisible.value = true
  await loadDictValues(1)
}

async function loadDictValues(page = 1) {
  if (!activeAttr.value) return
  dictLoading.value = true
  try {
    const res = await erpApi.browseOzonAttributeValues({
      dictionaryId: activeAttr.value.dictionary_id,
      typeId: activeAttr.value.type_id || '',
      keyword: dictKeyword.value,
      page,
      pageSize: 60,
    })
    if (res.code === 200 && res.data) {
      dictRows.value = res.data.list || []
    }
  } finally {
    dictLoading.value = false
  }
}

async function triggerSync(jobId: string) {
  const res = await erpApi.runJobNow(jobId, jobId === 'category_attrs_sync' ? { onlyUsed: true } : {})
  if (res.code === 200) ElMessage.success(t('后台同步已提交，可在「定时任务」查看进度'))
  else ElMessage.error(res.msg || t('提交失败'))
}

onMounted(async () => {
  loadCategories(1)
  const res = await erpApi.getOzonDataTypeIds()
  if (res.code === 200) typeIds.value = res.data || []
})
</script>
