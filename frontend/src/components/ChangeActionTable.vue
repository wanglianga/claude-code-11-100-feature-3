<script setup>
defineProps({ rows: { type: Array, default: () => [] } })
</script>

<template>
  <table>
    <thead>
      <tr>
        <th>类型</th><th>实物</th><th>件位</th><th>长度</th><th>裁短/锯缝/余段</th><th>限制说明</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="(a, i) in rows" :key="(a.piece && a.piece.piece_id) || (a.target_position + '-' + a.action) || i">
        <td class="small">{{ a.action }}</td>
        <td class="mono small">{{ a.piece ? a.piece.code : '补做新件' }}</td>
        <td class="small mono">{{ a.source_position || '—' }}→{{ a.target_position || '余件' }}</td>
        <td class="small mono">{{ a.from_length_mm ?? '—' }}→{{ a.target_length_mm }}</td>
        <td class="tiny mono">{{ a.trim_mm || 0 }} / {{ a.kerf_mm || 0 }} / {{ a.offcut_mm || 0 }}</td>
        <td class="tiny muted" style="max-width:230px">{{ a.constraint_note }}</td>
      </tr>
    </tbody>
  </table>
</template>
