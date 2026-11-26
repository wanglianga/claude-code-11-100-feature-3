<script setup>
import { computed } from 'vue'

const props = defineProps({
  segments: { type: Array, default: () => [] },
  length: { type: Number, required: true },
  compact: { type: Boolean, default: false },
})

// Build a contiguous, physically ordered strip: cuts, their kerf, defect scrap, offcut.
const blocks = computed(() => {
  if (!props.segments.length) return []
  const cuts = props.segments
    .filter((s) => s.type === 'cut')
    .sort((a, b) => a.start_mm - b.start_mm)
  const defects = props.segments.filter((s) => s.type === 'defect')
  const offcuts = props.segments.filter((s) => s.type === 'offcut')
  const out = []
  const push = (b) => {
    if (b.width > 0) out.push(b)
  }
  const merged = [
    ...cuts.map((c) => ({ ...c, kind: 'piece', width: c.length_mm })),
    ...offcuts.map((o) => ({
      ...o,
      kind: 'offcut',
      width: o.length_mm,
      reusable: o.eligible_if_measured,
    })),
    ...defects.map((d) => ({ ...d, kind: 'defect', width: d.end_mm - d.start_mm })),
  ].sort((a, b) => a.start_mm - b.start_mm)

  let cursor = 0
  for (const item of merged) {
    if (item.start_mm > cursor) push({ kind: 'gap', width: item.start_mm - cursor, start_mm: cursor })
    push(item)
    cursor = Math.max(cursor, item.end_mm ?? item.start_mm + item.width)
  }
  if (cursor < props.length) push({ kind: 'gap', width: props.length - cursor, start_mm: cursor })
  return out
})

const total = computed(() => props.length || 1)
const pct = (w) => `${(w / total.value) * 100}%`
const title = (b) => {
  if (b.kind === 'piece') return `第${b.cut_no}刀 成品 ${b.length_mm}mm（${b.start_mm}–${b.end_mm}）`
  if (b.kind === 'offcut') return `余料 ${b.width}mm（${b.start_mm}–${b.end_mm}）${b.reusable ? ' 达回用门槛' : ' 低于门槛'}`
  if (b.kind === 'defect') return `禁切区 ${b.start_mm}–${b.end_mm} ${b.reason || ''}`
  return ''
}
</script>

<template>
  <div class="bar-viz">
    <div class="bar-track" :style="{ height: compact ? '30px' : '40px' }">
      <div
        v-for="(b, i) in blocks"
        :key="i"
        class="seg"
        :class="[b.kind, b.reusable ? 'reusable' : '']"
        :style="{ width: pct(b.width), minWidth: b.width > 0 ? '2px' : '0' }"
        :title="title(b)"
      >
        <span v-if="b.width / total > 0.07">
          {{ b.kind === 'piece' ? `${b.length_mm}` : b.kind === 'offcut' ? `余${b.width}` : b.kind === 'defect' ? '禁切' : '' }}
        </span>
      </div>
    </div>
    <div class="bar-axis">
      <span>0</span>
      <span class="muted">总长 {{ length }} mm</span>
      <span>{{ length }}</span>
    </div>
  </div>
</template>
