<template>
  <section class="erp-page erp-page--scroll">
    <div class="erp-card">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <strong>任务中心</strong>
          <el-radio-group v-model="kind" size="small">
            <el-radio-button v-for="k in kinds" :key="k" :value="k">{{ k }}</el-radio-button>
          </el-radio-group>
          <el-select v-model="view" style="width:125px">
            <el-option v-for="v in ['全部状态','进行中','需处理','已完成']" :key="v" :value="v" />
          </el-select>
        </div>
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
      <p class="hint">每类显示最近 100 条 · 每 5 秒读取本机进度。{{ session.canManage && app.activeStoreId ? '切换到全部店铺可查看计划任务。' : '' }}</p>
      <el-alert v-if="error" type="error" :title="error" :closable="false" />
      <el-table :data="filtered" empty-text="当前筛选下暂无任务">
        <el-table-column type="expand">
          <template #default="{ row }"><div class="details">任务编号 {{ row.id }}
            <p v-for="(msg,i) in row.details" :key="i">{{ msg }}</p>
          </div></template>
        </el-table-column>
        <el-table-column label="任务" min-width="185">
          <template #default="{ row }"><strong>{{ row.title }}</strong><div class="hint">{{ row.kind }} · {{ row.shop || '本机' }}</div></template>
        </el-table-column>
        <el-table-column label="状态" width="125">
          <template #default="{ row }">
            <el-tag :type="group(row)==='进行中' ? 'primary' : group(row)==='已完成' ? 'success' : 'warning'">{{ labels[row.status] || row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="进度与反馈" min-width="250">
          <template #default="{ row }">
            <div v-if="row.total">{{ row.kind==='上架' ? '图片' : '商品' }} {{ row.done || 0 }} / {{ row.total }}</div>
            {{ row.message || '—' }}
            <div v-if="row.retryAt > now">限流等待 {{ Math.ceil(row.retryAt-now) }} 秒</div>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="170"><template #default="{ row }">{{ displayTime(row.at) }}</template></el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <el-button v-if="row.canStop || (row.retry && session.can('publish.submit'))" link type="primary" :disabled="busy" @click="act(row)">{{ row.canStop ? '停止' : '重试' }}</el-button>
            <el-button type="primary" link @click="$router.push(row.kind==='同步' ? '/online-products' : row.kind==='计划' ? '/jobs' : '/publish')">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </section>
</template>
<script setup lang="ts">
import { ref, computed, onActivated, onDeactivated, onBeforeUnmount, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useAppStore } from '@/stores/app'
import { useSessionStore } from '@/stores/session'
import { apiRequest } from '@/api/client'
import { erpApi } from '@/api/erp'
import { displayTime } from '@/composables/workbenchTime'
defineOptions({ name: 'Tasks' })
const app = useAppStore(), session = useSessionStore()
const kind = ref('全部'), view = ref('全部状态'), rows = ref<any[]>([]), error = ref('')
const kinds = computed(() => ['全部', ...new Set(rows.value.map(r => r.kind))])
const loading = ref(false), busy = ref(false), now = ref(Date.now()/1000)
const labels: Record<string,string> = { queued:'排队中', running:'执行中', pending:'排队中', processing:'处理中', published:'已上架', success:'已完成', partial:'部分失败', failed:'失败', error:'失败', interrupted:'已中断', rate_limited:'限流', published_with_errors:'审核异常', cancelled:'已取消', skipped:'已跳过', missed:'错过执行' }
const group = (r: any) => ['queued','running','processing','pending'].includes(r.status) ? '进行中' : ['published','success'].includes(r.status) ? '已完成' : '需处理'
const filtered = computed(() => rows.value.filter(r => (kind.value==='全部' || r.kind===kind.value) && (view.value==='全部状态' || group(r)===view.value)))
let timer = 0, version = 0
async function load() {
  const id = ++version
  if (app.activeStorePk === null) return
  loading.value = true
  const res = await apiRequest('/api/tasks?storeId=' + encodeURIComponent(app.activeStorePk))
  if (id !== version) return
  loading.value = false
  error.value = res.code === 200 ? '' : res.msg
  rows.value = Array.isArray(res.data) ? res.data : []
}
async function act(row: any) {
  const ok = await ElMessageBox.confirm(row.canStop ? '请求停止 ' + row.title + '？' : '重新向 ' + row.shop + ' 提交商品 ' + row.title + '？', '确认操作').catch(() => false)
  if (!ok) return
  busy.value = true
  const result = row.canStop ? await erpApi.stopJob(row.id) : await apiRequest('/api/publish/' + encodeURIComponent(row.id) + '/retry', { method:'POST' })
  busy.value = false
  ElMessage({ type:result.code===200 ? 'success' : 'error', message:result.msg })
  load()
}
watch(() => app.activeStorePk, () => { rows.value=[]; kind.value='全部'; if (timer) load() })
onActivated(() => {
  load()
  let ticks=0
  timer=window.setInterval(() => { now.value=Date.now()/1000; if (++ticks%5===0 && !loading.value && !document.hidden) load() },1000)
})
function stop() { window.clearInterval(timer); timer=0; version++; loading.value=false }
onDeactivated(stop)
onBeforeUnmount(stop)
</script>
<style scoped>
.hint { color:var(--erp-text-muted); font-size:12px; margin:6px 0 12px }
.details { padding:12px 32px; overflow-wrap:anywhere }
</style>
