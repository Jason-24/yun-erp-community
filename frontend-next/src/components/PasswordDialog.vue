<template>
  <el-dialog :model-value="true" append-to-body width="min(420px, 94vw)"
    :title="target ? t('重置密码 · ') + target.username : t('修改密码')"
    :close-on-click-modal="false" :before-close="close" @closed="emit('close')">
    <el-form label-position="top" size="default" @submit.prevent="save">
      <el-form-item v-if="!target" :label="t('当前密码')">
        <el-input v-model="current" autocomplete="current-password" type="password" show-password />
      </el-form-item>
      <el-form-item :label="t('新密码')">
        <el-input v-model="password" autocomplete="new-password" type="password" show-password :placeholder="t('至少 8 个字符')" />
      </el-form-item>
      <el-form-item :label="t('确认新密码')">
        <el-input v-model="repeat" autocomplete="new-password" type="password" @keyup.enter="save" />
      </el-form-item>
      <p>{{ target ? '' : t('请先保存正在编辑的内容。') }}{{ t('修改后，该账号的所有会话和扩展配对码会立即失效，需要重新登录。') }}</p>
      <p v-if="error" role="alert" style="color:var(--erp-red)">{{ error }}</p>
    </el-form>
    <template #footer>
      <el-button :disabled="busy" @click="emit('close')">{{ t('取消') }}</el-button>
      <el-button type="primary" :loading="busy" @click="save">{{ target ? t('确认重置') : t('保存并重新登录') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { apiRequest } from '@/api/client'
import type { Account } from '@/stores/session'

const props = defineProps<{ target?: Account }>()
const emit = defineEmits<{ close: [] }>()
const current = ref('')
const password = ref('')
const repeat = ref('')
const busy = ref(false)
const error = ref('')
function close(done: () => void) {
  if (!busy.value) done()
}
async function save() {
  if (busy.value) return
  if (!props.target && !current.value) { error.value = t('请输入当前密码'); return }
  if (password.value.length < 8 || !password.value.trim()) { error.value = t('新密码至少 8 个字符'); return }
  if (password.value !== repeat.value) { error.value = t('两次输入的密码不一致'); return }
  busy.value = true
  const path = props.target ? '/api/accounts/' + props.target.id + '/password' : '/api/auth/password'
  const res = await apiRequest(path, {
    method: 'PUT',
    body: JSON.stringify({ newPassword: password.value, currentPassword: props.target ? undefined : current.value }),
  })
  busy.value = false
  if (res.code !== 200) { error.value = res.msg; return }
  emit('close')
  ElMessage.success(res.msg)
  if (!props.target) window.dispatchEvent(new CustomEvent('yun-session-expired', { detail: 'password-changed' }))
}
</script>
