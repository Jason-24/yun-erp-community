<template>
  <section class="erp-page erp-page--scroll accounts">
    <header class="erp-heading">
      <div>
        <h1>{{ t('账号与权限') }}</h1>
        <p>{{ t('角色决定可用的功能，店铺范围决定可访问的业务数据。') }}</p>
      </div>
      <div class="erp-heading-actions">
        <el-button @click="$router.push('/roles')">{{ t('角色管理') }}</el-button>
        <el-button @click="$router.push('/operation-logs')">{{ t('操作日志') }}</el-button>
        <el-button :icon="Refresh" :loading="loading" @click="load">{{ t('刷新') }}</el-button>
        <el-button type="primary" :icon="Plus" @click="edit()">{{ t('新增账号') }}</el-button>
      </div>
    </header>
    <el-alert v-if="loadError" type="error" :title="loadError" :closable="false" />
    <div v-loading="loading" class="account-list">
      <table>
        <thead>
          <tr><th>{{ t('账号') }}</th><th>{{ t('角色') }}</th><th>{{ t('店铺范围') }}</th><th>{{ t('状态') }}</th><th>{{ t('最近登录') }}</th><th>{{ t('操作') }}</th></tr>
        </thead>
        <tbody>
          <tr v-for="user in accounts" :key="user.id">
            <td class="identity">
              <strong>{{ user.username }}</strong>
              <small v-if="user.id === session.user.id">{{ t('当前账号') }}</small>
              <p v-if="user.nickname !== user.username">{{ user.nickname }}</p>
            </td>
            <td>{{ roleLabels[user.role] ? t(user.roleName) : user.roleName }}</td>
            <td class="scope" :data-label="t('店铺范围')">{{ scopeLabel(user) }}</td>
            <td><span :class="['status', user.status]">{{ user.status === 'active' ? t('正常') : t('已停用') }}</span></td>
            <td class="last-login" :data-label="t('最近登录')">{{ user.last_login_at || (user.id === session.user.id ? t('首次登录') : t('尚未登录')) }}</td>
            <td class="actions">
              <el-button link type="primary" @click="edit(user)">{{ t('编辑') }}</el-button>
              <template v-if="user.id !== session.user.id">
                <el-button link type="primary" @click="resetTarget = user">{{ t('重置密码') }}</el-button>
                <el-button link :type="user.status === 'active' ? 'danger' : 'primary'"
                  :disabled="saving" @click="toggleStatus(user)">{{ user.status === 'active' ? t('停用') : t('启用') }}</el-button>
              </template>
              <el-button v-else link type="primary" @click="changeOwn = true">{{ t('修改密码') }}</el-button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <section class="roles">
      <h2>{{ t('内置角色') }}</h2>
      <dl>
        <template v-for="(label, role) in roleLabels" :key="role">
          <dt>{{ t(label) }}</dt><dd>{{ t(descriptions[role]) }}</dd>
        </template>
      </dl>
    </section>

    <el-dialog v-model="showForm" :title="editing ? t('编辑账号') : t('新增账号')" width="min(480px, 94vw)" top="5vh"
      :close-on-click-modal="false" destroy-on-close @closed="form.password = form.repeat = ''">
      <el-form label-position="top" size="default" @submit.prevent="save">
        <el-form-item :label="t('账号')" required>
          <el-input v-model.trim="form.username" :disabled="!!editing" maxlength="32" autocomplete="off" />
        </el-form-item>
        <el-form-item :label="t('昵称')">
          <el-input v-model.trim="form.nickname" maxlength="40" :placeholder="t('留空使用账号名')" />
        </el-form-item>
        <el-form-item :label="t('角色')">
          <el-select v-model="form.role" :disabled="editing?.id === session.user.id">
            <el-option v-for="(label, role) in roleLabels" :key="role" :value="role" :label="t(label)" />
            <el-option v-for="role in catalog?.list" :key="role.id" :value="role.key" :label="role.name" />
          </el-select>
          <p class="hint">{{ description }}</p>
        </el-form-item>
        <el-form-item v-if="form.role !== 'admin'" :label="t('店铺范围')">
          <el-radio-group v-model="form.allStores">
            <el-radio :value="false">{{ t('指定店铺') }}</el-radio>
            <el-radio :value="true">{{ t('全部店铺（含未来新增）') }}</el-radio>
          </el-radio-group>
          <el-select v-if="!form.allStores" v-model="form.storeIds" multiple filterable collapse-tags
            collapse-tags-tooltip :placeholder="t('选择可访问的店铺')" class="shop-picker">
            <el-option v-for="shop in app.stores" :key="shop.id" :value="Number(shop.id)"
              :label="(shop.alias || t('店铺')) + ' · ' + shop.store_id" />
          </el-select>
          <p v-if="!form.allStores && !form.storeIds.length" class="hint warning">{{ t('未选择店铺，该账号将看不到任何店铺业务数据。') }}</p>
          <p v-else class="hint">{{ form.allStores ? t('可访问所有店铺和未分配的采集草稿。') : t('仅可访问授权店铺的业务数据。') }}</p>
        </el-form-item>
        <template v-if="!editing">
          <el-form-item :label="t('初始密码')" required>
            <el-input v-model="form.password" type="password" show-password autocomplete="new-password" :placeholder="t('至少 8 个字符')" />
          </el-form-item>
          <el-form-item :label="t('确认密码')" required>
            <el-input v-model="form.repeat" type="password" autocomplete="new-password" @keyup.enter="save" />
          </el-form-item>
        </template>
        <p v-else-if="editing.id !== session.user.id" class="warning">{{ t('变更角色或店铺范围后，该账号的所有会话和扩展配对码会立即失效。') }}</p>
        <p v-if="error" role="alert">{{ error }}</p>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="showForm = false">{{ t('取消') }}</el-button>
        <el-button type="primary" :loading="saving" @click="save">{{ editing ? t('保存') : t('创建账号') }}</el-button>
      </template>
    </el-dialog>
    <PasswordDialog v-if="resetTarget || changeOwn" :target="resetTarget" @close="resetTarget = undefined; changeOwn = false" />
  </section>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onActivated, onDeactivated, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'
import { apiRequest } from '@/api/client'
import PasswordDialog from '@/components/PasswordDialog.vue'
import { roleLabels, useSessionStore, type Account, type Role, type RoleCatalog } from '@/stores/session'

import { useAppStore } from '@/stores/app'

defineOptions({ name: 'Accounts' })
const app = useAppStore()
const catalog = ref<RoleCatalog>()
const descriptions: Record<string, string> = {
  admin: '拥有全部店铺和功能权限，可管理账号、角色、扩展配对及系统设置。',
  operator: '可新增、编辑、删除和上架商品，调整价格与库存，同步商品、仓库和销量。',
  viewer: '可浏览工作台、商品、上架记录、店铺、仓库和销售统计，不能修改业务数据。',
}
const session = useSessionStore()
const accounts = ref<Account[]>([])
const loading = ref(false)
const saving = ref(false)
const showForm = ref(false)
const editing = ref<Account>()
const resetTarget = ref<Account>()
const changeOwn = ref(false)
const form = reactive({ username: '', nickname: '', role: 'viewer' as Role, allStores: false, storeIds: [] as number[], password: '', repeat: '' })
const error = ref('')
const loadError = ref('')

const description = computed(() => t(descriptions[form.role]) || catalog.value?.list
  .find(role => role.key === form.role)?.permissions.map(key => t(catalog.value?.permissions[key])).join('、'))

function scopeLabel(user: Account) {
  if (!user.storeIds) return t('全部店铺')
  return user.storeIds.map(id => {
    const shop = app.stores.find(item => Number(item.id) === id)
    return shop?.alias || shop?.store_id || t('已移除 #') + id
  }).join('、') || t('未授权店铺')
}

async function load() {
  loading.value = true
  const [res, roles] = await Promise.all([
    apiRequest<{ list: Account[] }>('/api/accounts'), apiRequest<RoleCatalog>('/api/roles'), app.loadStores(),
  ])
  catalog.value = roles.data
  loading.value = false
  loadError.value = [res, roles].find(result => result.code !== 200)?.msg || ''
  accounts.value = res.data?.list || []
}
onActivated(load)
onDeactivated(() => {
  showForm.value = changeOwn.value = false
  resetTarget.value = undefined
  form.password = form.repeat = ''
})

function edit(user?: Account) {
  editing.value = user
  Object.assign(form, {
    username: user?.username || '', nickname: user?.nickname || '',
    role: user?.role || 'viewer', password: '', repeat: '',
    allStores: user?.role !== 'admin' && user?.storeIds === null, storeIds: [...(user?.storeIds || [])],
  })
  error.value = ''
  showForm.value = true
}

async function save() {
  if (saving.value) return
  const { username, password, repeat, nickname, role } = form
  const id = editing.value?.id
  const storeIds = role === 'admin' || form.allStores ? null : form.storeIds
  if (!username) { error.value = t('请输入账号'); return }
  if (!id && (password.length < 8 || !password.trim())) { error.value = t('初始密码至少 8 个字符'); return }
  if (!id && repeat !== password) { error.value = t('两次输入的密码不一致'); return }
  saving.value = true
  const res = await apiRequest<Account>(id ? '/api/accounts/' + id : '/api/accounts', {
    method: id ? 'PUT' : 'POST',
    body: JSON.stringify({ nickname, role, storeIds, ...(!id && { username, password }) }),
  })
  saving.value = false
  if (res.code !== 200) { error.value = res.msg; return }
  if (id === session.user.id) session.user = res.data
  showForm.value = false
  ElMessage.success(res.msg)
  await load()
}

async function toggleStatus(user: Account) {
  const disable = user.status === 'active'
  const message = disable ? t('该账号的所有会话和扩展配对码会立即失效，业务数据将保留。')
    : t('启用后，该账号可使用原密码登录，拥有{role}权限。', { role: roleLabels[user.role] ? t(user.roleName) : user.roleName })
  try {
    await ElMessageBox.confirm(message, (disable ? t('停用账号') : t('启用账号')) + ' ' + user.username)
  } catch { return }
  saving.value = true
  const res = await apiRequest('/api/accounts/' + user.id, {
    method: 'PUT', body: JSON.stringify({ status: disable ? 'disabled' : 'active' }),
  })
  saving.value = false
  if (res.code !== 200) return ElMessage.error(res.msg)
  ElMessage.success(disable ? t('已停用账号') : t('已启用账号'))
  await load()
}
</script>

<style scoped>
.accounts { max-width:1240px; margin:auto; gap:22px; }
.erp-heading-actions { flex-wrap:wrap; gap:6px; }
@media (max-width:740px) {
  .erp-heading { flex-direction:column; align-items:flex-start; }
}
p { margin:6px 0 0; color:var(--erp-text-secondary); line-height:1.65; }
.account-list { border:1px solid var(--erp-border); border-radius:var(--erp-radius); overflow:hidden; }
table { width:100%; border-collapse:collapse; text-align:left; table-layout:fixed; }
th,td { padding:16px 18px; overflow-wrap:anywhere; }
th { background:var(--erp-surface-subtle); font-weight:500; font-size:12px; color:var(--erp-text-secondary); padding-block:12px; }
th:first-child { width:20%; }
th:nth-child(3) { width:22%; }
th:nth-child(4) { width:96px; }
th:nth-child(5),th:last-child { width:192px; }
.shop-picker { margin-top:6px; }
td { border-top:1px solid var(--erp-border-light); }
td p { margin-top:3px; font-size:12px; }
small { margin-left:8px; color:var(--erp-blue); background:var(--el-color-primary-light-9); padding:2px 6px; border-radius:4px; white-space:nowrap; }
.last-login { font-size:12px; color:var(--erp-text-secondary); font-variant-numeric:tabular-nums; }
.status { color:var(--erp-text-muted); white-space:nowrap; }
.status.active { color:var(--erp-green); }
.status::before { display:inline-block; content:''; width:6px; height:6px; background:currentColor; border-radius:50%; margin-right:6px; vertical-align:2px; }
.roles h2 { font-size:14px; margin:4px 0 12px; }
dl { margin:0; display:grid; grid-template-columns:auto 1fr; gap:9px 24px; line-height:1.65; }
dd { margin:0; color:var(--erp-text-secondary); }
.hint { font-size:12px; width:100%; }
.warning { color:var(--erp-yellow); }
[role=alert] { color:var(--erp-red); }
@media (max-width:1180px) {
  table,tbody,td { display:block; }
  thead { display:none; }
  tr { display:grid; grid-template-columns:minmax(0,1fr) auto auto; align-items:center; padding:15px; gap:10px; }
  tr+tr { border-top:1px solid var(--erp-border); }
  td { padding:0; border:none; }
  .last-login,.actions,.scope { grid-column:1/-1; }
  .scope { grid-row:2; }
  .scope::before { content:attr(data-label) '　'; color:var(--erp-text-secondary); }
  .last-login::before { content:attr(data-label) '　'; }
}
</style>
