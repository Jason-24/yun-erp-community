// Modified by Yun-ERP maintainers for the local, authenticated community edition.
import { onActivated, onDeactivated, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { ApiResponse } from '@/api/client'

// KeepAlive activates a page on its first mount as well as subsequent visits.
// One active page owns one request. A stale response cannot replace newer rows.
export function usePagedList(
  query: { page: number; keyword: string; status: string; view?: string; createdDate?: string },
  fetchPage: (signal: AbortSignal, scope: string) => Promise<[ApiResponse, ApiResponse?]>,
  scope: () => string | null = () => '',
) {
  const route = useRoute()
  const router = useRouter()
  const path = route.path
  const rows = ref<any[]>([])
  const stats = ref<Record<string, number>>({})
  const total = ref(0)
  const loading = ref(false)
  let active = false
  let lastScope: string | null = null
  let pending: AbortController | undefined

  async function load() {
    if (!active || route.path !== path) return
    pending?.abort()
    const store = scope()
    if (store !== lastScope) {
      rows.value = []
      stats.value = {}
      total.value = 0
      query.page = 1
      lastScope = store
    }
    if (store === null) {
      loading.value = false
      return
    }
    const request = new AbortController()
    pending = request
    loading.value = true
    try {
      const [list, counts] = await fetchPage(request.signal, store)
      if (request.signal.aborted) return
      if (list.code !== 200 || !list.data) {
        ElMessage.error(list.msg || '列表加载失败')
        return
      }
      rows.value = list.data.list || []
      total.value = Number(list.data.total || 0)
      stats.value = counts
        ? { ...counts.data?.stats, total: counts.data?.total ?? total.value }
        : list.data.stats || {}
    } finally {
      if (pending === request) {
        pending = undefined
        loading.value = false
      }
    }
  }

  function applyFilters() {
    query.page = 1
    // A search opened from the command menu must also clear on reload after a reset.
    const filters = {
      keyword: query.keyword || undefined,
      status: query.status || undefined,
      view: query.view || undefined,
      createdDate: query.createdDate || undefined,
    }
    const target = { path, query:filters }
    if (router.resolve(target).fullPath === route.fullPath) return load()
    return router.replace(target)
  }

  function refreshFromRoute() {
    if (!active || route.path !== path) return
    const { keyword, status, view, createdDate } = route.query
    if (typeof keyword === 'string' || status || view || createdDate) {
      query.keyword = typeof keyword === 'string' ? keyword : ''
      query.status = typeof status === 'string' ? status : ''
      if ('view' in query) query.view = view === 'pending' ? view : ''
      if ('createdDate' in query) query.createdDate = createdDate === 'today' ? createdDate : ''
      query.page = 1
    }
    load()
  }

  onActivated(() => {
    active = true
    refreshFromRoute()
  })
  onDeactivated(() => {
    active = false
    pending?.abort()
  })
  watch(() => route.fullPath, refreshFromRoute)
  watch(scope, load)
  return { rows, total, stats, loading, load, applyFilters }
}
