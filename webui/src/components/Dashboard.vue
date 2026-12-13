<script setup>
import { computed, ref } from 'vue'
import { api, formatBytes } from '../api'

const props = defineProps({ status: Object })
const emit = defineEmits(['refresh'])
const busy = ref(false)
const error = ref('')

const stats = computed(() => props.status?.stats || {})

const stateText = {
  Downloading: '下载中',
  StopDownload: '已暂停',
}

const telegramUser = computed(() => props.status?.telegram?.user || null)

function telegramLabel() {
  const t = props.status?.telegram
  if (t?.account_valid === false) return '会话已失效'
  if (!t?.authorized) return '未登录'
  return '已登录'
}

function telegramHint() {
  const t = props.status?.telegram
  if (t?.account_valid === false) return 'Session 已失效，请在登录页重新授权'
  if (!t?.authorized) return '请在登录页完成授权'
  const u = telegramUser.value
  if (u) {
    const name = u.username ? `@${u.username}` : (u.first_name || u.phone || u.id)
    return `账号 ${name} · ID ${u.id}`
  }
  return t.user_id ? `User ID ${t.user_id}` : '已授权'
}

async function setState(state) {
  busy.value = true
  error.value = ''
  try {
    await api.post('/api/tasks/state', { state })
    emit('refresh')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div>
    <div v-if="error" class="notice error">{{ error }}</div>

    <div class="grid grid-4">
      <div class="card stat-card">
        <div class="stat-label">Telegram 状态</div>
        <div class="stat-value" style="font-size: 18px">
          {{ telegramLabel() }}
        </div>
        <div class="stat-hint">{{ telegramHint() }}</div>
      </div>
      <div class="card stat-card">
        <div class="stat-label">下载记录</div>
        <div class="stat-value">{{ stats.total || 0 }}</div>
        <div class="stat-hint">
          成功 {{ stats.success || 0 }} · 失败 {{ stats.failed || 0 }} · 中断 {{ stats.interrupted || 0 }}
          <span v-if="stats.cancelled"> · 取消 {{ stats.cancelled }}</span>
        </div>
      </div>
      <div class="card stat-card">
        <div class="stat-label">累计下载</div>
        <div class="stat-value">{{ formatBytes(stats.total_bytes) }}</div>
        <div class="stat-hint">当前速度 {{ formatBytes(status?.download_speed) }}/s</div>
      </div>
      <div class="card stat-card">
        <div class="stat-label">进行中任务</div>
        <div class="stat-value">{{ status?.active_tasks || 0 }}</div>
        <div class="stat-hint">{{ stateText[status?.download_state] || status?.download_state || '—' }}</div>
      </div>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <h3>下载控制</h3>
        <div class="notice info">
          暂停后正在进行的下载会等待，恢复后继续。任务队列本身不会被清空。
        </div>
        <div class="row-actions">
          <button class="btn primary" :disabled="busy" @click="setState('resume')">恢复下载</button>
          <button class="btn" :disabled="busy" @click="setState('pause')">暂停下载</button>
        </div>
      </div>
      <div class="card">
        <h3>存储路径</h3>
        <div class="stat-hint" style="font-size: 13px; word-break: break-all">
          {{ status?.save_path || '—' }}
        </div>
        <div class="notice success" style="margin-top: 16px">
          所有媒体文件保存在此目录，可在「文件管理」中浏览、下载或删除。
        </div>
      </div>
    </div>
  </div>
</template>
