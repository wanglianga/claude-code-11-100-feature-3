<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuth, useToast } from './stores'
import { ROLE_LABELS } from './lib/api'

const auth = useAuth()
const toast = useToast()
const route = useRoute()
const router = useRouter()

const nav = computed(() => {
  const role = auth.role
  const items = []
  if (role === 'planner') {
    items.push({ to: '/requirements', label: '需求与排料', dot: true })
    items.push({ to: '/change-orders', label: '设计改制单', dot: true })
    items.push({ to: '/handover', label: '项目签收', dot: true })
  }
  if (role === 'picker') {
    items.push({ to: '/picking', label: '领料扫码', dot: true })
    items.push({ to: '/change-execution', label: '改制退回核对', dot: true })
  }
  if (role === 'cutter') {
    items.push({ to: '/cutting', label: '分刀报工', dot: true })
    items.push({ to: '/change-execution', label: '改制执行与交接', dot: true })
  }
  if (role === 'inspector') items.push({ to: '/remnants', label: '余料验收', dot: true })
  items.push({ to: '/inventory', label: '物理库存', dot: true })
  items.push({ to: '/simulator', label: '扫码/锯切模拟端', dot: true })
  return items
})

const isLogin = computed(() => route.name === 'login')

function logout() {
  auth.logout()
  router.push('/login')
}
</script>

<template>
  <router-view v-if="isLogin" />
  <div v-else class="shell">
    <aside class="side">
      <div class="brand">
        <div class="logo"><i>▤</i><span>定尺加工平台</span></div>
        <div class="sub">RECLAIMED STEEL · CUT-TO-LENGTH</div>
      </div>
      <div class="nav-group">工作台</div>
      <router-link
        v-for="item in nav"
        :key="item.to"
        :to="item.to"
        class="nav-link"
        :class="{ active: route.path.startsWith(item.to) }"
      >
        <span class="dot" />{{ item.label }}
      </router-link>
      <div class="side-foot">
        <div class="who">{{ auth.user?.display_name }}</div>
        <span class="role-chip">{{ ROLE_LABELS[auth.role] || auth.role }}</span>
        <button class="btn ghost sm" style="margin-top:10px;color:#a9b6c9" @click="logout">退出登录</button>
      </div>
    </aside>

    <main class="main">
      <div class="topbar">
        <div class="grow">
          <span class="crumb">{{ ROLE_LABELS[auth.role] }} · {{ route.meta.title || '' }}</span>
        </div>
        <span class="tag outline tiny">锯缝 5mm</span>
        <span class="tag outline tiny">余料门槛 1000mm</span>
      </div>
      <div class="page">
        <router-view />
      </div>
    </main>

    <div class="toast-wrap">
      <div v-for="t in toast.items" :key="t.id" class="toast" :class="t.kind" @click="toast.dismiss(t.id)">
        {{ t.message }}
      </div>
    </div>
  </div>
</template>
