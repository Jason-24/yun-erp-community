<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
<template>
  <div class="erp-shell" :class="{ 'is-collapsed': collapsed }">
    <aside class="erp-sidebar">
      <div class="brand-row">
        <button v-if="!collapsed" type="button" class="erp-brand" :aria-label="t('返回工作台')" @click="router.push('/home')">
          <YunMark /><strong>YunERP</strong><small>Ozon</small>
        </button>
        <button type="button" class="tool" :title="collapsed ? t('展开侧栏') : t('收起侧栏')" @click="toggleMenu">
          <svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5">
            <rect x="2.4" y="3" width="15.2" height="14" rx="2.5"/><path d="M7.4 3v14"/>
          </svg>
        </button>
      </div>
      <button class="search-launch" type="button" :title="t('搜索与快捷操作 (Ctrl+K)')" @click="openCommands">
        <el-icon><Search /></el-icon><template v-if="!collapsed"><span>{{ t('搜索与跳转') }}</span><kbd>Ctrl K</kbd></template>
      </button>
      <el-scrollbar class="erp-menu-scroll">
        <el-menu :default-active="activeMenu" :collapse="collapsed" :collapse-transition="false" router
          class="erp-side-menu" @select="menuOpen=false">
          <template v-for="group in navGroups" :key="group.label">
            <button v-if="!collapsed" type="button" class="menu-section" :aria-expanded="!folded.includes(group.label)"
              @click="toggleGroup(group.label)">
              <span>{{ t(group.label) }}</span><el-icon><ArrowDown /></el-icon>
            </button>
            <template v-if="collapsed || !folded.includes(group.label)">
              <el-menu-item v-for="item in group.items" :key="item.path" :index="item.path" :title="t(item.label)">
                <el-icon><component :is="item.icon" /></el-icon>
                <template #title><span>{{ t(item.label) }}</span></template>
              </el-menu-item>
            </template>
          </template>
          <el-sub-menu v-if="settings.length" index="settings-group">
            <template #title><el-icon><Setting /></el-icon><span>{{ t('系统设置') }}</span></template>
            <el-menu-item v-for="item in settings" :key="item.path" :index="item.path">
              <el-icon class="sub-icon"><component :is="item.icon" /></el-icon>
              <span>{{ t(item.label) }}</span>
            </el-menu-item>
          </el-sub-menu>
        </el-menu>
      </el-scrollbar>

      <el-dropdown trigger="click" placement="top-start" class="account-dropdown">
        <button type="button" class="account-menu" :aria-label="account + t(' 账号菜单')">
          <b>{{ accountInitial }}</b>
          <template v-if="!collapsed">
            <span class="account-meta">
              <span class="account-name">{{ account }}</span>
              <small v-if="!session.demo" class="account-role">{{ session.user.role?.startsWith('custom:') ? session.user.roleName : t(session.user.roleName) }}</small>
            </span>
            <el-icon><Sort /></el-icon>
          </template>
        </button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-if="session.canManage" @click="showPair = true">{{ t('扩展配对') }}</el-dropdown-item>
            <el-dropdown-item @click="inbox?.open(true)">{{ t('系统公告') }}</el-dropdown-item>
            <el-dropdown-item @click="appStore.toggleTheme()">{{ appStore.darkMode ? t('切换亮色') : t('切换暗色') }}</el-dropdown-item>
            <el-dropdown-item v-if="session.canManage" @click="router.push('/accounts')">{{ t('账号与权限') }}</el-dropdown-item>
            <el-dropdown-item v-if="session.canChangePassword" @click="showPassword = true">{{ t('修改密码') }}</el-dropdown-item>
            <el-dropdown-item divided @click="logout">{{ t('退出登录') }}</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </aside>

    <button v-if="!collapsed" type="button" class="mobile-shade" :aria-label="t('收起侧栏')" @click="toggleMenu" />
    <div class="erp-main">
      <header class="erp-header">
        <button class="tool mobile-only" type="button" :aria-label="menuOpen ? t('收起侧栏') : t('展开侧栏')" @click="toggleMenu">
          <el-icon><Fold v-if="menuOpen"/><Expand v-else/></el-icon>
        </button>
        <div class="tabs-frame">
          <div class="tabs-viewport" :class="{ 'fade-left': tabFadeLeft, 'fade-right': tabFadeRight }">
            <nav ref="tabs" :aria-label="t('打开的页面')" class="erp-tabs-scroll" @scroll="updateTabFade" @wheel="onTabsWheel">
              <div v-for="tab in appStore.visitedTabs" :key="tab.path" class="erp-tag-tab"
                :class="{ 'is-active': route.path === tab.path }">
                <button type="button" class="tab-link" :title="tabTitle(tab)" :aria-current="route.path === tab.path ? 'page' : undefined"
                  @click="router.push(tab.path)" @auxclick.middle.prevent="!tab.affix && handleCloseTab(tab.path)">
                  <el-icon v-if="appStore.visitedTabs.length === 1" class="single-tab-icon"><component :is="activeIcon" /></el-icon>
                  <span v-if="tab.dirty" class="erp-tag-dirty-dot" :title="t('有未保存修改')"></span>
                  <span class="erp-tag-label">{{ tabTitle(tab) }}</span>
                </button>
                <button v-if="!tab.affix" type="button" class="erp-tag-close" :aria-label="t('关闭') + ' ' + tabTitle(tab)"
                  @click="handleCloseTab(tab.path)"><el-icon><Close /></el-icon></button>
              </div>
            </nav>
          </div>
          <el-dropdown v-if="appStore.visitedTabs.length > 1" trigger="click" @command="handleTabMenu">
            <button type="button" :title="t('页签操作')" class="tool tabs-more"><el-icon><ArrowDown /></el-icon></button>
            <template #dropdown>
              <el-dropdown-menu>
                <template v-if="compact">
                  <el-dropdown-item v-for="tab in appStore.visitedTabs" :key="tab.path"
                    :disabled="route.path === tab.path" :command="tab.path">{{ tabTitle(tab) }}{{ tab.dirty ? ' •' : '' }}</el-dropdown-item>
                </template>
                <el-dropdown-item command="other" :divided="compact">{{ t('关闭其他页签') }}</el-dropdown-item>
                <el-dropdown-item command="all">{{ t('关闭全部页签') }}</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <div class="erp-header-right">
          <button class="tool mobile-only" type="button" :aria-label="t('搜索与跳转')" @click="openCommands"><el-icon><Search /></el-icon></button>
          <el-select v-if="!session.demo" v-model="selectedStore" :placeholder="t('全部店铺')" clearable size="small"
            class="erp-store-select" :class="{ 'has-store': Boolean(selectedStore) }">
            <template #prefix>
              <span class="store-dot" :class="{ 'is-active': Boolean(selectedStore) }" />
            </template>
            <el-option :label="t('全部店铺')" value="" />
            <el-option v-for="s in appStore.stores" :key="s.store_id || s.id"
              :label="s.alias + ' (' + (s.currency || 'CNY') + ')'" :value="String(s.store_id || s.id)" />
          </el-select>
          <el-button v-if="session.can('products.write') && route.path !== '/collect' && route.path !== '/collect/new'" type="primary" class="header-create" :icon="Plus"
            @click="quickCreateProduct">{{ t('新建商品') }}</el-button>
          <span v-if="session.readOnly" class="read-only"><el-icon><View /></el-icon>{{ session.demo ? t('只读演示') : t('只读') }}</span>
          <el-button v-if="session.canManage" text class="header-pair" @click="showPair = true">{{ t('扩展配对') }}</el-button>
          <TaskPopover />
          <MessageCenter ref="inbox" />
          <LanguageSwitcher compact />
          <button type="button" class="tool header-theme" :aria-label="appStore.darkMode ? t('切换亮色') : t('切换暗色')"
            :title="appStore.darkMode ? t('切换亮色') : t('切换暗色')" @click="appStore.toggleTheme()">
            <el-icon><Sunny v-if="appStore.darkMode"/><Moon v-else/></el-icon>
          </button>
        </div>
      </header>

      <!-- Workspace Content -->
      <main class="erp-workspace">
        <router-view v-slot="{ Component, route: currentRoute }">
          <keep-alive :include="appStore.cachedViews" :max="12">
            <component v-if="!isEditorRoute(currentRoute.name)" :is="Component" :key="currentRoute.path" />
          </keep-alive>
          <!-- Closing a specific editor must dispose its draft, even when other editors remain open. -->
          <keep-alive v-for="tab in editorTabs" :key="tab.path">
            <component v-if="currentRoute.path === tab.path" :is="Component" />
          </keep-alive>
        </router-view>
      </main>
    </div>

    <CommandMenu ref="commands" :pages="commandPages" @notices="inbox?.open(true)" />
    <PasswordDialog v-if="showPassword" @close="showPassword = false" />
    <el-dialog v-if="session.canManage" v-model="showPair" :title="t('连接采集扩展')" width="min(460px, 94vw)" append-to-body
      @closed="pairToken = ''">
      <p>{{ t('配对后扩展可采集商品、保存测算参数和选品规则、读取店铺列表并提交发布。请勿转发配对码。') }}</p>
      <p>{{ t('配对码有效期为 24 小时。生成新码、退出账号或重启服务时，当前账号的旧码会立即失效。') }}</p>
      <template v-if="pairToken">
        <el-input v-model="pairToken" type="password" show-password readonly :aria-label="t('配对码')" />
        <p>{{ t('请将配对码粘贴到扩展选项并保存。关闭后无法再次查看。') }}</p>
      </template>
      <template #footer>
        <el-button type="danger" plain :disabled="pairBusy" @click="revokePair">{{ t('撤销配对') }}</el-button>
        <el-button v-if="pairToken" type="primary" @click="copyPair">{{ t('复制配对码') }}</el-button>
        <el-button v-else type="primary" :loading="pairBusy" @click="pairExtension">{{ t('生成新配对码') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import LanguageSwitcher from '@/components/LanguageSwitcher.vue'
import { t } from '@/i18n'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  ArrowDown, Box, Close, Coin, Collection, Cpu, DataAnalysis, DataLine, Discount, Document,
  Expand, Fold, FolderChecked, FolderOpened, Goods, Key, List, MagicStick, Moon, Odometer,
  OfficeBuilding, Operation, Picture, PictureFilled, Plus, Refresh, Search, Setting, Shop,
  Sort, Sunny, Tickets, Timer, TrendCharts, Upload, User, View, Wallet,
} from '@element-plus/icons-vue'
import { useAppStore, tabTitle } from '@/stores/app'
import { useSessionStore } from '@/stores/session'
import PasswordDialog from '@/components/PasswordDialog.vue'
import CommandMenu from '@/components/CommandMenu.vue'
import MessageCenter from '@/components/MessageCenter.vue'
import TaskPopover from '@/components/TaskPopover.vue'
import YunMark from '@/components/YunMark.vue'
import { apiRequest } from '@/api/client'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const appStore = useAppStore()
const account = computed(() => session.user?.nickname || session.user?.username || '')
const showPassword = ref(false)
const accountInitial = computed(() => account.value.charAt(0).toLocaleUpperCase() || 'A')
const tabs = ref<HTMLElement>()
const tabFadeLeft = ref(false)
const tabFadeRight = ref(false)

function updateTabFade() {
  const el = tabs.value
  if (!el) { tabFadeLeft.value = tabFadeRight.value = false; return }
  tabFadeLeft.value = el.scrollLeft > 4
  tabFadeRight.value = el.scrollLeft + el.clientWidth < el.scrollWidth - 4
}
function onTabsWheel(event: WheelEvent) {
  const el = tabs.value
  if (!el || el.scrollWidth <= el.clientWidth) return
  if (Math.abs(event.deltaY) > Math.abs(event.deltaX)) {
    event.preventDefault()
    el.scrollLeft += event.deltaY
    updateTabFade()
  }
}
const commands = ref<InstanceType<typeof CommandMenu>>()
function openCommands() {
  menuOpen.value = false
  commands.value?.open()
}
const narrow = window.matchMedia('(max-width: 900px)')
const compact = ref(narrow.matches)
const menuOpen = ref(false)
const collapsed = computed(() => compact.value ? !menuOpen.value : appStore.sidebarCollapsed)
function toggleMenu() {
  if (compact.value) menuOpen.value = !menuOpen.value
  else appStore.toggleSidebar()
}
function resizeMenu() {
  compact.value = narrow.matches
  menuOpen.value = false
}
function onShortcut(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    if (!Array.from(document.querySelectorAll('.el-overlay')).some(el => el.getClientRects().length)) openCommands()
  }
  if (e.key === 'Escape') menuOpen.value = false
}
narrow.addEventListener('change', resizeMenu)
window.addEventListener('keydown', onShortcut)
window.addEventListener('resize', updateTabFade)
onBeforeUnmount(() => {
  narrow.removeEventListener('change', resizeMenu)
  window.removeEventListener('keydown', onShortcut)
  window.removeEventListener('resize', updateTabFade)
})
const showPair = ref(false)
const pairToken = ref('')
const pairBusy = ref(false)

async function pairExtension() {
  pairBusy.value = true
  const res = await apiRequest('/api/auth/extension', { method: 'POST' })
  pairBusy.value = false
  if (res.code !== 200) return ElMessage.error(res.msg)
  if (showPair.value) pairToken.value = res.data.token
}
async function revokePair() {
  try {
    await ElMessageBox.confirm(t('当前账号的扩展将立即断开，工作台仍保持登录。'), t('撤销配对'))
  } catch { return }
  pairBusy.value = true
  const res = await apiRequest('/api/auth/extension', { method: 'DELETE' })
  pairBusy.value = false
  if (res.code !== 200) return ElMessage.error(res.msg)
  showPair.value = false
  ElMessage.success(res.msg)
}
async function copyPair() {
  try {
    await navigator.clipboard.writeText(pairToken.value)
    ElMessage.success(t('已复制到剪贴板'))
  } catch { ElMessage.warning(t('请显示配对码后手动复制')) }
}
async function logout() {
  try {
    await ElMessageBox.confirm(t('退出会关闭当前页面并撤销配对码，请先保存编辑内容。'), t('退出登录'))
  } catch { return }
  const res = await apiRequest('/api/auth/logout', { method: 'POST' })
  if (res.code === 200) location.reload()
  else ElMessage.error(res.msg)
}

const isEditorRoute = (name?: unknown) => name === 'ProductEditor' || name === 'ProductCreate'
const editorTabs = computed(() => appStore.visitedTabs.filter(t => isEditorRoute(t.name)))
function preventDraftLoss(event: BeforeUnloadEvent) {
  if (editorTabs.value.some(tab => tab.dirty)) {
    event.preventDefault()
    event.returnValue = true
  }
}
window.addEventListener('beforeunload', preventDraftLoss)
onBeforeUnmount(() => window.removeEventListener('beforeunload', preventDraftLoss))

const groups = [
  {
    label: '核心运营',
    items: [
      { path: '/home', label: '工作台', icon: Odometer },
      { path: '/collect', label: '采集箱', icon: Box },
      { path: '/publish', label: '上架记录', icon: Upload },
      { path: '/online-products', label: '在线商品', icon: Goods },
      { path: '/tasks', label: '任务中心', icon: Tickets },
    ],
  },
  {
    label: '店铺与数据',
    items: [
      { path: '/store-manage', label: '店铺管理', icon: Shop },
      { path: '/warehouses', label: '仓库管理', icon: OfficeBuilding },
      { path: '/merchant', label: '运营中心', icon: TrendCharts },
      { path: '/sales', label: '销售统计', icon: DataLine },
      { path: '/orders', label: '订单管理', icon: List },
      { path: '/finance', label: '结算与利润', icon: Wallet },
    ],
  },
  {
    label: '定价与资料',
    items: [
      { path: '/calculator', label: '定价计算器', icon: Operation },
      { path: '/commissions', label: '类目佣金', icon: Discount },
      { path: '/exchange-rate', label: '汇率设置', icon: Refresh },
      { path: '/ozon-data', label: '类目资料', icon: FolderOpened },
    ],
  },
  {
    label: 'AI 与素材',
    items: [
      { path: '/ai-write', label: 'AI 文案', icon: MagicStick },
      { path: '/ai-image', label: 'AI 图片', icon: Picture },
      { path: '/gallery', label: '图片库', icon: Collection },
    ],
  },
]

const activeMenu = computed(() => (route.meta.activeMenu as string) || route.path)
const visible = (item: { path: string }) => session.canVisit(router.resolve(item.path).meta)
const navGroups = computed(() => groups.map(group => ({
  ...group, items: group.items.filter(visible),
})).filter(group => group.items.length))
const settings = computed(() => [
  { path: '/accounts', label: '账号与权限', icon: User },
  { path: '/roles', label: '角色管理', icon: Key },
  { path: '/operation-logs', label: '操作日志', icon: Document },
  { path: '/jobs', label: '定时任务', icon: Timer },
  { path: '/model-manage', label: 'AI 模型配置', icon: Cpu },
  { path: '/settings', label: '图片存储', icon: PictureFilled },
  { path: '/database-settings', label: '数据库设置', icon: Coin },
  { path: '/backups', label: '备份与恢复', icon: FolderChecked },
].filter(visible))
const commandPages = computed(() => [...navGroups.value.flatMap(g => g.items), ...settings.value])
const activeIcon = computed(() => commandPages.value.find(p => p.path === activeMenu.value)?.icon || DataAnalysis)
const folded = ref<string[]>([])
function toggleGroup(label: string) {
  folded.value = folded.value.includes(label) ? folded.value.filter(g => g !== label) : [...folded.value, label]
}

const selectedStore = computed({
  get: () => appStore.activeStoreId,
  set: (val: string) => appStore.setActiveStore(val || ''),
})

const inbox = ref<InstanceType<typeof MessageCenter>>()

watch(
  () => route.fullPath,
  () => {
    menuOpen.value = false
    const activeGroup = navGroups.value.find(g => g.items.some(item => item.path === activeMenu.value))
    if (activeGroup && folded.value.includes(activeGroup.label)) toggleGroup(activeGroup.label)
    const isEditor = isEditorRoute(route.name)
    const isNewEditor = route.name === 'ProductCreate'
    appStore.addTab({
      path: route.path,
      name: String(route.name || ''),
      title: isNewEditor
        ? '新建商品'
        : isEditor
          ? String(route.params.id || '').slice(-6)
          : String(route.meta.title || '页面'),
      affix: Boolean(route.meta.affix),
    })
    nextTick(() => {
      tabs.value?.querySelector('.is-active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
      updateTabFade()
    })
  },
  { immediate: true }
)

async function handleCloseTab(path: string) {
  if (!await appStore.confirmClose([path])) return
  const isCurrent = route.path === path || route.fullPath === path
  const nextPath = appStore.closeTab(path)
  if (isCurrent) router.push(nextPath)
  nextTick(updateTabFade)
}

async function handleTabMenu(cmd: string) {
  if (cmd.startsWith('/')) {
    router.push(cmd)
    return
  }
  const closing = editorTabs.value.filter(tab => cmd === 'all' || tab.path !== route.path)
  if (!await appStore.confirmClose(closing.map(tab => tab.path))) return
  if (cmd === 'other') {
    appStore.closeOtherTabs(route.path)
  } else if (cmd === 'all') {
    const nextPath = appStore.closeAllTabs()
    router.push(nextPath)
  }
  nextTick(updateTabFade)
}

function quickCreateProduct() {
  router.push('/collect/new')
}
</script>

<style scoped>
.erp-shell {
  display: flex;
  height: 100dvh;
  overflow: hidden;
  background: var(--erp-sidebar-bg);
}
button:where(:not(.el-button)) {
  border: 0;
  background: none;
  font: inherit;
  color: inherit;
  padding: 0;
  cursor: pointer;
}
.erp-sidebar {
  flex: none;
  width: var(--erp-sidebar-w);
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--erp-sidebar-bg);
  z-index: 20;
  transition: width 0.16s ease;
}
.is-collapsed .erp-sidebar {
  width: var(--erp-sidebar-collapsed-w);
}
.brand-row,
.erp-brand,
.tool,
.account-menu,
.search-launch,
.tab-link,
.tabs-frame,
.erp-header,
.erp-header-right,
.menu-section {
  display: flex;
  align-items: center;
}
.brand-row {
  height: 54px;
  padding: 0 12px 0 16px;
  justify-content: space-between;
  flex: none;
}
.erp-brand {
  gap: 8px;
}
.erp-brand svg {
  width: 23px;
  color: var(--erp-blue);
}
.erp-brand strong {
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.025em;
}
.erp-brand small {
  border-radius: 5px;
  padding: 1px 6px;
  color: var(--erp-text-muted);
  background: var(--erp-surface);
  border: 1px solid var(--erp-border);
  font-size: 10.5px;
  font-weight: 500;
}
.tool {
  flex: none;
  justify-content: center;
  color: var(--erp-text-secondary);
  font-size: 16px;
  width: 30px;
  height: 30px;
  border-radius: 7px;
  transition: background-color 0.12s ease, color 0.12s ease;
}
.tool:hover,
.account-menu:hover,
.search-launch:hover,
.erp-tag-tab:hover {
  color: var(--erp-text);
  background: var(--erp-hover);
}
.search-launch {
  flex: none;
  margin: 2px 12px 8px;
  padding: 0 10px;
  border-radius: 8px;
  gap: 8px;
  height: 32px;
  color: var(--erp-text-muted);
  border: 1px solid var(--erp-border);
  background: var(--erp-surface);
  box-shadow: var(--erp-shadow-xs);
  font-size: 12.5px;
  transition: border-color 0.12s ease, color 0.12s ease;
}
.search-launch:hover {
  background: var(--erp-surface);
  border-color: var(--erp-border-strong);
  color: var(--erp-text);
}
.search-launch .el-icon {
  font-size: 14px;
}
kbd {
  margin-left: auto;
  color: var(--erp-text-muted);
  background: var(--erp-surface-subtle);
  border: 1px solid var(--erp-border-light);
  border-radius: 4px;
  padding: 1px 5px;
  font: 500 10.5px/1.3 inherit;
}
.erp-menu-scroll {
  flex: 1;
  min-height: 0;
}
.erp-side-menu {
  padding: 0 9px 14px;
  border: none;
  --el-menu-bg-color: transparent;
  --el-menu-text-color: var(--erp-text-secondary);
  --el-menu-active-color: var(--erp-text);
  --el-menu-hover-bg-color: var(--erp-hover);
  --el-menu-base-level-padding: 10px;
  --el-menu-item-font-size: 13px;
}
.menu-section {
  width: 100%;
  padding: 14px 10px 5px;
  justify-content: space-between;
  color: var(--erp-text-muted);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.03em;
}
.menu-section .el-icon {
  font-size: 10px;
  transition: transform 0.15s ease;
  opacity: 0.55;
}
.menu-section[aria-expanded='false'] .el-icon {
  transform: rotate(-90deg);
}
.menu-section:hover,
.menu-section:focus-visible {
  color: var(--erp-text);
}
.erp-side-menu :deep(.el-menu-item),
.erp-side-menu :deep(.el-sub-menu__title) {
  height: 32px;
  line-height: 32px;
  margin: 1px 0;
  border-radius: 7px;
  font-size: 13px;
  font-weight: 500;
}
.erp-side-menu :deep(.el-menu-item .el-icon),
.erp-side-menu :deep(.el-sub-menu__title .el-icon:first-child) {
  width: 16px;
  font-size: 15px;
  margin-right: 9px;
  color: var(--erp-text-muted);
}
.erp-side-menu :deep(.el-menu-item:hover .el-icon) {
  color: var(--erp-text-secondary);
}
.erp-side-menu :deep(.el-menu-item.is-active) {
  font-weight: 600;
  color: var(--erp-text);
  background: var(--erp-active);
  box-shadow: inset 0 0 0 1px var(--erp-border);
}
.erp-side-menu :deep(.el-menu-item.is-active .el-icon) {
  color: var(--erp-text);
}
.erp-side-menu :deep(.el-sub-menu .el-menu-item) {
  min-width: 0;
  padding-left: 34px;
  font-size: 12.5px;
}
.erp-side-menu :deep(.sub-icon) {
  font-size: 14px;
  margin-right: 8px;
}
.account-dropdown {
  margin: 6px 10px 10px;
  padding-top: 6px;
  border-top: 1px solid var(--erp-border);
}
.account-menu {
  color: var(--erp-text);
  gap: 9px;
  width: 100%;
  padding: 6px 8px;
  font-weight: 500;
  font-size: 13px;
  border-radius: 8px;
  text-align: left;
}
.account-menu b {
  display: grid;
  place-items: center;
  flex: none;
  border-radius: 7px;
  width: 28px;
  height: 28px;
  background: var(--erp-ink);
  color: var(--erp-ink-fg);
  font-size: 12px;
  font-weight: 600;
}
.account-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
  line-height: 1.2;
}
.account-name {
  text-overflow: ellipsis;
  overflow: hidden;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 600;
}
.account-role {
  color: var(--erp-text-muted);
  font-size: 11px;
  font-weight: 400;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.account-menu .el-icon {
  color: var(--erp-text-muted);
  margin-left: auto;
  font-size: 13px;
}

.is-collapsed .brand-row,
.is-collapsed .account-menu {
  justify-content: center;
  padding: 0;
}
.is-collapsed .search-launch {
  margin: 2px auto 8px;
  padding: 0 8px;
}
.is-collapsed .erp-side-menu {
  padding-inline: 8px;
  width: 100%;
  --el-menu-base-level-padding: 10px;
}
.is-collapsed .erp-side-menu :deep(.el-menu-item .el-icon),
.is-collapsed .erp-side-menu :deep(.el-sub-menu__title .el-icon) {
  margin: 0;
}

.erp-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--erp-surface);
  border: 1px solid var(--erp-border);
  border-radius: 12px;
  margin: 8px 8px 8px 0;
  box-shadow: var(--erp-shadow-xs);
}
.erp-header {
  height: var(--erp-header-h);
  flex: none;
  padding: 0 14px 0 18px;
  border-bottom: 1px solid var(--erp-border-light);
  gap: 8px;
  background: var(--erp-surface);
}
.erp-header-right {
  margin-left: auto;
  flex: none;
  gap: 6px;
}
.erp-header-right .el-button {
  margin: 0;
  height: 29px;
}
.erp-store-select {
  width: 162px;
  margin-right: 4px;
}
.erp-store-select :deep(.el-select__wrapper) {
  min-height: 29px;
  background: var(--erp-surface-subtle);
  box-shadow: 0 0 0 1px var(--erp-border) inset;
  font-size: 12.5px;
  font-weight: 500;
}
.erp-store-select.has-store :deep(.el-select__wrapper) {
  background: var(--erp-surface);
}
.erp-store-select :deep(.el-select__wrapper:hover) {
  box-shadow: 0 0 0 1px var(--erp-border-strong) inset;
}
.store-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--erp-text-muted);
  display: inline-block;
}
.store-dot.is-active {
  background: var(--erp-green);
}
.read-only {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--erp-yellow);
  background: var(--erp-yellow-soft);
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.read-only .el-icon {
  font-size: 14px;
}
.tabs-frame {
  flex: 1;
  min-width: 0;
  gap: 4px;
}
.tabs-viewport {
  position: relative;
  flex: 1;
  min-width: 0;
  overflow: hidden;
}
.tabs-viewport.fade-left::before,
.tabs-viewport.fade-right::after {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  width: 22px;
  pointer-events: none;
  z-index: 2;
}
.tabs-viewport.fade-left::before {
  left: 0;
  background: linear-gradient(90deg, var(--erp-surface) 15%, transparent);
}
.tabs-viewport.fade-right::after {
  right: 0;
  background: linear-gradient(270deg, var(--erp-surface) 15%, transparent);
}
.erp-tabs-scroll {
  display: flex;
  gap: 4px;
  overflow-x: auto;
  scrollbar-width: none;
  scroll-behavior: smooth;
}
.erp-tag-tab {
  flex: none;
  display: flex;
  padding: 0 4px;
  color: var(--erp-text-secondary);
  align-items: center;
  border-radius: 7px;
  border: 1px solid transparent;
  transition: background 0.12s ease, color 0.12s ease, border-color 0.12s ease;
}
.erp-tag-tab.is-active {
  background: var(--erp-surface-muted);
  border-color: var(--erp-border);
  color: var(--erp-text);
  font-weight: 600;
}
.tab-link {
  height: 28px;
  gap: 6px;
  padding: 0 6px;
  font-size: 12.5px;
}
.single-tab-icon {
  font-size: 14px;
  color: var(--erp-text-muted);
}
.erp-tag-label {
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.erp-tag-close {
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  color: var(--erp-text-muted);
  border-radius: 4px;
}
.erp-tag-close:hover {
  background: var(--erp-border);
  color: var(--erp-text);
}
.erp-tag-dirty-dot {
  display: block;
  border-radius: 50%;
  background: var(--erp-yellow);
  width: 6px;
  height: 6px;
}
.tabs-more {
  font-size: 12px;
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
.erp-workspace {
  flex: 1;
  min-height: 0;
  overflow: auto;
  position: relative;
}
.mobile-shade,
.mobile-only {
  display: none;
}

@media (max-height: 805px) {
  .menu-section {
    padding-top: 10px;
    padding-bottom: 3px;
  }
  .erp-side-menu :deep(.el-menu-item),
  .erp-side-menu :deep(.el-sub-menu__title) {
    height: 30px;
    line-height: 30px;
  }
}
@media (max-width: 1060px) {
  .erp-header .header-pair {
    display: none;
  }
}
@media (max-width: 900px) {
  .erp-main {
    margin: 0;
    border: 0;
    border-radius: 0;
  }
  .mobile-only {
    display: flex;
  }
  .erp-sidebar {
    position: absolute;
    inset: 0 auto 0 0;
    box-shadow: var(--erp-shadow-float);
  }
  .is-collapsed .erp-sidebar {
    display: none;
  }
  .mobile-shade {
    display: block;
    position: absolute;
    inset: 0;
    background: rgba(15, 16, 20, 0.36);
    z-index: 19;
  }
  .erp-header {
    padding: 0 10px;
    gap: 6px;
  }
  .erp-header .header-pair,
  .erp-header .header-create,
  .erp-header .header-tasks,
  .erp-header .header-theme,
  .read-only .el-icon {
    display: none;
  }
  .erp-store-select {
    width: 130px;
    margin-right: 0;
  }
  .read-only {
    padding: 2px 7px;
    margin: 0;
  }
  .erp-header-right {
    gap: 4px;
  }
  .erp-tag-tab {
    min-width: 0;
    max-width: 100%;
  }
  .tab-link {
    min-width: 0;
  }
  .erp-tag-close,
  .tabs-more {
    flex: none;
  }
  .erp-tag-tab:not(.is-active) {
    display: none;
  }
  .erp-tag-label {
    max-width: clamp(74px, calc(100vw - 250px), 160px);
  }
}
@media (max-width: 520px) {
  .erp-store-select {
    width: clamp(98px, calc(100vw - 245px), 132px);
  }
  .erp-header {
    padding: 0 6px;
    gap: 3px;
  }
  .read-only {
    max-width: 85px;
    white-space: normal;
  }
  .erp-tag-tab,
  .tab-link {
    padding: 0 4px;
  }
}
</style>
