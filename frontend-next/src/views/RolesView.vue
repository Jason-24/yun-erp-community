<template>
  <section class="erp-page erp-page--scroll roles">
    <header class="erp-heading">
      <div>
        <h1>角色管理</h1>
        <p>自定义角色只包含业务权限。请在账号与权限中为每个账号单独指定店铺。</p>
      </div>
      <div class="erp-heading-actions">
        <el-button @click="$router.push('/accounts')">账号与权限</el-button>
        <el-button type="primary" :icon="Plus" :disabled="!catalog" @click="edit()">新增角色</el-button>
      </div>
    </header>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <div v-loading="loading" class="role-list">
      <article v-for="role in catalog?.list" :key="role.id">
        <div class="identity">
          <strong>{{ role.name }}</strong><small>{{ role.members }} 个账号</small>
        </div>
        <div class="grants">
          <span v-for="key in role.permissions" :key="key">{{ catalog?.permissions[key] }}</span>
        </div>
        <div class="buttons">
          <el-button link type="primary" @click="edit(role)">编辑</el-button>
          <el-button link type="danger" :disabled="!!role.members || saving"
            :title="role.members ? '请先调整关联账号的角色' : ''" @click="remove(role)">删除</el-button>
        </div>
      </article>
      <el-empty v-if="catalog && !catalog.list.length" :image-size="82" description="暂未创建自定义角色" />
    </div>
    <h2>内置角色</h2>
    <dl>
      <dt>管理员</dt><dd>管理全部店铺、账号、角色、扩展和系统设置，查看操作日志。</dd>
      <dt>运营</dt><dd>拥有全部业务权限，仅可操作授权范围内的数据。</dd>
      <dt>只读</dt><dd>可查看授权范围内的商品、上架记录、仓库和销售统计。</dd>
    </dl>
    <el-dialog v-model="open" :title="current ? '编辑角色' : '新增角色'" width="min(620px, 94vw)" top="5vh"
      :close-on-click-modal="false" destroy-on-close>
      <el-form label-position="top" @submit.prevent="save">
        <el-form-item label="角色名称" required>
          <el-input v-model.trim="name" maxlength="32" placeholder="例如，调价专员" />
        </el-form-item>
        <p>选择操作权限后，将自动勾选必需的查看权限。</p>
        <el-checkbox-group v-model="selected" @change="includeRequired">
          <div v-for="group in groups" :key="group.label" class="group">
            <strong>{{ group.label }}</strong>
            <div>
              <el-checkbox v-for="key in group.keys" :key="key" :value="key" :disabled="required.has(key)">
                {{ catalog?.permissions[key] }}
              </el-checkbox>
            </div>
          </div>
        </el-checkbox-group>
        <p v-if="current?.members" class="warning">保存后，使用此角色的 {{ current.members }} 个账号需要重新登录。</p>
        <p v-if="saveError" role="alert">{{ saveError }}</p>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="open = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存角色</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onActivated, onDeactivated, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { apiRequest } from '@/api/client'
import type { CustomRole, RoleCatalog } from '@/stores/session'

defineOptions({ name: 'Roles' })
const catalog = ref<RoleCatalog>()
const current = ref<CustomRole>()
const loading = ref(false)
const saving = ref(false)
const open = ref(false)
const error = ref('')
const saveError = ref('')
const name = ref('')
const selected = ref<string[]>([])
const modules = { products: '采集箱', publish: '上架记录', online: '在线商品', warehouses: '仓库', sales: '销售统计', orders: '订单管理', finance: '结算与利润' }
const groups = computed(() => Object.entries(modules).map(([prefix, label]) => ({
  label, keys: Object.keys(catalog.value?.permissions || {}).filter(key => key.startsWith(prefix + '.'))
    .sort((a, b) => Number(a.endsWith('.delete')) - Number(b.endsWith('.delete'))
      || Number(b.endsWith('.read')) - Number(a.endsWith('.read'))),
})))
const required = computed(() => new Set(selected.value.flatMap(key => catalog.value?.requires[key] || [])))
function includeRequired() {
  selected.value = Array.from(new Set([...selected.value, ...required.value]))
}

async function load() {
  loading.value = true
  const res = await apiRequest<RoleCatalog>('/api/roles')
  loading.value = false
  error.value = res.code === 200 ? '' : res.msg
  catalog.value = res.data
}
onActivated(load)
onDeactivated(() => { open.value = false })

function edit(role?: CustomRole) {
  current.value = role
  name.value = role?.name || ''
  selected.value = [...(role?.permissions || [])]
  saveError.value = ''
  open.value = true
}

async function save() {
  if (saving.value) return
  if (!name.value || !selected.value.length) {
    saveError.value = '请填写名称并选择至少一项权限'
    return
  }
  saving.value = true
  const role = current.value
  const res = await apiRequest(role ? '/api/roles/' + role.id : '/api/roles', {
    method: role ? 'PUT' : 'POST', body: JSON.stringify({ name: name.value, permissions: selected.value }),
  })
  saving.value = false
  if (res.code !== 200) { saveError.value = res.msg; return }
  open.value = false
  ElMessage.success(res.msg)
  await load()
}

async function remove(role: CustomRole) {
  try {
    await ElMessageBox.confirm('确定删除角色“' + role.name + '”吗？', '删除角色', { type: 'warning' })
  } catch { return }
  saving.value = true
  const res = await apiRequest('/api/roles/' + role.id, { method: 'DELETE' })
  saving.value = false
  if (res.code !== 200) ElMessage.error(res.msg)
  else ElMessage.success(res.msg)
  await load()
}
</script>

<style scoped>
.roles { max-width:1240px; margin:auto; gap:18px; }
h2 { font-size:14px; margin:8px 0 0; }
p,dd,small { color:var(--erp-text-secondary); line-height:1.65; margin:4px 0; }
dl { margin:0; display:grid; grid-template-columns:auto 1fr; align-items:baseline; gap:4px 24px; }
.role-list { border:1px solid var(--erp-border); border-radius:var(--erp-radius); }
article { display:grid; grid-template-columns:minmax(130px, 22%) 1fr auto; gap:16px; align-items:center; padding:18px; }
article+article,.group { border-top:1px solid var(--erp-border-light); }
.identity { overflow-wrap:anywhere; }
small { display:block; }
.grants { display:flex; flex-wrap:wrap; gap:6px; }
.grants span { background:var(--erp-surface-subtle); padding:5px 8px; border-radius:4px; font-size:12px; }
.group { display:grid; grid-template-columns:86px 1fr; align-items:baseline; padding:9px 0; font-size:13px; line-height:1.65; }
.group :deep(.el-checkbox) { margin-right:18px; }
.warning { color:var(--erp-yellow); }
[role=alert] { color:var(--erp-red); }
@media (max-width:740px) {
  article { grid-template-columns:1fr auto; padding:12px; gap:8px; }
  .grants { grid-row:2; grid-column:1/-1; }
  .group { display:block; }
  .group strong { display:block; margin-bottom:3px; }
  .erp-heading { flex-direction:column; align-items:flex-start; }
}
</style>
