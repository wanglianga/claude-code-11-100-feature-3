<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import PlanCard from '../components/PlanCard.vue'
import { api, fmt, PLAN_STATUS, PICK_STATUS, PIECE_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'

const route = useRoute()
const auth = useAuth()
const toast = useToast()
const data = ref(null)
const loading = ref(true)
const busy = ref('')
const selected = ref('')
const allowMixed = ref(false)
const genResult = ref(null)
const barScope = ref([])

const id = computed(() => Number(route.params.id))
const plans = computed(() => data.value?.plans || [])
const chosen = computed(() => plans.value.find((p) => p.strategy === selected.value))
const chosenPieces = computed(() =>
  (data.value?.pieces || []).filter((p) => !chosen.value || p.plan_id === chosen.value.id),
)
const progress = computed(() => data.value?.progress)
const hasLocked = computed(() => data.value?.pick_tickets?.some((t) => t.status === 'confirmed'))
const availableBars = ref([])
const showScope = ref(false)

function barTagOf(barId) {
  const fromChosen = chosen.value?.bars?.find((b) => b.bar_id === barId)
  if (fromChosen) return fromChosen.tag
  const fromTickets = data.value?.pick_tickets?.flatMap((t) => t.bars).find((b) => b.bar_id === barId)
  return fromTickets?.tag || `#${barId}`
}

async function load() {
  loading.value = true
  try {
    data.value = await api(`/requirements/${id.value}`)
    if (!selected.value && data.value.plans.length) selected.value = data.value.plans[0].strategy
    const inv = await api('/inventory/bars')
    availableBars.value = inv.bars.filter(
      (b) => b.status === 'available' && b.material === data.value.material,
    )
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

async function generate() {
  busy.value = 'gen'
  genResult.value = null
  try {
    const body = { allow_mixed: allowMixed.value }
    if (barScope.value.length) body.bar_tags = [...barScope.value]
    const res = await api(`/requirements/${id.value}/plans`, { method: 'POST', body })
    genResult.value = res
    selected.value = 'min_material'
    toast.good('已生成两种可比较方案')
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function approve(plan) {
  busy.value = 'approve'
  try {
    await api(`/plans/${plan.id}/approve`, { method: 'POST' })
    toast.good(`方案「${plan.strategy_label}」已批准`)
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function createTicket(plan) {
  busy.value = 'pick'
  try {
    const t = await api(`/plans/${plan.id}/pick-tickets`, { method: 'POST' })
    toast.good(`领料单 ${t.code} 已生成，请切换领料员账号扫码`)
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
  <div v-if="loading" class="empty"><span class="spinner" /> 加载中…</div>
  <div v-else-if="!data" class="empty">需求不存在</div>
  <div v-else>
    <div class="page-head">
      <div class="grow">
        <div class="row tight">
          <router-link to="/requirements" class="btn sm ghost">← 返回</router-link>
          <h1>{{ data.code }}</h1>
          <span class="tag outline">{{ data.project }}</span>
        </div>
        <p class="lead">
          {{ data.material }} · 交付 {{ data.needed_by || '未定' }} ·
          <span v-for="(l, i) in data.lines" :key="l.id">
            {{ l.length_mm }}mm × {{ l.quantity }}{{ l.substitutable_grades.length ? `（可替代 ${l.substitutable_grades.join('/')}）` : '' }}<span v-if="i < data.lines.length - 1"> + </span>
          </span>
        </p>
      </div>
      <div class="row">
        <label class="row tight small muted" style="cursor:pointer">
          <input v-model="allowMixed" type="checkbox" style="width:auto" />允许同根混切
        </label>
        <button class="btn" :disabled="busy === 'gen'" @click="showScope = !showScope">库存范围</button>
        <button class="btn primary" :disabled="busy === 'gen' || plans.length > 0 || hasLocked" @click="generate">
          <span v-if="busy === 'gen'" class="spinner" />
          {{ plans.length ? '已排料' : '生成排料方案' }}
        </button>
      </div>
    </div>

    <div v-if="showScope" class="card" style="margin-bottom:16px">
      <div class="card-head"><h3 class="grow">限定参与排料的物理原材</h3>
        <span class="tiny muted">不选则使用全部可用同材质原材</span>
      </div>
      <div class="card-body">
        <p class="small muted" style="margin-bottom:10px">
          用于复现指定库存场景（例如题目例题的三根原材）。勾选后只在这些物理编号之间排料，未勾选的整材保持原状。
        </p>
        <div class="row" style="gap:8px">
          <label v-for="b in availableBars" :key="b.id" class="tag outline" style="cursor:pointer;padding:6px 10px">
            <input v-model="barScope" type="checkbox" :value="b.tag" style="width:auto;margin-right:5px" />
            {{ b.tag }} · {{ b.measured_length_mm }}mm · {{ b.grade }}级
          </label>
        </div>
        <div v-if="!availableBars.length" class="small muted">当前没有可用原材。</div>
      </div>
    </div>

    <div v-if="genResult?.comparison" class="card" style="margin-bottom:16px;border-color:#c9dcf8">
      <div class="card-head" style="background:#f7faff">
        <h3 class="grow">方案比较结论</h3>
        <span class="tag blue">同一需求 · 两种目标</span>
      </div>
      <div class="card-body">
        <div class="grid g4" style="margin-bottom:12px">
          <div class="kpi">
            <div class="label">少领料方案领出</div>
            <div class="value" style="font-size:18px">{{ fmt(genResult.comparison.min_picked_total_mm) }}<span class="unit">mm</span></div>
          </div>
          <div class="kpi">
            <div class="label">余料方案领出</div>
            <div class="value" style="font-size:18px">{{ fmt(genResult.comparison.remnant_picked_total_mm) }}<span class="unit">mm</span></div>
            <div class="tiny" style="color:var(--accent)">多领 {{ fmt(genResult.comparison.extra_picked_mm) }} mm</div>
          </div>
          <div class="kpi">
            <div class="label">可回用余料增益</div>
            <div class="value" style="font-size:18px;color:#1a7f5a">+{{ fmt(genResult.comparison.remnant_gain_mm) }}<span class="unit">mm</span></div>
          </div>
          <div class="kpi">
            <div class="label">代价</div>
            <div class="tiny" style="margin-top:6px;line-height:1.5">
              少保留整材：<b>{{ genResult.comparison.whole_bars_lost.join('、') || '无' }}</b>
            </div>
          </div>
        </div>
        <ul class="small" style="margin:0;padding-left:18px;color:var(--ink-2);line-height:1.8">
          <li v-for="(line, i) in genResult.comparison.explanation" :key="i">{{ line }}</li>
        </ul>
      </div>
    </div>

    <div v-if="!plans.length" class="card">
      <div class="card-body">
        <div class="empty" style="padding:26px">
          <p style="font-weight:600;color:var(--ink)">尚未排料</p>
          <p class="small" style="margin-top:6px">
            「生成排料方案」会同时产出少领料优先与余料回用优先两套逐根切割方案，并列出多领长度与代价。
          </p>
        </div>
      </div>
    </div>

    <template v-else>
      <div class="plan-compare" style="margin-bottom:8px">
        <PlanCard
          v-for="p in plans"
          :key="p.id"
          :plan="p"
          :selectable="auth.role === 'planner'"
          :selected="selected === p.strategy"
          :highlight="p.strategy === 'min_material'
            ? '代价：余料常常只剩不足 1000mm 的小段，无法回用。'
            : '代价：多领一部分长料，当前剩余完整长料减少。'"
          @select="(pl) => (selected = pl.strategy)"
        />
      </div>

      <div v-if="auth.role === 'planner'" class="card" style="margin-top:16px">
        <div class="card-head">
          <h3 class="grow">批准与领料</h3>
          <span v-if="hasLocked" class="tag amber">已领料锁定</span>
        </div>
        <div class="card-body">
          <div v-if="!chosen" class="small muted">请选择一套方案。</div>
          <template v-else>
            <div class="spread">
              <div>
                <div style="font-weight:600">当前选择：{{ chosen.strategy_label }}</div>
                <div class="small muted" style="margin-top:4px">
                  状态 {{ (PLAN_STATUS[chosen.status] || {}).label }} ·
                  领出 {{ chosen.summary.bar_count }} 根 / {{ fmt(chosen.summary.picked_total_mm) }} mm
                </div>
              </div>
              <div class="row">
                <button
                  v-if="chosen.status === 'draft'"
                  class="btn primary"
                  :disabled="busy === 'approve'"
                  @click="approve(chosen)"
                >批准此方案</button>
                <button
                  v-else-if="chosen.status === 'approved'"
                  class="btn good"
                  :disabled="busy === 'pick'"
                  @click="createTicket(chosen)"
                >生成领料单</button>
                <span v-else class="tag green">方案已批准</span>
              </div>
            </div>
            <div class="alert info small" style="margin-top:12px">
              批准只确认切割顺序；生成领料单后，需领料员扫码并「确认领料」才锁定物理原材。
            </div>
          </template>
        </div>
      </div>

      <div v-if="data.pick_tickets?.length" class="card" style="margin-top:16px">
        <div class="card-head"><h3 class="grow">领料单</h3></div>
        <div class="card-body tight">
          <table>
            <thead><tr><th>单号</th><th>方案</th><th>状态</th><th>原材</th><th></th></tr></thead>
            <tbody>
              <tr v-for="t in data.pick_tickets" :key="t.id">
                <td class="mono">{{ t.code }}</td>
                <td class="small">{{ t.plan_id === plans.find(p => p.strategy === 'min_material')?.id ? '少领料' : '余料回用' }}</td>
                <td><span class="tag" :class="(PICK_STATUS[t.status] || {}).cls">{{ (PICK_STATUS[t.status] || {}).label }}</span></td>
                <td class="small mono">
                  <span v-for="b in t.bars" :key="b.bar_id" class="tag" :class="b.scanned ? 'green' : 'outline'" style="margin-right:4px">
                    {{ b.tag }}{{ b.scanned ? ' ✓' : '' }}
                  </span>
                </td>
                <td style="text-align:right">
                  <router-link v-if="auth.role === 'picker' && t.status === 'pending'" class="btn sm primary" to="/picking">去扫码</router-link>
                  <span v-else-if="t.cancelled_reason" class="tiny muted">{{ t.cancelled_reason }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="card" style="margin-top:16px">
        <div class="card-head">
          <h3 class="grow">实际交付进度（按成品签收）</h3>
          <span v-if="progress?.shortfall" class="tag amber">存在缺件</span>
          <span v-else-if="progress?.total_accepted" class="tag green">已齐套</span>
        </div>
        <div class="card-body">
          <div class="grid g4" style="margin-bottom:12px">
            <div class="kpi"><div class="label">需求件数</div><div class="value" style="font-size:18px">{{ progress.total_required }}</div></div>
            <div class="kpi"><div class="label">已切出</div><div class="value" style="font-size:18px">{{ progress.total_cut }}</div></div>
            <div class="kpi"><div class="label">已签收</div><div class="value" style="font-size:18px;color:#1a7f5a">{{ progress.total_accepted }}</div></div>
            <div class="kpi"><div class="label">缺件</div><div class="value" style="font-size:18px" :style="progress.total_missing ? 'color:#b3261e' : ''">{{ progress.total_missing }}</div></div>
          </div>
          <table>
            <thead><tr><th>定尺</th><th>需求</th><th>已切出</th><th>已签收</th><th>缺件</th></tr></thead>
            <tbody>
              <tr v-for="l in progress.lines" :key="l.line_id">
                <td class="mono">{{ l.length_mm }} mm</td>
                <td>{{ l.required }}</td>
                <td>{{ l.cut_pending_accept + l.accepted }}</td>
                <td style="color:#1a7f5a">{{ l.accepted }}</td>
                <td :style="l.missing ? 'color:#b3261e;font-weight:600' : ''">{{ l.missing }}</td>
              </tr>
            </tbody>
          </table>
          <div v-if="progress.open_rework_tasks.length" class="alert warn small" style="margin-top:12px">
            <div class="t">未关闭的补做 / 异常任务</div>
            <div v-for="t in progress.open_rework_tasks" :key="t.id" class="tiny mono" style="margin-top:3px">
              #{{ t.id }} · {{ t.reason }} · {{ t.length_mm }}mm × {{ t.quantity }} · {{ t.detail }}
            </div>
          </div>
          <div v-if="auth.role === 'planner' && data.cut_jobs?.length" class="row" style="margin-top:12px;justify-content:flex-end">
            <router-link class="btn primary" to="/handover">去项目签收</router-link>
          </div>
        </div>
      </div>

      <div v-if="chosen && data.pieces?.length" class="card" style="margin-top:16px">
        <div class="card-head"><h3 class="grow">成品清单 · {{ chosen.strategy_label }}</h3><span class="tag outline">{{ chosenPieces.length }}</span></div>
        <div class="card-body tight">
          <table>
            <thead><tr><th>成品编号</th><th>定尺</th><th>所属原材</th><th>第几刀</th><th>状态</th><th>签收</th></tr></thead>
            <tbody>
              <tr v-for="p in chosenPieces" :key="p.id">
                <td class="mono small">{{ p.code }}</td>
                <td class="mono">{{ p.length_mm }}</td>
                <td class="small mono">{{ barTagOf(p.bar_id) }}</td>
                <td class="small">{{ p.cut_no }}</td>
                <td><span class="tag" :class="(PIECE_STATUS[p.status] || {}).cls">{{ (PIECE_STATUS[p.status] || {}).label }}</span></td>
                <td class="small">{{ p.signed === true ? '合格' : p.signed === false ? '不合格' : '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>
  </div>
</template>
