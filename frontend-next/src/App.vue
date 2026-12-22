<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <router-view v-if="signedIn" />
  <main v-else class="entry">
    <form @submit.prevent="login">
      <div class="identity"><YunMark /><strong>YunERP</strong><span>{{ demo ? t('只读演示') : t('本地工作台') }}</span></div>
      <div class="login-title">
        <h1>{{ loading ? t('正在连接本机服务') : setup ? t('设置管理员密码') : t('登录工作台') }}</h1>
        <LanguageSwitcher />
      </div>
      <template v-if="!loading">
        <p v-if="setup">{{ demo ? t('为本次预览设置独立密码，至少 8 位。') : t('首次使用请为本机 admin 账号设置至少 8 位密码。') }}</p>
        <label>{{ t('账号') }}<input v-model.trim="username" :readonly="setup" required autocomplete="username"></label>
        <label>{{ t('密码') }}<input v-model="password" type="password" :minlength="setup ? 8 : 1" required
          :autocomplete="setup ? 'new-password' : 'current-password'"></label>
        <label v-if="setup">{{ t('确认密码') }}<input v-model="repeat" type="password" required autocomplete="new-password"></label>
        <button :disabled="busy">{{ busy ? t('请稍候…') : setup ? t('创建管理员并进入') : t('登录') }}</button>
      </template>
      <p v-if="error" role="alert">{{ t(error) }}</p>
    </form>
  </main>
</template>

<script setup lang="ts">
import LanguageSwitcher from '@/components/LanguageSwitcher.vue'
import { t } from '@/i18n'
import { ref, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { useSessionStore, type WebSession } from '@/stores/session'
import { apiRequest } from '@/api/client'
import YunMark from '@/components/YunMark.vue'

const appStore = useAppStore()
const session = useSessionStore()
const router = useRouter()
const signedIn = ref(false)
const loading = ref(true)
const setup = ref(false)
const demo = ref(false)
const busy = ref(false)
const username = ref('admin')
const password = ref('')
const repeat = ref('')
const error = ref('')

async function enter(data: WebSession) {
  password.value = repeat.value = ''
  if (!data?.user || !data.permissions?.includes('workspace.read')) {
    error.value = '无法获取账号权限，请检查服务版本并重新登录'
    return
  }
  session.$patch({ user: data.user, demo: data.demo, permissions: data.permissions })
  username.value = data.user.username
  // 初次打开直链时，路由解析可能早于会话恢复。先检查再挂载业务组件。
  await router.isReady()
  if (!session.canVisit(router.currentRoute.value.meta)) await router.replace('/home')
  signedIn.value = true
  setup.value = false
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
  if (result.code === 200) await enter(result.data)
  else error.value = result.msg
  busy.value = false
}

function signOut(event?: Event) {
  signedIn.value = false
  session.$reset()
  appStore.$reset()
  error.value = event instanceof CustomEvent && event.detail === 'password-changed' ? '' : '会话已过期，请重新登录'
}

async function checkSession() {
  if (!signedIn.value) return
  const previous = session.user
  const result = await apiRequest('/api/user/info')
  if (previous !== session.user) return
  if (result.code === 401) return signOut()
  if (result.code !== 200) return
  const { user, permissions } = result.data || {}
  if (user?.id !== previous?.id || user?.role !== previous?.role
      || JSON.stringify(user?.storeIds) !== JSON.stringify(previous?.storeIds)
      || JSON.stringify(permissions) !== JSON.stringify(session.permissions)) signOut()
}

onMounted(async () => {
  appStore.applyTheme(appStore.darkMode)
  window.addEventListener('yun-session-expired', signOut)
  window.addEventListener('yun-check-session', checkSession)
  window.addEventListener('focus', checkSession)
  const result = await apiRequest('/api/user/info')
  loading.value = false
  if (result.code !== 200) { error.value = result.msg; return }
  setup.value = result.data.needsSetup
  demo.value = result.data.demo
  if (result.data.isLoggedIn) await enter(result.data)
})
onUnmounted(() => {
  window.removeEventListener('yun-session-expired', signOut)
  window.removeEventListener('yun-check-session', checkSession)
  window.removeEventListener('focus', checkSession)
})
</script>

<style scoped>
.entry { height:100dvh; overflow:auto; display:grid; place-items:center; padding:18px; background:var(--erp-bg); color:var(--erp-text) }
form { width:min(410px,100%); padding:clamp(22px,5vw,36px); border-radius:12px; background:var(--erp-surface); border:1px solid var(--erp-border); box-shadow:0 4px 14px #16162708 }
.identity { display:flex; align-items:center; gap:9px; margin-bottom:30px; }
.identity svg { width:36px; color:var(--erp-blue); }
.identity span { color:var(--erp-text-muted); margin-left:auto; font-size:12px; background:var(--erp-surface-subtle); padding:4px 9px; border-radius:5px; }
strong { color:var(--erp-text); font-size:21px; letter-spacing:-.6px }
.login-title { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin:16px 0 20px }
h1 { flex:1 1 160px; font-size:22px; margin:0 }
label { display:block; font-weight:500; margin:14px 0 }
input,button { display:block; font:inherit; width:100%; border-radius:7px; padding:11px; margin-top:6px; box-sizing:border-box }
input { border:1px solid var(--erp-border); color:var(--erp-text); background:var(--erp-surface) }
button { margin-top:24px; border:0; background:#6064ca; color:white; cursor:pointer; font-weight:600; font-size:14px }
button:hover { background:#5457bd }
input:focus { outline:2px solid #b2b3ed; border-color:transparent }
p { font-size:14px; line-height:1.6; color:var(--erp-text-secondary) }
[role=alert] { color:#ad3529 }
</style>
