<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, fmt } from '../lib/api'
import { useToast } from '../stores'

/**
 * 模拟端：一台「扫码枪 + 锯床」设备。
 * 它调用与正式页面相同的 API，用于在没有真实硬件时演示扫码确认、
 * 逐刀锯切和余料登记；全部校验（并发锁料、顺序、幂等、禁切区）照常生效。
 */
const toast = useToast()
const device = ref('scanner') // scanner | saw
const tickets = ref([])
const ticket = ref(null)
const scanInput = ref('')
const log = ref([])
const jobs = ref([])
const job = ref(null)
const offcutInput = ref(null)
const ready = ref([])
const busy = ref('')

function note(kind, text) {
  log.value.unshift({ kind, text, at: new Date().toLocaleTimeString('zh-CN') })
}

async function load() {
  const settle = async (path, key) => {
    try {
      const res = await api(path)
      return res
    } catch (e) {
      note('bad', `${path}: ${e.message}`)
      return null
    }
  }
  const [t, j, r] = await Promise.all([
    settle('/pick-tickets'),
    settle('/cut-jobs'),
    settle('/cut-ready'),
  ])
  if (t) tickets.value = t.tickets
  if (j) jobs.value = j.jobs
  if (r) ready.value = r.items
  if (ticket.value) {
    try { ticket.value = await api(`/pick-tickets/${ticket.value.id}`) } catch { ticket.value = null }
  }
  if (job.value) {
    try { job.value = await api(`/cut-jobs/${job.value.id}`) } catch { job.value = null }
  }
}

async function selectTicket(t) {
  ticket.value = await api(`/pick-tickets/${t.id}`)
  note('info', `载入领料单 ${t.code}`)
}

async function scan(code) {
  const value = (code || scanInput.value).trim()
  if (!value || !ticket.value) return
  busy.value = 'scan'
  try {
    const res = await api(`/pick-tickets/${ticket.value.id}/scan`, { method: 'POST', body: { scan_code: value } })
    note('good', `扫码 ${value} ✓ 已扫 ${res.scanned.length} 根，待扫 ${res.pending.length} 根`)
    scanInput.value = ''
    ticket.value = await api(`/pick-tickets/${ticket.value.id}`)
  } catch (e) {
    note('bad', `扫码 ${value} ✗ ${e.message}`)
  } finally {
    busy.value = ''
  }
}

async function confirmPick() {
  if (!ticket.value) return
  busy.value = 'confirm'
  try {
    const res = await api(`/pick-tickets/${ticket.value.id}/confirm`, { method: 'POST' })
    note('good', `确认领料：锁定 ${res.locked_bars.map((b) => b.tag).join('、')}`)
    await load()
  } catch (e) {
    note('bad', `确认领料 ✗ ${e.message}`)
  } finally {
    busy.value = ''
  }
}

async function selectJob(j) {
  job.value = await api(`/cut-jobs/${j.id}`)
  note('info', `载入锯切作业 ${j.code}`)
}

async function startJob(planBarId) {
  busy.value = 'start'
  try {
    const res = await api(`/plan-bars/${planBarId}/start`, { method: 'POST' })
    job.value = await api(`/cut-jobs/${res.id}`)
    note('good', `开切 ${res.code} · 原材 ${job.value.bar.tag}`)
    await load()
  } catch (e) {
    note('bad', `开切 ✗ ${e.message}`)
  } finally {
    busy.value = ''
  }
}

async function sawOne() {
  if (!job.value?.next_piece) return
  busy.value = 'saw'
  try {
    const key = `SIM-${job.value.id}-${Date.now()}`
    const res = await api(`/cut-jobs/${job.value.id}/report`, {
      method: 'POST',
      body: { piece_id: job.value.next_piece.id, idempotency_key: key },
    })
    if (res.duplicate) note('info', '重复报工被拦截，返回首次结果')
    else note('good', `第 ${res.event.cut_no} 刀完成 ${res.event.length_mm}mm + 锯缝 5mm，剩余 ${res.remaining_mm}mm`)
    job.value = await api(`/cut-jobs/${job.value.id}`)
    await load()
  } catch (e) {
    note('bad', `锯切 ✗ ${e.message}`)
  } finally {
    busy.value = ''
  }
}

async function finish() {
  if (!job.value) return
  busy.value = 'close'
  try {
    const res = await api(`/cut-jobs/${job.value.id}/close`, {
      method: 'POST',
      body: { measured_offcut_mm: offcutInput.value === '' ? null : offcutInput.value, note: '模拟端量测' },
    })
    note('good', `结束作业：余料 ${res.conservation.offcut_mm ?? 0}mm，损耗 ${res.conservation.scrap_mm}mm`)
    offcutInput.value = null
    job.value = await api(`/cut-jobs/${job.value.id}`)
    await load()
  } catch (e) {
    note('bad', `结束 ✗ ${e.message}`)
  } finally {
    busy.value = ''
  }
}

async function acceptRemnant(remId, mm) {
  busy.value = 'rem'
  try {
    const res = await api(`/remnants/${remId}/accept`, { method: 'POST', body: { measured_length_mm: mm } })
    note(res.accepted ? 'good' : 'info', res.message)
    if (job.value) job.value = await api(`/cut-jobs/${job.value.id}`)
    await load()
  } catch (e) {
    note('bad', `余料验收 ✗ ${e.message}`)
  } finally {
    busy.value = ''
  }
}

const allScanned = computed(() => ticket.value && ticket.value.bars.every((b) => b.scanned))
const openJobs = computed(() => jobs.value.filter((j) => j.status === 'open'))
const nextPiece = computed(() => job.value?.next_piece || null)

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div class="grow">
        <h1>扫码 / 锯切模拟端</h1>
        <p class="lead">
          没有真实扫码枪与锯床时，用这台模拟设备驱动同一套后端规则：扫码、确认锁料、逐刀锯切、登记余料。
          所有并发锁、防重复、禁切区校验与正式页面完全一致。
        </p>
      </div>
      <div class="row tight">
        <button class="btn sm" :class="device === 'scanner' ? 'primary' : ''" @click="device = 'scanner'">扫码枪</button>
        <button class="btn sm" :class="device === 'saw' ? 'primary' : ''" @click="device = 'saw'">锯床</button>
        <button class="btn sm" @click="load">刷新</button>
      </div>
    </div>

    <div class="grid" style="grid-template-columns: 1fr 340px; align-items:start">
      <div>
        <div v-if="device === 'scanner'" class="card">
          <div class="card-head"><h3 class="grow">扫码枪</h3>
            <span class="tag outline">{{ tickets.length }} 张领料单</span>
          </div>
          <div class="card-body">
            <div class="row" style="margin-bottom:12px;flex-wrap:wrap;gap:6px">
              <button
                v-for="t in tickets"
                :key="t.id"
                class="btn sm"
                :class="ticket?.id === t.id ? 'primary' : ''"
                @click="selectTicket(t)"
              >{{ t.code }} · {{ t.status === 'pending' ? '待扫' : t.status === 'confirmed' ? '已锁' : '已取消' }}</button>
            </div>

            <template v-if="ticket">
              <div class="scan-box">
                <div class="small muted">当前领料单 {{ ticket.code }} · {{ ticket.requirement?.project }}</div>
                <div class="code">{{ ticket.bars.find(b => !b.scanned)?.tag || '全部已扫' }}</div>
                <div class="row" style="justify-content:center">
                  <input
                    v-model="scanInput"
                    type="text"
                    placeholder="输入/扫描物理编号"
                    style="max-width:260px"
                    @keyup.enter="scan()"
                  />
                  <button class="btn primary" :disabled="busy === 'scan' || ticket.status !== 'pending'" @click="scan()">扣扳机</button>
                </div>
              </div>

              <div style="margin-top:12px">
                <div v-for="b in ticket.bars" :key="b.bar_id" class="scan-row" :class="b.scanned ? 'done' : ''">
                  <span class="tag" :class="b.scanned ? 'green' : 'outline'">{{ b.scanned ? '已扫' : '待扫' }}</span>
                  <div class="grow mono">{{ b.tag }}</div>
                  <span class="tiny muted">{{ b.length_mm }} mm · {{ b.grade }} 级</span>
                  <button v-if="!b.scanned && ticket.status === 'pending'" class="btn sm ghost" @click="scan(b.tag)">模拟扫</button>
                </div>
              </div>

              <div class="row" style="justify-content:flex-end;margin-top:14px">
                <button class="btn primary" :disabled="!allScanned || ticket.status !== 'pending'" @click="confirmPick">
                  确认领料（锁定原材）
                </button>
              </div>
              <div class="alert info small" style="margin-top:10px">
                提示：可在另一浏览器窗口用 picker2 同时确认另一张含相同原材的领料单，验证「两人领同一根」会被拒绝。
              </div>
            </template>
            <div v-else class="empty small">选择一张领料单开始扫码。</div>
          </div>
        </div>

        <div v-else class="card">
          <div class="card-head"><h3 class="grow">锯床</h3><span class="tag outline">{{ openJobs.length }} 个进行中</span></div>
          <div class="card-body">
            <div class="row" style="margin-bottom:12px;flex-wrap:wrap;gap:6px">
              <button
                v-for="j in jobs"
                :key="j.id"
                class="btn sm"
                :class="job?.id === j.id ? 'primary' : ''"
                @click="selectJob(j)"
              >{{ j.bar_tag }} · {{ j.status === 'open' ? '进行中' : '已结束' }}</button>
            </div>

            <template v-if="job">
              <div class="spread" style="margin-bottom:10px">
                <div>
                  <div class="mono" style="font-weight:650">{{ job.code }} · {{ job.bar.tag }}</div>
                  <div class="tiny muted">{{ job.requirement?.code }} · {{ job.requirement?.project }}</div>
                </div>
                <span class="tag" :class="job.status === 'open' ? 'amber' : 'green'">{{ job.status === 'open' ? '进行中' : '已结束' }}</span>
              </div>
              <div class="grid g4" style="margin-bottom:12px">
                <div><div class="tiny muted">领出</div><div class="mono">{{ fmt(job.source_length_mm) }}</div></div>
                <div><div class="tiny muted">成品</div><div class="mono">{{ fmt(job.cut_length_mm) }}</div></div>
                <div><div class="tiny muted">锯缝</div><div class="mono">{{ fmt(job.kerf_total_mm) }}</div></div>
                <div><div class="tiny muted">剩余</div><div class="mono">{{ fmt(job.remaining_mm) }}</div></div>
              </div>
              <div v-if="nextPiece" class="alert info small" style="margin-bottom:12px">
                下一刀：第 {{ nextPiece.cut_no }} 刀，成品 {{ nextPiece.length_mm }}mm + 锯缝 5mm
              </div>
              <div v-else-if="job.status === 'open'" class="alert good small" style="margin-bottom:12px">本根已切完，请登记余料并结束。</div>

              <div v-if="job.status === 'open'" class="row" style="margin-bottom:12px">
                <button class="btn primary" :disabled="!nextPiece || busy === 'saw'" @click="sawOne">锯一刀</button>
                <input v-model.number="offcutInput" type="number" placeholder="实测余料 mm（可空）" style="max-width:180px" />
                <button class="btn good" :disabled="busy === 'close'" @click="finish">结束并登记余料</button>
              </div>

              <table>
                <thead><tr><th>刀</th><th>成品</th><th>长度</th><th>锯缝</th></tr></thead>
                <tbody>
                  <tr v-for="e in job.events" :key="e.id">
                    <td class="mono">第 {{ e.cut_no }} 刀</td>
                    <td class="tiny mono">{{ job.pieces.find(p => p.id === e.piece_id)?.code }}</td>
                    <td class="mono">{{ e.length_mm }} mm</td>
                    <td class="mono">{{ e.kerf_mm }} mm</td>
                  </tr>
                </tbody>
              </table>
            </template>

            <div v-if="ready.length" style="margin-top:14px">
              <div class="small muted" style="margin-bottom:6px">对已领料原材开切：</div>
              <div v-for="r in ready" :key="r.plan_bar_id" class="scan-row">
                <div class="grow">
                  <div class="mono" style="font-weight:600">{{ r.bar_tag }}</div>
                  <div class="tiny muted">{{ fmt(r.length_mm) }} mm · {{ r.planned_piece_count }} 件 · 预计余 {{ fmt(r.planned_offcut_mm) }}mm</div>
                </div>
                <button v-if="r.open_job_id" class="btn sm" @click="selectJob({ id: r.open_job_id })">继续</button>
                <button v-else class="btn sm primary" :disabled="busy === 'start'" @click="startJob(r.plan_bar_id)">开切</button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3 class="grow">设备日志</h3><button class="btn sm ghost" @click="log = []">清空</button></div>
        <div class="card-body" style="max-height:560px;overflow:auto">
          <div v-if="!log.length" class="small muted">操作后会在此显示设备与后端的反馈。</div>
          <div v-for="(l, i) in log" :key="i" class="small" style="padding:6px 0;border-bottom:1px dashed var(--line-2)">
            <span class="tag tiny" :class="l.kind === 'good' ? 'green' : l.kind === 'bad' ? 'red' : 'gray'">
              {{ l.kind === 'good' ? 'OK' : l.kind === 'bad' ? 'ERR' : 'INFO' }}
            </span>
            <span class="tiny muted mono" style="margin-left:6px">{{ l.at }}</span>
            <div style="margin-top:3px">{{ l.text }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
