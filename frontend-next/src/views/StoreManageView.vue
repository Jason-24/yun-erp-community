<template>
  <div class="erp-page">
    <header class="erp-heading">
      <div class="page-head-title">
        <h1>{{ t('Ozon 店铺列表') }}</h1>
        <span class="head-count">{{ filteredStores.length }}</span>
      </div>
      <div class="erp-heading-actions">
        <el-button :icon="Refresh" :loading="loading" @click="loadStores">{{ t('刷新') }}</el-button>
        <el-button v-if="session.canManage" type="primary" :icon="Plus" @click="openDialog()">{{ t('添加店铺') }}</el-button>
      </div>
    </header>

    <div class="erp-card erp-card--table">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <el-input v-model="keyword" :placeholder="t('搜索店铺别名 / Client ID')" clearable style="width: 260px; max-width: 100%" />
        </div>
      </div>

      <div class="erp-table-wrap" v-loading="loading">
        <el-table :data="filteredStores" height="100%">
          <template #empty>
            <div class="empty-guide">
              <p>{{ keyword ? t('没有匹配的店铺') : t('尚未绑定 Ozon 店铺') }}</p>
              <el-button v-if="!keyword && session.canManage" type="primary" size="small" :icon="Plus" @click="openDialog()">
                {{ t('添加店铺') }}
              </el-button>
            </div>
          </template>
          <el-table-column prop="alias" :label="t('店铺别名')" min-width="160" />
          <el-table-column prop="store_id" :label="t('Client-Id / 店铺 ID')" width="160">
            <template #default="{ row }">
              <span class="mono">{{ row.store_id }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="currency" :label="t('结算币种')" width="100" align="center">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ row.currency || 'CNY' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="store_group" :label="t('分组')" width="130">
            <template #default="{ row }">{{ row.storeGroup || row.store_group || t('未分组') }}</template>
          </el-table-column>
          <el-table-column :label="t('授权状态')" width="115" align="center">
            <template #default="{ row }">
              <el-tag :type="(row.authStatus || row.auth_status) === 'active' ? 'success' : 'danger'" size="small" effect="light">
                {{ (row.authStatus || row.auth_status) === 'active' ? t('已授权') : t('未授权/异常') }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column v-if="session.canManage" :label="t('操作')" width="200" :fixed="wide ? 'right' : false" align="center">
            <template #default="{ row }">
              <el-button link type="primary" @click="openDialog(row)">{{ t('编辑') }}</el-button>
              <el-button link type="success" :loading="Boolean(verifyingIds[row.id])" @click="refreshAuth(row.id)">{{ t('验权') }}</el-button>
              <el-popconfirm :title="t('确定删除该店铺？')" @confirm="deleteStore(row.id)">
                <template #reference>
                  <el-button link type="danger">{{ t('删除') }}</el-button>
                </template>
              </el-popconfirm>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <el-dialog v-if="session.canManage" v-model="dialogVisible" :title="form.id ? t('编辑店铺') : t('添加 Ozon 店铺')" width="min(480px, 94vw)">
      <el-form :model="form" label-width="100px">
        <el-form-item :label="t('店铺别名')" required>
          <el-input v-model="form.alias" :placeholder="t('如：Ozon 跨境主店')" />
        </el-form-item>
        <el-form-item label="Client-Id" required>
          <el-input v-model="form.clientId" :placeholder="t('Ozon Seller 后台 Client-Id')" />
        </el-form-item>
        <el-form-item label="Api-Key" :required="!form.id">
          <el-input v-model="form.apiKey" type="password" show-password :placeholder="t('留空表示不修改已有密钥')" />
        </el-form-item>
        <el-form-item :label="t('合同币种')">
          <el-select v-model="form.currency" style="width: 100%">
            <el-option :label="t('CNY（人民币 - 跨境店）')" value="CNY" />
            <el-option :label="t('RUB（卢布 - 俄罗斯本地店）')" value="RUB" />
            <el-option :label="t('USD（美元）')" value="USD" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('分组')">
          <el-input v-model="form.group" :placeholder="t('如：主力店')" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">{{ t('取消') }}</el-button>
        <el-button type="primary" :loading="saving" @click="saveStore">{{ t('保存') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'
import { useAppStore } from '@/stores/app'
import { useProductListLayout } from '@/composables/useProductListLayout'

defineOptions({ name: 'StoreManage' })

const appStore = useAppStore()
const { session, wide } = useProductListLayout()
const loading = ref(false)
const saving = ref(false)
const verifyingIds = reactive<Record<number | string, boolean>>({})
const stores = ref<any[]>([])
const keyword = ref('')
const dialogVisible = ref(false)

const form = reactive({
  id: 0 as number | string,
  alias: '',
  clientId: '',
  apiKey: '',
  currency: 'CNY',
  group: '',
})

const filteredStores = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return stores.value
  return stores.value.filter(
    (s) =>
      String(s.alias || '').toLowerCase().includes(kw) ||
      String(s.store_id || '').toLowerCase().includes(kw)
  )
})

async function loadStores() {
  loading.value = true
  try {
    const res = await erpApi.getStores()
    if (res.code === 200) {
      stores.value = res.data?.list || []
      appStore.setStores(stores.value)
    }
  } finally {
    loading.value = false
  }
}

function openDialog(row?: any) {
  form.id = row?.id || 0
  form.alias = row?.alias || ''
  form.clientId = row?.store_id || ''
  form.apiKey = ''
  form.currency = row?.currency || 'CNY'
  form.group = row?.storeGroup || row?.store_group || ''
  dialogVisible.value = true
}

async function saveStore() {
  if (!form.alias.trim() || !form.clientId.trim()) {
    ElMessage.warning(t('请填写店铺别名与 Client-Id'))
    return
  }
  saving.value = true
  try {
    const payload: any = {
      alias: form.alias.trim(),
      storeId: form.clientId.trim(),
      clientId: form.clientId.trim(),
      currency: form.currency,
      group: form.group.trim(),
    }
    if (form.apiKey.trim()) payload.apiKey = form.apiKey.trim()
    const res = form.id
      ? await erpApi.updateStore(form.id, payload)
      : await erpApi.createStore(payload)
    if (res.code === 200) {
      ElMessage.success(t('店铺已保存'))
      dialogVisible.value = false
      loadStores()
    } else {
      ElMessage.error(res.msg || t('保存失败'))
    }
  } finally {
    saving.value = false
  }
}

async function refreshAuth(id: number) {
  if (verifyingIds[id]) return
  verifyingIds[id] = true
  try {
    const res = await erpApi.refreshStoreAuth(id)
    if (res.code === 200) {
      ElMessage.success(t('授权验证通过'))
      loadStores()
    } else {
      ElMessage.error(res.msg || t('授权验证失败'))
    }
  } finally {
    verifyingIds[id] = false
  }
}

async function deleteStore(id: number) {
  const res = await erpApi.deleteStore(id)
  if (res.code === 200) {
    ElMessage.success(t('店铺已删除'))
    loadStores()
  } else {
    ElMessage.error(res.msg || t('删除失败'))
  }
}

onMounted(loadStores)
</script>
