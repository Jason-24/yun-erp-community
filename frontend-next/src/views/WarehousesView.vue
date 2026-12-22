<template>
  <div class="erp-page">
    <div class="erp-card erp-card--table">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <strong style="font-size: 14px">{{ t('Ozon 店铺仓库') }}</strong>
          <span style="font-size: 12px; color: var(--erp-text-muted)"> {{ t('当前店铺：') }}{{ appStore.activeStore?.alias || t('全部店铺') }}
          </span>
        </div>
        <div class="erp-toolbar-right">
          <el-button :icon="Refresh" @click="loadWarehouses">{{ t('刷新') }}</el-button>
          <el-button v-if="session.can('warehouses.sync')" type="primary" :loading="syncing" @click="syncFromOzon">
            {{ t('从 Ozon 同步仓库') }}
          </el-button>
        </div>
      </div>

      <div class="erp-table-wrap" v-loading="loading">
        <el-table :data="rows" border stripe height="100%">
          <el-table-column prop="warehouse_id" :label="t('仓库 ID')" width="160">
            <template #default="{ row }">
              <span class="mono">{{ row.warehouseId || row.warehouse_id || row.id }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="name" :label="t('仓库名称')" min-width="220" />
          <el-table-column :label="t('所属店铺')" width="160">
            <template #default="{ row }">{{ row.storeName || row.store_alias || row.storeId || '-' }}</template>
          </el-table-column>
          <el-table-column :label="t('状态')" width="110" align="center">
            <template #default="{ row }">
              <el-tag :type="row.status === 'created' || row.is_rfbs ? 'success' : 'info'" size="small">
                {{ row.status || t('正常') }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="t('类型')" width="110" align="center">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ row.type || '—' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="t('更新时间')" width="150">
            <template #default="{ row }">
              <span class="mono" style="font-size: 12px; color: var(--erp-text-muted)">
                {{ String(row.syncedAt || row.updated_at || '').replace('T', ' ').slice(0, 16) || '—' }}
              </span>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { onActivated, onDeactivated, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'

defineOptions({ name: 'Warehouses' })

const appStore = useAppStore()
const session = useSessionStore()
const loading = ref(false)
const syncing = ref(false)
const rows = ref<any[]>([])

let active = false
let generation = 0
async function loadWarehouses() {
  const store = appStore.activeStorePk
  if (!active || store === null) return
  const current = ++generation
  loading.value = true
  try {
    const res = await erpApi.getWarehouses(store)
    if (current !== generation || store !== appStore.activeStorePk) return
    if (res.code === 200) {
      rows.value = res.data?.list || res.data || []
    } else ElMessage.error(res.msg || t('仓库读取失败'))
  } finally {
    if (current === generation) loading.value = false
  }
}

async function syncFromOzon() {
  if (appStore.activeStorePk === null) return
  syncing.value = true
  try {
    const res = await erpApi.syncWarehouses(appStore.activeStorePk)
    if (res.code === 200) {
      if (res.data?.results?.some((item: any) => item.status === 'failed')) ElMessage.warning(res.msg)
      else ElMessage.success(t('仓库同步完成'))
      loadWarehouses()
    } else {
      ElMessage.error(res.msg || t('同步失败，请先在店铺管理配置已授权店铺'))
    }
  } finally {
    syncing.value = false
  }
}

watch(() => appStore.activeStorePk, () => {
  rows.value = []
  loadWarehouses()
})
onActivated(() => { active = true; loadWarehouses() })
onDeactivated(() => { active = false })
</script>
