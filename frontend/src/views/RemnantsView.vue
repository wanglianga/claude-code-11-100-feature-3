<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, fmt, REMNANT_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'

const auth = useAuth()
const toast = useToast()
const data = ref(null)
const loading = ref(true)
const busy = ref('')
const form = ref({ id: null, measured: null, note: '' })
const filter = ref('awaiting')

const rems = computed(() => data.value?.remnants || [])
const shown = computed(() => {
  if (filter.value === 'all') return rems.value
  if (filter.value === 'awaiting') return rems.value.filter((r) => r.status === 'cut')
  if (filter.value === 'reusable') return rems.value.filter((r) => r.status === 'accepted')
  if (filter.value === 'rejected') return rems.value.filter((r) => r.status === 'rejected')
  return rems.value.filter((r) => r.status === 'planned')
})

async function load() {
  loading.value = true
  try {
    data.value = await api('/inventory/remnants')
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

function openForm(r) {
  form.value = {
    id: r.id,
    measured: r.measured_length_mm ?? r.planned_length_mm ?? null,
    note: '',
  }
}

async function accept() {
  busy.value = 'accept'
  try {
    const res = await api(`/remnants/${form.value.id}/accept`, {
      method: 'POST',
      body: { measured_length_mm: Number(form.value.measured), note: form.value.note },
    })
    if (res.accepted) {
      toast.good(res.message)
    } else {
      toast.push(res.message, 'info', 8000)
    }
    form.value = { id: null, measured: null, note: '' }
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

const target = computed(() => form.value.id ? rems.value.find((r) => r.id === form.value.id) : null)

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div class="grow">
        <h1>余料验收</h1>
        <p class="lead">
          排料图上的预计余料不是库存。只有实际切出、量测合格且长度 ≥1000mm 的余料，才取得独立可回用编号；
          低于门槛的短段按损耗登记，不得计入可售库存。
        </p>
      </div>
      <button class="btn" @click="load">刷新</button>
    </div>

    <div v-if="loading" class="empty"><span class="spinner" /></div>
    <div v-else-if="data">
      <div class="grid g4" style="margin-bottom:16px">
        <div class="kpi">
          <div class="label">预计余料（非库存）</div>
          <div class="value">{{ data.summary.planned_only }}<span class="unit">段</span></div>
        </div>
        <div class="kpi">
          <div class="label">待验收</div>
          <div class="value" style="color:#a45b00">{{ data.summary.awaiting_inspection }}<span class="unit">段</span></div>
        </div>
        <div class="kpi">
          <div class="label">可回用库存</div>
          <div class="value" style="color:#1a7f5a">{{ data.summary.reusable_stock }}<span class="unit">段</span></div>
          <div class="tiny muted">{{ fmt(data.summary.reusable_total_mm) }} mm</div>
        </div>
        <div class="kpi">
          <div class="label">低于门槛不可回用</div>
          <div class="value" style="color:#b3261e">{{ data.summary.rejected_below_threshold }}<span class="unit">段</span></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h3 class="grow">余料台账</h3>
          <div class="row tight">
            <button v-for="f in [
              { k: 'awaiting', l: '待验收' }, { k: 'planned', l: '预计' },
              { k: 'reusable', l: '可回用' }, { k: 'rejected', l: '不可回用' }, { k: 'all', l: '全部' },
            ]" :key="f.k" class="btn sm" :class="filter === f.k ? 'primary' : 'ghost'" @click="filter = f.k">{{ f.l }}</button>
          </div>
        </div>
        <div class="card-body tight">
          <div v-if="!shown.length" class="empty small">没有符合条件的余料记录。</div>
          <table v-else>
            <thead>
              <tr><th>余料编号</th><th>来源原材</th><th>预计</th><th>实测</th><th>状态</th><th>入库编号</th><th></th></tr>
            </thead>
            <tbody>
              <tr v-for="r in shown" :key="r.id">
                <td class="mono small">{{ r.code }}</td>
                <td class="mono small">{{ r.origin_bar_tag }}</td>
                <td class="mono small" :class="r.planned_length_mm ? '' : 'muted'">{{ r.planned_length_mm ? r.planned_length_mm + ' mm' : '—' }}</td>
                <td class="mono small">{{ r.measured_length_mm ? r.measured_length_mm + ' mm' : '—' }}</td>
                <td><span class="tag" :class="(REMNANT_STATUS[r.status] || {}).cls">{{ (REMNANT_STATUS[r.status] || {}).label }}</span></td>
                <td class="tiny mono">{{ r.accepted_stock_bar_id ? '原材 #' + r.accepted_stock_bar_id : '—' }}</td>
                <td style="text-align:right">
                  <button
                    v-if="r.status === 'cut' && auth.role === 'inspector'"
                    class="btn sm primary"
                    @click="openForm(r)"
                  >量测验收</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="form.id" class="modal-back" @click.self="form.id = null">
        <div class="modal">
          <div class="card-head"><h3 class="grow">余料量测验收 · {{ target?.code }}</h3></div>
          <div class="modal-body stack">
            <div class="spread small">
              <span class="muted">来源原材</span><span class="mono">{{ target?.origin_bar_tag }}</span>
            </div>
            <div class="spread small">
              <span class="muted">排料预计余料</span><span class="mono">{{ target?.planned_length_mm ?? '—' }} mm</span>
            </div>
            <div class="field">
              <label>实测长度 (mm)</label>
              <input v-model.number="form.measured" type="number" min="0" />
              <span class="hint" :style="Number(form.measured) >= 1000 ? 'color:var(--good)' : 'color:var(--bad)'">
                {{ Number(form.measured) >= 1000 ? '≥1000mm：验收后将生成独立可回用原材编号' : '<1000mm：不取得回用编号，按损耗登记' }}
              </span>
            </div>
            <div class="field">
              <label>备注</label>
              <input v-model="form.note" type="text" placeholder="如：实测偏短 170mm" />
            </div>
          </div>
          <div class="modal-foot">
            <button class="btn" @click="form.id = null">取消</button>
            <button class="btn primary" :disabled="busy === 'accept'" @click="accept">
              <span v-if="busy === 'accept'" class="spinner" />提交验收
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
