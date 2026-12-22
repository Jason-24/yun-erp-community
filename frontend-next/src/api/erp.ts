import { apiRequest } from './client'

export const erpApi = {
  // Dashboard & Notices
  getDashboardStats: (store = '') => apiRequest('/api/dashboard/stats' + (store ? '?storeId=' + encodeURIComponent(store) : '')),
  getNotices: (params: { page?: number; pageSize?: number } = {}) => {
    const qs = new URLSearchParams({
      page: String(params.page || 1),
      pageSize: String(params.pageSize || 50),
    })
    return apiRequest(`/api/notices?${qs}`)
  },

  // Stores
  getStores: (params: Record<string, string> = {}) => {
    const qs = new URLSearchParams(params)
    return apiRequest(`/api/stores${qs.toString() ? '?' + qs : ''}`)
  },
  createStore: (payload: any) =>
    apiRequest('/api/stores', { method: 'POST', body: JSON.stringify(payload) }),
  updateStore: (id: number | string, payload: any) =>
    apiRequest(`/api/stores/${id}`, { method: 'PUT', body: JSON.stringify(payload) }),
  deleteStore: (id: number | string) =>
    apiRequest(`/api/stores/${id}`, { method: 'DELETE' }),
  refreshStoreAuth: (id: number | string) =>
    apiRequest(`/api/stores/${id}/refresh-auth`, { method: 'POST' }),

  // Collected Products
  getProducts: (params: Record<string, any> = {}, signal?: AbortSignal) => {
    const qs = new URLSearchParams({
      summary: '1',
      page: String(params.page || 1),
      pageSize: String(params.pageSize || 30),
      status: params.status || '',
      keyword: params.keyword || '',
      group: params.group || '',
      view: params.view || '',
      createdDate: params.createdDate || '',
      storeId: params.storeId || '',
    })
    return apiRequest(`/api/products?${qs}`, { signal })
  },
  getProductStats: (signal?: AbortSignal, storeId = '') =>
    apiRequest('/api/products/stats' + (storeId ? '?storeId=' + encodeURIComponent(storeId) : ''), { signal }),
  getProduct: (id: string) => apiRequest(`/api/products/${encodeURIComponent(id)}`),
  collectProduct: (payload: any) =>
    apiRequest('/api/products/collect', {
      method: 'POST',
      body: JSON.stringify(payload),
      timeout: 90000,
    }),
  updateProduct: (id: string, payload: any) =>
    apiRequest(`/api/products/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteProduct: (id: string) =>
    apiRequest(`/api/products/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  assignProducts: (ids: string[], storeId: string) =>
    apiRequest('/api/products/batch/update', {
      method: 'POST', body: JSON.stringify({ ids, updates: { storeId } }),
    }),
  batchDeleteProducts: (ids: string[]) =>
    apiRequest('/api/products/batch/delete', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  uploadImage: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return apiRequest('/api/images/upload', { method: 'POST', body: fd, timeout: 45000 })
  },

  // Publish & Publish Records
  submitPublish: (payload: any) =>
    apiRequest('/api/publish', { method: 'POST', body: JSON.stringify(payload) }),
  getPublishRecords: (params: Record<string, any> = {}, signal?: AbortSignal) => {
    const qs = new URLSearchParams({
      includeStats: '1',
      page: String(params.page || 1),
      pageSize: String(params.pageSize || 30),
      status: params.status || '',
      keyword: params.keyword || '',
      storeId: params.storeId || '',
    })
    return apiRequest(`/api/publish-records?${qs}`, { signal })
  },
  getPublishRecordStats: () => apiRequest('/api/publish-records/stats'),
  submitPublishRecord: (id: string) =>
    apiRequest(`/api/publish-records/${encodeURIComponent(id)}/submit`, { method: 'POST' }),
  refreshPublishRecord: (id: string) =>
    apiRequest(`/api/publish-records/${encodeURIComponent(id)}/refresh`, {
      method: 'POST',
      timeout: 60000,
    }),
  deletePublishRecord: (id: string) =>
    apiRequest(`/api/publish-records/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  batchDeletePublishRecords: (ids: string[]) =>
    apiRequest('/api/publish-records/batch/delete', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  batchSubmitPublishRecords: (ids: string[]) =>
    apiRequest('/api/publish-records/batch/submit', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),

  // Online Products
  getOnlineProducts: (params: Record<string, any> = {}, signal?: AbortSignal) => {
    const qs = new URLSearchParams({
      page: String(params.page || 1),
      pageSize: String(params.pageSize || 30),
      status: params.status || '',
      keyword: params.keyword || '',
      storeId: params.storeId || '',
      group: params.group || '',
    })
    return apiRequest(`/api/online-products?${qs}`, { signal })
  },
  getOnlineProductStats: (storeId = '', signal?: AbortSignal) => {
    const qs = storeId ? `?storeId=${encodeURIComponent(storeId)}` : ''
    return apiRequest(`/api/online-products/stats${qs}`, { signal })
  },
  syncOnlineProducts: (payload: any) =>
    apiRequest('/api/online-products/sync', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  syncOnlineProduct: (id: number | string) =>
    apiRequest(`/api/online-products/${id}/sync`, { method: 'POST', timeout: 30000 }),
  updateOnlineProductPrice: (id: number | string, payload: any) =>
    apiRequest(`/api/online-products/${id}/price`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  getWarehouseStocks: (id: number | string) =>
    apiRequest(`/api/online-products/${id}/warehouse-stocks`, { timeout: 60000 }),
  updateOnlineProductStock: (id: number | string, payload: { warehouseId: string; stock: number; expectedStock?: number }) =>
    apiRequest(`/api/online-products/${id}/stock`, {
      method: 'PUT',
      body: JSON.stringify(payload),
      timeout: 60000,
    }),
  deleteOnlineProduct: (id: number | string) =>
    apiRequest(`/api/online-products/${id}`, { method: 'DELETE' }),

  // Categories & Attributes
  getCategories: (refresh = false) =>
    apiRequest(`/api/categories${refresh ? '?refresh=1' : ''}`, { timeout: 60000 }),
  aiMatchCategory: (category: string, description = '') =>
    apiRequest('/api/categories/ai-match', {
      method: 'POST',
      body: JSON.stringify({ category, description }),
      timeout: 60000,
    }),
  getCategoryAttributes: (descriptionCategoryId: number, typeId: number, refresh = false) =>
    apiRequest(
      `/api/categories/attributes?description_category_id=${descriptionCategoryId}&type_id=${typeId}&lang=ZH_HANS${refresh ? '&refresh=1' : ''}`,
      { timeout: 60000 }
    ),
  getAttributeOptions: (params: {
    descriptionCategoryId: number
    typeId: number
    attributeId: number
    query?: string
    page?: number
    pageSize?: number
    selectedIds?: number[]
  }) => {
    const qs = new URLSearchParams({
      description_category_id: String(params.descriptionCategoryId),
      type_id: String(params.typeId),
      attribute_id: String(params.attributeId),
      query: params.query || '',
      page: String(params.page || 1),
      page_size: String(params.pageSize || 40),
    })
    if (params.selectedIds?.length) {
      qs.set('selected_ids', params.selectedIds.join(','))
    }
    return apiRequest(`/api/categories/attribute-values/options?${qs}`, { timeout: 20000 })
  },

  // AI Generation
  aiGenerate: (payload: { type: string; text: string; prompt?: string; platform?: string; language?: string }) =>
    apiRequest<{ text: string; provider: string; model: string; language: string }>('/api/ai/generate', {
      method: 'POST',
      body: JSON.stringify({ platform: 'ozon', language: 'ru', ...payload }),
      timeout: 100000,
    }),

  // Jobs
  getJobs: () => apiRequest('/api/jobs'),
  runJobNow: (jobId: string, body: any = {}) =>
    apiRequest(`/api/jobs/${encodeURIComponent(jobId)}/run`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  stopJob: (jobId: string) =>
    apiRequest(`/api/jobs/${encodeURIComponent(jobId)}/stop`, { method: 'POST' }),
  toggleJob: (jobId: string, enabled: boolean) =>
    apiRequest(`/api/jobs/${encodeURIComponent(jobId)}/${enabled ? 'resume' : 'pause'}`, {
      method: 'POST',
    }),
  updateJobSchedule: (jobId: string, cron: string) =>
    apiRequest(`/api/jobs/${encodeURIComponent(jobId)}/schedule`, {
      method: 'PUT',
      body: JSON.stringify({ cron }),
    }),
  deleteJob: (jobId: string) =>
    apiRequest(`/api/jobs/${encodeURIComponent(jobId)}`, { method: 'DELETE' }),
  getDeletedJobs: () => apiRequest('/api/jobs/deleted'),
  restoreJobs: (jobIds?: string[]) =>
    apiRequest('/api/jobs/restore', {
      method: 'POST',
      body: JSON.stringify(jobIds ? { job_ids: jobIds } : {}),
    }),
  getJobLogs: (jobId: string, pageSize = 30) =>
    apiRequest(`/api/jobs/${encodeURIComponent(jobId)}/logs?page=1&pageSize=${pageSize}`),
  clearJobLogs: (jobId: string) =>
    apiRequest(`/api/jobs/${encodeURIComponent(jobId)}/logs`, { method: 'DELETE' }),

  // Warehouses
  getWarehouses: (storeId = '') =>
    apiRequest(`/api/warehouses${storeId ? `?storeId=${encodeURIComponent(storeId)}` : ''}`),
  syncWarehouses: (storeId = '') =>
    apiRequest('/api/warehouses/sync', {
      method: 'POST',
      body: JSON.stringify({ storeId }),
      timeout: 120000,
    }),

  // Sales Stats
  getSalesStats: (params: Record<string, string>) => {
    const qs = new URLSearchParams(params)
    return apiRequest(`/api/sales/stats?${qs}`)
  },
  syncSalesStats: (payload: Record<string, any>) =>
    apiRequest('/api/sales/sync', {
      method: 'POST',
      body: JSON.stringify(payload),
      timeout: 120000,
    }),

  // Exchange Rate
  getExchangeRate: () => apiRequest('/api/exchange_rate'),
  updateExchangeRate: (payload: { rate: number; revision?: number }) =>
    apiRequest('/api/exchange_rate', { method: 'POST', body: JSON.stringify(payload) }),

  // Commissions
  getCommissionVersions: () => apiRequest('/api/commissions/versions'),
  getCommissions: (params: Record<string, any>) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    return apiRequest(`/api/commissions?${qs}`)
  },
  importCommissions: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return apiRequest('/api/commissions/import', { method: 'POST', body: fd, timeout: 60000 })
  },

  // Pricing & CEL Calculator
  getCelVersions: () => apiRequest('/api/cel/versions'),
  getCelVersion: (id: string) => apiRequest(`/api/cel/versions/${encodeURIComponent(id)}`),
  importCelVersion: (file: File, label?: string) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('label', label || file.name)
    return apiRequest('/api/cel/versions/import', { method: 'POST', body: fd, timeout: 60000 })
  },
  activateCelVersion: (id: string, data: Record<string, any> = {}) =>
    apiRequest(`/api/cel/versions/${encodeURIComponent(id)}/activate`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),
  calculateCel: (payload: Record<string, any>) =>
    apiRequest('/api/cel/calculate', { method: 'POST', body: JSON.stringify(payload) }),
  saveCelHistory: (payload: Record<string, any>) =>
    apiRequest('/api/cel/history', { method: 'POST', body: JSON.stringify(payload) }),
  getCelHistory: () => apiRequest('/api/cel/history'),
  calculateProfit: (payload: Record<string, any>) =>
    apiRequest('/api/pricing/profit', { method: 'POST', body: JSON.stringify(payload) }),
  calculatePrice: (payload: Record<string, any>) =>
    apiRequest('/api/pricing/calculate', { method: 'POST', body: JSON.stringify(payload) }),

  // Ozon Data Browser
  browseOzonCategories: (params: Record<string, any>) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    return apiRequest(`/api/ozon-data/categories?${qs}`)
  },
  browseOzonAttributes: (params: Record<string, any>) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) {
        qs.set(k, v === true ? '1' : String(v))
      }
    })
    return apiRequest(`/api/ozon-data/attributes?${qs}`)
  },
  browseOzonAttributeValues: (params: Record<string, any>) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    return apiRequest(`/api/ozon-data/attribute-values?${qs}`)
  },
  getOzonDataTypeIds: () => apiRequest('/api/ozon-data/type-ids'),

  // AI Models & Prompts
  getAIStatus: () => apiRequest<{ name: string; model: string; has_key: boolean; base_url: string }>('/api/ai/models/status'),
  getAIModels: () => apiRequest('/api/ai/models'),
  getAIModelPresets: () => apiRequest('/api/ai/models/presets'),
  updateAIModel: (providerKey: string, payload: Record<string, any>) =>
    apiRequest(`/api/ai/models/${encodeURIComponent(providerKey)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  setActiveAIModel: (provider: string) =>
    apiRequest('/api/ai/models/active', { method: 'PUT', body: JSON.stringify({ provider }) }),
  deleteAIModel: (providerKey: string) =>
    apiRequest(`/api/ai/models/${encodeURIComponent(providerKey)}`, { method: 'DELETE' }),
  testAIModelConnection: (payload: Record<string, any>) =>
    apiRequest('/api/ai/models/test', {
      method: 'POST',
      body: JSON.stringify(payload),
      timeout: 30000,
    }),
  getAiPrompts: () => apiRequest('/api/ai/prompts'),
  updateAiPrompts: (prompts: Record<string, any>) =>
    apiRequest('/api/ai/prompts', { method: 'PUT', body: JSON.stringify({ prompts }) }),
  previewAiPrompt: (payload: { contentType: string; system: string; user: string; enabled: boolean; sampleText: string; language: string }) =>
    apiRequest<{ system: string; user: string }>('/api/ai/prompts/preview', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  resetAiPrompts: (type: string) =>
    apiRequest('/api/ai/prompts/reset', {
      method: 'POST',
      body: JSON.stringify({ contentTypes: [type] }),
    }),

  // Gallery & AI Image
  getGallery: (params: Record<string, any> = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    return apiRequest(`/api/gallery${qs.toString() ? `?${qs}` : ''}`)
  },
  getImageLibrary: (params: Record<string, any> = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    return apiRequest(`/api/gallery/library${qs.toString() ? `?${qs}` : ''}`)
  },
  uploadGallery: (files: File[], tags = '') => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    if (tags) fd.append('tags', tags)
    return apiRequest('/api/gallery/upload', { method: 'POST', body: fd, timeout: 60000 })
  },
  deleteGalleryAsset: (id: number) => apiRequest(`/api/gallery/${id}`, { method: 'DELETE' }),
  generateAiImage: (payload: { prompt: string; model: string; size: string; count: number; referenceUrl?: string; transparent?: boolean }) =>
    apiRequest<{ assets: Array<{ id: string; url: string }>; model: string }>('/api/ai/images/generate', {
      method: 'POST',
      body: JSON.stringify(payload),
      timeout: 280000,
    }),

  // Storage & Database Settings
  getStorageConfig: () => apiRequest('/api/config/storage'),
  updateStorageConfig: (payload: Record<string, any>) =>
    apiRequest('/api/config/storage', { method: 'PUT', body: JSON.stringify(payload) }),
  testStorageConfig: (payload: Record<string, any>) =>
    apiRequest('/api/config/storage/test', {
      method: 'POST',
      body: JSON.stringify(payload),
      timeout: 30000,
    }),
  getStorageUsage: () => apiRequest('/api/config/storage/usage'),
  getDatabaseConfig: () => apiRequest('/api/config/database'),
  updateDatabaseConfig: (payload: Record<string, any>) =>
    apiRequest('/api/config/database', { method: 'PUT', body: JSON.stringify(payload) }),
  testDatabaseConfig: (payload: Record<string, any>) =>
    apiRequest('/api/config/database/test', {
      method: 'POST',
      body: JSON.stringify(payload),
      timeout: 20000,
    }),
}
