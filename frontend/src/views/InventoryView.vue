<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, fmt, BAR_STATUS, REMNANT_STATUS } from '../lib/api'
import { useToast } from '../stores'

const toast = useToast()
const inv = ref(null)
const rems = ref(null)
const loading = ref(true)
const filter = ref('all')
const q = ref('')
const openBar = ref(null)

async function load() {
  loading.value = true
  try {
    const [i, r] = await Promise.all([api('/inventory/bars'), api('/inventory/remnants')])
    inv.value = i
    rems.value = r
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

const bars = computed(() => {
  let list = inv.value?.bars || []
  if (filter.value !== 'all') list = list.filter((b) => b.status === filter.value)
  if (q.value.trim()) {
    const s = q.value.trim().toLowerCase()
    list = list.filter((b) => b.tag.toLowerCase().includes(s) || String(b.id) === s)
  }
  return list
})

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div class="grow">
        <h1>物理库存</h1>
        <p class="lead">
          每根原材是一个物理编号，拥有独立材质、等级、实测长度、缺陷禁切区与状态。
          状态变化如实反映实际：在库 → 已锁定 → 加工中 → 已耗用。预计余料不计入这里。
        </p>
      </div>
      <button class="btn" @click="load">刷新</button>
    </div>

    <div v-if="loading" class="empty"><span class="spinner" /></div>
    <div v-else-if="inv">
      <div class="grid g4" style="margin-bottom:16px">
        <div class="kpi">
          <div class="label">在库整材</div>
          <div class="value" style="color:#1a7f5a">{{ inv.summary.available_bars }}<span class="unit">根</span></div>
          <div class="tiny muted">{{ fmt(inv.summary.available_total_mm) }} mm</div>
        </div>
        <div class="kpi">
          <div class="label">已锁定 / 加工中</div>
          <div class="value" style="font-size:20px">{{ inv.summary.reserved_bars }} / {{ inv.summary.in_process_bars }}</div>
        </div>
        <div class="kpi">
          <div class="label">可回用余料库存</div>
          <div class="value" style="color:#1a7f5a">{{ rems.summary.reusable_stock }}<span class="unit">段</span></div>
          <div class="tiny muted">{{ fmt(rems.summary.reusable_total_mm) }} mm（已验收）</div>
        </div>
        <div class="kpi">
          <div class="label">预计余料（不计库存）</div>
          <div class="value" style="color:var(--ink-3)">{{ rems.summary.planned_only }}<span class="unit">段</span></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h3 class="grow">原材台账</h3>
          <div class="row tight">
            <input v-model="q" type="text" placeholder="按物理编号搜索" style="width:180px" />
            <button v-for="f in [
              { k: 'all', l: '全部' }, { k: 'available', l: '在库' },
              { k: 'reserved', l: '已锁定' }, { k: 'in_process', l: '加工中' }, { k: 'consumed', l: '已耗用' },
            ]" :key="f.k" class="btn sm" :class="filter === f.k ? 'primary' : 'ghost'" @click="filter = f.k">{{ f.l }}</button>
          </div>
        </div>
        <div class="card-body tight">
          <div v-if="!bars.length" class="empty small">没有匹配的原材。</div>
          <table v-else>
            <thead>
              <tr><th>物理编号</th><th>材质/等级</th><th>标称</th><th>实测</th><th>禁切区</th><th>状态</th><th>来源</th><th></th></tr>
            </thead>
            <tbody>
              <tr v-for="b in bars" :key="b.id">
                <td>
                  <div class="mono" style="font-weight:600">{{ b.tag }}</div>
                  <div class="tiny muted">{{ b.location }}</div>
                </td>
                <td class="small">{{ b.material }} <span class="tag outline tiny">{{ b.grade }}</span></td>
                <td class="mono small">{{ fmt(b.nominal_length_mm) }}</td>
                <td class="mono small" :style="b.measured_length_mm !== b.nominal_length_mm ? 'color:#a45b00' : ''">{{ fmt(b.measured_length_mm) }}</td>
                <td class="tiny">
                  <span v-if="b.defect_zones?.length" style="color:var(--bad)">
                    {{ b.defect_zones.map(z => `${z.start_mm}-${z.end_mm}`).join(', ') }}
                  </span>
                  <span v-else class="muted">—</span>
                </td>
                <td><span class="tag" :class="(BAR_STATUS[b.status] || {}).cls">{{ (BAR_STATUS[b.status] || {}).label }}</span></td>
                <td class="tiny muted">{{ b.note || '—' }}</td>
                <td style="text-align:right"><button class="btn sm ghost" @click="openBar = openBar === b.id ? null : b.id">明细</button></td>
              </tr>
              <tr v-if="openBar">
                <td colspan="8" style="background:#fafbfd">
                  <div v-if="!bars.find(x => x.id === openBar)" />
                  <template v-else>
                    <div v-for="b in [bars.find(x => x.id === openBar)]" :key="b.id">
                      <div class="row" style="gap:20px;align-items:flex-start">
                        <div style="min-width:220px">
                          <div class="small" style="font-weight:650">{{ b.tag }} 加工历史</div>
                          <div v-if="!b.cut_jobs.length" class="tiny muted">尚无锯切作业</div>
                          <div v-for="j in b.cut_jobs" :key="j.id" class="tiny mono" style="margin-top:4px">
                            {{ j.code }} · {{ j.status }} · 成品 {{ j.cut_length_mm }} + 锯缝 {{ j.kerf_total_mm }} + 损耗 {{ j.scrap_total_mm }} + 余料 {{ j.offcut_mm ?? 0 }} = {{ j.source_length_mm }}
                          </div>
                        </div>
                        <div style="min-width:220px">
                          <div class="small" style="font-weight:650">余料</div>
                          <div v-if="!b.remnants.length" class="tiny muted">无余料记录</div>
                          <div v-for="r in b.remnants" :key="r.id" class="tiny mono" style="margin-top:4px">
                            {{ r.code }} · {{ (REMNANT_STATUS[r.status] || {}).label }} · 预计 {{ r.planned_length_mm ?? '—' }} / 实测 {{ r.measured_length_mm ?? '—' }}
                          </div>
                        </div>
                      </div>
                    </div>
                  </template>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="card" style="margin-top:16px">
        <div class="card-head">
          <h3 class="grow">余料台账</h3>
          <span class="tag amber">预计 {{ rems.summary.planned_only }}</span>
          <span class="tag green">可回用 {{ rems.summary.reusable_stock }}</span>
        </div>
        <div class="card-body tight">
          <table>
            <thead><tr><th>编号</th><th>来源原材</th><th>预计</th><th>实测</th><th>状态</th><th>是否库存</th></tr></thead>
            <tbody>
              <tr v-for="r in rems.remnants" :key="r.id">
                <td class="mono small">{{ r.code }}</td>
                <td class="mono small">{{ r.origin_bar_tag }}</td>
                <td class="mono small">{{ r.planned_length_mm ?? '—' }}</td>
                <td class="mono small">{{ r.measured_length_mm ?? '—' }}</td>
                <td><span class="tag" :class="(REMNANT_STATUS[r.status] || {}).cls">{{ (REMNANT_STATUS[r.status] || {}).label }}</span></td>
                <td>
                  <span class="tag" :class="r.is_inventory ? 'green' : 'gray'">{{ r.is_inventory ? '计入' : '不计入' }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>
