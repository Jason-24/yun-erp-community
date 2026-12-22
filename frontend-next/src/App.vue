<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <router-view v-if="signedIn" />
  <main v-else class="entry">
    <div class="entry-grid" aria-hidden="true" />
    <div class="entry-frame">
      <div class="entry-top">
        <div class="identity">
          <YunMark />
          <div class="identity-text">
            <strong>YunERP</strong>
            <small>Ozon Seller Suite</small>
          </div>
          <span class="env-badge" :class="{ 'is-demo': demo }">
            <i class="env-dot" />
            {{ demo ? t('只读演示') : t('本地工作台') }}
          </span>
        </div>
        <LanguageSwitcher />
      </div>

      <form class="entry-card" @submit.prevent="login">
        <div class="login-title">
          <h1>{{ loading ? t('正在连接本机服务') : setup ? t('设置管理员密码') : t('登录工作台') }}</h1>
          <p v-if="!loading && setup" class="login-sub">
            {{ demo ? t('为本次预览设置独立密码，至少 8 位。') : t('首次使用请为本机 admin 账号设置至少 8 位密码。') }}
          </p>
        </div>

        <template v-if="!loading">
          <label class="field">
            <span>{{ t('账号') }}</span>
            <input v-model.trim="username" :readonly="setup" required autocomplete="username" />
          </label>
          <label class="field">
            <span>{{ t('密码') }}</span>
            <input
              v-model="password"
              type="password"
              :minlength="setup ? 8 : 1"
              required
              :autocomplete="setup ? 'new-password' : 'current-password'"
            />
          </label>
          <label v-if="setup" class="field">
            <span>{{ t('确认密码') }}</span>
            <input v-model="repeat" type="password" required autocomplete="new-password" />
          </label>
          <button type="submit" class="submit-btn" :disabled="busy">
            {{ busy ? t('请稍候…') : setup ? t('创建管理员并进入') : t('登录') }}
          </button>
        </template>
        <div v-else class="entry-loading">
          <span class="loading-bar" />
        </div>
        <p v-if="error" class="entry-error" role="alert">{{ t(error) }}</p>
      </form>
    </div>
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
    method: 'POST',
    body: JSON.stringify({ username: username.value, password: password.value }),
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
  if (
    user?.id !== previous?.id ||
    user?.role !== previous?.role ||
    JSON.stringify(user?.storeIds) !== JSON.stringify(previous?.storeIds) ||
    JSON.stringify(permissions) !== JSON.stringify(session.permissions)
  ) {
    signOut()
  }
}

onMounted(async () => {
  appStore.applyTheme(appStore.darkMode)
  window.addEventListener('yun-session-expired', signOut)
  window.addEventListener('yun-check-session', checkSession)
  window.addEventListener('focus', checkSession)
  const result = await apiRequest('/api/user/info')
  loading.value = false
  if (result.code !== 200) {
    error.value = result.msg
    return
  }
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
.entry {
  position: relative;
  height: 100dvh;
  overflow: auto;
  display: grid;
  place-items: center;
  padding: 20px;
  background: var(--erp-bg);
  color: var(--erp-text);
}
.entry-grid {
  position: fixed;
  inset: 0;
  pointer-events: none;
  background-image:
    linear-gradient(to right, var(--erp-border-light) 1px, transparent 1px),
    linear-gradient(to bottom, var(--erp-border-light) 1px, transparent 1px);
  background-size: 36px 36px;
  mask-image: radial-gradient(circle at 50% 42%, rgba(0, 0, 0, 0.55), transparent 72%);
  opacity: 0.7;
}
.entry-frame {
  position: relative;
  z-index: 1;
  width: min(424px, 100%);
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.entry-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 0 2px;
}
.identity {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.identity svg {
  width: 30px;
  height: 30px;
  color: var(--erp-blue);
  flex: none;
}
.identity-text {
  display: flex;
  flex-direction: column;
  line-height: 1.15;
}
.identity-text strong {
  color: var(--erp-text);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.02em;
}
.identity-text small {
  color: var(--erp-text-muted);
  font-size: 11px;
}
.env-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 500;
  background: var(--erp-surface);
  border: 1px solid var(--erp-border);
  color: var(--erp-text-secondary);
  white-space: nowrap;
}
.env-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--erp-green);
}
.env-badge.is-demo .env-dot {
  background: var(--erp-yellow);
}
.entry-card {
  width: 100%;
  padding: clamp(24px, 4.5vw, 32px);
  border-radius: 14px;
  background: var(--erp-surface);
  border: 1px solid var(--erp-border);
  box-shadow: var(--erp-shadow-md);
}
.login-title {
  margin-bottom: 20px;
}
h1 {
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.02em;
  margin: 0;
  color: var(--erp-text);
}
.login-sub {
  margin: 8px 0 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--erp-text-muted);
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 14px 0;
}
.field span {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--erp-text-secondary);
}
.field input {
  width: 100%;
  height: 38px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid var(--erp-border);
  background: var(--erp-surface-subtle);
  color: var(--erp-text);
  font: inherit;
  font-size: 13.5px;
  transition: border-color 0.14s ease, box-shadow 0.14s ease, background-color 0.14s ease;
}
.field input:focus {
  outline: none;
  background: var(--erp-surface);
  border-color: var(--erp-blue);
  box-shadow: 0 0 0 3px var(--erp-blue-soft);
}
.field input[readonly] {
  opacity: 0.72;
}
.submit-btn {
  display: block;
  width: 100%;
  height: 40px;
  margin-top: 22px;
  border: 0;
  border-radius: 8px;
  background: var(--erp-ink);
  color: var(--erp-ink-fg);
  font: inherit;
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.14s ease, opacity 0.14s ease;
}
.submit-btn:hover:not(:disabled) {
  background: var(--erp-ink-hover);
}
.submit-btn:disabled {
  opacity: 0.55;
  cursor: default;
}
.entry-loading {
  height: 4px;
  border-radius: 999px;
  background: var(--erp-surface-muted);
  overflow: hidden;
  margin: 12px 0;
}
.loading-bar {
  display: block;
  width: 40%;
  height: 100%;
  border-radius: 999px;
  background: var(--erp-blue);
  animation: slideBar 1.2s ease-in-out infinite;
}
@keyframes slideBar {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(350%); }
}
.entry-error {
  margin: 14px 0 0;
  padding: 9px 11px;
  border-radius: 8px;
  background: var(--erp-red-soft);
  color: var(--erp-red);
  font-size: 12.5px;
  line-height: 1.5;
}
</style>
