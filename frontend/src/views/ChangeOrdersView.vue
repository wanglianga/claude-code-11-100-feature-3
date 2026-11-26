<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, fmt, CHANGE_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'

const auth = useAuth()
const toast = useToast()
const router = useRouter()
const orders = ref([])
const reqs = ref([])
const loading = ref(true)
const showForm = ref(false)
const busy = ref('')

const form = reactive({
  requirement_id: null,
  title: '设计尺寸变更',
  reason: '',
  swap_allowed: true,
  customer_confirmed: true,
  customer_reference: '',
  lines: [{ old_position: 'X', old_length_mm: 3100, new_length_mm: 2500, scope: 'uninstalled_only', customer_confirmed: true, note: '' }],
})

async function load() {
  loading.value = true
  try {
    const [o, r] = await Promise.all([api('/change-orders'), api('/requirements')])
    orders.value = o.change_orders
    reqs.value = r.requirements
    if (!form.requirement_id && reqs.value.length) form.requirement_id = reqs.value[0].id
  } catch (e) {
    toast.bad(e.message)
  } finally {
    loading.value = false
  }
}

function addLine() {
  form.lines.push({ old_position: '', old_length_mm: 1000, new_length_mm: 900, scope: 'uninstalled_only', customer_confirmed: true, note: '' })
}
function removeLine(i) { form.lines.splice(i, 1) }

async function create() {
  busy.value = 'create'
  try {
    const payload = {
      requirement_id: Number(form.requirement_id),
      title: form.title,
      reason: form.reason,
      swap_allowed: form.swap_allowed,
      customer_confirmed: form.customer_confirmed,
      customer_reference: form.customer_reference,
      lines: form.lines
        .filter((l) => l.old_position && l.old_length_mm > 0 && l.new_length_mm > 0)
        .map((l) => ({
          old_position: l.old_position,
          old_length_mm: Number(l.old_length_mm),
          new_length_mm: Number(l.new_length_mm),
          scope: l.scope,
          customer_confirmed: l.customer_confirmed,
          note: l.note || '',
        })),
    }
    if (!payload.lines.length) throw new Error('至少需要一行有效变更（旧安装位/旧尺寸/新尺寸）')
    const res = await api('/change-orders', { method: 'POST', body: payload })
    toast.good(`改制单 ${res.code} 已创建，请生成预览并在批准前核对四类清单`)
    showForm.value = false
    router.push(`/change-orders/${res.id}`)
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
        <h1>设计改制单</h1>
        <p class="lead">
          设计尺寸变动后先提交正式改制单：逐行登记旧安装位、旧尺寸、新尺寸、生效范围与客户确认。
          批准前可看到「可改制 / 需补做 / 转余件 / 已安装不可处理」四类清单，而不是一键覆盖订单。
        </p>
      </div>
      <button v-if="auth.role === 'planner'" class="btn primary" @click="showForm = !showForm">
        {{ showForm ? '收起' : '＋ 新建改制单' }}
      </button>
    </div>

    <div v-if="showForm" class="card" style="margin-bottom:16px">
      <div class="card-head"><h3 class="grow">新建设计改制单</h3></div>
      <div class="card-body stack">
        <div class="grid g3">
          <div class="field">
            <label>关联需求</label>
            <select v-model="form.requirement_id">
              <option v-for="r in reqs" :key="r.id" :value="r.id">{{ r.code }} · {{ r.project }}</option>
            </select>
          </div>
          <div class="field"><label>变更标题</label><input v-model="form.title" type="text" /></div>
          <div class="field"><label>客户确认函编号</label><input v-model="form.customer_reference" type="text" placeholder="客户函-..." /></div>
        </div>
        <div class="field"><label>变更原因</label><textarea v-model="form.reason" placeholder="现场复尺/设计调整..." /></div>

        <div>
          <div class="spread" style="margin-bottom:8px">
            <label style="font-size:12.5px;color:var(--ink-2);font-weight:600">变更行（旧安装位 / 旧尺寸 / 新尺寸 / 生效范围）</label>
            <button class="btn sm" @click="addLine">＋ 增加一行</button>
          </div>
          <table>
            <thead>
              <tr><th>旧安装位</th><th>旧尺寸(mm)</th><th>新尺寸(mm)</th><th>生效范围</th><th>客户确认</th><th></th></tr>
            </thead>
            <tbody>
              <tr v-for="(l, i) in form.lines" :key="i">
                <td><input v-model="l.old_position" type="text" style="max-width:110px" /></td>
                <td><input v-model.number="l.old_length_mm" type="number" /></td>
                <td><input v-model.number="l.new_length_mm" type="number" /></td>
                <td>
                  <select v-model="l.scope" style="width:auto">
                    <option value="uninstalled_only">仅未安装件</option>
                    <option value="all">全部（含已安装位）</option>
                  </select>
                </td>
                <td><input v-model="l.customer_confirmed" type="checkbox" style="width:auto" /></td>
                <td style="text-align:right">
                  <button class="btn sm ghost" @click="removeLine(i)" :disabled="form.lines.length <= 1">删除</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="grid g3">
          <label class="row tight small" style="cursor:pointer">
            <input v-model="form.swap_allowed" type="checkbox" style="width:auto" />
            客户允许未安装成品互换安装位（可采用重匹配策略）
          </label>
          <label class="row tight small" style="cursor:pointer">
            <input v-model="form.customer_confirmed" type="checkbox" style="width:auto" />
            客户已整体确认（未确认不能批准）
          </label>
        </div>

        <div class="alert info small">
          实物长度、孔位与饰面状态始终保留：已钻孔的件不能当无孔坯料，短件不能靠改字段变长；
          每次裁短扣 5mm 锯缝，被裁长度不全部计入可用余料。
        </div>
        <div class="row" style="justify-content:flex-end">
          <button class="btn" @click="showForm = false">取消</button>
          <button class="btn primary" :disabled="busy === 'create'" @click="create">
            <span v-if="busy === 'create'" class="spinner" />创建改制单
          </button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3 class="grow">改制单列表</h3><span class="tag outline">{{ orders.length }}</span></div>
      <div class="card-body tight">
        <div v-if="loading" class="empty"><span class="spinner" /> 加载中…</div>
        <div v-else-if="!orders.length" class="empty">还没有改制单。</div>
        <table v-else>
          <thead>
            <tr><th>单号</th><th>标题</th><th>客户允许互换</th><th>客户确认</th><th>处置策略</th><th>状态</th><th></th></tr>
          </thead>
          <tbody>
            <tr v-for="o in orders" :key="o.id">
              <td class="mono">{{ o.code }}</td>
              <td class="small">{{ o.title }}</td>
              <td><span class="tag" :class="o.swap_allowed ? 'green' : 'gray'">{{ o.swap_allowed ? '允许' : '不允许' }}</span></td>
              <td><span class="tag" :class="o.customer_confirmed ? 'green' : 'red'">{{ o.customer_confirmed ? '已确认' : '未确认' }}</span></td>
              <td class="small mono">{{ o.chosen_strategy === 'keep' ? '保留归属' : o.chosen_strategy === 'rematch' ? '重新匹配' : '—' }}</td>
              <td><span class="tag" :class="(CHANGE_STATUS[o.status] || {}).cls">{{ (CHANGE_STATUS[o.status] || {}).label }}</span></td>
              <td style="text-align:right"><router-link class="btn sm" :to="`/change-orders/${o.id}`">打开</router-link></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
