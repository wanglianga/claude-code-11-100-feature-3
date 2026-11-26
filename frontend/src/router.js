import { createRouter, createWebHistory } from 'vue-router'
import { getToken, getUser, ROLE_HOME } from './lib/api'
import LoginView from './views/LoginView.vue'

const routes = [
  { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
  { path: '/', redirect: () => ROLE_HOME[getUser()?.role] || '/requirements' },
  { path: '/requirements', name: 'requirements', component: () => import('./views/RequirementsView.vue'),
    meta: { title: '需求与排料' } },
  { path: '/requirements/:id', name: 'requirement', component: () => import('./views/RequirementDetailView.vue'),
    meta: { title: '需求详情' } },
  { path: '/picking', name: 'picking', component: () => import('./views/PickingView.vue'),
    meta: { title: '领料扫码' } },
  { path: '/cutting', name: 'cutting', component: () => import('./views/CuttingView.vue'),
    meta: { title: '分刀报工' } },
  { path: '/cutting/:id', name: 'job', component: () => import('./views/CutJobView.vue'),
    meta: { title: '锯切作业' } },
  { path: '/remnants', name: 'remnants', component: () => import('./views/RemnantsView.vue'),
    meta: { title: '余料验收' } },
  { path: '/handover', name: 'handover', component: () => import('./views/HandoverView.vue'),
    meta: { title: '项目签收' } },
  { path: '/change-orders', name: 'change-orders', component: () => import('./views/ChangeOrdersView.vue'),
    meta: { title: '设计改制单' } },
  { path: '/change-orders/:id', name: 'change-order', component: () => import('./views/ChangeOrderDetailView.vue'),
    meta: { title: '改制单详情' } },
  { path: '/change-execution', name: 'change-execution', component: () => import('./views/ChangeExecutionView.vue'),
    meta: { title: '改制执行与交接' } },
  { path: '/inventory', name: 'inventory', component: () => import('./views/InventoryView.vue'),
    meta: { title: '物理库存' } },
  { path: '/simulator', name: 'simulator', component: () => import('./views/SimulatorView.vue'),
    meta: { title: '扫码/锯切模拟端' } },
]

const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to) => {
  if (to.meta.public) return true
  if (!getToken()) return { name: 'login', query: { next: to.fullPath } }
  return true
})

export default router
