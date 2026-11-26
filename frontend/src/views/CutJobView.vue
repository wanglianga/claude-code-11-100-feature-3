<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import BarViz from '../components/BarViz.vue'
import { api, fmt, PIECE_STATUS } from '../lib/api'
import { useToast } from '../stores'

const route = useRoute()
const toast = useToast()
const job = ref(null)
const loading = ref(true)
const busy = ref('')
const errorMsg = ref('')
const errorCode = ref('')
const errorExtra = ref(null)
const idemCounter = ref(1)

const pieceLength = ref(null)
const pieceNote = ref('')
const closeForm = reactive({ measured_offcut_mm: null, note: '', scrap_reason: '' })
const showClose = ref(false)

const id = computed(() => Number(route.params.id))
const remaining = computed(() => {
  if (!job.value) return 0
  return job.value.source_length_mm - job.value.cut_length_mm - job.value.kerf_total_mm - job.value.scrap_total_mm - (job.value.offcut_mm || 0)
})
const next = computed(() => job.value?.next_piece || null)
const conservation = computed(() => {
  if (!job.value) return null
  const j = job.value
  const accounted = j.cut_length_mm + j.kerf_total_mm + j.scrap_total_mm + (j.offcut_mm || 0)
  return {
    source: j.source_length_mm,
    pieces: j.cut_length_mm,
    kerf: j.kerf_total_mm,
    scrap: j.scrap_total_mm,
    offcut: j.offcut_mm || 0,
    accounted,
    balanced: j.status === 'closed' ? accounted === j.source_length_mm : true,
  }
})

async function load() {
  loading.value = true
  try {
    job.value = await api(`/cut-jobs/${id.value}`)
    if (job.value.next_piece) {
      pieceLength.value = job.value.next_piece.length_mm
      idemCounter.value = (job.value.events?.length || 0) + 1
    }
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

const nextIdemKey = () => `JOB${id.value}-CUT${String(idemCounter.value).padStart(2, '0')}-${Math.random().toString(36).slice(2, 6).toUpperCase()}`

async function report(duplicate = false) {
  if (!next.value) return
  busy.value = 'report'
  errorMsg.value = ''
  errorCode.value = ''
  errorExtra.value = null
  try {
    const key = duplicate ? (job.value.events?.at(-1)?.idempotency_key || 'RETRY') : nextIdemKey()
    const res = await api(`/cut-jobs/${id.value}/report`, {
      method: 'POST',
      body: {
        piece_id: next.value.id,
        idempotency_key: key,
        measured_length_mm: pieceLength.value && pieceLength.value !== next.value.length_mm ? Number(pieceLength.value) : null,
        note: pieceNote.value,
      },
    })
    if (res.duplicate) {
      toast.push('重复报工被拦截：返回首次结果，不重复扣料', 'info', 6000)
    } else {
      toast.good(`第 ${res.event.cut_no} 刀完成，剩余 ${fmt(res.remaining_mm)} mm`)
      idemCounter.value += 1
    }
    await load()
  } catch (e) {
    errorMsg.value = e.message
    errorCode.value = e.code
    errorExtra.value = e.detail
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function close() {
  busy.value = 'close'
  try {
    const res = await api(`/cut-jobs/${id.value}/close`, {
      method: 'POST',
      body: {
        measured_offcut_mm: closeForm.measured_offcut_mm === '' ? null : closeForm.measured_offcut_mm,
        note: closeForm.note,
        scrap_reason: closeForm.scrap_reason,
      },
    })
    const c = res.conservation
    toast.good(
      `作业已结束：成品 ${fmt(c.pieces_mm)} + 锯缝 ${fmt(c.kerf_mm)} + 损耗 ${fmt(c.scrap_mm)} + 余料 ${fmt(c.offcut_mm || 0)} = ${fmt(c.source_mm)} mm`,
      )
    showClose.value = false
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div v-if="loading" class="empty"><span class="spinner" /></div>
  <div v-else-if="!job" class="empty">作业不存在</div>
  <div v-else>
    <div class="page-head">
      <div class="grow">
        <div class="row tight">
          <router-link to="/cutting" class="btn sm ghost">← 返回</router-link>
          <h1>{{ job.code }}</h1>
          <span class="tag" :class="job.status === 'open' ? 'amber' : 'green'">
            {{ job.status === 'open' ? '进行中' : job.status === 'closed' ? '已结束' : '已取消' }}
          </span>
        </div>
        <p class="lead">{{ job.requirement?.code }} · {{ job.requirement?.project }}（{{ job.plan_id ? '方案 #' + job.plan_id : '' }}）</p>
      </div>
      <div class="row">
        <button v-if="job.status === 'open' && !next" class="btn good" @click="showClose = true">结束并登记余料</button>
        <button v-if="job.status === 'open' && next" class="btn" @click="showClose = true">少切 / 提前结束</button>
        <button class="btn" @click="load">刷新</button>
      </div>
    </div>

    <div class="grid g2" style="grid-template-columns: 1.5fr 1fr; align-items:start">
      <div class="card">
        <div class="card-head">
          <div class="grow">
            <h3>{{ job.bar.tag }} · {{ job.bar.length_mm }} mm</h3>
            <div class="tiny muted" style="margin-top:2px">{{ job.bar.grade }} 级 · 物理原材</div>
          </div>
        </div>
        <div class="card-body">
          <BarViz :segments="job.plan_bar?.segments || []" :length="job.source_length_mm" />
          <div class="row" style="gap:16px;margin-top:10px" v-if="job.bar.defect_zones?.length">
            <span class="tiny" style="color:var(--bad)">禁切区：{{ job.bar.defect_zones.map(z => `${z.start_mm}–${z.end_mm} ${z.reason}`).join('；') }}</span>
          </div>

          <div class="divider" style="margin:14px 0" />
          <div class="grid g4">
            <div><div class="tiny muted">领出</div><div class="mono" style="font-weight:650">{{ fmt(job.source_length_mm) }}</div></div>
            <div><div class="tiny muted">成品</div><div class="mono" style="font-weight:650">{{ fmt(job.cut_length_mm) }}</div></div>
            <div><div class="tiny muted">锯缝</div><div class="mono" style="font-weight:650">{{ fmt(job.kerf_total_mm) }}</div></div>
            <div><div class="tiny muted">剩余</div><div class="mono" style="font-weight:650" :style="remaining < 1000 ? 'color:#a45b00' : ''">{{ fmt(remaining) }}</div></div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3 class="grow">下一刀</h3>
          <span class="tag outline">第 {{ next?.cut_no ?? '—' }} 刀</span>
        </div>
        <div class="card-body">
          <div v-if="!next && job.status === 'open'" class="small" style="color:var(--good);font-weight:600;margin-bottom:10px">
            本根已全部切完。请结束作业并登记余料。
          </div>
          <template v-else-if="next">
            <div class="stack">
              <div class="spread">
                <span class="small muted">成品定尺</span>
                <span class="mono" style="font-size:22px;font-weight:650">{{ next.length_mm }}<span class="unit"> mm</span></span>
              </div>
              <div class="spread">
                <span class="small muted">消耗（成品 + 锯缝）</span>
                <span class="mono">{{ next.length_mm + 5 }} mm</span>
              </div>
              <div class="spread">
                <span class="small muted">切割位置</span>
                <span class="mono small">{{ job.pieces.find(p => p.id === next.id)?.start_mm }}–{{ job.pieces.find(p => p.id === next.id)?.end_mm }} mm</span>
              </div>
              <div class="field">
                <label>实测长度（可选，默认等于定尺）</label>
                <input v-model.number="pieceLength" type="number" :min="1" :max="next.length_mm" />
                <span v-if="pieceLength < next.length_mm" class="hint" style="color:var(--warn)">
                  实测偏短 {{ next.length_mm - pieceLength }}mm，该件可能判为不合格需补做。
                </span>
              </div>
              <div class="field">
                <label>备注</label>
                <input v-model="pieceNote" type="text" placeholder="如：首件，用于校准挡板" />
              </div>
              <div class="row" style="justify-content:flex-end">
                <button class="btn primary" :disabled="busy === 'report'" @click="report(false)">
                  <span v-if="busy === 'report'" class="spinner" />完成本刀报工
                </button>
              </div>
            </div>
          </template>
          <div v-else-if="job.status === 'closed'" class="small muted">作业已结束。</div>

          <div v-if="job.events.length && job.status === 'open'" class="row" style="margin-top:12px;justify-content:flex-end">
            <button class="btn sm" :disabled="busy === 'report'" @click="report(true)">
              用上一刀单号重复提交（验证幂等）
            </button>
          </div>

          <div v-if="errorMsg" class="alert bad small" style="margin-top:12px">
            <div class="t">{{ errorCode === 'defect_zone_violation' ? '命中禁切区，禁止切出合格件' : '报工被拒绝' }}</div>
            {{ errorMsg }}
            <div v-if="errorExtra?.next_action" class="tiny" style="margin-top:4px">下一步：{{ errorExtra.next_action }}</div>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><h3 class="grow">报工记录</h3><span class="tag outline">{{ job.events.length }} 刀</span></div>
      <div class="card-body tight">
        <div v-if="!job.events.length" class="empty small">还没有报工。完成第一刀后会显示切割顺序与锯缝。</div>
        <table v-else>
          <thead><tr><th>刀序</th><th>成品</th><th>长度</th><th>位置</th><th>锯缝</th><th>报工单号</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="e in job.events" :key="e.id">
              <td class="mono">第 {{ e.cut_no }} 刀</td>
              <td class="small mono">{{ job.pieces.find(p => p.id === e.piece_id)?.code }}</td>
              <td class="mono">{{ e.length_mm }} mm</td>
              <td class="mono small">{{ e.start_mm }}–{{ e.end_mm }}</td>
              <td class="mono">{{ e.kerf_mm }} mm</td>
              <td class="tiny mono muted">{{ e.idempotency_key }}</td>
              <td class="tiny muted">{{ e.created_at ? new Date(e.created_at).toLocaleTimeString('zh-CN') : '' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><h3 class="grow">成品与守恒</h3></div>
      <div class="card-body">
        <table>
          <thead><tr><th>成品</th><th>定尺</th><th>第几刀</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-for="p in job.pieces" :key="p.id">
              <td class="mono small">{{ p.code }}</td>
              <td class="mono">{{ p.length_mm }} mm</td>
              <td>{{ p.cut_no }}</td>
              <td><span class="tag" :class="(PIECE_STATUS[p.status] || {}).cls">{{ (PIECE_STATUS[p.status] || {}).label }}</span></td>
            </tr>
          </tbody>
        </table>
        <div class="alert small" :class="conservation.balanced ? 'info' : 'warn'" style="margin-top:14px">
          <div class="t">长度守恒</div>
          领出 {{ fmt(conservation.source) }} mm = 成品 {{ fmt(conservation.pieces) }} + 锯缝 {{ fmt(conservation.kerf) }}
          + 损耗 {{ fmt(conservation.scrap) }} + 余料 {{ fmt(conservation.offcut) }} mm
          <span class="mono">（已归集 {{ fmt(conservation.accounted) }} mm）</span>
          <span v-if="job.status !== 'closed'" class="tiny muted"> — 作业未结束，损耗与余料尚待登记</span>
          <span v-else-if="conservation.balanced" style="color:var(--good)"> ✓ 平衡</span>
        </div>
      </div>
    </div>

    <div v-if="showClose" class="modal-back" @click.self="showClose = false">
      <div class="modal">
        <div class="card-head"><h3 class="grow">结束作业 / 少切登记</h3></div>
        <div class="modal-body stack">
          <div class="alert warn small" v-if="next">
            仍有 {{ job.pieces.filter(p => p.status === 'planned').length }} 件未切。提前结束会把这些成品记为缺件，进入补做流程，旧方案不会被改写。
          </div>
          <div class="spread">
            <span class="small">台账剩余长度</span>
            <span class="mono" style="font-weight:650">{{ fmt(remaining) }} mm</span>
          </div>
          <div class="field">
            <label>实测余料长度 (mm)</label>
            <input v-model.number="closeForm.measured_offcut_mm" type="number" min="0" :placeholder="String(remaining)" />
            <span class="hint">若实测短于台账，差额自动记入损耗；填 0 表示无余料。低于 1000mm 将由验收判定不可回用。</span>
          </div>
          <div class="field">
            <label>备注</label>
            <input v-model="closeForm.note" type="text" placeholder="如：尾端磕伤，实测偏短" />
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn" @click="showClose = false">取消</button>
          <button class="btn primary" :disabled="busy === 'close'" @click="close">
            <span v-if="busy === 'close'" class="spinner" />确认结束
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
