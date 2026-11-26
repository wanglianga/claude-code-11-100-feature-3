<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, fmt } from '../lib/api'
import { useToast } from '../stores'

const toast = useToast()
const reqs = ref([])
const active = ref(null)
const detail = ref(null)
const loading = ref(true)
const busy = ref('')
const selection = ref({})
const rework = ref([])

async function load() {
  loading.value = true
  try {
    const [r, rw] = await Promise.all([api('/requirements'), api('/rework-tasks')])
    reqs.value = r.requirements
    rework.value = rw.tasks
    if (!active.value && reqs.value.length) await open(reqs.value[0].id)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

async function open(id) {
  active.value = id
  detail.value = await api(`/requirements/${id}`)
  const sel = {}
  for (const p of detail.value.pieces) {
    if (p.status === 'cut') sel[p.id] = { accepted: true, measured_length_mm: p.length_mm, note: '' }
  }
  selection.value = sel
}

const cutPieces = computed(() => (detail.value?.pieces || []).filter((p) => p.status === 'cut'))
const expectedAfter = computed(() => {
  if (!detail.value) return null
  const accepted = detail.value.pieces.filter(
    (p) => p.status === 'accepted' || (p.status === 'cut' && selection.value[p.id]?.accepted),
  )
  const lines = detail.value.lines.map((l) => {
    const got = accepted.filter((p) => p.length_mm === l.length_mm).length
    return { ...l, got, missing: Math.max(0, l.quantity - got) }
  })
  return { lines, totalGot: accepted.length, totalMissing: lines.reduce((a, l) => a + l.missing, 0) }
})

async function submit() {
  const items = Object.entries(selection.value).map(([pid, v]) => ({
    piece_id: Number(pid),
    accepted: v.accepted,
    measured_length_mm: v.measured_length_mm ? Number(v.measured_length_mm) : null,
    note: v.note || '',
  }))
  if (!items.length) return
  busy.value = 'sign'
  try {
    const res = await api(`/requirements/${active.value}/deliveries`, {
      method: 'POST',
      body: { items, note: '项目负责人按实际成品签收' },
    })
    toast.good(res.next_action, 'good', 7000)
    await open(active.value)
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
  <div>
    <div class="page-head">
      <div class="grow">
        <h1>项目签收</h1>
        <p class="lead">
          按实际成品收货：只对已经切出的成品逐件签收。缺件会生成补做任务，旧排料方案保持不变，
          异常以「项目缺件 + 补做」呈现，而不是改写历史计划。
        </p>
      </div>
      <button class="btn" @click="load">刷新</button>
    </div>

    <div class="grid" style="grid-template-columns: 300px 1fr; align-items:start">
      <div class="card">
        <div class="card-head"><h3 class="grow">需求</h3><span class="tag outline">{{ reqs.length }}</span></div>
        <div class="card-body tight">
          <div v-if="loading" class="empty"><span class="spinner" /></div>
          <div v-else-if="!reqs.length" class="empty small">暂无需求</div>
          <button
            v-for="r in reqs"
            :key="r.id"
            class="demo-user"
            style="border-radius:0;border:0;border-bottom:1px solid var(--line-2)"
            :style="active === r.id ? 'background:#f2f7ff' : ''"
            @click="open(r.id)"
          >
            <div class="grow" style="text-align:left">
              <div class="row tight"><span class="mono small" style="font-weight:650">{{ r.code }}</span>
                <span v-if="r.progress.shortfall" class="tag amber">缺 {{ r.progress.total_missing }}</span>
                <span v-else-if="r.progress.total_accepted === r.progress.total_required" class="tag green">齐套</span>
              </div>
              <div class="tiny muted">{{ r.project }} · 签收 {{ r.progress.total_accepted }}/{{ r.progress.total_required }}</div>
            </div>
          </button>
        </div>
      </div>

      <div v-if="detail">
        <div class="card">
          <div class="card-head">
            <div class="grow">
              <h3>{{ detail.code }} · {{ detail.project }}</h3>
              <div class="tiny muted" style="margin-top:2px">{{ detail.material }} · 交付 {{ detail.needed_by || '未定' }}</div>
            </div>
          </div>
          <div class="card-body">
            <div v-if="expectedAfter" class="grid g3" style="margin-bottom:14px">
              <div class="kpi"><div class="label">需求件数</div><div class="value" style="font-size:19px">{{ detail.progress.total_required }}</div></div>
              <div class="kpi"><div class="label">本次签收后</div><div class="value" style="font-size:19px;color:#1a7f5a">{{ expectedAfter.totalGot }}</div></div>
              <div class="kpi"><div class="label">预计缺件</div><div class="value" style="font-size:19px" :style="expectedAfter.totalMissing ? 'color:#b3261e' : ''">{{ expectedAfter.totalMissing }}</div></div>
            </div>

            <div v-if="!cutPieces.length" class="alert info small">当前没有待签收的成品（成品需先完成锯切报工）。</div>
            <template v-else>
              <table>
                <thead>
                  <tr><th>成品</th><th>定尺</th><th>签收</th><th>实测长度</th><th>备注</th></tr>
                </thead>
                <tbody>
                  <tr v-for="p in cutPieces" :key="p.id">
                    <td class="mono small">{{ p.code }}</td>
                    <td class="mono">{{ p.length_mm }} mm</td>
                    <td>
                      <select v-model="selection[p.id].accepted" style="width:auto">
                        <option :value="true">合格收货</option>
                        <option :value="false">不合格 / 拒收</option>
                      </select>
                    </td>
                    <td><input v-model.number="selection[p.id].measured_length_mm" type="number" style="max-width:120px" /></td>
                    <td><input v-model="selection[p.id].note" type="text" placeholder="可选" /></td>
                  </tr>
                </tbody>
              </table>
              <div class="row" style="justify-content:flex-end;margin-top:14px">
                <button class="btn primary" :disabled="busy === 'sign'" @click="submit">
                  <span v-if="busy === 'sign'" class="spinner" />提交项目签收
                </button>
              </div>
            </template>
          </div>
        </div>

        <div class="card" style="margin-top:16px">
          <div class="card-head"><h3 class="grow">补做 / 异常任务（全部需求）</h3><span class="tag outline">{{ rework.length }}</span></div>
          <div class="card-body tight">
            <div v-if="!rework.length" class="empty small">没有补做任务。</div>
            <table v-else>
              <thead><tr><th>#</th><th>需求</th><th>原因</th><th>规格</th><th>说明</th><th>状态</th></tr></thead>
              <tbody>
                <tr v-for="t in rework" :key="t.id">
                  <td class="mono small">#{{ t.id }}</td>
                  <td class="small"><div class="mono">{{ t.requirement_code }}</div><div class="tiny muted">{{ t.project }}</div></td>
                  <td>
                    <span class="tag" :class="t.reason === 'reject' ? 'red' : t.reason === 'cancel' ? 'amber' : 'outline'">
                      {{ t.reason === 'shortfall' ? '缺件' : t.reason === 'reject' ? '不合格' : t.reason === 'cancel' ? '退单' : t.reason }}
                    </span>
                  </td>
                  <td class="mono small">{{ t.length_mm }} mm × {{ t.quantity }}</td>
                  <td class="tiny muted">{{ t.detail }}</td>
                  <td><span class="tag" :class="t.status === 'closed' ? 'green' : 'amber'">{{ t.status === 'closed' ? '已关闭' : '待处理' }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
      <div v-else class="card"><div class="empty">选择左侧需求。</div></div>
    </div>
  </div>
</template>
