// Modified by Yun-ERP maintainers for the local, authenticated community edition.
/**
 * Unified HTTP client for Yun-ERP backend (/api/*).
 */
import { t } from '@/i18n'

export interface ApiResponse<T = any> {
  code: number
  msg: string
  data: T
  syncing?: boolean
}

export async function apiRequest<T = any>(
  endpoint: string,
  options: RequestInit & { timeout?: number } = {}
): Promise<ApiResponse<T>> {
  const { timeout = 30000, headers, ...rest } = options
  const controller = new AbortController()
  const cancel = () => controller.abort()
  if (options.signal?.aborted) cancel()
  options.signal?.addEventListener('abort', cancel, { once: true })
  const timer = window.setTimeout(() => controller.abort(), timeout)

  const isFormData = typeof FormData !== 'undefined' && rest.body instanceof FormData
  const reqHeaders: Record<string, string> = isFormData
    ? {}
    : { 'Content-Type': 'application/json' }

  if (headers) {
    Object.assign(reqHeaders, headers)
  }

  try {
    const res = await fetch(endpoint, {
      ...rest,
      headers: reqHeaders,
      signal: controller.signal,
    })
    // Older servers also forward Ozon 401 responses. Only the session endpoint can confirm logout.
    if (res.status === 401 && endpoint !== '/api/auth/login' && endpoint !== '/api/user/info') {
      window.dispatchEvent(new Event('yun-check-session'))
    }
    const data = await res.json().catch(() => ({
      code: res.status || -1,
      msg: `HTTP ${res.status}`,
      data: null,
    }))
    // Only translate known system messages. Keep response data and platform feedback intact.
    if (typeof data?.msg === 'string' && endpoint !== '/api/auth/login') data.msg = t(data.msg)
    return data as ApiResponse<T>
  } catch (err: any) {
    if (err?.name === 'AbortError') {
      return { code: -1, msg: t('请求超时，请检查网络连接'), data: null as any }
    }
    return { code: -2, msg: err?.message || t('后端服务未连接'), data: null as any }
  } finally {
    window.clearTimeout(timer)
    options.signal?.removeEventListener('abort', cancel)
  }
}

export function imagePreviewUrl(url?: string): string {
  if (!url) return ''
  const trimmed = url.trim()
  if (!trimmed) return ''
  if (
    trimmed.startsWith('data:') ||
    trimmed.startsWith('blob:') ||
    trimmed.startsWith('/uploads/') ||
    trimmed.startsWith('/api/')
  ) {
    return trimmed
  }
  if (/^https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?\/(?:uploads|api)\//i.test(trimmed)) {
    try {
      const parsed = new URL(trimmed)
      return parsed.pathname + parsed.search
    } catch {
      return trimmed
    }
  }
  if (/^https?:\/\//i.test(trimmed)) {
    return `/api/image_proxy?url=${encodeURIComponent(trimmed)}`
  }
  return trimmed
}

export function currencySymbol(currency?: string): string {
  const map: Record<string, string> = {
    CNY: '¥',
    RUB: '₽',
    USD: '$',
    EUR: '€',
    KZT: '₸',
    BYN: 'Br',
  }
  return map[(currency || 'RUB').toUpperCase()] || '₽'
}
