<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <div class="erp-page record-list" :class="{ 'is-compact': appStore.compactRows }">
    <div class="erp-card erp-card--table">
      <div class="erp-status-bar">
        <div class="erp-status-tabs">
          <button
            v-for="tab in statusTabs"
            :key="tab.value"
            type="button"
            class="erp-status-tab"
            :class="{ 'is-active': query.status === tab.value }"
            :aria-pressed="query.status === tab.value"
            @click="switchStatus(tab.value)"
          >
            <span>{{ tab.label }}</span>
            <span class="erp-tab-count">{{ tab.count }}</span>
          </button>
        </div>
        <div class="list-actions">
          <ListDisplay />
          <el-button :icon="Refresh" :loading="loading" @click="loadRecords">{{ t('刷新列表') }}</el-button>
        </div>
      </div>

      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <el-input
            v-model="query.keyword"
            :placeholder="t('搜索标题 / SKU / Offer ID / 错误原因')"
            clearable
            class="product-filter"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          >
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-button @click="handleSearch">{{ t('查询') }}</el-button>
          <el-button text :disabled="!query.status && !query.keyword" @click="resetFilters">{{ t('重置') }}</el-button>
        </div>
        <div v-if="selectedIds.length" class="erp-toolbar-right">
          <el-button
            type="primary"
            plain
            v-if="canSubmit"
            :loading="submitting"
            @click="handleBatchSubmit"
          >
            {{ t('批量重提 ({count})', { count: selectedIds.length }) }}
          </el-button>
          <el-button
            type="danger"
            plain
            v-if="canDelete"
            @click="handleBatchDelete"
          >
            {{ t('批量删除') }}
          </el-button>
        </div>
      </div>

      <div class="erp-table-wrap" v-loading="loading">
        <div v-if="compactList" class="mobile-reports">
          <article v-for="row in rows" :key="row.id">
            <ProductThumb v-if="appStore.productPhotos" :src="row.image" />
            <div>
              <button class="erp-prod-title" :disabled="!row.productId || !session.can('products.read')" @click="openProduct(row.productId)">{{ row.title || t('未命名商品') }}</button>
              <small>{{ [row.storeName, row.offerId, displayTime(row.updatedAt || row.createdAt)].filter(Boolean).join(' · ') }}</small>
            </div>
            <el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
            <p v-if="row.error || row.failReason">{{ row.error || row.failReason }}</p>
            <div v-if="canSubmit || canDelete || (row.productId && session.can('products.write'))" class="mobile-card-actions">
              <el-button v-if="row.productId && session.can('products.write')" link size="small" type="primary"
                @click="router.push(`/collect/edit/${row.productId}`)">{{ t('改资料') }}</el-button>
              <el-button v-if="canSubmit" link size="small" type="primary" @click="handleRefresh(row.id)">{{ t('复核') }}</el-button>
              <el-button v-if="canSubmit" :disabled="submitting" link size="small" type="success" @click="handleSubmit(row.id)">{{ t('重提') }}</el-button>
              <el-popconfirm v-if="canDelete" :title="t('确定删除该条上架记录？')" @confirm="handleDelete(row.id)">
                <template #reference>
                  <el-button link size="small" type="danger">{{ t('删除') }}</el-button>
                </template>
              </el-popconfirm>
            </div>
          </article>
          <p v-if="!loading && !rows.length">{{ t('暂无上架记录') }}</p>
        </div>
        <el-table v-else :data="rows" height="100%" row-key="id" @selection-change="onSelectionChange">
          <el-table-column v-if="canSubmit || canDelete" type="selection" width="42" align="center" :fixed="wide" />
          <el-table-column :label="t('商品信息')" min-width="290" :fixed="wide">
            <template #default="{ row }">
              <div class="erp-prod-cell">
                <ProductThumb v-if="appStore.productPhotos" :src="row.image" />
                <div class="erp-prod-info">
                  <button class="erp-prod-title" :disabled="!row.productId || !session.can('products.read')" @click="openProduct(row.productId)">
                    {{ row.title || t('未命名商品') }}
                  </button>
                  <div class="erp-prod-meta">
                    <CopyChip v-if="row.offerId" :text="row.offerId" />
                    <span v-if="row.storeName">{{ row.storeName }}</span>
                  </div>
                </div>
              </div>
            </template>
          </el-table-column>

          <el-table-column :label="t('售价')" width="110" align="right">
            <template #default="{ row }">
              <span class="mono">{{ row.price == null ? '—' : currencySymbol(row.currency) + Number(row.price).toLocaleString(locale) }}</span>
            </template>
          </el-table-column>

          <el-table-column :label="t('状态')" width="105" align="center">
            <template #default="{ row }">
              <el-tag :type="statusType(row.status)" size="small" effect="light">
                {{ statusLabel(row.status) }}
              </el-tag>
            </template>
          </el-table-column>

          <el-table-column :label="t('平台反馈 / 失败原因')" min-width="240">
            <template #default="{ row }">
              <div v-if="row.error || row.failReason" class="err-text">
                {{ row.error || row.failReason }}
              </div>
              <span v-else style="color: var(--erp-text-muted); font-size: 12px">
                {{ row.status === 'published' ? t('已成功同步到 Ozon') : '—' }}
              </span>
            </template>
          </el-table-column>

          <el-table-column :label="t('更新时间')" width="128">
            <template #default="{ row }">
              <span class="mono" style="font-size: 12px; color: var(--erp-text-muted)">
                {{ displayTime(row.updatedAt || row.createdAt) }}
              </span>
            </template>
          </el-table-column>

          <el-table-column v-if="canSubmit || canDelete || session.can('products.write')" :label="t('操作')" width="210" :fixed="wide ? 'right' : false" align="center">
            <template #default="{ row }">
              <el-button v-if="row.productId && session.can('products.write')" link type="primary" @click="router.push(`/collect/edit/${row.productId}`)">
                {{ t('改资料') }}
              </el-button>
              <el-button v-if="canSubmit" link type="primary" @click="handleRefresh(row.id)">{{ t('复核') }}</el-button>
              <el-button v-if="canSubmit" :disabled="submitting" link type="success" @click="handleSubmit(row.id)">{{ t('重提') }}</el-button>
              <el-popconfirm v-if="canDelete" :title="t('确定删除该条上架记录？')" @confirm="handleDelete(row.id)">
                <template #reference>
                  <el-button link type="danger">{{ t('删除') }}</el-button>
                </template>
              </el-popconfirm>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div class="erp-pagination">
        <span style="font-size: 12px; color: var(--erp-text-muted)">{{ t('共 {total} 条上架记录', { total }) }}</span>
        <el-pagination
          v-model:current-page="query.page"
          v-model:page-size="query.pageSize"
          :page-sizes="[20, 30, 50, 100]"
          :total="total"
          :layout="wide ? 'sizes, prev, pager, next, jumper' : 'prev, pager, next'"
          background
          @current-change="loadRecords"
          @size-change="handleSearch"
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { locale, t } from '@/i18n'
import { computed, reactive, ref } from 'vue'
import { displayTime } from '@/composables/workbenchTime'
import { useProductListLayout } from '@/composables/useProductListLayout'
import { usePagedList } from '@/composables/usePagedList'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, Search } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import ProductThumb from '@/components/ProductThumb.vue'
import CopyChip from '@/components/CopyChip.vue'
import ListDisplay from '@/components/ListDisplay.vue'
import { currencySymbol } from '@/api/client'
import { useAppStore } from '@/stores/app'

defineOptions({ name: 'Publish' })

const router = useRouter()
const { session, wide, compactList } = useProductListLayout()
const canSubmit = computed(() => session.can('publish.submit'))
const canDelete = computed(() => session.can('publish.delete'))
function openProduct(id: string) {
  if (!session.can('products.write')) router.push({ path:'/collect', query:{ product:id, keyword:'' } })
  else router.push('/collect/edit/' + encodeURIComponent(id))
}
const appStore = useAppStore()

const selectedIds = ref<string[]>([])

const query = reactive({
  page: 1,
  pageSize: 30,
  status: '',
  keyword: '',
})

const statusTabs = computed(() => [
  { label: t('全部记录'), value: '', count: stats.value.total ?? total.value },
  { label: t('待提交'), value: 'pending', count: stats.value.pending ?? 0 },
  { label: t('发布中'), value: 'processing', count: stats.value.processing ?? 0 },
  { label: t('已上架'), value: 'published', count: stats.value.published ?? 0 },
  { label: t('失败/警告'), value: 'attention', count: (stats.value.failed ?? 0) + (stats.value.published_with_errors ?? 0) },
])

function statusLabel(s?: string) {
  const m: Record<string, string> = {
    pending: t('待提交'),
    processing: t('发布中'),
    publishing: t('发布中'),
    published: t('已上架'),
    published_with_errors: t('已上架有误'),
    warning: t('有警告'),
    failed: t('失败'),
  }
  return m[s || ''] || s || '-'
}

function statusType(s?: string): any {
  if (s === 'published') return 'success'
  if (s === 'failed') return 'danger'
  if (s === 'warning' || s === 'published_with_errors') return 'warning'
  if (s === 'processing' || s === 'publishing') return 'primary'
  return 'info'
}

const { rows, total, stats, loading, applyFilters: handleSearch, load: loadRecords } = usePagedList(
  query,
  async (signal, storeId) => [await erpApi.getPublishRecords({ ...query, storeId }, signal)],
  () => appStore.activeStorePk === null ? null : appStore.activeStoreId,
)

function switchStatus(v: string) {
  query.status = v
  handleSearch()
}

function resetFilters() {
  query.keyword = ''
  query.status = ''
  handleSearch()
}

function onSelectionChange(list: any[]) {
  selectedIds.value = list.map((i) => i.id)
}

async function handleRefresh(id: string) {
  const res = await erpApi.refreshPublishRecord(id)
  if (res.code === 200) {
    ElMessage.info(res.msg || t('复核完成'))
    loadRecords()
  } else {
    ElMessage.error(res.msg || t('刷新失败'))
  }
}

const submitting = ref(false)
function handleSubmit(id: string) {
  return resubmit([id])
}
function handleBatchSubmit() {
  return resubmit([...selectedIds.value])
}
async function resubmit(ids: string[]) {
  if (submitting.value || !ids.length) return
  const selected = rows.value.filter(row => ids.includes(row.id))
  const shops = new Map<string, number>()
  for (const row of selected) {
    const shop = [row.storeName, row.storeId].filter(Boolean).join(' · ') || t('缺少目标店铺')
    shops.set(shop, (shops.get(shop) || 0) + 1)
  }
  const summary = [...shops].map(([shop, count]) => shop + '（' + count + t(' 条）')).join('、')
  const ok = await ElMessageBox.confirm(t('按原店铺重新提交，可能更新线上商品。') + summary, t('确认重提'), { type: 'warning' }).catch(() => false)
  if (!ok) return
  submitting.value = true
  const res = await erpApi.batchSubmitPublishRecords(ids)
  submitting.value = false
  if (!res.data?.results) return ElMessage.error(res.code < 0 ? t('结果待确认，请先查看任务中心') : res.msg)
  const failures = res.data.results.filter((r: any) => r.status !== 'submitted')
  if (failures.length) {
    const reasons = failures.map((r: any) => r.id + ' ' + r.error)
    await ElMessageBox.alert([res.msg, ...reasons].join('；'), t('重提结果'), { type: 'warning' }).catch(() => {})
  } else ElMessage.success(res.msg)
  loadRecords()
}

async function handleDelete(id: string) {
  const res = await erpApi.deletePublishRecord(id)
  if (res.code === 200) {
    ElMessage.success(t('已删除'))
    loadRecords()
  } else {
    ElMessage.error(res.msg || t('删除失败'))
  }
}

async function handleBatchDelete() {
  try {
    await ElMessageBox.confirm(t('确定删除选中的 {count} 条记录？', { count: selectedIds.value.length }), t('批量删除'), { type: 'warning' })
  } catch {
    return
  }
  const res = await erpApi.batchDeletePublishRecords(selectedIds.value)
  if (res.code === 200) {
    ElMessage.success(t('批量删除成功'))
    loadRecords()
  } else {
    ElMessage.error(res.msg || t('批量删除失败'))
  }
}

</script>

<style scoped>
.err-text {
  font-size: 12px;
  color: var(--erp-red);
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
