<template>
  <el-popover
    v-model:visible="open"
    placement="bottom-end"
    :width="340"
    trigger="click"
    popper-class="task-popover-popper"
    @show="loadTasks"
  >
    <template #reference>
      <button
        type="button"
        class="tool header-tasks"
        :class="{ 'has-running': app.runningTasks > 0 }"
        :aria-label="t('查看任务进度')"
        :title="app.runningTasks > 0 ? t('任务中心（{count} 个进行中）', { count: app.runningTasks }) : t('任务中心')"
      >
        <el-icon><Tickets /></el-icon>
        <span v-if="app.runningTasks > 0" class="task-badge">{{ app.runningTasks > 9 ? '9+' : app.runningTasks }}</span>
      </button>
    </template>

    <div class="task-pop">
      <header class="task-pop-head">
        <div class="task-pop-title">
          <strong>{{ t('任务中心') }}</strong>
          <span v-if="app.runningTasks > 0" class="task-pop-pill">
            {{ t('{count} 个进行中', { count: app.runningTasks }) }}
          </span>
        </div>
        <el-button link size="small" :loading="loading" @click="loadTasks">{{ t('刷新') }}</el-button>
      </header>

      <div v-if="loading && !items.length" class="task-pop-skeleton">
        <span class="sk-line" />
        <span class="sk-line short" />
        <span class="sk-line" />
      </div>
      <div v-else-if="!items.length" class="task-pop-empty">{{ t('当前筛选下暂无任务') }}</div>
      <div v-else class="task-pop-list">
        <button
          v-for="row in items"
          :key="row.id"
          type="button"
          class="task-pop-item"
          @click="openTask(row)"
        >
          <div class="task-pop-row">
            <strong class="task-pop-name">{{ row.kind === '上架' ? row.title : t(row.title) }}</strong>
            <el-tag :type="tagType(row)" size="small" effect="light">
              {{ t(labels[row.status]) || row.status }}
            </el-tag>
          </div>
          <div v-if="row.total" class="task-pop-progress">
            <el-progress
              :percentage="percent(row)"
              :stroke-width="4"
              :show-text="false"
              :status="isDone(row) ? 'success' : isRunning(row) ? undefined : 'warning'"
            />
            <span class="mono">{{ row.done || 0 }}/{{ row.total }}</span>
          </div>
          <div class="task-pop-meta">
            <span>{{ t(row.kind) }} · {{ row.shop || t('本机') }}</span>
            <time>{{ displayTime(row.at) }}</time>
          </div>
        </button>
      </div>

      <footer class="task-pop-foot">
        <el-button link type="primary" size="small" @click="goTasks">{{ t('查看全部') }} →</el-button>
      </footer>
    </div>
  </el-popover>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { Tickets } from '@element-plus/icons-vue'
import { t } from '@/i18n'
import { apiRequest } from '@/api/client'
import { useAppStore } from '@/stores/app'
import { displayTime } from '@/composables/workbenchTime'

const app = useAppStore()
const router = useRouter()
const open = ref(false)
const loading = ref(false)
const items = ref<any[]>([])

const labels: Record<string, string> = {
  queued: '排队中', running: '执行中', pending: '排队中', processing: '处理中',
  published: '已上架', success: '已完成', partial: '需复核', failed: '失败',
  error: '失败', interrupted: '已中断', rate_limited: '限流',
  published_with_errors: '审核异常', cancelled: '已取消', paused: '已暂停', uncertain: '待核对',
}

const isRunning = (r: any) => ['queued', 'running', 'processing', 'pending'].includes(r.status)
const isDone = (r: any) => ['published', 'success'].includes(r.status)
const tagType = (r: any) => (isRunning(r) ? 'primary' : isDone(r) ? 'success' : 'warning')
const percent = (r: any) => {
  const total = Number(r.total || 0)
  return total > 0 ? Math.max(0, Math.min(100, Math.round((Number(r.done || 0) / total) * 100))) : 0
}

let version = 0
async function loadTasks() {
  if (app.activeStorePk === null) return
  const id = ++version
  loading.value = true
  const res = await apiRequest('/api/tasks?storeId=' + encodeURIComponent(app.activeStorePk))
  if (id !== version) return
  loading.value = false
  if (res.code === 200 && Array.isArray(res.data)) {
    const running = res.data.filter(isRunning).length
    app.runningTasks = running
    items.value = res.data.slice(0, 5)
  }
}

function goTasks() {
  open.value = false
  router.push('/tasks')
}

function openTask(row: any) {
  open.value = false
  if (row.batch && /^[a-f0-9]{32}$/.test(String(row.id))) {
    router.push({ path: '/tasks', query: { batch: row.id } })
  } else {
    router.push('/tasks')
  }
}
</script>

<style scoped>
.tool {
  display: flex;
  align-items: center;
  justify-content: center;
  flex: none;
  border: 0;
  padding: 0;
  background: none;
  cursor: pointer;
  color: var(--erp-text-secondary);
  font-size: 16px;
  width: 30px;
  height: 30px;
  border-radius: 7px;
  transition: background-color 0.12s ease, color 0.12s ease;
}
.tool:hover {
  color: var(--erp-text);
  background: var(--erp-hover);
}
.header-tasks {
  position: relative;
}
.header-tasks.has-running {
  color: var(--erp-blue);
  background: var(--erp-blue-soft);
}
.task-badge {
  position: absolute;
  top: -4px;
  right: -4px;
  min-width: 16px;
  padding: 0 4px;
  border-radius: 999px;
  font: 600 10px/16px system-ui;
  background: var(--erp-blue);
  color: #fff;
  text-align: center;
  animation: taskPulse 1.8s ease-in-out infinite;
}
@keyframes taskPulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.65; }
}
.task-pop {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.task-pop-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--erp-border-light);
}
.task-pop-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
}
.task-pop-pill {
  font-size: 11px;
  font-weight: 500;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--erp-blue-soft);
  color: var(--erp-blue);
}
.task-pop-empty {
  text-align: center;
  padding: 20px 8px;
  color: var(--erp-text-muted);
  font-size: 12.5px;
}
.task-pop-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 290px;
  overflow-y: auto;
}
.task-pop-item {
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;
  text-align: left;
  padding: 8px 9px;
  border: 1px solid var(--erp-border-light);
  border-radius: 8px;
  background: var(--erp-surface-subtle);
  color: var(--erp-text);
  font: inherit;
  cursor: pointer;
  transition: border-color 0.12s ease, background-color 0.12s ease;
}
.task-pop-item:hover {
  border-color: var(--erp-border-strong);
  background: var(--erp-hover);
}
.task-pop-row,
.task-pop-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.task-pop-name {
  font-size: 12.5px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-pop-progress {
  display: grid;
  grid-template-columns: 1fr auto;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--erp-text-muted);
}
.task-pop-meta {
  font-size: 11.5px;
  color: var(--erp-text-muted);
}
.task-pop-foot {
  display: flex;
  justify-content: flex-end;
  padding-top: 6px;
  border-top: 1px solid var(--erp-border-light);
}
.task-pop-skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 6px 0;
}
.sk-line {
  display: block;
  height: 12px;
  border-radius: 6px;
  background: linear-gradient(90deg, var(--erp-surface-muted) 25%, var(--erp-hover) 50%, var(--erp-surface-muted) 75%);
  background-size: 200% 100%;
  animation: skPulse 1.4s ease-in-out infinite;
}
.sk-line.short {
  width: 65%;
}
@keyframes skPulse {
  0% { background-position: 100% 0; }
  100% { background-position: -100% 0; }
}
</style>
