<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, fmt, CHANGE_STATUS, CHANGE_ACTION, TAG_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'
import ActionTable from '../components/ChangeActionTable.vue'

const route = useRoute()
const auth = useAuth()
const toast = useToast()
const order = ref(null)
const preview = ref(null)
const check = ref(null)
const loading = ref(true)
const busy = ref('')
const showWithdraw = ref(false)
const withdrawNote = ref('客户暂缓变更')
const selectedStrategy = ref('keep')

const id = computed(() => Number(route.params.id))
const keep = computed(() => preview.value?.strategies?.keep || null)
const rematch = computed(() => preview.value?.strategies?.rematch || null)
const isDraft = computed(() => order.value?.status === 'draft')

async function load() {
  loading.value = true
  try {
    order.value = await api(`/change-orders/${id.value}`)
    const p = order.value.preview
    preview.value = p && p.strategies ? p : null
    if (order.value.status !== 'draft') {
      check.value = await api(`/change-orders/${id.value}/delivery-check`)
    }
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

async function genPreview() {
  busy.value = 'preview'
  try {
    preview.value = await api(`/change-orders/${id.value}/preview`, { method: 'POST' })
    order.value.preview = preview.value
    toast.good('已生成两种处置策略预览')
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function approve() {
  busy.value = 'approve'
  try {
    const res = await api(`/change-orders/${id.value}/approve`, {
      method: 'POST',
      body: { strategy: selectedStrategy.value },
    })
    order.value = res
    check.value = await api(`/change-orders/${id.value}/delivery-check`)
    toast.good(`已按「${selectedStrategy.value === 'keep' ? '保留归属' : '重新匹配'}」批准改制单`)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function withdraw() {
  busy.value = 'withdraw'
  try {
    const res = await api(`/change-orders/${id.value}/withdraw`, {
      method: 'POST',
      body: { note: withdrawNote.value },
    })
    toast.push(res.message, 'info', 7000)
    showWithdraw.value = false
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

function listRows(strategy, key) {
  return strategy?.lists?.[key] || []
}

function pieceName(a) {
  return a.piece ? a.piece.code : '—'
}

onMounted(load)
</script>

<template>
  <div v-if="loading" class="empty"><span class="spinner" /> 加载中…</div>
  <div v-else-if="!order" class="empty">改制单不存在</div>
  <div v-else>
    <div class="page-head">
      <div class="grow">
        <div class="row tight">
          <router-link to="/change-orders" class="btn sm ghost">← 返回</router-link>
          <h1>{{ order.code }}</h1>
          <span class="tag" :class="(CHANGE_STATUS[order.status] || {}).cls">{{ (CHANGE_STATUS[order.status] || {}).label }}</span>
        </div>
        <p class="lead">
          {{ order.title }} · 客户函 {{ order.customer_reference || '—' }} ·
          互换件位：<b>{{ order.swap_allowed ? '允许' : '不允许' }}</b> ·
          客户确认：<b :style="order.customer_confirmed ? 'color:#1a7f5a' : 'color:#b3261e'">{{ order.customer_confirmed ? '已确认' : '未确认' }}</b>
        </p>
      </div>
      <div class="row">
        <button class="btn" @click="load">刷新</button>
        <button v-if="auth.role === 'planner' && ['approved', 'in_progress'].includes(order.status)"
                class="btn danger" @click="showWithdraw = true">撤回修改单</button>
      </div>
    </div>

    <!-- 变更行 -->
    <div class="card">
      <div class="card-head"><h3 class="grow">变更申请（逐行客户确认）</h3><span class="tag outline">{{ order.lines.length }} 行</span></div>
      <div class="card-body tight">
        <table>
          <thead><tr><th>旧安装位</th><th>旧尺寸</th><th>新尺寸</th><th>生效范围</th><th>客户确认</th><th>备注</th></tr></thead>
          <tbody>
            <tr v-for="l in order.lines" :key="l.id">
              <td class="mono">{{ l.old_position }}</td>
              <td class="mono">{{ fmt(l.old_length_mm) }} mm</td>
              <td class="mono" :style="l.new_length_mm < l.old_length_mm ? 'color:#1a7f5a' : 'color:#a45b00'">
                {{ fmt(l.new_length_mm) }} mm
                <span class="tiny muted">{{ l.new_length_mm < l.old_length_mm ? '变短' : '变长→须补做' }}</span>
              </td>
              <td class="small">{{ l.scope === 'all' ? '全部（含已安装位）' : '仅未安装件' }}</td>
              <td><span class="tag" :class="l.customer_confirmed ? 'green' : 'red'">{{ l.customer_confirmed ? '已确认' : '未确认' }}</span></td>
              <td class="tiny muted">{{ l.note || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 预览与批准 -->
    <template v-if="isDraft">
      <div class="card" style="margin-top:16px">
        <div class="card-head">
          <h3 class="grow">批准前预览 · 四类清单（不覆盖订单）</h3>
          <button class="btn primary" :disabled="busy === 'preview'" @click="genPreview">
            <span v-if="busy === 'preview'" class="spinner" />{{ preview ? '重新生成预览' : '生成处置预览' }}
          </button>
        </div>
        <div class="card-body">
          <div v-if="!preview" class="empty small">生成预览后可比较「保留归属」与「重新匹配」两种策略。</div>
          <div v-else class="alert info small" style="margin-bottom:12px">
            锯缝固定 5mm：可登记余段 = 裁短量 − 5mm，被裁去的长度不会全部当成可用余料；
            余段仍须量测验收（≥1000mm）才能成为库存。
          </div>

          <div v-if="preview" class="plan-compare">
            <!-- 保留归属 -->
            <div class="card" :class="selectedStrategy === 'keep' ? 'sel' : ''" style="border:1px solid var(--line-2)">
              <div class="card-head">
                <h3 class="grow">保留归属（keep）</h3>
                <span class="tag" :class="keep?.feasible ? 'green' : 'red'">{{ keep?.feasible ? '可行' : '缺料不可行' }}</span>
              </div>
              <div class="card-body tight">
                <p class="small muted">减少归属变更与现场重贴标；不够长的位置补开原材并留下余件。</p>
                <div class="grid g4" style="margin-bottom:10px">
                  <div class="kpi"><div class="label">可改制</div><div class="value" style="font-size:18px">{{ keep.summary.rework_count }}</div></div>
                  <div class="kpi"><div class="label">需补做</div><div class="value" style="font-size:18px;color:#a45b00">{{ keep.summary.remake_count }}</div></div>
                  <div class="kpi"><div class="label">转余件</div><div class="value" style="font-size:18px">{{ keep.summary.surplus_count }}</div></div>
                  <div class="kpi"><div class="label">不可处理</div><div class="value" style="font-size:18px;color:#b3261e">{{ keep.summary.blocked_count }}</div></div>
                </div>
                <div class="tiny muted" style="margin-bottom:8px">
                  锯场合计 {{ fmt(keep.summary.total_kerf_mm) }}mm · 新占原材：
                  <b>{{ keep.summary.new_raw_bars.map(b => b.tag).join('、') || '无' }}</b>
                  <span v-if="keep.summary.missing_stock_positions.length" style="color:#b3261e">
                    · 缺料件位 {{ keep.summary.missing_stock_positions.join('、') }}
                  </span>
                </div>
                <ActionTable :rows="keep.actions" />
                <label class="row tight" style="margin-top:10px;cursor:pointer">
                  <input type="radio" value="keep" v-model="selectedStrategy" style="width:auto" /> 采用保留归属策略
                </label>
              </div>
            </div>

            <!-- 重新匹配 -->
            <div class="card" :class="selectedStrategy === 'rematch' ? 'sel' : ''" style="border:1px solid var(--line-2)">
              <div class="card-head">
                <h3 class="grow">重新匹配（rematch）</h3>
                <span v-if="!rematch" class="tag gray">客户未允许互换</span>
                <span v-else class="tag" :class="rematch.feasible ? 'green' : 'red'">{{ rematch.feasible ? '可行' : '受限不可行' }}</span>
              </div>
              <div class="card-body tight">
                <p class="small muted">节约原材，但要撤销旧标、重新交接，并核验每件与新位置的尺寸及加工限制。</p>
                <div v-if="!rematch" class="empty small">该改制单未获得客户互换许可，不能重匹配。</div>
                <template v-else>
                  <div class="grid g4" style="margin-bottom:10px">
                    <div class="kpi"><div class="label">可改制</div><div class="value" style="font-size:18px">{{ rematch.summary.rework_count }}</div></div>
                    <div class="kpi"><div class="label">需补做</div><div class="value" style="font-size:18px;color:#a45b00">{{ rematch.summary.remake_count }}</div></div>
                    <div class="kpi"><div class="label">转余件</div><div class="value" style="font-size:18px">{{ rematch.summary.surplus_count }}</div></div>
                    <div class="kpi"><div class="label">不可处理</div><div class="value" style="font-size:18px;color:#b3261e">{{ rematch.summary.blocked_count }}</div></div>
                  </div>
                  <div class="tiny muted" style="margin-bottom:8px">
                    重发标识 {{ rematch.summary.relabel_count }} 件 · 新占原材：
                    <b>{{ rematch.summary.new_raw_bars.map(b => b.tag).join('、') || '无' }}</b>
                  </div>
                  <ActionTable :rows="rematch.actions" />
                  <label class="row tight" style="margin-top:10px;cursor:pointer">
                    <input type="radio" value="rematch" v-model="selectedStrategy" :disabled="!rematch.feasible" style="width:auto" />
                    采用重新匹配策略
                  </label>
                </template>
              </div>
            </div>
          </div>

          <div class="row" style="justify-content:flex-end;margin-top:14px">
            <button class="btn primary" :disabled="busy === 'approve' || !order.customer_confirmed" @click="approve">
              <span v-if="busy === 'approve'" class="spinner" />
              批准改制单（{{ selectedStrategy === 'keep' ? '保留归属' : '重新匹配' }}）
            </button>
          </div>
          <div v-if="!order.customer_confirmed" class="alert bad small" style="margin-top:8px">客户尚未确认，不能批准。</div>
        </div>
      </div>
    </template>

    <!-- 批准后：动作执行 + 交付核验 -->
    <template v-else>
      <div class="card" style="margin-top:16px">
        <div class="card-head"><h3 class="grow">逐件处置动作</h3><span class="tag outline">{{ order.actions.length }}</span></div>
        <div class="card-body tight">
          <table>
            <thead>
              <tr><th>类型</th><th>实物</th><th>源件位→目标件位</th><th>长度变化</th><th>锯缝/余段</th><th>限制说明</th><th>状态</th></tr>
            </thead>
            <tbody>
              <tr v-for="a in order.actions" :key="a.id">
                <td><span class="tag" :class="(CHANGE_ACTION[a.action] || {}).cls">{{ (CHANGE_ACTION[a.action] || {}).label }}</span></td>
                <td class="mono small">{{ a.piece_id ? '#' + a.piece_id : '补做新件' }}</td>
                <td class="small mono">{{ a.source_position || '—' }} → {{ a.target_position || '余件库' }}</td>
                <td class="small mono">{{ a.from_length_mm ?? '—' }} → {{ fmt(a.target_length_mm) }}</td>
                <td class="tiny mono">{{ fmt(a.kerf_mm) }} / {{ fmt(a.expected_offcut_mm) }}mm</td>
                <td class="tiny muted" style="max-width:260px">{{ a.constraint_note }}</td>
                <td><span class="tag" :class="a.status === 'done' ? 'green' : a.status === 'blocked' ? 'red' : 'amber'">
                  {{ a.status === 'done' ? '已完成' : a.status === 'scanned' ? '已扫码待改制' : a.status === 'blocked' ? '不可处理' : a.status === 'cancelled' ? '已取消' : '待执行' }}
                </span></td>
              </tr>
            </tbody>
          </table>
          <div class="alert info small" style="margin-top:10px">
            现场未安装件须先到「改制执行与交接」扫码核对回仓，再由锯切员裁短报工；不能远程当作已回仓。
            <router-link to="/change-execution" class="btn sm primary" style="margin-left:8px">去执行</router-link>
          </div>
        </div>
      </div>

      <div v-if="check" class="card" style="margin-top:16px">
        <div class="card-head">
          <h3 class="grow">交付核验（安装位缺件 / 真实长度 / 有效标识 / 原材占用）</h3>
          <span class="tag" :class="check.missing_positions.length ? 'red' : 'green'">
            {{ check.missing_positions.length ? '缺件 ' + check.missing_positions.join('、') : '件位齐全' }}
          </span>
        </div>
        <div class="card-body tight">
          <table>
            <thead><tr><th>件位</th><th>新尺寸</th><th>实物真实长度</th><th>长度相符</th><th>孔位</th><th>饰面</th><th>当前有效标识</th><th>处置</th></tr></thead>
            <tbody>
              <tr v-for="r in check.positions" :key="r.position">
                <td class="mono">{{ r.position }}</td>
                <td class="mono">{{ fmt(r.new_length_mm) }}</td>
                <td class="mono">{{ r.actual_length_mm == null ? '—' : fmt(r.actual_length_mm) }}</td>
                <td><span class="tag" :class="r.length_matches ? 'green' : 'red'">{{ r.length_matches ? '相符' : '不符' }}</span></td>
                <td class="tiny">{{ (r.holes || []).length }} 孔</td>
                <td class="tiny">{{ r.finish_status || '—' }}</td>
                <td class="small mono">
                  <span v-if="r.active_tag_code" class="tag green">{{ r.active_tag_code }}</span>
                  <span v-else class="tag red">无有效标识</span>
                </td>
                <td class="tiny">{{ r.action }} · {{ r.action_status }}</td>
              </tr>
            </tbody>
          </table>
          <div class="tiny muted" style="margin-top:8px">
            补做占用原材：{{ check.occupied_raw_bars.map(b => '#' + b.bar_id + '→' + b.position).join('、') || '无' }}
          </div>
        </div>
      </div>

      <div class="grid" style="grid-template-columns:1fr 1fr;margin-top:16px;gap:16px">
        <div class="card">
          <div class="card-head"><h3 class="grow">件位标识（现场只收 active）</h3></div>
          <div class="card-body tight">
            <table>
              <thead><tr><th>标识号</th><th>件位</th><th>版本</th><th>状态</th></tr></thead>
              <tbody>
                <tr v-for="t in order.tags" :key="t.id">
                  <td class="mono small">{{ t.code }}</td><td class="mono">{{ t.position }}</td><td>v{{ t.version }}</td>
                  <td><span class="tag" :class="(TAG_STATUS[t.status] || {}).cls">{{ (TAG_STATUS[t.status] || {}).label }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h3 class="grow">退回补证（扫码核对）</h3><span class="tag outline">{{ order.return_proofs.length }}</span></div>
          <div class="card-body tight">
            <div v-if="!order.return_proofs.length" class="empty small">暂无现场退回记录。</div>
            <table v-else>
              <thead><tr><th>补证号</th><th>扫码</th><th>实测长度</th><th>孔位确认</th><th>饰面</th></tr></thead>
              <tbody>
                <tr v-for="p in order.return_proofs" :key="p.code">
                  <td class="mono small">{{ p.code }}</td><td class="small mono">{{ p.scan_code }}</td>
                  <td class="mono">{{ fmt(p.measured_length_mm) }}</td>
                  <td><span class="tag" :class="p.holes_confirmed ? 'blue' : 'gray'">{{ p.holes_confirmed ? '有孔已核' : '无孔' }}</span></td>
                  <td class="tiny">{{ p.finish_status }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </template>

    <!-- 撤回弹窗 -->
    <div v-if="showWithdraw" class="modal-back" @click.self="showWithdraw = false">
      <div class="modal">
        <div class="card-head"><h3 class="grow">撤回改制单</h3></div>
        <div class="modal-body stack">
          <div class="alert warn small">
            未动刀撤回会恢复旧标识并释放补做占料；已开切再撤回时，已减少的长度不可恢复，将生成后续处置任务。
          </div>
          <div class="field"><label>说明</label><textarea v-model="withdrawNote" /></div>
        </div>
        <div class="modal-foot">
          <button class="btn" @click="showWithdraw = false">暂不撤回</button>
          <button class="btn danger" :disabled="busy === 'withdraw'" @click="withdraw">确认撤回</button>
        </div>
      </div>
    </div>
  </div>
</template>
