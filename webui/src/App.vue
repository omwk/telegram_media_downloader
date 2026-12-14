<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { api } from './api'
import AdminLogin from './components/AdminLogin.vue'
import Dashboard from './components/Dashboard.vue'
import TelegramLogin from './components/TelegramLogin.vue'
import ConfigPanel from './components/ConfigPanel.vue'
import Tasks from './components/Tasks.vue'
import History from './components/History.vue'
import Files from './components/Files.vue'

const isLoginPage = window.location.pathname === '/login'
const current = ref('dashboard')
const sidebarOpen = ref(false)
const status = ref(null)
const toast = ref('')
const pingState = ref('idle')
const pingLatency = ref(null)
const pingError = ref('')
const pingPreLogin = ref(false)
const pingBusy = ref(false)
const pingTick = ref(0)

const nav = [
  { key: 'dashboard', label: '概览' },
  { key: 'login', label: 'Telegram 登录' },
  { key: 'config', label: '配置管理' },
  { key: 'tasks', label: '下载任务' },
  { key: 'history', label: '历史记录' },
  { key: 'files', label: '文件管理' },
]

const pageTitle = () => nav.find((item) => item.key === current.value)?.label || '概览'

function navigate(key) {
  current.value = key
  sidebarOpen.value = false
}

async function refreshStatus() {
  try {
    status.value = await api.get('/api/status')
  } catch (_) {
    status.value = null
  }
}

function pingClass() {
  const classes = {
    ok: 'success',
    testing: 'neutral',
    idle: 'neutral',
    not_logged_in: 'warning',
    disconnected: 'warning',
    flood_wait: 'warning',
    session_invalid: 'danger',
    network_error: 'danger',
    error: 'danger',
    unavailable: 'danger',
  }
  return classes[pingState.value] || 'neutral'
}

function pingLabel() {
  if (pingState.value === 'testing') return '正在测试 Telegram...'
  if (pingState.value === 'ok') return `Telegram ${pingLatency.value ?? 0} ms`
  const labels = {
    idle: '测试 Telegram 连通',
    not_logged_in: '等待 Telegram 登录',
    disconnected: 'Telegram 客户端未连接',
    flood_wait: 'Telegram 请求过于频繁',
    session_invalid: 'Telegram 会话已失效',
    network_error: 'Telegram 网络异常',
    error: '连通性测试失败',
    unavailable: '连通性测试未就绪',
  }
  return labels[pingState.value] || '测试 Telegram 连通'
}

function pingTitle() {
  if (pingState.value === 'ok') {
    return pingPreLogin.value
      ? 'Telegram 网络正常（登录前探测），点击可重新测试'
      : 'Telegram 通讯正常，点击可重新测试'
  }
  if (pingError.value) return `${pingError.value}（点击重新测试）`
  return '点击测试 Telegram 连通性和延迟'
}

async function testTelegram() {
  if (pingBusy.value) return
  pingBusy.value = true
  pingState.value = 'testing'
  pingError.value = ''
  try {
    const data = await api.post('/api/telegram/ping')
    pingState.value = data.state || (data.ok ? 'ok' : 'error')
    pingLatency.value = data.latency_ms ?? null
    pingPreLogin.value = !!data.pre_login
    pingError.value = data.error || ''
    if (data.ok) pingTick.value += 1
    await refreshStatus()
  } catch (e) {
    pingState.value = 'error'
    pingError.value = e.message
  } finally {
    pingBusy.value = false
  }
}

async function logout() {
  await api.post('/api/logout')
  window.location.href = '/login'
}

async function restartApp() {
  if (!window.confirm('确定重启程序吗？当前下载任务会被中断。')) return
  try {
    await api.post('/api/system/restart')
    toast.value = '重启指令已发送，页面将在几秒后自动刷新'
    setTimeout(() => window.location.reload(), 6000)
  } catch (e) {
    toast.value = `重启失败：${e.message}`
  }
}

// The dashboard is fed by status, which used to be fetched only once on
// mount. Keep it live so completed downloads update the counters without a
// manual page refresh. Skip polling while the tab is in the background.
let statusTimer = null
onMounted(() => {
  if (isLoginPage) return
  refreshStatus()
  statusTimer = setInterval(() => {
    if (!document.hidden) refreshStatus()
  }, 2000)
})
onUnmounted(() => clearInterval(statusTimer))
</script>

<template>
  <AdminLogin v-if="isLoginPage" />

  <div v-else class="app-shell">
    <div
      v-if="sidebarOpen"
      class="sidebar-backdrop"
      @click="sidebarOpen = false"
    ></div>
    <aside class="sidebar" :class="{ open: sidebarOpen }">
      <div class="brand">
        <h1>Telegram Downloader</h1>
        <span>管理后台 · v{{ status?.version || '—' }}</span>
        <button class="sidebar-close" @click="sidebarOpen = false" aria-label="关闭菜单">×</button>
      </div>
      <button
        v-for="item in nav"
        :key="item.key"
        class="nav-item"
        :class="{ active: current === item.key }"
        @click="navigate(item.key)"
      >
        <span class="nav-dot"></span>
        {{ item.label }}
        <span
          v-if="item.key === 'login' && status?.telegram?.authorized"
          class="badge success"
          style="margin-left: auto"
        >已登录</span>
      </button>
    </aside>

    <main class="main">
      <div class="topbar">
        <button class="menu-toggle" @click="sidebarOpen = true" aria-label="打开菜单">☰</button>
        <h2>{{ pageTitle() }}</h2>
        <div class="topbar-actions">
          <button
            class="badge ping-badge"
            :class="pingClass()"
            :title="pingTitle()"
            :disabled="pingBusy"
            @click="testTelegram"
          >
            <span class="ping-dot"></span>
            {{ pingLabel() }}
          </button>
          <button class="btn small" @click="refreshStatus">刷新</button>
          <button class="btn small" @click="restartApp">重启程序</button>
          <button class="btn small" @click="logout">退出</button>
        </div>
      </div>

      <div v-if="toast" class="toast">{{ toast }}</div>

      <Dashboard v-if="current === 'dashboard'" :status="status" @refresh="refreshStatus" />
      <TelegramLogin
        v-else-if="current === 'login'"
        :ping-tick="pingTick"
        @refresh="refreshStatus"
      />
      <ConfigPanel v-else-if="current === 'config'" />
      <Tasks v-else-if="current === 'tasks'" />
      <History v-else-if="current === 'history'" />
      <Files v-else-if="current === 'files'" />
    </main>
  </div>
</template>
