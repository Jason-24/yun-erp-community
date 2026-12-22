<template>
  <div class="erp-page">
    <header class="erp-heading">
      <h1>{{ t('Ozon 类目佣金表') }}</h1>
      <div class="erp-heading-actions">
        <input ref="fileInput" type="file" accept=".xlsx,.xls,.csv" style="display: none" @change="handleImport" />
        <el-button type="primary" :loading="importing" @click="fileInput?.click()">
          {{ t('导入官方佣金 Excel') }}
        </el-button>
      </div>
    </header>

    <div class="erp-card erp-card--table">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <el-select
            v-if="versions.length"
            v-model="query.versionId"
            :placeholder="t('选择佣金版本')"
            style="width: 210px; max-width: 100%"
            @change="handleSearch"
          >
            <el-option
              v-for="v in versions"
              :key="v.id"
              :label="v.label || v.filename || v.id"
              :value="v.id"
            />
          </el-select>
          <el-input
            v-model="query.keyword"
            :placeholder="t('搜索类目 / 商品类型名称')"
            clearable
            style="width: 250px; max-width: 100%"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />
          <el-button @click="handleSearch">{{ t('查询') }}</el-button>
        </div>
      </div>

      <div class="erp-table-wrap" v-loading="loading">
        <el-table :data="rows" height="100%">
          <el-table-column prop="category" :label="t('一级/二级类目')" min-width="200" />
          <el-table-column prop="type_name" :label="t('商品类型')" min-width="200">
            <template #default="{ row }">{{ row.type_name || row.product_type || row.name || '-' }}</template>
          </el-table-column>
          <el-table-column :label="t('FBO 佣金')" width="110" align="right">
            <template #default="{ row }">
              <span class="mono">{{ formatPct(row.fbo_rate ?? row.fbo) }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('FBS 佣金')" width="110" align="right">
            <template #default="{ row }">
              <span class="mono">{{ formatPct(row.fbs_rate ?? row.fbs) }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('rFBS 佣金')" width="110" align="right">
            <template #default="{ row }">
              <span class="mono">{{ formatPct(row.rfbs_rate ?? row.rfbs) }}</span>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div class="erp-pagination">
        <span style="font-size: 12px; color: var(--erp-text-muted)">{{ t('共 {total} 条佣金规则', { total }) }}</span>
        <el-pagination
          v-model:current-page="query.page"
          v-model:page-size="query.pageSize"
          :page-sizes="[30, 50, 100]"
          :total="total"
          :layout="wide ? 'sizes, prev, pager, next' : 'prev, pager, next'"
          background
          @current-change="loadList"
          @size-change="handleSearch"
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { erpApi } from '@/api/erp'
import { useProductListLayout } from '@/composables/useProductListLayout'

defineOptions({ name: 'Commissions' })

const { wide } = useProductListLayout()
const loading = ref(false)
const importing = ref(false)
const fileInput = ref<HTMLInputElement>()
const versions = ref<any[]>([])
const rows = ref<any[]>([])
const total = ref(0)

const query = reactive({
  page: 1,
  pageSize: 50,
  keyword: '',
  versionId: '',
})

function formatPct(v: any) {
  if (v === undefined || v === null || v === '') return '—'
  const n = Number(v)
  if (Number.isNaN(n)) return String(v)
  return `${n > 1 ? n.toFixed(1) : (n * 100).toFixed(1)}%`
}

async function loadVersions() {
  const res = await erpApi.getCommissionVersions()
  if (res.code === 200) {
    versions.value = Array.isArray(res.data) ? res.data : res.data?.list || []
    if (versions.value.length && !query.versionId) {
      query.versionId = versions.value[0].id
    }
  }
}

async function loadList() {
  loading.value = true
  try {
    const res = await erpApi.getCommissions(query)
    if (res.code === 200 && res.data) {
      rows.value = res.data.list || []
      total.value = Number(res.data.total || 0)
    }
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  query.page = 1
  loadList()
}

async function handleImport(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  importing.value = true
  try {
    const res = await erpApi.importCommissions(file)
    if (res.code === 200) {
      ElMessage.success(t('佣金表导入成功'))
      await loadVersions()
      await loadList()
    } else {
      ElMessage.error(res.msg || t('导入失败'))
    }
  } finally {
    importing.value = false
  }
}

onMounted(async () => {
  await loadVersions()
  await loadList()
})
</script>
