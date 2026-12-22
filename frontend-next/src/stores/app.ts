// Modified by Yun-ERP maintainers for the local, authenticated community edition.
import { t } from '@/i18n'
import { defineStore } from 'pinia'
import { ElMessageBox } from 'element-plus'
import { erpApi } from '@/api/erp'

export interface VisitedTab {
  path: string
  name: string
  title: string
  affix?: boolean
  dirty?: boolean
}

export function tabTitle(tab: VisitedTab) {
  if (tab.name === 'ProductCreate' && tab.title === '新建商品') return t('新建商品')
  return (tab.name === 'ProductEditor' || tab.name === 'ProductCreate') ? t('编辑 · {title}', { title: tab.title }) : t(tab.title)
}

export interface StoreOption {
  id: number | string
  store_id: string
  alias: string
  currency?: string
  auth_status?: string
  store_group?: string
}

export const useAppStore = defineStore('app', {
  state: () => ({
    sidebarCollapsed: localStorage.getItem('yunerp_next_collapsed') === '1',
    darkMode: localStorage.getItem('yunerp_next_dark') === '1',
    compactRows: localStorage.getItem('yunerp_compact_rows') === '1',
    productPhotos: localStorage.getItem('yunerp_product_photos') !== '0',
    stores: [] as StoreOption[],
    activeStoreId: localStorage.getItem('yunerp_next_store') || '',
    visitedTabs: [
      { path: '/home', name: 'Home', title: '工作台', affix: true },
    ] as VisitedTab[],
    cachedViews: ['Home'] as string[],
    runningTasks: 0,
  }),

  getters: {
    activeStore(state): StoreOption | undefined {
      return state.stores.find((s) => String(s.store_id || s.id) === state.activeStoreId)
    },
    // null means a selected store has not resolved yet. Never fall back to all stores.
    activeStorePk(): string | null {
      if (!this.activeStoreId) return ''
      return this.activeStore?.id != null ? String(this.activeStore.id) : null
    },
  },

  actions: {
    setListDisplay(compact: boolean, photos: boolean) {
      this.compactRows = compact
      this.productPhotos = photos
      localStorage.setItem('yunerp_compact_rows', compact ? '1' : '0')
      localStorage.setItem('yunerp_product_photos', photos ? '1' : '0')
    },

    toggleSidebar() {
      this.sidebarCollapsed = !this.sidebarCollapsed
      localStorage.setItem('yunerp_next_collapsed', this.sidebarCollapsed ? '1' : '0')
    },

    applyTheme(dark: boolean) {
      this.darkMode = dark
      localStorage.setItem('yunerp_next_dark', dark ? '1' : '0')
      document.documentElement.classList.toggle('dark', dark)
    },

    toggleTheme() {
      this.applyTheme(!this.darkMode)
    },

    setActiveStore(storeId: string) {
      this.activeStoreId = storeId || ''
      localStorage.setItem('yunerp_next_store', this.activeStoreId)
    },

    setStores(stores: StoreOption[]) {
      this.stores = stores
      if (this.activeStoreId && !this.activeStore) this.setActiveStore('')
    },

    async loadStores() {
      const res = await erpApi.getStores()
      if (res.code === 200) this.setStores(res.data?.list || [])
    },

    addTab(tab: VisitedTab) {
      const existing = this.visitedTabs.find((t) => t.path === tab.path)
      if (existing) {
        if (tab.name !== 'ProductEditor' && tab.name !== 'ProductCreate' && tab.title) existing.title = tab.title
      } else {
        this.visitedTabs.push({ ...tab })
      }
      if (tab.name && !this.cachedViews.includes(tab.name)) {
        this.cachedViews.push(tab.name)
      }
    },

    updateTabMeta(path: string, patch: Partial<VisitedTab>) {
      const target = this.visitedTabs.find((t) => t.path === path)
      if (target) Object.assign(target, patch)
    },

    async confirmClose(paths: string[]) {
      const dirty = this.visitedTabs.filter((tab) => tab.dirty && paths.includes(tab.path))
      if (!dirty.length) return true
      try {
        await ElMessageBox.confirm(
          t('以下商品有未保存的修改，确定放弃并关闭吗？') + '\n' + dirty.map(tabTitle).join('\n'),
          t('未保存的修改'),
          { type: 'warning', confirmButtonText: t('放弃并关闭'), cancelButtonText: t('继续编辑') }
        )
        return true
      } catch {
        return false
      }
    },

    replaceTabPath(oldPath: string, nextTab: VisitedTab) {
      const idx = this.visitedTabs.findIndex((tab) => tab.path === oldPath)
      if (idx >= 0) this.visitedTabs.splice(idx, 1, { ...nextTab })
      else this.addTab(nextTab)
    },

    closeTab(path: string): string {
      const idx = this.visitedTabs.findIndex((t) => t.path === path)
      if (idx < 0 || this.visitedTabs[idx].affix) return '/home'
      const [removed] = this.visitedTabs.splice(idx, 1)
      if (removed?.name) {
        const stillUsed = this.visitedTabs.some((t) => t.name === removed.name)
        if (!stillUsed) {
          this.cachedViews = this.cachedViews.filter((n) => n !== removed.name)
        }
      }
      const fallback = this.visitedTabs[Math.min(idx, this.visitedTabs.length - 1)]
      return fallback?.path || '/home'
    },

    closeOtherTabs(currentPath: string) {
      this.visitedTabs = this.visitedTabs.filter((t) => t.affix || t.path === currentPath)
      this.cachedViews = Array.from(new Set(this.visitedTabs.map((t) => t.name).filter(Boolean)))
    },

    closeAllTabs(): string {
      this.visitedTabs = this.visitedTabs.filter((t) => t.affix)
      this.cachedViews = Array.from(new Set(this.visitedTabs.map((t) => t.name).filter(Boolean)))
      return this.visitedTabs[0]?.path || '/home'
    },
  },
})
