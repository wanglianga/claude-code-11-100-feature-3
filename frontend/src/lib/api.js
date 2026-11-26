const TOKEN_KEY = 'cutplan.token'
const USER_KEY = 'cutplan.user'

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function getUser() {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  } catch {
    return null
  }
}

export function setSession(token, user) {
  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(USER_KEY, JSON.stringify(user))
}

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}

export class ApiError extends Error {
  constructor(message, status, detail) {
    super(message)
    this.status = status
    this.code = detail?.code || 'error'
    this.detail = detail
  }
}

export async function api(path, { method = 'GET', body, token } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  const t = token ?? getToken()
  if (t) headers.Authorization = `Bearer ${t}`
  const res = await fetch(`/api${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await res.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = { detail: text }
  }
  if (!res.ok) {
    const d = data?.detail
    const msg =
      typeof d === 'string'
        ? d
        : d?.message || d?.detail?.detail || d?.detail || `请求失败 (${res.status})`
    if (res.status === 401) clearSession()
    throw new ApiError(typeof msg === 'string' ? msg : JSON.stringify(msg), res.status, typeof d === 'object' ? d : null)
  }
  return data
}

export const ROLE_LABELS = {
  planner: '项目负责人',
  picker: '领料员',
  cutter: '锯切员',
  inspector: '余料验收员',
}

export const ROLE_HOME = {
  planner: '/requirements',
  picker: '/picking',
  cutter: '/cutting',
  inspector: '/remnants',
}

export const BAR_STATUS = {
  available: { label: '在库整材', cls: 'green' },
  reserved: { label: '已锁定（领料）', cls: 'blue' },
  in_process: { label: '加工中', cls: 'amber' },
  consumed: { label: '已耗用', cls: 'gray' },
  scrapped: { label: '报废', cls: 'red' },
}

export const REMNANT_STATUS = {
  planned: { label: '预计余料（非库存）', cls: 'gray' },
  cut: { label: '已切出·待验收', cls: 'amber' },
  accepted: { label: '可回用库存', cls: 'green' },
  rejected: { label: '低于门槛·不可回用', cls: 'red' },
  scrapped: { label: '已报废', cls: 'gray' },
}

export const PIECE_STATUS = {
  planned: { label: '计划中', cls: 'gray' },
  cut: { label: '已切出·待签收', cls: 'amber' },
  accepted: { label: '已签收', cls: 'green' },
  rejected: { label: '不合格', cls: 'red' },
  surplus: { label: '转余件', cls: 'gray' },
  scrapped: { label: '报废', cls: 'gray' },
}

export const PLAN_STATUS = {
  draft: { label: '草稿', cls: 'gray' },
  approved: { label: '已批准', cls: 'blue' },
  locked: { label: '已领料锁定', cls: 'amber' },
  completed: { label: '已完成', cls: 'green' },
  cancelled: { label: '已取消', cls: 'red' },
}

export const PICK_STATUS = {
  pending: { label: '待扫码确认', cls: 'amber' },
  confirmed: { label: '已锁定原材', cls: 'blue' },
  cancelled: { label: '已取消', cls: 'gray' },
}

export const CHANGE_STATUS = {
  draft: { label: '待批准', cls: 'amber' },
  approved: { label: '已批准·待执行', cls: 'blue' },
  in_progress: { label: '改制执行中', cls: 'blue' },
  completed: { label: '已完成', cls: 'green' },
  withdrawn: { label: '已撤回', cls: 'gray' },
}

export const CHANGE_ACTION = {
  rework: { label: '可改制', cls: 'blue' },
  remake: { label: '需补做', cls: 'amber' },
  surplus: { label: '转余件', cls: 'gray' },
  blocked: { label: '已安装·不可处理', cls: 'red' },
}

export const SITE_STATUS = {
  warehouse: { label: '在仓/加工区', cls: 'green' },
  on_site_uninstalled: { label: '现场未安装', cls: 'amber' },
  installed: { label: '已安装', cls: 'blue' },
  returned: { label: '已扫码回仓', cls: 'green' },
}

export const TAG_STATUS = {
  active: { label: '当前有效', cls: 'green' },
  void: { label: '已作废', cls: 'red' },
}

export const fmt = (n) => (n === null || n === undefined ? '—' : new Intl.NumberFormat('zh-CN').format(n))
export const mm = (n) => (n === null || n === undefined ? '—' : `${fmt(n)} mm`)
