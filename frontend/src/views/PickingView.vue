<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, fmt, PICK_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'

const auth = useAuth()
const toast = useToast()
const tickets = ref([])
const current = ref(null)
const loading = ref(true)
const busy = ref('')
const scanCode = ref('')
const scanError = ref('')
const scanLog = ref([])
const showCancel = ref(false)
const cancelReason = ref('客户变更，订单取消')

const pending = computed(() => (current.value?.bars || []).filter((b) => !b.scanned))
const scanned = computed(() => (current.value?.bars || []).filter((b) => b.scanned))

async function load() {
  loading.value = true
  try {
    const res = await api('/pick-tickets')
    tickets.value = res.tickets
    if (current.value) {
      try {
        current.value = await api(`/pick-tickets/${current.value.id}`)
      } catch {
        current.value = null
      }
    } else {
      const open = tickets.value.find((t) => t.status === 'pending')
      if (open) current.value = await api(`/pick-tickets/${open.id}`)
    }
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

async function open(t) {
  scanError.value = ''
  scanLog.value = []
  current.value = await api(`/pick-tickets/${t.id}`)
}

async function scan(codeFromButton) {
  const code = (codeFromButton || scanCode.value).trim()
  if (!code) return
  scanError.value = ''
  busy.value = 'scan'
  try {
    const res = await api(`/pick-tickets/${current.value.id}/scan`, {
      method: 'POST',
      body: { scan_code: code },
    })
    scanLog.value.unshift({ code, ok: true, msg: '扫码匹配成功' })
    scanCode.value = ''
    current.value = await api(`/pick-tickets/${current.value.id}`)
  } catch (e) {
    scanError.value = e.message
    scanLog.value.unshift({ code, ok: false, msg: e.message })
  } finally {
    busy.value = ''
  }
}

async function confirm() {
  busy.value = 'confirm'
  try {
    const res = await api(`/pick-tickets/${current.value.id}/confirm`, { method: 'POST' })
    toast.good(`已锁定 ${res.locked_bars.length} 根物理原材：${res.locked_bars.map((b) => b.tag).join('、')}`)
    await load()
    current.value = await api(`/pick-tickets/${current.value.id}`)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = ''
  }
}

async function cancel() {
  busy.value = 'cancel'
  try {
    const res = await api(`/pick-tickets/${current.value.id}/cancel`, {
      method: 'POST',
      body: { reason: cancelReason.value },
    })
    toast.push(
      `取消完成：返库 ${res.returned_whole.length} 根，保留加工中 ${res.kept_in_process.length} 根`,
      'info',
      7000,
    )
    showCancel.value = false
    await load()
    current.value = await api(`/pick-tickets/${current.value.id}`)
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
        <h1>领料扫码</h1>
        <p class="lead">
          扫码时只核对物理编号是否属于本单。全部扫完后点「确认领料」才会锁定原材；
          在确认之前，别人仍可领同一根。
        </p>
      </div>
      <button class="btn" @click="load">刷新</button>
    </div>

    <div class="grid" style="grid-template-columns: 330px 1fr; align-items:start">
      <div class="card">
        <div class="card-head"><h3 class="grow">领料单</h3><span class="tag outline">{{ tickets.length }}</span></div>
        <div class="card-body tight">
          <div v-if="loading" class="empty"><span class="spinner" /></div>
          <div v-else-if="!tickets.length" class="empty small">暂无领料单。项目负责人批准方案后可生成。</div>
          <button
            v-for="t in tickets"
            :key="t.id"
            class="demo-user"
            style="border-radius:0;border:0;border-bottom:1px solid var(--line-2)"
            :style="current?.id === t.id ? 'background:#f2f7ff' : ''"
            @click="open(t)"
          >
            <div class="grow" style="text-align:left">
              <div class="row tight">
                <span class="mono small" style="font-weight:650">{{ t.code }}</span>
                <span class="tag" :class="(PICK_STATUS[t.status] || {}).cls">{{ (PICK_STATUS[t.status] || {}).label }}</span>
              </div>
              <div class="tiny muted" style="margin-top:2px">
                {{ t.project }} · {{ t.plan_strategy === 'min_material' ? '少领料' : '余料回用' }} ·
                {{ t.bars.length }} 根 / {{ fmt(t.bars.reduce((a, b) => a + b.length_mm, 0)) }}mm
              </div>
            </div>
          </button>
        </div>
      </div>

      <div v-if="current">
        <div class="card">
          <div class="card-head">
            <div class="grow">
              <div class="row tight">
                <h3>{{ current.code }}</h3>
                <span class="tag" :class="(PICK_STATUS[current.status] || {}).cls">{{ (PICK_STATUS[current.status] || {}).label }}</span>
              </div>
              <p class="small muted" style="margin-top:3px">{{ current.requirement?.project }} · {{ current.requirement?.code }}</p>
            </div>
            <button v-if="current.status === 'confirmed'" class="btn sm danger" @click="showCancel = true">退单 / 取消领料</button>
          </div>
          <div class="card-body">
            <div v-if="current.status === 'pending'" class="scan-box" style="margin-bottom:14px">
              <div class="small muted">待扫原材 {{ pending.length }} 根 / 已扫 {{ scanned.length }} 根</div>
              <div class="code">{{ pending[0]?.tag || '全部已扫' }}</div>
              <div class="row" style="justify-content:center;max-width:420px;margin:0 auto">
                <input v-model="scanCode" type="text" placeholder="扫描或输入原材物理编号" @keyup.enter="scan()" />
                <button class="btn primary" :disabled="busy === 'scan'" @click="scan()">扫码</button>
              </div>
              <div style="margin-top:10px">
                <button
                  v-for="b in pending"
                  :key="b.bar_id"
                  class="btn sm ghost"
                  style="margin:2px"
                  @click="scan(b.tag)"
                >模拟扫 {{ b.tag }}</button>
              </div>
            </div>

            <div v-if="scanError" class="alert bad small" style="margin-bottom:12px">{{ scanError }}</div>

            <div v-for="b in current.bars" :key="b.bar_id" class="scan-row" :class="b.scanned ? 'done' : ''">
              <span class="tag" :class="b.scanned ? 'green' : 'outline'">{{ b.scanned ? '已扫' : '待扫' }}</span>
              <div class="grow">
                <div class="row tight">
                  <b class="mono">{{ b.tag }}</b>
                  <span class="tag outline tiny">{{ b.grade }} 级</span>
                  <span class="tiny muted">{{ fmt(b.length_mm) }} mm</span>
                </div>
              </div>
              <span class="small muted">{{ b.status === 'available' ? '在库整材' : b.status === 'reserved' ? '已锁定' : b.status }}</span>
            </div>

            <div v-if="current.status === 'pending'" class="row" style="margin-top:16px;justify-content:flex-end">
              <button
                class="btn primary"
                :disabled="pending.length > 0 || busy === 'confirm'"
                @click="confirm"
              >
                <span v-if="busy === 'confirm'" class="spinner" />
                确认领料并锁定原材{{ pending.length ? `（还差 ${pending.length} 根）` : '' }}
              </button>
            </div>

            <div v-else-if="current.status === 'confirmed'" class="alert good small" style="margin-top:14px">
              <div class="t">物理原材已锁定</div>
              未开切前退单可整根返库；一旦开切，原材不能恢复成未加工整材，只能按实际切出的成品、余料与损耗登记。
            </div>
            <div v-else-if="current.status === 'cancelled'" class="alert warn small" style="margin-top:14px">
              <div class="t">领料单已取消</div>未开切整材已返库；已开切原材保留在加工中。
            </div>

            <div v-if="scanLog.length" class="small muted" style="margin-top:12px">
              <div v-for="(l, i) in scanLog" :key="i" class="mono tiny" :style="l.ok ? '' : 'color:#b3261e'">
                {{ l.code }} · {{ l.msg }}
              </div>
            </div>
          </div>
        </div>
      </div>
      <div v-else class="card"><div class="empty">选择左侧领料单开始扫码。</div></div>
    </div>

    <div v-if="showCancel" class="modal-back" @click.self="showCancel = false">
      <div class="modal">
        <div class="card-head"><h3 class="grow">取消领料 / 退单</h3></div>
        <div class="modal-body stack">
          <div class="alert warn small">
            已开切的原材不会返库成整材；未开切的整材会退回可用库存，并生成补做/异常任务。
          </div>
          <div class="field">
            <label>原因</label>
            <textarea v-model="cancelReason" />
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn" @click="showCancel = false">暂不取消</button>
          <button class="btn danger" :disabled="busy === 'cancel'" @click="cancel">确认取消</button>
        </div>
      </div>
    </div>
  </div>
</template>
