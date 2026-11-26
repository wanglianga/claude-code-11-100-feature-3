<script setup>
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuth } from '../stores'
import { ROLE_HOME } from '../lib/api'

const auth = useAuth()
const route = useRoute()
const router = useRouter()
const form = reactive({ username: '', password: '' })
const error = ref('')

const demo = [
  { u: 'planner', p: 'planner123', name: '项目负责人·李工', role: '需求录入 / 排料比较 / 项目签收' },
  { u: 'picker', p: 'picker123', name: '领料员·王师傅', role: '扫码领料 / 锁定物理原材' },
  { u: 'picker2', p: 'picker123', name: '领料员·赵师傅', role: '第二领料员（并发演示）' },
  { u: 'cutter', p: 'cutter123', name: '锯切员·陈师傅', role: '开切 / 分刀报工 / 余料登记' },
  { u: 'inspector', p: 'inspector123', name: '余料验收员·周工', role: '余料实测 / 可回用判定' },
]

async function submit() {
  error.value = ''
  try {
    const user = await auth.login(form.username.trim(), form.password)
    const next = route.query.next
    router.push(typeof next === 'string' && next.startsWith('/') ? next : ROLE_HOME[user.role] || '/requirements')
  } catch (e) {
    error.value = e.message
  }
}

function fill(d) {
  form.username = d.u
  form.password = d.p
}
</script>

<template>
  <div class="login-wrap">
    <div class="login-aside">
      <div>
        <div class="eyebrow">RECLAIMED MATERIAL · CUT-TO-LENGTH PLATFORM</div>
        <h1>回收建材 → 项目定尺构件<br />每一毫米都要有归属</h1>
        <p>
          原材按物理编号保存材质、等级、实测长度与缺陷禁切区。排料逐根列出切割顺序，
          每刀扣 5mm 锯缝；成品、余料、损耗与领出的原材长度必须守恒。
          余料只有实际切出、量测合格且 ≥1000mm 才取得独立可回用编号。
        </p>
        <div class="facts">
          <div class="fact"><i>1</i><span><b>领料确认才锁定物理原材</b>；开切后取消订单不能返库成未加工整材。</span></div>
          <div class="fact"><i>2</i><span><b>相同总长不等于可互换</b>；禁止只按需求总长 ÷ 原材总长估算。</span></div>
          <div class="fact"><i>3</i><span><b>预计余料不是库存</b>；排料图上的余料在实测验收前不可售。</span></div>
        </div>
      </div>
      <div class="tiny" style="color:#67728a">演示数据与账号均为虚构 · 仅用于加工流程验证</div>
    </div>

    <div class="login-panel">
      <div class="login-form">
        <h2>登录加工平台</h2>
        <p class="small muted" style="margin:6px 0 20px">按岗位进入对应工作台，操作权限由角色决定。</p>
        <form class="stack" @submit.prevent="submit">
          <div class="field">
            <label>账号</label>
            <input v-model="form.username" type="text" autocomplete="username" placeholder="如 planner" required />
          </div>
          <div class="field">
            <label>密码</label>
            <input v-model="form.password" type="password" autocomplete="current-password" placeholder="••••••" required />
          </div>
          <div v-if="error" class="alert bad small">{{ error }}</div>
          <button class="btn primary block" type="submit" :disabled="auth.loading">
            <span v-if="auth.loading" class="spinner" />{{ auth.loading ? '登录中…' : '登录' }}
          </button>
        </form>

        <div class="divider" style="margin:20px 0 14px" />
        <div class="small" style="font-weight:650">演示账号（点击填入）</div>
        <div class="demo-users">
          <button v-for="d in demo" :key="d.u" class="demo-user" type="button" @click="fill(d)">
            <div class="grow">
              <div class="nm">{{ d.name }}</div>
              <div class="rl">{{ d.role }}</div>
            </div>
            <span class="tag outline mono tiny">{{ d.u }}</span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
