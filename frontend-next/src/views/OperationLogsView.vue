<template>
  <section class="erp-page logs">
    <header class="erp-heading">
      <div>
        <h1>{{ t('操作日志') }}</h1>
        <p>{{ t('记录本机登录、写入和访问失败。结果反映接口响应，上架最终状态请查看上架记录。') }}</p>
      </div>
      <el-button :icon="Refresh" :loading="loading" @click="load">{{ t('刷新') }}</el-button>
    </header>
    <div class="erp-card erp-card--table">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <el-input v-model.trim="keyword" :placeholder="t('搜索账号、操作、对象或路径')" clearable maxlength="100"
            :prefix-icon="Search" @keyup.enter="search" @clear="search" />
          <el-select v-model="days" :aria-label="t('时间范围')" :placeholder="t('全部时间')" @change="search">
            <el-option :label="t('全部时间')" value="" />
            <el-option :label="t('近 24 小时')" value="1" />
            <el-option :label="t('近 7 天')" value="7" />
            <el-option :label="t('近 30 天')" value="30" />
          </el-select>
          <el-select v-model="result" :aria-label="t('操作结果')" :placeholder="t('全部结果')" @change="search">
            <el-option :label="t('全部结果')" value="" />
            <el-option :label="t('成功')" value="success" />
            <el-option :label="t('拒绝')" value="denied" />
            <el-option :label="t('失败')" value="failed" />
          </el-select>
          <el-button type="primary" @click="search">{{ t('查询') }}</el-button>
        </div>
      </div>
      <el-alert v-if="error" type="error" :title="error" :closable="false" />
      <div v-loading="loading" class="erp-table-wrap">
        <div v-if="mobile" class="mobile-logs">
          <article v-for="row in logs" :key="row.id">
            <div class="log-title">
              <strong>{{ t(row.action) }}</strong>
              <el-tag size="small" :type="outcome(row.status).type">{{ outcome(row.status).label }} {{ row.status }}</el-tag>
            </div>
            <small>{{ row.username || t('未登录') }} · {{ sourceName(row.source) }} · {{ localTime(row.created_at) }}</small>
            <p v-if="row.target">{{ row.target }}</p>
            <small v-if="row.detail">{{ row.detail }}</small>
            <small>{{ row.method }} {{ row.route }}</small>
          </article>
          <el-empty v-if="!loading && !logs.length" :image-size="64" :description="t('没有符合条件的操作记录')" />
        </div>
        <el-table v-else :data="logs" height="100%" row-key="id" :empty-text="t('没有符合条件的操作记录')">
          <el-table-column :label="t('时间（本地）')" width="158">
            <template #default="{row}">
              {{ localTime(row.created_at) }}
              <small>{{ sourceName(row.source) }}</small>
            </template>
          </el-table-column>
          <el-table-column :label="t('账号')" width="138">
            <template #default="{row}">
              {{ row.username || t('未登录') }}<small v-if="row.role">{{ t(row.role) }}</small>
            </template>
          </el-table-column>
          <el-table-column :label="t('操作')" min-width="214">
            <template #default="{row}">
              {{ t(row.action) }}<small>{{ row.method }} {{ row.route }}</small>
            </template>
          </el-table-column>
          <el-table-column :label="t('对象与变更')" min-width="215">
            <template #default="{row}">
              {{ row.target || (row.detail ? '' : '—') }}<small v-if="row.detail">{{ row.detail }}</small>
            </template>
          </el-table-column>
          <el-table-column :label="t('结果')" width="105" fixed="right" align="center">
            <template #default="{row}">
              <el-tag size="small" :type="outcome(row.status).type">{{ outcome(row.status).label }} {{ row.status }}</el-tag>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <div class="erp-pagination">
        <span>{{ t('共 {total} 条', { total }) }}</span>
        <el-pagination v-model:current-page="page" :total="total" :page-size="pageSize" :pager-count="5"
          layout="prev, pager, next" background @current-change="load" />
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { locale, t } from '@/i18n'
import { onActivated, onBeforeUnmount, ref } from 'vue'
import { Refresh, Search } from '@element-plus/icons-vue'
import { apiRequest } from '@/api/client'

defineOptions({ name: 'OperationLogs' })
const sourceName = (source:string) => source==='worker' ? t('后台任务') : source==='extension' ? t('采集扩展') : t('管理端')
interface LogEntry {
  id: number
  created_at: string
  username: string
  role: string
  source: string
  method: string
  route: string
  action: string
  target: string
  detail: string
  status: number
}
const phone = window.matchMedia('(max-width: 740px)')
const mobile = ref(phone.matches)
function resize() { mobile.value = phone.matches }
phone.addEventListener('change', resize)
onBeforeUnmount(() => phone.removeEventListener('change', resize))

const logs = ref<LogEntry[]>([])
const loading = ref(false)
const error = ref('')
const days = ref('')
const keyword = ref('')
const result = ref('')
const page = ref(1)
const total = ref(0)
const pageSize = 30
let generation = 0

function localTime(time: string) {
  return new Date(time.replace(' ', 'T') + 'Z').toLocaleString(locale.value, { hour12: false })
}
function outcome(code: number) {
  if (code < 400) return { label: t('成功'), type: 'success' } as const
  if (code === 401 || code === 403) return { label: t('拒绝'), type: 'warning' } as const
  return { label: t('失败'), type: 'danger' } as const
}
async function load() {
  const current = ++generation
  loading.value = true
  const params = new URLSearchParams({
    page: String(page.value), pageSize: String(pageSize), days: days.value, result: result.value, keyword: keyword.value,
  })
  const res = await apiRequest<{ list: LogEntry[]; total: number }>('/api/operation-logs?' + params)
  if (generation !== current) return
  loading.value = false
  error.value = res.code === 200 ? '' : res.msg
  logs.value = res.data?.list || []
  total.value = res.data?.total || 0
}
function search() {
  page.value = 1
  load()
}
onActivated(load)
</script>

<style scoped>
.logs { gap:16px; }
p,small,.erp-pagination span { color:var(--erp-text-secondary); line-height:1.6; margin:4px 0 0; font-size:12px; }
small { display:block; overflow-wrap:anywhere; }
.el-input { width:260px; }
.el-select { width:124px; }
@media (max-width:740px) {
  .mobile-logs { height:100%; overflow:auto; width:100%; }
  article { padding:12px 14px; overflow-wrap:anywhere; border-bottom:1px solid var(--erp-border-light); }
  .log-title { display:flex; justify-content:space-between; align-items:center; }
  article p { color:var(--erp-text); font-size:13px; }
  .erp-toolbar-left { display:grid; grid-template-columns:1fr 1fr auto; width:100%; }
  .el-input { grid-column:1/-1; width:100%; }
  .el-select { width:100%; }
  .erp-pagination { flex-wrap:wrap; }
}
</style>
