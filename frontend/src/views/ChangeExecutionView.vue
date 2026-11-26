<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, fmt, CHANGE_STATUS, CHANGE_ACTION, SITE_STATUS, TAG_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'

const auth = useAuth()
const toast = useToast()
const orders = ref([])
const current = ref(null)
const detail = ref(null)
const loading = ref(true)
const busy = ref('')
const scanCode = ref('')
const tagVerifyCode = ref('')
const tagResult = ref(null)
const offcutInput = ref(null)
const remakeLength = ref(null)

async function load() {
  loading.value = true
  try {
    const res = await api('/change-orders')
    orders.value = res.change_orders.filter((o) => ['approved', 'in_progress'].includes(o.status))
    if (current.value) {
      try { await open(current.value.id) } catch { current.value = null }
    } else if (orders.value.length) {
      await open(orders.value[0].id)
    }
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

async function open(id) {
  current.value = orders.value.find((o) => o.id === id) || { id }
  detail.value = await api(`/change-orders/${id}`)
}

const pendingActions = computed(() =>
  (detail.value?.actions || []).filter((a) => ['pending', 'scanned'].includes(a.status)),
)

function pieceOf(action) {
  // 从 preview 物理事实里找件的现场状态（批准后 preview 仍保留快照）。
  const facts = detail.value?.preview?.physical_facts || []
  for (const f of facts) {
    const hit = f.pieces.find((p) => p.piece_id === action.piece_id)
    if (hit) return hit
  }
  return null
}

async function scan() {
  const code = scanCode.value.trim()
  if (!code) return
  busy.value = 'scan'
  try {
    const res = await api(`/change-orders/${detail.value.id}/scan-verify`, {
      method: 'POST',
      body: { scan_code: code },
    })
    toast.good(res.message)
    scanCode.value = ''
    await open(detail.value.id)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function modify(action) {
  busy.value = 'mod' + action.id
  try {
    const res = await api(`/change-actions/${action.id}/modify`, {
      method: 'POST',
      body: {
        idempotency_key: `MOD-${action.id}-${Date.now()}`,
        measured_offcut_mm: offcutInput.value === '' || offcutInput.value == null ? null : Number(offcutInput.value),
      },
    })
    toast.good(`裁短完成：${res.job.source_mm}→${res.job.result_mm}mm，新标识 ${res.new_tag_code}`)
    offcutInput.value = null
    await open(detail.value.id)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function remake(action) {
  busy.value = 'rk' + action.id
  try {
    const res = await api(`/change-actions/${action.id}/remake`, {
      method: 'POST',
      body: { idempotency_key: `RK-${action.id}-${Date.now()}`, measured_length_mm: Number(remakeLength.value || action.target_length_mm) },
    })
    toast.good(`补做完成，占用原材 ${res.bar_tag}，新标识 ${res.new_tag_code}`)
    remakeLength.value = null
    await open(detail.value.id)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function surplus(action) {
  busy.value = 'sp' + action.id
  try {
    await api(`/change-actions/${action.id}/surplus`, { method: 'POST' })
    toast.good('已转余件，实物保留但退出安装位')
    await open(detail.value.id)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function verifyTag() {
  const code = tagVerifyCode.value.trim()
  if (!code) return
  try {
    tagResult.value = await api('/piece-tags/verify', { method: 'POST', body: { code } })
  } catch (e) {
    tagResult.value = { error: e.message }
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div class="grow">
        <h1>改制执行与交接</h1>
        <p class="lead">
          已搬到现场但未安装的实物先扫码核对回仓（退回补证），再裁短报工；系统保留真实长度、孔位与饰面，
          短件不能变长、钻孔件不能当无孔坯料。每件完成后签发新的 active 件位标识，旧标同步作废。
        </p>
      </div>
      <button class="btn" @click="load">刷新</button>
    </div>

    <div class="grid" style="grid-template-columns:300px 1fr;align-items:start">
      <div class="card">
        <div class="card-head"><h3 class="grow">待执行改制单</h3><span class="tag outline">{{ orders.length }}</span></div>
        <div class="card-body tight">
          <div v-if="loading" class="empty"><span class="spinner" /></div>
          <div v-else-if="!orders.length" class="empty small">没有已批准、待执行的改制单。</div>
          <button
            v-for="o in orders" :key="o.id" class="demo-user"
            style="border-radius:0;border:0;border-bottom:1px solid var(--line-2)"
            :style="detail?.id === o.id ? 'background:#f2f7ff' : ''"
            @click="open(o.id)"
          >
            <div class="grow" style="text-align:left">
              <div class="mono small" style="font-weight:650">{{ o.code }}</div>
              <div class="tiny muted">
                <span class="tag" :class="(CHANGE_STATUS[o.status] || {}).cls">{{ (CHANGE_STATUS[o.status] || {}).label }}</span>
                · {{ o.action_count }} 个动作
              </div>
            </div>
          </button>
        </div>
      </div>

      <div v-if="detail">
        <!-- 退回扫码 -->
        <div class="card">
          <div class="card-head"><h3 class="grow">现场退回核对（扫码）</h3><span class="tag outline">{{ detail.return_proofs.length }} 条补证</span></div>
          <div class="card-body">
            <div class="scan-box" style="margin-bottom:12px">
              <div class="small muted">扫描现场未安装件的旧标识/成品编号；远程不扫码不能改制</div>
              <div class="row" style="justify-content:center;max-width:480px;margin:8px auto 0">
                <input v-model="scanCode" type="text" placeholder="扫描件位标识或成品编号" @keyup.enter="scan()" />
                <button class="btn primary" :disabled="busy === 'scan'" @click="scan()">扫码核对</button>
              </div>
            </div>
            <div v-if="detail.return_proofs.length" class="tiny muted">
              已补证：<span v-for="p in detail.return_proofs" :key="p.code" class="tag green" style="margin:2px">
                {{ p.scan_code }} · {{ fmt(p.measured_length_mm) }}mm
              </span>
            </div>
          </div>
        </div>

        <!-- 动作执行 -->
        <div class="card" style="margin-top:16px">
          <div class="card-head"><h3 class="grow">逐件处置</h3><span class="tag outline">{{ detail.actions.length }}</span></div>
          <div class="card-body tight">
            <table>
              <thead>
                <tr><th>类型</th><th>实物/现场状态</th><th>件位</th><th>长度</th><th>处置</th><th>状态</th></tr>
              </thead>
              <tbody>
                <tr v-for="a in detail.actions" :key="a.id">
                  <td><span class="tag" :class="(CHANGE_ACTION[a.action] || {}).cls">{{ (CHANGE_ACTION[a.action] || {}).label }}</span></td>
                  <td class="small">
                    <div class="mono">#{{ a.piece_id || a.replacement_piece_id || '新件' }}</div>
                    <div v-if="pieceOf(a)" class="tiny muted">
                      {{ (SITE_STATUS[pieceOf(a).site_status] || {}).label }} · {{ pieceOf(a).hole_count }} 孔 · {{ pieceOf(a).finish_status }}
                    </div>
                  </td>
                  <td class="small mono">{{ a.source_position || '—' }} → {{ a.target_position || '余件库' }}</td>
                  <td class="small mono">{{ a.from_length_mm ?? '—' }} → {{ fmt(a.target_length_mm) }}</td>
                  <td>
                    <!-- 改制裁短 -->
                    <template v-if="a.action === 'rework' && a.status !== 'done'">
                      <div class="row tight">
                        <input v-model.number="offcutInput" type="number" :placeholder="`余段(预计${a.expected_offcut_mm})`" style="max-width:130px" />
                        <button class="btn sm primary" :disabled="busy === 'mod' + a.id" @click="modify(a)">裁短报工</button>
                      </div>
                      <div class="tiny muted">锯缝 {{ fmt(a.kerf_mm) }}mm</div>
                    </template>
                    <!-- 补做 -->
                    <template v-else-if="a.action === 'remake' && a.status !== 'done'">
                      <div class="row tight">
                        <input v-model.number="remakeLength" type="number" :placeholder="`实测≥${a.target_length_mm}`" style="max-width:130px" />
                        <button class="btn sm" :disabled="busy === 'rk' + a.id" @click="remake(a)">确认补做</button>
                      </div>
                    </template>
                    <!-- 余件 -->
                    <template v-else-if="a.action === 'surplus' && a.status !== 'done'">
                      <button class="btn sm" :disabled="busy === 'sp' + a.id" @click="surplus(a)">确认转余件</button>
                    </template>
                    <span v-else-if="a.action === 'blocked'" class="tiny" style="color:#b3261e">现场拆装另行处置</span>
                    <span v-else class="tag green">已完成</span>
                  </td>
                  <td>
                    <span class="tag" :class="a.status === 'done' ? 'green' : a.status === 'scanned' ? 'blue' : a.status === 'blocked' ? 'red' : 'amber'">
                      {{ a.status === 'done' ? '已完成' : a.status === 'scanned' ? '已扫码' : a.status === 'blocked' ? '不可处理' : a.status === 'cancelled' ? '已取消' : '待执行' }}
                    </span>
                    <div v-if="a.detail?.new_tag_code" class="tiny mono green" style="margin-top:2px">新标 {{ a.detail.new_tag_code }}</div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- 标识核验 -->
        <div class="card" style="margin-top:16px">
          <div class="card-head"><h3 class="grow">出库标识核验（现场只收 active）</h3></div>
          <div class="card-body">
            <div class="row tight">
              <input v-model="tagVerifyCode" type="text" placeholder="输入件位标识号核验" style="max-width:280px" @keyup.enter="verifyTag()" />
              <button class="btn" @click="verifyTag">核验</button>
            </div>
            <div v-if="tagResult" style="margin-top:10px">
              <div v-if="tagResult.error" class="alert bad small">{{ tagResult.error }}</div>
              <div v-else class="alert good small">
                标识 {{ tagResult.code }} 有效 · 件位 {{ tagResult.position }} · v{{ tagResult.version }} · 成品 {{ tagResult.piece_code }}
              </div>
            </div>
            <table style="margin-top:12px">
              <thead><tr><th>标识号</th><th>件位</th><th>版本</th><th>状态</th><th>作废原因</th></tr></thead>
              <tbody>
                <tr v-for="t in detail.tags" :key="t.id">
                  <td class="mono small">{{ t.code }}</td><td class="mono">{{ t.position }}</td><td>v{{ t.version }}</td>
                  <td><span class="tag" :class="(TAG_STATUS[t.status] || {}).cls">{{ (TAG_STATUS[t.status] || {}).label }}</span></td>
                  <td class="tiny muted">{{ t.void_reason || '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
      <div v-else class="card"><div class="empty">选择左侧改制单。</div></div>
    </div>
  </div>
</template>
