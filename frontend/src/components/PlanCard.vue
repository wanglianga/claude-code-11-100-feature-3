<script setup>
import { computed } from 'vue'
import BarViz from './BarViz.vue'
import { PLAN_STATUS, fmt } from '../lib/api'

const props = defineProps({
  plan: { type: Object, required: true },
  highlight: { type: String, default: '' },
  selectable: Boolean,
  selected: Boolean,
})
defineEmits(['select'])

const sum = computed(() => props.plan.summary || {})
const isRemnant = computed(() => props.plan.strategy === 'remnant_focus')
const status = computed(() => PLAN_STATUS[props.plan.status] || { label: props.plan.status, cls: 'gray' })
const c = computed(() => props.plan.tradeoff?.comparison || {})
const offcutBarCount = computed(
  () => (sum.value.bars || []).filter((b) => (b.leftovers || []).some((l) => l.leftover_mm > 0)).length,
)
</script>

<template>
  <div class="card" :style="selected ? 'border-color:#1f5fbf;box-shadow:0 0 0 3px rgba(31,95,191,0.12)' : ''">
    <div class="card-head">
      <div class="grow">
        <div class="row tight">
          <h3>{{ plan.strategy_label }}</h3>
          <span class="tag" :class="status.cls">{{ status.label }}</span>
          <span class="tag outline">方案 #{{ plan.id }}</span>
          <span v-if="isRemnant" class="tag green">余料可回用</span>
        </div>
        <p class="small muted" style="margin-top:4px">{{ plan.objective_note }}</p>
      </div>
      <button v-if="selectable" class="btn sm" :class="selected ? 'primary' : ''" @click="$emit('select', plan)">
        {{ selected ? '已选择' : '选择此方案' }}
      </button>
    </div>
    <div class="card-body">
      <div class="grid g4" style="margin-bottom:14px">
        <div>
          <div class="kpi label">领出原材</div>
          <div class="value" style="font-size:19px">{{ fmt(sum.picked_total_mm) }}<span class="unit">mm</span></div>
          <div class="tiny muted">{{ sum.bar_count }} 根 · {{ fmt(sum.piece_count) }} 件成品</div>
        </div>
        <div>
          <div class="kpi label">锯缝损耗</div>
          <div class="value" style="font-size:19px">{{ fmt(sum.kerf_total_mm) }}<span class="unit">mm</span></div>
          <div class="tiny muted">5mm × {{ sum.piece_count }} 刀</div>
        </div>
        <div>
          <div class="kpi label">预计余料（非库存）</div>
          <div class="value" style="font-size:19px">{{ fmt(sum.planned_remnant_total_mm) }}<span class="unit">mm</span></div>
          <div class="tiny muted">{{ offcutBarCount }} 段，需实际切出量测</div>
        </div>
        <div>
          <div class="kpi label">达到回用门槛</div>
          <div class="value" style="font-size:19px" :style="sum.reusable_remnant_total_mm ? 'color:#1a7f5a' : 'color:#a45b00'">
            {{ fmt(sum.reusable_remnant_total_mm) }}<span class="unit">mm</span>
          </div>
          <div class="tiny muted">{{ sum.reusable_remnant_count }} 段 ≥1000mm</div>
        </div>
      </div>

      <div v-if="highlight" class="alert info small" style="margin-bottom:12px">
        <span class="t">方案对照</span>{{ highlight }}
      </div>

      <div class="stack">
        <div v-for="b in plan.bars" :key="b.plan_bar_id">
          <div class="spread" style="margin-bottom:6px">
            <div class="row tight">
              <span class="tag blue">#{{ b.seq }}</span>
              <b class="mono">{{ b.tag }}</b>
              <span class="tag outline">{{ b.grade }} 级</span>
              <span class="tiny muted">{{ b.material }} · {{ fmt(b.length_mm) }}mm</span>
            </div>
            <div class="tiny muted">
              成品 {{ fmt(b.conservation.pieces) }} + 锯缝 {{ fmt(b.conservation.kerf) }}
              <template v-if="b.conservation.defect"> + 禁切 {{ fmt(b.conservation.defect) }}</template>
              + 余料 {{ fmt(b.conservation.leftover) }} = {{ fmt(b.conservation.source) }} mm
            </div>
          </div>
          <BarViz :segments="b.segments" :length="b.length_mm" compact />
          <details style="margin-top:6px">
            <summary class="small muted" style="cursor:pointer">逐刀切割顺序</summary>
            <div class="seg-list" style="margin-top:6px">
              <div v-for="(s, i) in b.segments" :key="i" class="ln">
                <span class="k">
                  {{ s.type === 'cut' ? `第${s.cut_no}刀` : s.type === 'offcut' ? '余料' : s.type === 'defect' ? '禁切' : '区间' }}
                </span>
                <span class="mono" style="width:120px">{{ s.start_mm }}–{{ s.end_mm }}</span>
                <span class="mono" style="width:80px">{{ s.type === 'offcut' ? s.length_mm : s.type === 'defect' ? s.end_mm - s.start_mm : s.length_mm }} mm</span>
                <span class="small muted grow">
                  <template v-if="s.type === 'cut'">成品 {{ s.length_mm }}mm + 锯缝 {{ s.kerf_mm }}mm</template>
                  <template v-else-if="s.type === 'offcut'">
                    {{ s.eligible_if_measured ? '长度达 1000mm 门槛，切出量测后可入可回用库' : '不足 1000mm，按损耗处理，不可回用' }}
                  </template>
                  <template v-else-if="s.type === 'defect'">{{ s.reason || '缺陷区' }}，整段切除，禁切</template>
                </span>
              </div>
            </div>
          </details>
        </div>
      </div>

      <div v-if="plan.summary.untouched_bars?.length" class="alert warn small" style="margin-top:14px">
        <span class="t">未领整材仍如实保留（{{ plan.summary.untouched_bars.length }} 根）</span>
        <span class="mono small">{{ plan.summary.untouched_bars.map(b => `${b.tag}(${b.length_mm})`).join('、') }}</span>
      </div>
    </div>
  </div>
</template>
