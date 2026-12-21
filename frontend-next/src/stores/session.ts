import { defineStore } from 'pinia'

export const roleLabels = { admin: '管理员', operator: '运营', viewer: '只读' } as const
export type Role = keyof typeof roleLabels | `custom:${number}`
export interface CustomRole {
  id: number
  key: Role
  name: string
  permissions: string[]
  members: number
}
export interface RoleCatalog {
  list: CustomRole[]
  permissions: Record<string, string>
  requires: Record<string, string[]>
}

export interface Account {
  id: number
  username: string
  nickname: string
  role: Role
  roleName: string
  storeIds: number[] | null
  status: 'active' | 'disabled'
  last_login_at: string | null
}

export interface WebSession {
  user: Account | null
  demo: boolean
  permissions: string[]
}

export const useSessionStore = defineStore('session', {
  state: (): WebSession => ({ user: null, demo: false, permissions: [] }),
  getters: {
    canManage: state => state.permissions.includes('admin.manage'),
    can: state => (permission: string) => state.permissions.includes(permission),
    readOnly: state => !state.permissions.some(key => !key.endsWith('.read') && key !== 'password.change'),
    canChangePassword: state => state.permissions.includes('password.change'),
    // 未明确向业务角色开放的新页面仅管理员可见。
    canVisit: state => (meta: { permission?: unknown }) =>
      state.permissions.includes(String(meta.permission || 'admin.manage')),
  },
})
