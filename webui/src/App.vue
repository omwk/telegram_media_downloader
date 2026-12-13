<script setup>
import { onMounted, ref } from 'vue'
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
const status = ref(null)
const toast = ref('')

const nav = [
  { key: 'dashboard', label: '概览' },
  { key: 'login', label: 'Telegram 登录' },
  { key: 'config', label: '配置管理' },
  { key: 'tasks', label: '下载任务' },
  { key: 'history', label: '历史记录' },
  { key: 'files', label: '文件管理' },
]

const pageTitle = () => nav.find((item) => item.key === current.value)?.label || '概览'

async function refreshStatus() {
  try {
    status.value = await api.get('/api/status')
  } catch (_) {
    status.value = null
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

onMounted(() => {
  if (!isLoginPage) refreshStatus()
})
</script>

<template>
  <AdminLogin v-if="isLoginPage" />

  <div v-else class="app-shell">
    <aside class="sidebar">
      <div class="brand">
        <h1>Telegram Downloader</h1>
        <span>管理后台 · v{{ status?.version || '—' }}</span>
      </div>
      <button
        v-for="item in nav"
        :key="item.key"
        class="nav-item"
        :class="{ active: current === item.key }"
        @click="current = item.key"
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
        <h2>{{ pageTitle() }}</h2>
        <div class="topbar-actions">
          <span
            class="badge"
            :class="status?.telegram?.authorized ? 'success' : 'warning'"
          >
            {{ status?.telegram?.authorized ? 'Telegram 已连接' : '等待 Telegram 登录' }}
          </span>
          <button class="btn small" @click="refreshStatus">刷新</button>
          <button class="btn small" @click="restartApp">重启程序</button>
          <button class="btn small" @click="logout">退出</button>
        </div>
      </div>

      <div v-if="toast" class="toast">{{ toast }}</div>

      <Dashboard v-if="current === 'dashboard'" :status="status" @refresh="refreshStatus" />
      <TelegramLogin v-else-if="current === 'login'" @refresh="refreshStatus" />
      <ConfigPanel v-else-if="current === 'config'" />
      <Tasks v-else-if="current === 'tasks'" />
      <History v-else-if="current === 'history'" />
      <Files v-else-if="current === 'files'" />
    </main>
  </div>
</template>
