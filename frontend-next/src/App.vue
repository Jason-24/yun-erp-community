<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <router-view v-if="signedIn" />
  <main v-else class="entry">
    <form @submit.prevent="login">
      <div class="identity"><YunMark /><strong>YunERP</strong><span>{{ demo ? '只读演示' : '本地工作台' }}</span></div>
      <h1>{{ loading ? '正在连接本机服务' : setup ? '设置管理员密码' : '登录工作台' }}</h1>
      <template v-if="!loading">
        <p v-if="setup">{{ demo ? '为本次预览设置独立密码，至少 8 位。' : '首次使用请为本机 admin 账号设置至少 8 位密码。' }}</p>
        <label>账号<input v-model.trim="username" :readonly="setup" required autocomplete="username"></label>
        <label>密码<input v-model="password" type="password" :minlength="setup ? 8 : 1" required
          :autocomplete="setup ? 'new-password' : 'current-password'"></label>
        <label v-if="setup">确认密码<input v-model="repeat" type="password" required autocomplete="new-password"></label>
        <button :disabled="busy">{{ busy ? '请稍候…' : setup ? '创建管理员并进入' : '登录' }}</button>
      </template>
      <p v-if="error" role="alert">{{ error }}</p>
    </form>
  </main>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, provide } from 'vue'
import { useAppStore } from '@/stores/app'
import { apiRequest } from '@/api/client'
import YunMark from '@/components/YunMark.vue'

const appStore = useAppStore()
const signedIn = ref(false)
const loading = ref(true)
const setup = ref(false)
const demo = ref(false)
const busy = ref(false)
const username = ref('admin')
const password = ref('')
const repeat = ref('')
const error = ref('')
provide('demo', demo)
const account = ref('')
provide('accountName', account)

function enter(user?: { username?: string; nickname?: string }) {
  account.value = user?.nickname || user?.username || username.value
  signedIn.value = true
  setup.value = false
  password.value = repeat.value = ''
  appStore.loadStores()
}

async function login() {
  if (busy.value) return
  if (setup.value && password.value !== repeat.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  busy.value = true
  const result = await apiRequest('/api/auth/login', {
    method: 'POST', body: JSON.stringify({ username: username.value, password: password.value })
  })
  busy.value = false
  if (result.code === 200) enter(result.data?.user)
  else error.value = result.msg
}

function signOut() {
  account.value = ''
  signedIn.value = false
  error.value = '会话已过期，请重新登录'
}

onMounted(async () => {
  appStore.applyTheme(appStore.darkMode)
  window.addEventListener('yun-session-expired', signOut)
  const result = await apiRequest('/api/user/info')
  loading.value = false
  if (result.code !== 200) { error.value = result.msg; return }
  setup.value = result.data.needsSetup
  demo.value = result.data.demo
  if (result.data.isLoggedIn) enter(result.data.user)
})
onUnmounted(() => window.removeEventListener('yun-session-expired', signOut))
</script>

<style scoped>
.entry { height:100dvh; overflow:auto; display:grid; place-items:center; padding:18px; background:var(--erp-bg); color:var(--erp-text) }
form { width:min(410px,100%); padding:clamp(22px,5vw,36px); border-radius:12px; background:var(--erp-surface); border:1px solid var(--erp-border); box-shadow:0 4px 14px #16162708 }
.identity { display:flex; align-items:center; gap:9px; margin-bottom:30px; }
.identity svg { width:36px; color:var(--erp-blue); }
.identity span { color:var(--erp-text-muted); margin-left:auto; font-size:12px; background:var(--erp-surface-subtle); padding:4px 9px; border-radius:5px; }
strong { color:var(--erp-text); font-size:21px; letter-spacing:-.6px }
h1 { font-size:22px; margin:16px 0 20px }
label { display:block; font-weight:500; margin:14px 0 }
input,button { display:block; font:inherit; width:100%; border-radius:7px; padding:11px; margin-top:6px; box-sizing:border-box }
input { border:1px solid var(--erp-border); color:#172b42; background:var(--erp-surface) }
button { margin-top:24px; border:0; background:#6064ca; color:white; cursor:pointer; font-weight:600; font-size:14px }
button:hover { background:#5457bd }
input:focus { outline:2px solid #b2b3ed; border-color:transparent }
p { font-size:14px; line-height:1.6; color:var(--erp-text-secondary) }
[role=alert] { color:#ad3529 }
</style>
