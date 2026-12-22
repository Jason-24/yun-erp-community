<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <section class="erp-page record-list collect" :aria-label="t('采集箱')" :class="{ 'is-compact': appStore.compactRows }">
    <div class="erp-card erp-card--table">
      <div class="erp-status-bar">
        <div class="erp-status-tabs">
          <button v-for="tab in statusTabs" :key="tab.value" type="button" class="erp-status-tab"
            :class="{ 'is-active': activeFilter === tab.value }" :aria-pressed="activeFilter === tab.value"
            @click="switchStatus(tab.value)">
            {{ t(tab.label) }}
            <span v-if="!tab.value" class="erp-tab-count">{{ stats.total ?? total }}</span>
          </button>
        </div>
        <div class="list-actions">
          <DraftTools v-if="session.canManage" :ids="selectedIds" @saved="loadProducts"/>
          <ListDisplay />
          <el-button :icon="Refresh" :loading="loading" @click="loadProducts">{{ t('刷新') }}</el-button>
          <el-button v-if="!readOnly" type="primary" :icon="Plus" @click="createManualProduct">{{ t('新建商品') }}</el-button>
        </div>
      </div>

      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <el-input v-model="query.keyword" :placeholder="t('搜索商品、SKU、货源编号或类目')" clearable
            class="product-filter" @keyup.enter="handleSearch" @clear="handleSearch">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-button @click="handleSearch">{{ t('查询') }}</el-button>
          <el-button text :disabled="!query.keyword && !activeFilter" @click="resetFilters">{{ t('重置') }}</el-button>
        </div>
      </div>

      <div class="erp-table-wrap" v-loading="loading">
        <div v-if="compactList" class="mobile-products" :class="{ 'without-photos': !appStore.productPhotos }">
          <div v-for="row in rows" :key="row.id" class="mobile-product-item">
            <button type="button" class="mobile-product" @click="openEditor(row)">
              <ProductThumb v-if="appStore.productPhotos" :src="row.images?.[0]" />
              <span class="stack">
                <strong class="erp-prod-title">{{ row.title || t('未命名商品') }}</strong>
                <small>{{ row.sku || row.category || t('未设置类目') }}</small>
              </span>
              <span class="stack mobile-price">
                <strong>{{ priceOf(row) }}</strong>
                <span class="state" :class="statusTagType(row.publishStatus || row.status)">{{ statusLabel(row.publishStatus || row.status) }}</span>
              </span>
            </button>
            <div v-if="canPublish || canDelete" class="mobile-product-ops">
              <el-button v-if="canPublish" link size="small" type="primary" @click="openPublishDialog([row.id])">{{ t('上架') }}</el-button>
              <el-popconfirm v-if="canDelete" :title="t('确定删除该采集商品？')" @confirm="handleDelete(row.id)">
                <template #reference><el-button link size="small" class="remove">{{ t('删除') }}</el-button></template>
              </el-popconfirm>
            </div>
          </div>
          <div v-if="!loading && !rows.length" class="empty-guide">
            <p>{{ query.keyword || activeFilter ? t('没有符合条件的商品') : t('暂无采集商品') }}</p>
            <div class="empty-guide-actions">
              <el-button v-if="query.keyword || activeFilter" size="small" @click="resetFilters">{{ t('清空筛选') }}</el-button>
              <el-button v-else-if="!readOnly" type="primary" size="small" :icon="Plus" @click="createManualProduct">{{ t('新建商品') }}</el-button>
            </div>
          </div>
        </div>
        <el-table v-else :data="rows" height="100%" row-key="id" @selection-change="onSelectionChange">
          <template #empty>
            <div class="empty-guide">
              <p v-if="query.keyword || activeFilter">{{ t('没有符合条件的商品') }}</p>
              <p v-else>{{ t('暂无采集商品') }}</p>
              <small v-if="!query.keyword && !activeFilter && !readOnly">{{ t('可通过浏览器扩展一键采集货源，或直接手动新建商品。') }}</small>
              <div class="empty-guide-actions">
                <el-button v-if="query.keyword || activeFilter" size="small" @click="resetFilters">{{ t('清空筛选') }}</el-button>
                <el-button v-else-if="!readOnly" type="primary" size="small" :icon="Plus" @click="createManualProduct">{{ t('新建商品') }}</el-button>
              </div>
            </div>
          </template>
          <el-table-column v-if="canPublish || canDelete" type="selection" width="44" align="center" :fixed="wide" />
          <el-table-column :label="t('商品信息')" min-width="285" :fixed="wide">
            <template #default="{ row }">
              <div class="erp-prod-cell">
                <ProductThumb v-if="appStore.productPhotos" :src="row.images?.[0]" />
                <div class="erp-prod-info">
                  <button class="erp-prod-title" @click="openEditor(row)">{{ row.title || t('未命名商品') }}</button>
                  <div class="erp-prod-meta">
                    <span v-if="row.storeId || session.canManage">{{ storeLabel(row) }}</span>
                    <CopyChip v-if="row.sku || row.sourceId" :text="row.sku || '#' + row.sourceId" />
                    <span>{{ t('{skuCount} 个 SKU', { skuCount: row.skuCount || 1 }) }}</span>
                    <a v-if="row.sourceLink && row.sourceLink !== '#'" :href="row.sourceLink" target="_blank" rel="noopener noreferrer">{{ t('货源 ↗') }}</a>
                    <span v-else-if="row.platform && row.platform !== 'manual'">{{ row.platform }}</span>
                  </div>
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column :label="t('Ozon 类目')" min-width="148">
            <template #default="{ row }">
              <div class="stack">
                <span class="cat-label" :title="row.categoryMatch?.label || row.category">{{ row.categoryMatch?.label || row.category || t('未设置类目') }}</span>
                <small>{{ row.descriptionCategoryId || row.categoryMatch?.matched ? t('已匹配') : t('待匹配') }}</small>
              </div>
            </template>
          </el-table-column>
          <el-table-column :label="t('售价')" width="128" align="right">
            <template #default="{ row }">
              <div class="stack">
                <strong>{{ priceOf(row) }}</strong>
                <small v-if="row.sourcePrice != null">{{ t('货源 ¥{value}', { value: Number(row.sourcePrice).toLocaleString(locale) }) }}</small>
              </div>
            </template>
          </el-table-column>
          <el-table-column :label="t('发布状态')" width="128" align="center">
            <template #default="{ row }">
              <span class="state" :class="statusTagType(row.publishStatus || row.status)">{{ statusLabel(row.publishStatus || row.status) }}</span>
            </template>
          </el-table-column>
          <el-table-column v-if="!readOnly" :label="t('备注')" min-width="120">
            <template #default="{ row }">
              <el-popover placement="top" :width="260" trigger="click">
                <template #reference>
                  <button class="inline-note" :class="{ 'is-empty': !row.note }">{{ row.note || t('+ 添加备注') }}</button>
                </template>
                <el-input v-model="noteDrafts[row.id]" type="textarea" :rows="3" :placeholder="t('输入内部备注')"
                  @focus="noteDrafts[row.id] = noteDrafts[row.id] ?? (row.note || '')" />
                <div style="margin-top: 8px; text-align: right">
                  <el-button type="primary" size="small" @click="saveInlineNote(row)">{{ t('保存备注') }}</el-button>
                </div>
              </el-popover>
            </template>
          </el-table-column>
          <el-table-column :label="t('采集时间')" width="138">
            <template #default="{ row }">
              <span class="time-text">{{ displayTime(row.claimedAt || row.createdAt) }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('操作')" :width="canDelete || canPublish ? (readOnly ? 180 : 196) : 136" :fixed="wide ? 'right' : false" align="center">
            <template #default="{ row }">
              <div class="row-actions">
                <el-button v-if="!readOnly" link @click="showDetail(String(row.id))">{{ t('速览') }}</el-button>
                <el-button link type="primary" @click="openEditor(row)">{{ readOnly ? t('查看详情') : t('编辑') }}</el-button>
                <template v-if="canPublish || canDelete">
                  <el-button v-if="canPublish" link type="primary" @click="openPublishDialog([row.id])">{{ t('上架') }}</el-button>
                  <el-popconfirm v-if="canDelete" :title="t('确定删除该采集商品？')" @confirm="handleDelete(row.id)">
                    <template #reference><el-button link class="remove">{{ t('删除') }}</el-button></template>
                  </el-popconfirm>
                </template>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div v-if="selectedIds.length" class="erp-batch-dock">
        <span class="dock-count">{{ t('已选') }} {{ selectedIds.length }} {{ t('件') }}</span>
        <el-button v-if="session.canManage" size="small" @click="assignStoreId = ''; assignOpen = true">{{ t('分配店铺') }}</el-button>
        <el-button v-if="canPublish" type="primary" plain size="small" @click="openPublishDialog(selectedIds)">{{ t('批量上架') }}</el-button>
        <el-button v-if="canDelete" type="danger" plain size="small" @click="handleBatchDelete">{{ t('批量删除') }}</el-button>
      </div>

      <div class="erp-pagination">
        <span>{{ activeFilter || query.keyword ? t('共 {total} 件符合条件', { total }) : t('共 {total} 件商品', { total }) }}</span>
        <el-pagination v-model:current-page="query.page" v-model:page-size="query.pageSize"
          :page-sizes="[20, 30, 50, 100]" :total="total" :layout="wide ? 'sizes, prev, pager, next, jumper' : 'prev, pager, next'"
          background @current-change="loadProducts" @size-change="handleSearch" />
      </div>
    </div>

    <el-drawer v-model="detailOpen" :title="t('商品详情')" size="min(460px, 95vw)" @closed="closeDetail">
      <div v-loading="detailLoading" style="min-height: 180px">
        <template v-if="detail">
          <div class="detail-summary">
            <ProductThumb :src="detail.images?.[0]" />
            <div>
              <h2>{{ detail.title }}</h2>
              <CopyChip v-if="detail.sku" :text="detail.sku" />
            </div>
          </div>
          <dl class="detail-fields">
            <dt>{{ t('发布状态') }}</dt><dd><span class="state" :class="statusTagType(detail.publishStatus || detail.status)">{{ statusLabel(detail.publishStatus || detail.status) }}</span></dd>
            <dt>{{ t('商品类目') }}</dt><dd>{{ detail.category || t('未选择') }}</dd>
            <dt>{{ t('售价') }}</dt><dd class="mono">{{ priceOf(detail) }}</dd>
            <dt>{{ t('库存') }}</dt><dd class="mono">{{ detail.stock ?? '—' }}</dd>
            <dt>{{ t('重量') }}</dt><dd class="mono">{{ detail.weight != null ? detail.weight + ' g' : '—' }}</dd>
            <dt>{{ t('采集时间') }}</dt><dd class="mono">{{ displayTime(detail.createdAt) }}</dd>
            <template v-if="detail.note"><dt>{{ t('备注') }}</dt><dd>{{ detail.note }}</dd></template>
          </dl>
          <div class="detail-actions">
            <el-button v-if="!readOnly" type="primary" @click="detailOpen = false; router.push('/collect/edit/' + encodeURIComponent(detail.id))">
              {{ t('进入完整编辑') }}
            </el-button>
            <el-button v-if="canPublish" @click="detailOpen = false; openPublishDialog([detail.id])">{{ t('上架') }}</el-button>
            <el-button v-if="session.can('publish.read') && detail.publishStatus === 'failed'" type="primary" plain @click="showIssue">{{ t('查看上架反馈') }}</el-button>
          </div>
        </template>
        <p v-else-if="!detailLoading">{{ t('找不到该商品，请刷新采集箱。') }}</p>
      </div>
    </el-drawer>

    <!-- Store Select Dialog for Publishing -->
    <el-dialog v-if="session.canManage" v-model="assignOpen" :title="t('分配店铺')" width="min(440px, 94vw)">
      <p>{{ t('将 {count} 件商品分配给目标店铺，已有的上架记录保持不变。关联多家店铺的商品，需要拥有全部相关店铺的权限才能访问。', { count: selectedIds.length }) }}</p>
      <el-select v-model="assignStoreId" :placeholder="t('请选择目标店铺')" filterable>
        <el-option v-for="shop in appStore.stores" :key="shop.id" :label="shop.alias + ' · ' + shop.store_id"
          :value="String(shop.store_id)" />
      </el-select>
      <template #footer>
        <el-button @click="assignOpen = false">{{ t('取消') }}</el-button>
        <el-button type="primary" :loading="assigning" :disabled="!assignStoreId" @click="assignProducts">{{ t('确认分配') }}</el-button>
      </template>
    </el-dialog>
    <PublishCheck v-if="canPublish" v-model="publishDialogVisible" :ids="pendingPublishIds" @submitted="loadProducts" />
  </section>
</template>

<script setup lang="ts">
import { locale, t } from '@/i18n'
import { computed, reactive, ref, watch } from 'vue'
import { useProductListLayout } from '@/composables/useProductListLayout'
import { usePagedList } from '@/composables/usePagedList'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh, Search } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import { currencySymbol } from '@/api/client'
import { useAppStore } from '@/stores/app'

import DraftTools from '@/components/DraftTools.vue'
import ListDisplay from '@/components/ListDisplay.vue'
import PublishCheck from '@/components/PublishCheck.vue'
import ProductThumb from '@/components/ProductThumb.vue'
import CopyChip from '@/components/CopyChip.vue'
import { displayTime } from '@/composables/workbenchTime'

defineOptions({ name: 'Collect' })
const { session, wide, compactList } = useProductListLayout()
const readOnly = computed(() => !session.can('products.write'))
const canPublish = computed(() => session.can('publish.submit'))
const canDelete = computed(() => session.can('products.delete'))
const route = useRoute()
const router = useRouter()
const appStore = useAppStore()

const selectedIds = ref<string[]>([])
const assignOpen = ref(false)
const assigning = ref(false)
const assignStoreId = ref('')
function storeLabel(row: { store?: string; storeId?: string }) {
  return appStore.stores.find(shop => String(shop.store_id) === String(row.storeId))?.alias
    || row.store || row.storeId || t('未分配')
}
async function assignProducts() {
  assigning.value = true
  const res = await erpApi.assignProducts(selectedIds.value, assignStoreId.value)
  assigning.value = false
  if (res.code !== 200) return ElMessage.error(res.msg)
  assignOpen.value = false
  ElMessage.success(res.msg)
  await loadProducts()
}
const noteDrafts = reactive<Record<string, string>>({})

const query = reactive({
  page: 1,
  pageSize: 30,
  status: '',
  keyword: '',
  view: '',
  createdDate: '',
})

const publishDialogVisible = ref(false)
const pendingPublishIds = ref<string[]>([])

const statusTabs = [
  { label:'全部商品', value:'' },
  { label:'今日采集', value:'today' },
  { label:'待上架', value:'pending' },
  { label:'定时上架', value:'scheduled' },
  { label:'已上架', value:'published' },
]
const activeFilter = computed(() => query.createdDate || query.view || query.status)
function priceOf(row: any) {
  return row.price == null ? '—' : currencySymbol(row.currencyCode || row.currency || 'RUB') + Number(row.price).toLocaleString(locale.value)
}

function statusLabel(s?: string) {
  const map: Record<string, string> = {
    unpublished: t('待上架'),
    pending: t('待上架'),
    draft: t('草稿'),
    scheduled: t('定时上架'),
    publishing: t('上架中'),
    processing: t('上架中'),
    published: t('已上架'),
    failed: t('上架失败'),
    published_with_errors: t('上架异常'),
  }
  return map[s || 'unpublished'] || s || t('待上架')
}

function statusTagType(s?: string): any {
  if (s === 'published') return 'success'
  if (s === 'failed' || s === 'published_with_errors') return 'danger'
  if (s === 'publishing' || s === 'processing') return 'primary'
  return 'info'
}

const { rows, total, stats, loading, applyFilters: handleSearch, load: loadProducts } = usePagedList(
  query,
  (signal, storeId) => Promise.all([erpApi.getProducts({ ...query, storeId }, signal), erpApi.getProductStats(signal, storeId)]),
  () => appStore.activeStorePk === null ? null : appStore.activeStoreId,
)

function switchStatus(val: string) {
  query.view = val === 'pending' ? 'pending' : ''
  query.createdDate = val === 'today' ? 'today' : ''
  query.status = query.view || query.createdDate ? '' : val
  handleSearch()
}

function resetFilters() {
  query.keyword = ''
  switchStatus('')
}

function onSelectionChange(list: any[]) {
  selectedIds.value = list.map((item) => item.id)
}

const detail = ref<any>(null)
const detailOpen = ref(false)
const detailLoading = ref(false)
let requestId = 0
async function showDetail(id: string) {
  const current = ++requestId
  detailOpen.value = true
  detailLoading.value = true
  detail.value = null
  try {
    const response = await erpApi.getProduct(id)
    if (current === requestId && response.code === 200) detail.value = response.data
  } finally {
    if (current === requestId) detailLoading.value = false
  }
}
function closeDetail() {
  requestId++
  if (route.path === '/collect' && route.query.product) {
    const { product, ...rest } = route.query
    router.replace({ path:'/collect', query: rest })
  }
}
function showIssue() {
  detailOpen.value = false
  router.push({ path:'/publish', query:{ keyword:detail.value.title } })
}
watch(() => route.fullPath, () => {
  if (readOnly.value && route.path === '/collect' && typeof route.query.product === 'string') {
    showDetail(route.query.product)
  } else detailOpen.value = false
}, { immediate:true })

function openEditor(row: any) {
  if (readOnly.value) showDetail(String(row.id))
  else router.push('/collect/edit/' + encodeURIComponent(row.id))
}

function createManualProduct() {
  router.push('/collect/new')
}

async function saveInlineNote(row: any) {
  const note = (noteDrafts[row.id] ?? '').trim()
  const res = await erpApi.updateProduct(row.id, { note })
  if (res.code === 200) {
    row.note = note
    ElMessage.success(t('备注已更新'))
  } else {
    ElMessage.error(res.msg || t('保存备注失败'))
  }
}

async function handleDelete(id: string) {
  const res = await erpApi.deleteProduct(id)
  if (res.code === 200) {
    ElMessage.success(t('已删除'))
    loadProducts()
  } else {
    ElMessage.error(res.msg || t('删除失败'))
  }
}

async function handleBatchDelete() {
  if (!selectedIds.value.length) return
  try {
    await ElMessageBox.confirm(t('确定删除选中的 {count} 件采集商品吗？', { count: selectedIds.value.length }), t('批量删除'), {
      type: 'warning',
    })
  } catch {
    return
  }
  const res = await erpApi.batchDeleteProducts(selectedIds.value)
  if (res.code === 200) {
    ElMessage.success(t('已删除 {count} 件商品', { count: selectedIds.value.length }))
    selectedIds.value = []
    loadProducts()
  } else {
    ElMessage.error(res.msg || t('批量删除失败'))
  }
}

function openPublishDialog(ids: string[]) {
  pendingPublishIds.value = [...ids]
  publishDialogVisible.value = true
}

</script>

<style scoped>
.row-actions, .detail-summary { display:flex; align-items:center; gap:14px; }
.selected-hint, .erp-pagination>span, .time-text, .detail-summary span { color:var(--erp-text-muted); font-size:13px; font-variant-numeric:tabular-nums; }
.without-photos .mobile-product { grid-template-columns:minmax(0,1fr) auto; }
.is-compact .mobile-product { padding-block:6px; --thumb-size:32px; }
.mobile-products { height:100%; overflow:auto; text-align:center; }
.mobile-product-item { border-bottom:1px solid var(--erp-border-light); }
.mobile-product {
  width:100%; border:0; padding:12px 12px 10px;
  background:none; color:var(--erp-text); cursor:pointer; display:grid; align-items:center;
  grid-template-columns:auto minmax(0,1fr) auto; gap:10px; text-align:left;
}
.mobile-product:active { background:var(--erp-surface-subtle); }
.mobile-product-ops { display:flex; justify-content:flex-end; gap:12px; padding:0 12px 10px; }
.empty-guide { display:flex; flex-direction:column; align-items:center; gap:8px; padding:28px 16px; color:var(--erp-text-muted); }
.empty-guide p { margin:0; font-size:13.5px; color:var(--erp-text-secondary); }
.empty-guide small { font-size:12px; color:var(--erp-text-muted); }
.empty-guide-actions { display:flex; gap:8px; margin-top:4px; }
.mobile-product .stack strong { font-size:13px; }
.mobile-price { justify-items:end; }
.erp-prod-title, .inline-note { background:none; border:0; padding:0; text-align:left; }
.erp-prod-meta > * + * { padding-left:9px; border-left:1px solid var(--erp-border); line-height:1; }
.erp-prod-meta a { color:var(--erp-blue); text-decoration:none; }
.stack { display:grid; gap:3px; font-variant-numeric:tabular-nums; }
.stack small { color:var(--erp-text-muted); font-size:12px; }
.stack strong { font-size:14px; font-weight:600; }
.cat-label { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.state { --tone:var(--erp-text-secondary); display:inline-flex; gap:5px; align-items:center; line-height:22px;
  border-radius:999px; padding:0 9px; font-size:12px; font-weight:500; background:color-mix(in srgb,var(--tone) 10%,transparent); color:var(--tone); }
.state::before { content:''; height:6px; width:6px; border-radius:50%; background:currentColor; }
.state.danger { --tone:var(--erp-red); }
.state.success { --tone:var(--erp-green); }
.state.primary { --tone:var(--erp-blue); }
.inline-note { color:var(--erp-text-secondary); font-weight:400; cursor:pointer; font-size:13px; }
.inline-note.is-empty, .remove { color:var(--erp-text-muted); }
.inline-note:hover { color:var(--erp-blue); }
.remove:hover { color:var(--erp-red); }
.row-actions { justify-content:center; flex-wrap:wrap; gap:5px 8px; }
.row-actions .el-button { margin:0; font-size:13px; }
.detail-summary { --thumb-size:78px; padding-bottom:14px; border-bottom:1px solid var(--erp-border-light); }
.detail-summary h2 { font-size:15.5px; font-weight:600; margin:0 0 6px; line-height:1.4; }
.detail-fields { display:grid; grid-template-columns:92px 1fr; gap:14px 16px; padding:14px 0; font-size:13px; color:var(--erp-text-muted); align-items:center; }
.detail-fields dd { margin:0; text-align:right; color:var(--erp-text); }
.detail-actions { display:flex; gap:8px; flex-wrap:wrap; padding-top:12px; border-top:1px solid var(--erp-border-light); }
</style>
