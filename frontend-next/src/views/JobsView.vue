<template>
  <div class="erp-page">
    <div class="erp-card erp-card--table">
      <div class="erp-toolbar">
        <div class="erp-toolbar-left">
          <strong style="font-size: 14px">后台定时任务</strong>
          <span style="font-size: 12px; color: var(--erp-text-muted)">
            支持启停、修改 Cron 计划、立即执行、查看与清空历史日志
          </span>
        </div>
        <div class="erp-toolbar-right">
          <el-button v-if="deletedJobs.length" size="small" type="warning" plain @click="restoreAllJobs">
            恢复已删任务 ({{ deletedJobs.length }})
          </el-button>
          <el-button :icon="Refresh" @click="loadJobs">刷新</el-button>
        </div>
      </div>

      <div class="erp-table-wrap" v-loading="loading">
        <el-table :data="jobs" border stripe height="100%" row-key="job_id">
          <el-table-column label="任务名称" min-width="240">
            <template #default="{ row }">
              <div>
                <div style="display: flex; align-items: center; gap: 6px">
                  <strong>{{ row.name }}</strong>
                  <el-tag v-if="row.executing" type="primary" size="small" effect="light">执行中</el-tag>
                </div>
                <div style="font-size: 11.5px; color: var(--erp-text-muted); margin-top: 2px">
                  {{ row.description }}
                </div>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="执行计划 (Cron)" width="195">
            <template #default="{ row }">
              <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px">
                <div>
                  <div style="font-size: 12.5px">{{ formatCron(row.cron) }}</div>
                  <div class="mono" style="font-size: 11px; color: var(--erp-text-muted)">{{ row.cron }}</div>
                </div>
                <el-button link type="primary" size="small" @click="openScheduleDialog(row)">修改</el-button>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="启用状态" width="90" align="center">
            <template #default="{ row }">
              <el-switch
                :model-value="Boolean(row.enabled)"
                :loading="busyIds[row.job_id]"
                @change="(v: any) => toggleJob(row, Boolean(v))"
              />
            </template>
          </el-table-column>

          <el-table-column label="最近执行结果" min-width="230">
            <template #default="{ row }">
              <div v-if="row.last">
                <el-tag
                  :type="lastStatusType(row.last.status)"
                  size="small"
                  effect="light"
                >
                  {{ lastStatusLabel(row.last.status) }}
                </el-tag>
                <span style="margin-left: 6px; font-size: 12px; color: var(--erp-text-secondary)">
                  {{ row.last.message || '完成' }}
                </span>
                <div class="mono" style="font-size: 11px; color: var(--erp-text-muted); margin-top: 2px">
                  {{ formatTime(row.last.started_at) }}
                  <span v-if="row.last.duration_ms != null"> · {{ row.last.duration_ms }}ms</span>
                </div>
              </div>
              <span v-else style="color: var(--erp-text-muted); font-size: 12px">尚未执行</span>
            </template>
          </el-table-column>

          <el-table-column label="下次执行" width="142">
            <template #default="{ row }">
              <span class="mono" style="font-size: 12px; color: var(--erp-text-muted)">
                {{ row.enabled && row.next_run_at ? formatTime(row.next_run_at) : '已暂停' }}
              </span>
            </template>
          </el-table-column>

          <el-table-column label="操作" width="215" fixed="right" align="center">
            <template #default="{ row }">
              <el-button
                v-if="row.executing"
                link
                type="warning"
                @click="stopJob(row)"
              >
                停止
              </el-button>
              <el-button
                v-else
                link
                type="primary"
                :loading="busyIds[row.job_id]"
                @click="runNow(row)"
              >
                立即执行
              </el-button>
              <el-button link type="info" @click="openLogs(row)">
                日志{{ row.log_count ? ` (${row.log_count})` : '' }}
              </el-button>
              <el-popconfirm
                v-if="row.deletable"
                title="确定隐藏/删除该示例任务？"
                @confirm="deleteJob(row)"
              >
                <template #reference>
                  <el-button link type="danger">删除</el-button>
                </template>
              </el-popconfirm>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <!-- Edit Cron Schedule Dialog -->
    <el-dialog v-model="scheduleVisible" :title="`修改执行计划 · ${scheduleJob?.name || ''}`" width="440px">
      <el-form label-width="92px">
        <el-form-item label="快捷预设">
          <el-select v-model="scheduleCron" placeholder="选择常用周期" style="width: 100%">
            <el-option label="每小时整点 (0 * * * *)" value="0 * * * *" />
            <el-option label="每 4 小时 (0 */4 * * *)" value="0 */4 * * *" />
            <el-option label="每天 03:00 (0 3 * * *)" value="0 3 * * *" />
            <el-option label="每天 09:00 (0 9 * * *)" value="0 9 * * *" />
            <el-option label="每周一 03:00 (0 3 * * 1)" value="0 3 * * 1" />
          </el-select>
        </el-form-item>
        <el-form-item label="Cron 表达式">
          <el-input v-model="scheduleCron" class="mono" placeholder="分 时 日 月 周，例如 0 9 * * *" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="scheduleVisible = false">取消</el-button>
        <el-button type="primary" :loading="scheduleSaving" @click="saveSchedule">保存计划</el-button>
      </template>
    </el-dialog>

    <!-- Execution Logs Drawer -->
    <el-drawer v-model="logsVisible" :title="`执行日志 · ${activeJob?.name || ''}`" size="620px">
      <div style="margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center">
        <span style="font-size: 12px; color: var(--erp-text-muted)">
          默认自动保留最近 30 天 / 单任务 200 条记录
        </span>
        <div style="display: flex; gap: 8px">
          <el-button size="small" @click="activeJob && openLogs(activeJob)">刷新</el-button>
          <el-popconfirm title="确定清空该任务的历史执行日志？" @confirm="clearLogs">
            <template #reference>
              <el-button size="small" type="danger" plain :disabled="!logs.length">清空日志</el-button>
            </template>
          </el-popconfirm>
        </div>
      </div>
      <el-table :data="logs" border size="small" v-loading="logsLoading">
        <el-table-column label="时间" width="128">
          <template #default="{ row }">
            <span class="mono">{{ formatTime(row.started_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="84" align="center">
          <template #default="{ row }">
            <el-tag :type="lastStatusType(row.status)" size="small" effect="light">
              {{ lastStatusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="76" align="right">
          <template #default="{ row }">
            <span class="mono">{{ row.duration_ms != null ? `${row.duration_ms}ms` : '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="结果摘要">
          <template #default="{ row }">
            {{ row.message || row.result_summary || row.error_message || '—' }}
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { erpApi } from '@/api/erp'

defineOptions({ name: 'Jobs' })

const loading = ref(false)
const jobs = ref<any[]>([])
const deletedJobs = ref<any[]>([])
const busyIds = reactive<Record<string, boolean>>({})

const scheduleVisible = ref(false)
const scheduleSaving = ref(false)
const scheduleJob = ref<any>(null)
const scheduleCron = ref('')

const logsVisible = ref(false)
const logsLoading = ref(false)
const activeJob = ref<any>(null)
const logs = ref<any[]>([])

function formatTime(v?: string) {
  if (!v) return '—'
  return String(v).replace('T', ' ').slice(5, 16)
}

function formatCron(cron?: string) {
  if (!cron) return '未设置'
  const c = cron.trim()
  const presets: Record<string, string> = {
    '0 * * * *': '每小时整点',
    '0 */4 * * *': '每 4 小时',
    '0 3 * * *': '每天 03:00',
    '0 9 * * *': '每天 09:00',
    '0 3 * * 1': '每周一 03:00',
    '0 3 * * 0': '每周日 03:00',
  }
  return presets[c] || `自定义 (${c})`
}

function lastStatusLabel(s?: string) {
  const map: Record<string, string> = {
    success: '成功',
    failed: '失败',
    skipped: '跳过',
    cancelled: '已取消',
    running: '执行中',
  }
  return map[s || ''] || s || '-'
}

function lastStatusType(s?: string): any {
  if (s === 'success') return 'success'
  if (s === 'failed') return 'danger'
  if (s === 'running') return 'primary'
  return 'info'
}

async function loadJobs() {
  loading.value = true
  try {
    const [res, delRes] = await Promise.all([erpApi.getJobs(), erpApi.getDeletedJobs()])
    if (res.code === 200) {
      jobs.value = Array.isArray(res.data) ? res.data : res.data?.jobs || []
    }
    if (delRes.code === 200) {
      deletedJobs.value = Array.isArray(delRes.data) ? delRes.data : delRes.data?.jobs || []
    }
  } finally {
    loading.value = false
  }
}

async function toggleJob(row: any, enabled: boolean) {
  const id = row.job_id
  busyIds[id] = true
  try {
    const res = await erpApi.toggleJob(id, enabled)
    if (res.code === 200) {
      ElMessage.success(enabled ? `已启用「${row.name}」` : `已暂停「${row.name}」`)
      await loadJobs()
    } else {
      ElMessage.error(res.msg || '切换状态失败')
    }
  } finally {
    busyIds[id] = false
  }
}

async function runNow(row: any) {
  const id = row.job_id
  busyIds[id] = true
  try {
    const res = await erpApi.runJobNow(id)
    if (res.code === 200) {
      ElMessage.success(`已触发执行「${row.name}」`)
      setTimeout(loadJobs, 800)
    } else {
      ElMessage.error(res.msg || '执行失败')
    }
  } finally {
    busyIds[id] = false
  }
}

async function stopJob(row: any) {
  const res = await erpApi.stopJob(row.job_id)
  if (res.code === 200) {
    ElMessage.success('已请求停止任务')
    setTimeout(loadJobs, 600)
  } else {
    ElMessage.error(res.msg || '停止失败')
  }
}

function openScheduleDialog(row: any) {
  scheduleJob.value = row
  scheduleCron.value = row.cron || ''
  scheduleVisible.value = true
}

async function saveSchedule() {
  if (!scheduleJob.value || !scheduleCron.value.trim()) return
  scheduleSaving.value = true
  try {
    const res = await erpApi.updateJobSchedule(scheduleJob.value.job_id, scheduleCron.value.trim())
    if (res.code === 200) {
      ElMessage.success('执行计划已更新')
      scheduleVisible.value = false
      loadJobs()
    } else {
      ElMessage.error(res.msg || '更新失败')
    }
  } finally {
    scheduleSaving.value = false
  }
}

async function deleteJob(row: any) {
  const res = await erpApi.deleteJob(row.job_id)
  if (res.code === 200) {
    ElMessage.success('已删除任务')
    loadJobs()
  } else {
    ElMessage.error(res.msg || '删除失败')
  }
}

async function restoreAllJobs() {
  const res = await erpApi.restoreJobs()
  if (res.code === 200) {
    ElMessage.success('已恢复隐藏任务')
    loadJobs()
  } else {
    ElMessage.error(res.msg || '恢复失败')
  }
}

async function openLogs(row: any) {
  activeJob.value = row
  logsVisible.value = true
  logsLoading.value = true
  try {
    const res = await erpApi.getJobLogs(row.job_id, 50)
    logs.value = res.code === 200 ? res.data?.list || res.data?.logs || [] : []
  } finally {
    logsLoading.value = false
  }
}

async function clearLogs() {
  if (!activeJob.value) return
  const res = await erpApi.clearJobLogs(activeJob.value.job_id)
  if (res.code === 200) {
    ElMessage.success('执行日志已清空')
    logs.value = []
    loadJobs()
  } else {
    ElMessage.error(res.msg || '清空失败')
  }
}

onMounted(loadJobs)
</script>
