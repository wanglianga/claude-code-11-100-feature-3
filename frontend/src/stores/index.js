import { defineStore } from 'pinia'
import { api, clearSession, getToken, getUser, setSession } from '../lib/api'

export const useAuth = defineStore('auth', {
  state: () => ({
    token: getToken(),
    user: getUser(),
    loading: false,
  }),
  getters: {
    isAuthed: (s) => Boolean(s.token && s.user),
    role: (s) => s.user?.role || '',
  },
  actions: {
    async login(username, password) {
      this.loading = true
      try {
        const res = await api('/auth/login', { method: 'POST', body: { username, password }, token: '' })
        this.token = res.token
        this.user = res.user
        setSession(res.token, res.user)
        return res.user
      } finally {
        this.loading = false
      }
    },
    logout() {
      this.token = ''
      this.user = null
      clearSession()
    },
  },
})

export const useToast = defineStore('toast', {
  state: () => ({ items: [] }),
  actions: {
    push(message, kind = 'info', ttl = 4200) {
      const id = Math.random().toString(36).slice(2)
      this.items.push({ id, message, kind })
      setTimeout(() => this.dismiss(id), ttl)
    },
    good(m) { this.push(m, 'good') },
    bad(m) { this.push(m, 'bad', 6500) },
    dismiss(id) {
      this.items = this.items.filter((i) => i.id !== id)
    },
  },
})
