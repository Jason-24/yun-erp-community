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
            <span v-if="tab.count!==''" class="erp-tab-count">{{ tab.count }}</span>
          </button>
        </div>

        <div class="list-actions">
          <ListDisplay />
          <el-button @click="$router.push('/tasks')">{{ t('任务进度') }}</el-button>
          <el-button v-if="!canSync" :icon="Refresh" :loading="loading" @click="loadList">{{ t('刷新') }}</el-button>
          <el-button v-else type="primary" :icon="Refresh" :loading="syncing" @click="triggerSync">
            {{ t('同步店铺商品') }}
          </el-button>
        </div>
      </div>

      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <el-input
            v-model="query.keyword"
            :placeholder="t('搜索标题 / SKU / Offer ID / 平台 SKU')"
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
        <div v-if="!session.readOnly" class="erp-toolbar-right">
          <PriceLimits v-if="canPrice" />
          <OnlineBatch v-if="(canPrice || canStock) && !compactList" :items="selected" :query="query" @refresh="afterBatch" />
          <span style="font-size: 12px; color: var(--erp-text-muted)">
            {{ t('当前店铺：') }}<strong>{{ appStore.activeStore?.alias || t('全部店铺') }}</strong>
          </span>
        </div>
      </div>

      <div class="erp-table-wrap" v-loading="loading">
        <div v-if="compactList" class="mobile-reports">
          <article v-for="row in rows" :key="row.id">
            <ProductThumb v-if="appStore.productPhotos" :src="row.image" />
            <div>
              <strong class="erp-prod-title">{{ row.title || t('未命名商品') }}</strong>
              <small>{{ t('{sku} · 库存 {value2}', { sku: row.sku || row.offerId || '—', value2: row.stock ?? '—' }) }}</small>
            </div>
            <div class="mobile-price">
              <strong>{{ currencySymbol(row.currency || 'RUB') }}{{ Number(row.price || 0).toLocaleString(locale) }}</strong>
              <small>{{ saleStatus(row.status) }}</small>
            </div>
            <div v-if="canPrice || canStock || canSync || canDelete" class="mobile-card-actions">
              <el-popover v-if="canPrice" placement="top" :width="220" trigger="click">
                <template #reference>
                  <el-button link size="small" type="primary">{{ t('改价') }}</el-button>
                </template>
                <div style="display: flex; flex-direction: column; gap: 8px">
                  <span style="font-size: 12px; color: var(--erp-text-secondary)">{{ t('调整 Ozon 售价') }}</span>
                  <el-input-number v-model="priceDrafts[row.id]" :min="0.01" :precision="2" style="width: 100%" />
                  <el-button type="primary" size="small" :loading="pricing" @click="pushPrice(row)">{{ t('保存并推送 Ozon') }}</el-button>
                </div>
              </el-popover>
              <el-button v-if="canStock" link size="small" type="primary" @click="openStock(row)">{{ t('改库存') }}</el-button>
              <el-button v-if="canSync" link size="small" type="primary" @click="syncSingle(row.id)">{{ t('单条同步') }}</el-button>
              <el-popconfirm v-if="canDelete" :title="t('仅从本地移除，不影响 Ozon 线上商品？')" @confirm="removeItem(row.id)">
                <template #reference>
                  <el-button link size="small" type="danger">{{ t('移除') }}</el-button>
                </template>
              </el-popconfirm>
            </div>
          </article>
          <p v-if="!loading && !rows.length">{{ t('暂无在线商品') }}</p>
        </div>
        <el-table v-else ref="onlineTable" :data="rows" height="100%" row-key="id" @selection-change="onSelect">
          <el-table-column v-if="canPrice || canStock" type="selection" reserve-selection width="42" />
          <el-table-column :label="t('商品信息')" min-width="300" :fixed="wide">
            <template #default="{ row }">
              <div class="erp-prod-cell">
                <ProductThumb v-if="appStore.productPhotos" :src="row.image" />
                <div class="erp-prod-info">
                  <div class="erp-prod-title">{{ row.title || t('未命名商品') }}</div>
                  <div class="erp-prod-meta">
                    <CopyChip v-if="row.sku || row.offerId" :text="row.sku || row.offerId" />
                    <span v-else class="mono">—</span>
                    <span v-if="row.store">{{ row.store }}</span>
                  </div>
                </div>
              </div>
            </template>
          </el-table-column>

          <el-table-column :label="t('状态')" width="100" align="center">
            <template #default="{ row }">
              <el-tag :type="row.status === 'onsale' ? 'success' : row.status === 'failed' ? 'danger' : 'info'" size="small">
                {{ saleStatus(row.status) }}
              </el-tag>
            </template>
          </el-table-column>

          <el-table-column :label="!canPrice ? t('售价') : t('售价（点击快改）')" width="145" align="right">
            <template #default="{ row }">
              <span v-if="!canPrice" class="mono">{{ currencySymbol(row.currency || 'RUB') }}{{ Number(row.price || 0).toLocaleString(locale) }}</span>
              <el-popover v-else placement="top" :width="220" trigger="click">
                <template #reference>
                  <el-button link type="primary" class="mono">
                    {{ currencySymbol(row.currency || 'RUB') }}{{ Number(row.price || 0).toLocaleString(locale) }}
                  </el-button>
                </template>
                <div style="display: flex; flex-direction: column; gap: 8px">
                  <span style="font-size: 12px; color: var(--erp-text-secondary)">{{ t('调整 Ozon 售价') }}</span>
                  <el-input-number v-model="priceDrafts[row.id]" :min="0.01" :precision="2" style="width: 100%" />
                  <el-button type="primary" size="small" :loading="pricing" @click="pushPrice(row)">{{ t('保存并推送 Ozon') }}</el-button>
                </div>
              </el-popover>
            </template>
          </el-table-column>

          <el-table-column :label="!canStock ? t('库存') : t('库存（点击快改）')" width="110" align="right">
            <template #default="{ row }">
              <span v-if="!canStock" class="mono">{{ row.stock ?? '—' }}</span>
              <el-button v-else link type="primary" class="mono" @click="openStock(row)">{{ row.stock ?? '—' }}</el-button>
            </template>
          </el-table-column>

          <el-table-column :label="t('内容评分')" width="95" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.contentScore != null" :type="row.contentScore >= 80 ? 'success' : 'warning'" size="small">
                {{ row.contentScore }}
              </el-tag>
              <span v-else style="color: var(--erp-text-muted)">—</span>
            </template>
          </el-table-column>

          <el-table-column v-if="canSync || canDelete" :label="t('操作')" width="140" :fixed="wide ? 'right' : false" align="center">
            <template #default="{ row }">
              <el-button v-if="canSync" link type="primary" @click="syncSingle(row.id)">{{ t('单条同步') }}</el-button>
              <el-popconfirm v-if="canDelete" :title="t('仅从本地移除，不影响 Ozon 线上商品？')" @confirm="removeItem(row.id)">
                <template #reference>
                  <el-button link type="danger">{{ t('移除') }}</el-button>
                </template>
              </el-popconfirm>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div class="erp-pagination">
        <span style="font-size: 12px; color: var(--erp-text-muted)">{{ t('共 {total} 件在线商品', { total }) }}</span>
        <el-pagination
          v-model:current-page="query.page"
          v-model:page-size="query.pageSize"
          :page-sizes="[20, 30, 50, 100]"
          :total="total"
          :layout="wide ? 'sizes, prev, pager, next, jumper' : 'prev, pager, next'"
          background
          @current-change="loadList"
          @size-change="handleSearch"
        />
      </div>
    </div>
    <el-dialog v-if="canSync" v-model="syncPickVisible" :title="t('选择要同步的店铺')" width="min(420px, 94vw)" destroy-on-close>
      <el-form label-position="top">
        <el-form-item :label="t('目标店铺')">
          <el-select v-model="syncStorePk" :placeholder="t('请选择目标店铺')" style="width: 100%">
            <el-option v-for="s in appStore.stores" :key="s.id" :value="String(s.id)"
              :label="s.alias + ' (' + (s.currency || 'CNY') + ')'" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="syncPickVisible = false">{{ t('取消') }}</el-button>
        <el-button type="primary" :loading="syncing" :disabled="!syncStorePk" @click="confirmSyncStore">{{ t('开始同步') }}</el-button>
      </template>
    </el-dialog>
    <el-dialog v-if="canStock" v-model="stockVisible" :title="t('修改仓库库存')" width="min(460px, 94vw)" destroy-on-close
      :close-on-click-modal="false" :show-close="!pushingStock" :close-on-press-escape="!pushingStock">
      <el-form v-loading="readingStock" label-width="92px" @submit.prevent>
        <el-form-item :label="t('商品')">{{ stockRow?.title }} · {{ stockRow?.ozonOfferId || stockRow?.sku }}</el-form-item>
        <el-form-item :label="t('目标仓库')">
          <el-select v-model="warehouseId" :placeholder="t('请选择仓库')" :disabled="pushingStock" @change="quantity = undefined">
            <el-option v-for="w in warehouses" :key="w.warehouseId" :value="w.warehouseId"
              :label="w.name + ' (#' + w.warehouseId + ')'" :disabled="w.disabled" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('当前库存')">{{ selectedWarehouse?.present ?? '—' }}</el-form-item>
        <el-form-item :label="t('目标库存')">
          <el-input-number v-model="quantity" :min="0" :precision="0" :disabled="pushingStock" :placeholder="t('输入新数量')" />
          <span v-if="quantity === 0" style="color:var(--el-color-danger)">{{ t('将清空该仓库存') }}</span>
        </el-form-item>
        <el-alert v-if="stockMessage" :title="stockMessage" :type="stockError ? 'error' : 'warning'" :closable="false" />
      </el-form>
      <template #footer>
        <el-button :disabled="pushingStock" @click="stockVisible = false">{{ t('关闭') }}</el-button>
        <el-button type="primary" :loading="pushingStock" :disabled="!selectedWarehouse || quantity == null || readingStock"
          @click="pushStock">{{ t('推送到所选仓库') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { locale, t } from '@/i18n'
import { computed, reactive, ref, watch, onDeactivated } from 'vue'
import { useProductListLayout } from '@/composables/useProductListLayout'
import { usePagedList } from '@/composables/usePagedList'
import { ElMessage, ElMessageBox } from 'element-plus'
import OnlineBatch from '@/components/OnlineBatch.vue'
import PriceLimits from '@/components/PriceLimits.vue'
import { Refresh, Search } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import ProductThumb from '@/components/ProductThumb.vue'
import CopyChip from '@/components/CopyChip.vue'
import ListDisplay from '@/components/ListDisplay.vue'
import { currencySymbol } from '@/api/client'
import { useAppStore } from '@/stores/app'

defineOptions({ name: 'OnlineProducts' })

const { session, wide, compactList } = useProductListLayout()
const canSync = computed(() => session.can('online.sync'))
const canPrice = computed(() => session.can('online.price'))
const canStock = computed(() => session.can('online.stock'))
const canDelete = computed(() => session.can('online.delete'))
const appStore = useAppStore()

const syncing = ref(false)
const syncPickVisible = ref(false)
const syncStorePk = ref('')
const pricing = ref(false)
const selected = ref<any[]>([])
const onlineTable = ref<{clearSelection: () => void}>()
function onSelect(items: any[]) { selected.value = items }
function afterBatch() {
  onlineTable.value?.clearSelection()
  selected.value = []
  loadList()
}
const priceDrafts = reactive<Record<string, number>>({})
type Warehouse = { warehouseId: string; name: string; disabled: boolean; present: number | null }
const stockRow = ref<any>(null)
const stockVisible = ref(false)
const readingStock = ref(false)
const pushingStock = ref(false)
const warehouses = ref<Warehouse[]>([])
const warehouseId = ref('')
const selectedWarehouse = computed(() => warehouses.value.find(w => w.warehouseId === warehouseId.value && !w.disabled))
const quantity = ref<number>()
const stockMessage = ref('')
const stockError = ref(false)

const query = reactive({
  page: 1,
  pageSize: 30,
  status: '',
  keyword: '',
})

function saleStatus(status: string) {
  return status === 'onsale' ? t('在售中') : status === 'ready' ? t('待售') : status === 'failed' ? t('异常') : status || '—'
}

const statusTabs = computed(() => [
  { label: t('全部在线'), value: '', count: stats.value.total ?? total.value },
  { label: t('在售中'), value: 'onsale', count: stats.value.onsale ?? 0 },
  { label: t('准备销售'), value: 'ready', count: stats.value.ready ?? 0 },
  { label: t('待补货'), value: 'low_stock', count: query.status === 'low_stock' ? total.value : '' },
  { label: t('已下架/归档'), value: 'archived', count: stats.value.archived ?? 0 },
  { label: t('异常'), value: 'failed', count: stats.value.failed ?? 0 },
])

const { rows, total, stats, loading, applyFilters: handleSearch, load: loadList } = usePagedList(
  query,
  (signal, storeId) => Promise.all([
    erpApi.getOnlineProducts({ ...query, storeId }, signal),
    erpApi.getOnlineProductStats(storeId, signal),
  ]),
  () => appStore.activeStorePk,
)

watch([() => appStore.activeStorePk, () => query.keyword, () => query.status], () => {
  selected.value = []
  onlineTable.value?.clearSelection()
})

watch(rows, list => {
  for (const id of Object.keys(priceDrafts)) delete priceDrafts[id]
  for (const row of list) priceDrafts[row.id] = Number(row.price || 0)
})

function switchStatus(v: string) {
  query.status = v
  handleSearch()
}

function resetFilters() {
  query.keyword = ''
  query.status = ''
  handleSearch()
}

async function triggerSync() {
  if (!appStore.activeStorePk) {
    if (!appStore.stores.length) {
      ElMessage.warning(t('请先在顶部选择一家具体店铺再同步'))
      return
    }
    syncStorePk.value = String(appStore.stores[0].id)
    syncPickVisible.value = true
    return
  }
  await runSyncForStore(appStore.activeStorePk)
}

async function confirmSyncStore() {
  if (!syncStorePk.value) return
  const target = syncStorePk.value
  syncPickVisible.value = false
  await runSyncForStore(target)
}

async function runSyncForStore(storeId: string) {
  syncing.value = true
  try {
    const res = await erpApi.syncOnlineProducts({ storeId, mode: 'full' })
    if (res.code === 200) {
      ElMessage.success(t('同步已启动，可在任务进度中查看结果'))
    } else {
      ElMessage.error(res.msg || t('同步启动失败'))
    }
  } finally {
    syncing.value = false
  }
}

async function syncSingle(id: number) {
  const res = await erpApi.syncOnlineProduct(id)
  if (res.code === 200) {
    ElMessage.success(t('已同步最新信息'))
    loadList()
  } else {
    ElMessage.error(res.msg || t('同步失败'))
  }
}

async function pushPrice(row: any) {
  const price = priceDrafts[row.id]
  if (pricing.value || !price || price === Number(row.price)) return
  const confirm = await ElMessageBox.confirm([row.store, row.ozonOfferId || row.sku, row.currency, row.price + ' → ' + price].join(' · '), t('确认修改线上售价')).catch(() => false)
  if (!confirm) return
  pricing.value = true
  const res = await erpApi.updateOnlineProductPrice(row.id, { price, expectedPrice: row.price, currency: row.currency })
  pricing.value = false
  if (res.code === 200) {
    row.price = res.data.price
    ElMessage.success(res.msg)
  } else {
    ElMessage.error(res.code < 0 ? t('调价结果待确认，请先同步核对') : res.msg)
  }
}

let stockSession = 0
function closeStock() {
  stockSession++
  stockVisible.value = false
}
watch(() => appStore.activeStoreId, closeStock)
onDeactivated(closeStock)

async function openStock(row: any) {
  if (pushingStock.value) return
  const session = ++stockSession
  stockRow.value = row
  warehouses.value = []
  warehouseId.value = ''
  quantity.value = undefined
  stockMessage.value = ''
  stockError.value = false
  stockVisible.value = readingStock.value = true
  const res = await erpApi.getWarehouseStocks(row.id)
  if (session !== stockSession) return
  readingStock.value = false
  if (res.code !== 200) {
    stockError.value = true
    stockMessage.value = res.msg || t('仓库库存读取失败')
    return
  }
  warehouses.value = res.data?.warehouses || []
  stockMessage.value = res.data?.warning || ''
  if (!warehouses.value.some(w => !w.disabled)) stockMessage.value = t('这家店铺暂无可用仓库')
}

async function pushStock() {
  if (!selectedWarehouse.value || quantity.value == null || pushingStock.value) return
  const session = stockSession
  const row = stockRow.value
  pushingStock.value = true
  try {
    const res = await erpApi.updateOnlineProductStock(row.id, { warehouseId: warehouseId.value, stock: quantity.value })
    if (session !== stockSession) return
    const receipt = res.data?.stockUpdate
    if (receipt?.totalPresent != null) row.stock = receipt.totalPresent
    if (receipt?.actual != null && selectedWarehouse.value) selectedWarehouse.value.present = receipt.actual
    if (res.code === 200 && receipt?.status === 'verified') {
      ElMessage.success(t('所选仓库库存已回读确认'))
      closeStock()
    } else {
      stockError.value = receipt?.status === 'failed' || res.code !== 200
      stockMessage.value = receipt?.message || res.msg || t('库存尚未确认，请重新读取后核对')
      quantity.value = undefined
    }
  } finally {
    pushingStock.value = false
  }
}

async function removeItem(id: number) {
  const res = await erpApi.deleteOnlineProduct(id)
  if (res.code === 200) {
    ElMessage.success(t('已移除'))
    loadList()
  } else {
    ElMessage.error(res.msg || t('移除失败'))
  }
}

</script>
