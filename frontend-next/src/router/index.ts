import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import ErpLayout from '@/layout/ErpLayout.vue'
import { useSessionStore } from '@/stores/session'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    component: ErpLayout,
    redirect: '/home',
    children: [
      {
        path: 'tasks', name: 'Tasks', component: () => import('@/views/TasksView.vue'),
        meta: { title: '任务中心', group: '核心运营', permission: 'workspace.read' },
      },
      {
        path: 'merchant', name: 'Merchant', component: () => import('@/views/MerchantView.vue'),
        meta: { title: '运营中心', group: '店铺与数据', permission: 'admin.manage' },
      },
      {
        path: 'orders', name: 'Orders', component: () => import('@/views/OrdersView.vue'),
        meta: { title: '订单管理', group: '店铺与数据', permission: 'orders.read' },
      },
      {
        path: 'finance', name: 'Finance', component: () => import('@/views/FinanceView.vue'),
        meta: { title: '结算与利润', group: '店铺与数据', permission: 'finance.read' },
      },
      {
        path: 'backups', name: 'Backups', component: () => import('@/views/BackupsView.vue'),
        meta: { title: '备份与恢复', group: '系统设置', permission: 'admin.manage' },
      },
      {
        path: 'home',
        name: 'Home',
        component: () => import('@/views/HomeView.vue'),
        meta: { title: '工作台', group: '核心运营', affix: true, permission: 'workspace.read' },
      },
      {
        path: 'collect',
        name: 'Collect',
        component: () => import('@/views/CollectView.vue'),
        meta: { title: '采集箱', group: '核心运营', permission: 'products.read' },
      },
      {
        path: 'collect/new',
        name: 'ProductCreate',
        component: () => import('@/views/ProductEditorView.vue'),
        meta: { title: '新建商品', group: '核心运营', activeMenu: '/collect', permission: 'products.write' },
      },
      {
        path: 'collect/edit/:id',
        name: 'ProductEditor',
        component: () => import('@/views/ProductEditorView.vue'),
        meta: { title: '编辑商品', group: '核心运营', activeMenu: '/collect', permission: 'products.write' },
      },
      {
        path: 'publish',
        name: 'Publish',
        component: () => import('@/views/PublishView.vue'),
        meta: { title: '上架记录', group: '核心运营', permission: 'publish.read' },
      },
      {
        path: 'online-products',
        name: 'OnlineProducts',
        component: () => import('@/views/OnlineProductsView.vue'),
        meta: { title: '在线商品', group: '核心运营', permission: 'online.read' },
      },
      {
        path: 'store-manage',
        name: 'StoreManage',
        component: () => import('@/views/StoreManageView.vue'),
        meta: { title: '店铺管理', group: '店铺与数据', permission: 'workspace.read' },
      },
      {
        path: 'warehouses',
        name: 'Warehouses',
        component: () => import('@/views/WarehousesView.vue'),
        meta: { title: '仓库管理', group: '店铺与数据', permission: 'warehouses.read' },
      },
      {
        path: 'sales',
        name: 'Sales',
        component: () => import('@/views/SalesView.vue'),
        meta: { title: '销售统计', group: '店铺与数据', permission: 'sales.read' },
      },
      {
        path: 'calculator',
        name: 'Calculator',
        component: () => import('@/views/CalculatorView.vue'),
        meta: { title: '定价计算器', group: '定价与资料' },
      },
      {
        path: 'commissions',
        name: 'Commissions',
        component: () => import('@/views/CommissionsView.vue'),
        meta: { title: '类目佣金', group: '定价与资料' },
      },
      {
        path: 'exchange-rate',
        name: 'ExchangeRate',
        component: () => import('@/views/ExchangeRateView.vue'),
        meta: { title: '汇率设置', group: '定价与资料' },
      },
      {
        path: 'ozon-data',
        name: 'OzonData',
        component: () => import('@/views/OzonDataView.vue'),
        meta: { title: '类目资料', group: '定价与资料' },
      },
      {
        path: 'ai-write',
        name: 'AiWrite',
        component: () => import('@/views/AiWriteView.vue'),
        meta: { title: 'AI 文案', group: 'AI 与素材' },
      },
      {
        path: 'ai-image',
        name: 'AiImage',
        component: () => import('@/views/AiImageView.vue'),
        meta: { title: 'AI 图片', group: 'AI 与素材' },
      },
      {
        path: 'gallery',
        name: 'Gallery',
        component: () => import('@/views/GalleryView.vue'),
        meta: { title: '图片库', group: 'AI 与素材' },
      },
      {
        path: 'accounts',
        name: 'Accounts',
        component: () => import('@/views/AccountsView.vue'),
        meta: { title: '账号与权限', group: '系统设置' },
      },
      {
        path: 'roles',
        name: 'Roles',
        component: () => import('@/views/RolesView.vue'),
        meta: { title: '角色管理', group: '系统设置' },
      },
      {
        path: 'operation-logs',
        name: 'OperationLogs',
        component: () => import('@/views/OperationLogsView.vue'),
        meta: { title: '操作日志', group: '系统设置' },
      },
      {
        path: 'jobs',
        name: 'Jobs',
        component: () => import('@/views/JobsView.vue'),
        meta: { title: '定时任务', group: '系统设置' },
      },
      {
        path: 'model-manage',
        name: 'ModelManage',
        component: () => import('@/views/ModelManageView.vue'),
        meta: { title: 'AI 模型配置', group: '系统设置' },
      },
      {
        path: 'settings',
        name: 'StorageSettings',
        component: () => import('@/views/StorageSettingsView.vue'),
        meta: { title: '图片存储', group: '系统设置' },
      },
      {
        path: 'database-settings',
        name: 'DatabaseSettings',
        component: () => import('@/views/DatabaseSettingsView.vue'),
        meta: { title: '数据库设置', group: '系统设置' },
      },
    ],
  },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
})

router.beforeEach(to => {
  const session = useSessionStore()
  if (session.user && !session.canVisit(to.meta)) return { path: '/home', replace: true }
})

export default router
