<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, fmt } from '../lib/api'
import { useToast } from '../stores'

const router = useRouter()
const toast = useToast()
const jobs = ref([])
const loading = ref(true)
const busy = ref('')

async function load() {
  loading.value = true
  try {
    const [j, ready] = await Promise.all([api('/cut-jobs'), api('/cut-ready')])
    jobs.value = j.jobs
    readyLines.value = ready.items
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

const readyLines = ref([])

async function start(planBarId) {
  busy.value = String(planBarId)
  try {
    const job = await api(`/plan-bars/${planBarId}/start`, { method: 'POST' })
    toast.good(`开切作业 ${job.code} 已创建`)
    router.push(`/cutting/${job.id}`)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div class="grow">
        <h1>分刀报工</h1>
        <p class="lead">
          只有领料已确认的原材才能开切。每次报工对应一刀成品 + 5mm 锯缝，系统按排料顺序校验，
          并拒绝重复报工（同一报工单号幂等、同一成品不可切两次）。
        </p>
      </div>
      <button class="btn" @click="load">刷新</button>
    </div>

    <div v-if="loading" class="empty"><span class="spinner" /></div>
    <template v-else>
      <div class="card">
        <div class="card-head">
          <h3 class="grow">已领料、可开切的原材</h3>
          <span class="tag outline">{{ readyLines.length }} 根</span>
        </div>
        <div class="card-body tight">
          <div v-if="!readyLines.length" class="empty small">
            当前没有已锁定领料的原材。请先由领料员扫码确认领料。
          </div>
          <table v-else>
            <thead><tr><th>原材</th><th>需求</th><th>方案</th><th>计划</th><th></th></tr></thead>
            <tbody>
              <tr v-for="l in readyLines" :key="l.plan_bar_id">
                <td>
                  <div class="mono" style="font-weight:600">{{ l.bar_tag }}</div>
                  <div class="tiny muted">{{ fmt(l.length_mm) }} mm · {{ l.bar_status }}</div>
                </td>
                <td class="small">
                  <div class="mono small">{{ l.requirement_code }}</div>
                  <div class="tiny muted">{{ l.project }}</div>
                </td>
                <td>
                  <span class="tag" :class="l.strategy === 'min_material' ? 'blue' : 'green'">{{ l.strategy_label }}</span>
                  <div class="tiny muted" style="margin-top:3px">第 {{ l.seq }} 根</div>
                </td>
                <td class="tiny muted">{{ l.planned_piece_count }} 件 / 预计余 {{ fmt(l.planned_offcut_mm) }}mm</td>
                <td style="text-align:right">
                  <button v-if="l.open_job_id" class="btn sm primary" @click="router.push(`/cutting/${l.open_job_id}`)">继续报工</button>
                  <button v-else class="btn sm primary" :disabled="busy === String(l.plan_bar_id)" @click="start(l.plan_bar_id)">开切</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3 class="grow">锯切作业</h3><span class="tag outline">{{ jobs.length }}</span></div>
        <div class="card-body tight">
          <div v-if="!jobs.length" class="empty small">还没有锯切作业。</div>
          <table v-else>
            <thead>
              <tr>
                <th>作业号</th><th>原材</th><th>需求/项目</th>
                <th>领出</th><th>成品</th><th>锯缝</th><th>剩余</th><th>状态</th><th></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="j in jobs" :key="j.id">
                <td class="mono small">{{ j.code }}</td>
                <td class="mono small">{{ j.bar_tag }}</td>
                <td class="small">
                  <div>{{ j.requirement_code }}</div>
                  <div class="tiny muted">{{ j.project }}</div>
                </td>
                <td class="mono">{{ fmt(j.source_length_mm) }}</td>
                <td class="mono">{{ fmt(j.cut_length_mm) }}</td>
                <td class="mono">{{ fmt(j.kerf_total_mm) }}</td>
                <td class="mono" :style="j.remaining_mm < 1000 ? 'color:#a45b00' : ''">{{ fmt(j.remaining_mm) }}</td>
                <td>
                  <span class="tag" :class="j.status === 'open' ? 'amber' : j.status === 'closed' ? 'green' : 'gray'">
                    {{ j.status === 'open' ? '进行中' : j.status === 'closed' ? '已结束' : '已取消' }}
                  </span>
                </td>
                <td style="text-align:right">
                  <router-link class="btn sm" :to="`/cutting/${j.id}`">{{ j.status === 'open' ? '继续报工' : '查看' }}</router-link>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>
  </div>
</template>
