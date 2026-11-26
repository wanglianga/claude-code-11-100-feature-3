<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, fmt } from '../lib/api'
import { useAuth, useToast } from '../stores'

const auth = useAuth()
const toast = useToast()
const router = useRouter()
const reqs = ref([])
const bars = ref([])
const loading = ref(true)
const err = ref('')
const creating = ref(false)
const showForm = ref(false)
const meta = ref(null)

const form = reactive({
  project: '示范项目-A栋',
  code: '',
  material: 'Q235方钢',
  needed_by: '2026-12-15',
  lines: [
    { length_mm: 2500, quantity: 2, grade: 'A', substitutable_grades: [] },
    { length_mm: 1500, quantity: 2, grade: 'A', substitutable_grades: [] },
  ],
})

async function load() {
  loading.value = true
  err.value = ''
  try {
    const [r, inv, m] = await Promise.all([
      api('/requirements'),
      api('/inventory/bars'),
      api('/meta'),
    ])
    reqs.value = r.requirements
    bars.value = inv.bars
    meta.value = m
  } catch (e) {
    err.value = e.message
  } finally {
    loading.value = false
  }
}

async function create() {
  creating.value = true
  try {
    const payload = {
      ...form,
      code: form.code.trim() || null,
      lines: form.lines
        .filter((l) => l.length_mm > 0 && l.quantity > 0)
        .map((l) => ({ length_mm: Number(l.length_mm), quantity: Number(l.quantity), grade: l.grade })),
    }
    if (!payload.lines.length) throw new Error('至少需要一行有效定尺')
    const res = await api('/requirements', { method: 'POST', body: payload })
    toast.good(`需求 ${res.code} 已创建`)
    showForm.value = false
    router.push(`/requirements/${res.id}`)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    creating.value = false
  }
}

function addLine() {
  form.lines.push({ length_mm: 1000, quantity: 1, grade: 'A', substitutable_grades: [] })
}
function removeLine(i) {
  form.lines.splice(i, 1)
}

function useExample() {
  form.project = '例题复现'
  form.code = ''
  form.lines = [
    { length_mm: 2500, quantity: 2, grade: 'A', substitutable_grades: [] },
    { length_mm: 1500, quantity: 2, grade: 'A', substitutable_grades: [] },
  ]
  toast.push('已填入题目例题：2500×2 + 1500×2，等级 A')
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div class="grow">
        <h1>需求与排料</h1>
        <p class="lead">
          录入交付项目的定尺需求，系统按物理原材逐根排料，给出「少领料优先」与「余料回用优先」两种可比较方案。
          排料不代表占用库存——只有领料确认才锁定物理原材。
        </p>
      </div>
      <button v-if="auth.role === 'planner'" class="btn primary" @click="showForm = !showForm">
        {{ showForm ? '收起' : '＋ 新建需求' }}
      </button>
    </div>

    <div v-if="err" class="alert bad">{{ err }}</div>

    <div v-if="showForm" class="card" style="margin-bottom:16px">
      <div class="card-head">
        <h3 class="grow">新建定尺需求</h3>
        <button class="btn sm ghost" @click="useExample">填入题目例题</button>
      </div>
      <div class="card-body stack">
        <div class="grid g3">
          <div class="field">
            <label>交付项目</label>
            <input v-model="form.project" type="text" />
          </div>
          <div class="field">
            <label>需求编号（留空自动生成）</label>
            <input v-model="form.code" type="text" placeholder="REQ-..." />
          </div>
          <div class="field">
            <label>材质</label>
            <select v-model="form.material">
              <option>Q235方钢</option>
              <option>6061铝管</option>
            </select>
          </div>
          <div class="field">
            <label>交付日期</label>
            <input v-model="form.needed_by" type="text" placeholder="2026-12-15" />
          </div>
        </div>

        <div>
          <div class="spread" style="margin-bottom:8px">
            <label style="font-size:12.5px;color:var(--ink-2);font-weight:600">定尺明细</label>
            <button class="btn sm" @click="addLine">＋ 增加一行</button>
          </div>
          <table>
            <thead>
              <tr><th style="width:34%">定尺长度 (mm)</th><th style="width:24%">件数</th><th style="width:24%">等级</th><th></th></tr>
            </thead>
            <tbody>
              <tr v-for="(l, i) in form.lines" :key="i">
                <td><input v-model.number="l.length_mm" type="number" min="1" step="1" /></td>
                <td><input v-model.number="l.quantity" type="number" min="1" step="1" /></td>
                <td>
                  <select v-model="l.grade">
                    <option value="A">A</option><option value="B">B</option><option value="C">C</option>
                  </select>
                </td>
                <td style="text-align:right">
                  <button class="btn sm ghost" @click="removeLine(i)" :disabled="form.lines.length <= 1">删除</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="alert info small">
          注意：需求总长只是粗筛条件。系统会逐根按实测长度、等级、禁切区排料，相同总长不等于可互换。
        </div>
        <div class="row" style="justify-content:flex-end">
          <button class="btn" @click="showForm = false">取消</button>
          <button class="btn primary" :disabled="creating" @click="create">
            <span v-if="creating" class="spinner" />创建需求
          </button>
        </div>
      </div>
    </div>

    <div class="grid g4" style="margin-bottom:16px" v-if="!loading">
      <div class="kpi">
        <div class="label">可用整材</div>
        <div class="value">{{ bars.filter(b => b.status === 'available').length }}<span class="unit">根</span></div>
        <div class="tiny muted">{{ fmt(bars.filter(b => b.status === 'available').reduce((a, b) => a + b.measured_length_mm, 0)) }} mm</div>
      </div>
      <div class="kpi">
        <div class="label">需求数</div>
        <div class="value">{{ reqs.length }}<span class="unit">项</span></div>
      </div>
      <div class="kpi">
        <div class="label">缺件需求</div>
        <div class="value" :style="reqs.filter(r => r.progress?.shortfall).length ? 'color:#a45b00' : ''">
          {{ reqs.filter(r => r.progress?.shortfall).length }}<span class="unit">项</span>
        </div>
      </div>
      <div class="kpi">
        <div class="label">系统规则</div>
        <div class="value" style="font-size:15px;margin-top:7px">锯缝 5mm · 余料门槛 1000mm</div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3 class="grow">需求列表</h3><span class="tag outline">{{ reqs.length }} 项</span></div>
      <div class="card-body tight">
        <div v-if="loading" class="empty"><span class="spinner" /> 加载中…</div>
        <div v-else-if="!reqs.length" class="empty">还没有需求，点击右上角「新建需求」开始。</div>
        <table v-else>
          <thead>
            <tr>
              <th style="width:150px">需求编号</th>
              <th>项目 / 明细</th>
              <th style="width:190px">方案状态</th>
              <th style="width:190px">实际交付进度</th>
              <th style="width:110px"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in reqs" :key="r.id">
              <td class="mono">{{ r.code }}</td>
              <td>
                <div style="font-weight:600">{{ r.project }}</div>
                <div class="tiny muted">
                  {{ r.material }} ·
                  <span v-for="(l, i) in r.lines" :key="l.id">
                    {{ l.length_mm }}×{{ l.quantity }}<span v-if="i < r.lines.length - 1"> + </span>
                  </span>
                </div>
              </td>
              <td>
                <div class="row tight" v-if="r.plans.length">
                  <span v-for="p in r.plans" :key="p.id" class="tag" :class="p.strategy === 'min_material' ? 'blue' : 'green'">
                    {{ p.strategy_label }} · {{ p.status === 'draft' ? '草稿' : p.status === 'approved' ? '已批准' : p.status === 'locked' ? '已锁定' : p.status }}
                  </span>
                </div>
                <span v-else class="tag gray">未排料</span>
              </td>
              <td>
                <div class="tiny">
                  <span :style="r.progress.total_accepted === r.progress.total_required ? 'color:#1a7f5a;font-weight:600' : ''">
                    签收 {{ r.progress.total_accepted }}/{{ r.progress.total_required }}
                  </span>
                  <span class="muted"> · 已切 {{ r.progress.total_cut }}</span>
                  <span v-if="r.progress.total_missing" style="color:#a45b00"> · 缺 {{ r.progress.total_missing }}</span>
                </div>
              </td>
              <td style="text-align:right">
                <router-link class="btn sm" :to="`/requirements/${r.id}`">打开</router-link>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
