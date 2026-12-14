<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, chatSource, formatBytes, formatTime, statusLabel } from '../api'

const tab = ref('active')
const items = ref([])
const completedStatus = ref('')
const error = ref('')
const notice = ref('')
const paused = ref(false)
const busy = ref({})
const selected = ref({})
const batchBusy = ref(false)
let timer = null

const statusClass = {
  queued: 'neutral',
  downloading: 'warning',
  interrupted: 'danger',
  paused: 'neutral',
  success: 'success',
  failed: 'danger',
  skipped: 'neutral',
  cancelled: 'neutral',
}

function rowKey(item) {
  return `${item.chat_id}:${item.message_id}`
}

function isSelected(item) {
  return Boolean(selected.value[rowKey(item)])
}

function toggleSelect(item) {
  const key = rowKey(item)
  const next = { ...selected.value }
  if (next[key]) delete next[key]
  else next[key] = true
  selected.value = next
}

const allSelected = computed(
  () => items.value.length > 0 && items.value.every((item) => isSelected(item)),
)

function toggleSelectAll() {
  const next = { ...selected.value }
  items.value.forEach((item) => {
    if (allSelected.value) delete next[rowKey(item)]
    else next[rowKey(item)] = true
  })
  selected.value = next
}

const selectedCount = computed(
  () => items.value.filter((item) => isSelected(item)).length,
)

function percent(item) {
  if (!item.total_size) return 0
  return Math.min(100, (item.down_byte / item.total_size) * 100)
}

function displayName(item) {
  if (!item.file_name) return `#${item.message_id}`
  const parts = String(item.file_name).split(/[\\/]/)
  return parts[parts.length - 1] || `#${item.message_id}`
}

function formatDuration(seconds) {
  const total = Math.max(0, Math.ceil(seconds))
  if (total < 60) return `${total} 秒`
  const minutes = Math.floor(total / 60)
  const restSeconds = total % 60
  if (minutes < 60) {
    return restSeconds ? `${minutes} 分 ${restSeconds} 秒` : `${minutes} 分钟`
  }
  const hours = Math.floor(minutes / 60)
  const restMinutes = minutes % 60
  return restMinutes ? `${hours} 小时 ${restMinutes} 分` : `${hours} 小时`
}

function eta(item) {
  if (item.status !== 'downloading' || !(Number(item.download_speed) > 0)) return '—'
  const remain = Math.max(0, Number(item.total_size || 0) - Number(item.down_byte || 0))
  if (!remain) return '即将完成'
  return formatDuration(remain / Number(item.download_speed))
}

function shortError(item) {
  const text = String(item.error || '').trim()
  if (!text) return '—'
  return text.length > 40 ? `${text.slice(0, 40)}…` : text
}

function notify(message, isError = false) {
  if (isError) error.value = message
  else notice.value = message
  setTimeout(() => {
    if (notice.value === message) notice.value = ''
    if (error.value === message) error.value = ''
  }, 4000)
}

async function load() {
  error.value = ''
  try {
    if (tab.value === 'active') {
      items.value = await api.get('/api/tasks/progress')
    } else {
      const params = new URLSearchParams({ limit: '200' })
      if (completedStatus.value) params.set('status', completedStatus.value)
      items.value = await api.get(`/api/tasks/completed?${params}`)
    }
    const status = await api.get('/api/status')
    paused.value = status.download_state === 'StopDownload'
    const validKeys = new Set(items.value.map(rowKey))
    const next = {}
    Object.keys(selected.value).forEach((key) => {
      if (validKeys.has(key)) next[key] = true
    })
    selected.value = next
  } catch (e) {
    error.value = e.message
  }
}

function switchTab(value) {
  tab.value = value
  selected.value = {}
  load()
}

async function togglePause() {
  try {
    await api.post('/api/tasks/state', { state: paused.value ? 'resume' : 'pause' })
    paused.value = !paused.value
    notify(paused.value ? '已暂停下载队列' : '已恢复下载队列')
  } catch (e) {
    error.value = e.message
  }
}

async function setTaskPause(item, nextPaused) {
  busy.value[item.message_id] = true
  try {
    await api.post('/api/tasks/pause', {
      chat_id: item.chat_id,
      message_id: item.message_id,
      paused: nextPaused,
    })
    notify(nextPaused ? `已暂停任务 #${item.message_id}` : `已恢复任务 #${item.message_id}`)
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value[item.message_id] = false
  }
}

async function resumeTask(item) {
  busy.value[item.message_id] = true
  try {
    const result = await api.post('/api/tasks/resume', {
      chat_id: item.chat_id,
      message_id: item.message_id,
    })
    notify(result.message || `已重新排队任务 #${item.message_id}`)
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value[item.message_id] = false
  }
}

async function cancelTask(item) {
  if (!confirm(`取消任务 #${item.message_id}？已下载的部分会被丢弃。`)) return
  busy.value[item.message_id] = true
  try {
    await api.post('/api/tasks/cancel', {
      chat_id: item.chat_id,
      message_id: item.message_id,
    })
    notify(`已取消任务 #${item.message_id}`)
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value[item.message_id] = false
  }
}

async function deleteTask(item) {
  if (!confirm(`删除任务 #${item.message_id} 及其所有记录？此操作不可恢复。`)) return
  busy.value[item.message_id] = true
  try {
    await api.post('/api/tasks/delete', {
      chat_id: item.chat_id,
      message_id: item.message_id,
    })
    notify(`已删除任务 #${item.message_id}`)
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value[item.message_id] = false
  }
}

const batchActions = {
  pause: '暂停',
  resume: '恢复',
  retry: '重试',
  delete: '删除',
}

async function runBatch(action) {
  const targets = items.value
    .filter((item) => isSelected(item))
    .map((item) => ({ chat_id: item.chat_id, message_id: item.message_id }))
  if (!targets.length) {
    notify('请先勾选需要操作的任务', true)
    return
  }
  if (action === 'delete' && !confirm(`确定删除选中的 ${targets.length} 个任务及其记录？此操作不可恢复。`)) {
    return
  }
  batchBusy.value = true
  try {
    const result = await api.post('/api/tasks/batch', { action, items: targets })
    const failures = result.failures || []
    if (failures.length) {
      notify(`部分任务${batchActions[action]}失败：${failures.join('；')}`, true)
    } else {
      notify(`已${batchActions[action]} ${result.processed || targets.length} 个任务`)
    }
    selected.value = {}
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    batchBusy.value = false
  }
}

onMounted(() => {
  load()
  timer = setInterval(load, 2000)
})
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <div>
    <div v-if="error" class="notice error">{{ error }}</div>
    <div v-if="notice" class="notice success">{{ notice }}</div>

    <div class="card">
      <div class="task-head">
        <div class="tabs">
          <button class="tab" :class="{ active: tab === 'active' }" @click="switchTab('active')">
            进行中（含排队）
          </button>
          <button class="tab" :class="{ active: tab === 'completed' }" @click="switchTab('completed')">
            已完成 / 中断
          </button>
        </div>
        <button class="btn small" :class="paused ? 'primary' : ''" @click="togglePause">
          {{ paused ? '▶ 恢复队列' : '⏸ 暂停队列' }}
        </button>
      </div>

      <div class="toolbar batch-bar">
        <label class="select-all">
          <input type="checkbox" :checked="allSelected" :disabled="!items.length" @change="toggleSelectAll" />
          全选本页
        </label>
        <span class="selected-count">已选 {{ selectedCount }} 项</span>
        <span class="batch-actions">
          <button class="btn tiny" :disabled="batchBusy || !selectedCount" @click="runBatch('pause')">批量暂停</button>
          <button class="btn tiny" :disabled="batchBusy || !selectedCount" @click="runBatch('resume')">批量恢复</button>
          <button class="btn tiny" :disabled="batchBusy || !selectedCount" @click="runBatch('retry')">批量重试</button>
          <button class="btn tiny danger" :disabled="batchBusy || !selectedCount" @click="runBatch('delete')">批量删除</button>
        </span>
        <select v-if="tab === 'completed'" v-model="completedStatus" @change="load">
          <option value="">全部状态</option>
          <option value="success">成功</option>
          <option value="failed">失败</option>
          <option value="skipped">跳过</option>
          <option value="interrupted">中断</option>
          <option value="cancelled">已取消</option>
        </select>
      </div>

      <div v-if="!items.length" class="empty">
        {{ tab === 'active' ? '当前没有进行中或排队中的任务' : '暂无已完成任务' }}
      </div>

      <div class="table-wrap" v-else-if="tab === 'active'">
      <table>
        <thead>
          <tr>
            <th class="check-col"></th>
            <th>文件</th>
            <th>状态</th>
            <th>聊天 / 消息</th>
            <th>进度</th>
            <th>速度 / 剩余</th>
            <th>开始时间</th>
            <th>错误原因</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="`a-${item.chat_id}-${item.message_id}`">
            <td class="check-col">
              <input type="checkbox" :checked="isSelected(item)" @change="toggleSelect(item)" />
            </td>
            <td :title="item.file_name || ''">{{ displayName(item) }}</td>
            <td>
              <span class="badge" :class="statusClass[item.status] || 'neutral'">
                {{ statusLabel(item.status) }}
              </span>
              <span v-if="item.instant" class="badge instant">秒传</span>
            </td>
            <td>{{ chatSource(item) }}</td>
            <td>
              <div class="progress-cell">
                <div class="progress-track">
                  <div class="progress-fill" :style="{ width: percent(item) + '%' }"></div>
                </div>
                <span>{{ percent(item).toFixed(1) }}%</span>
              </div>
              <div style="font-size: 12px; color: var(--muted); margin-top: 4px">
                {{ formatBytes(item.down_byte) }} / {{ formatBytes(item.total_size) }}
              </div>
            </td>
            <td>
              <div>
                {{ item.status === 'downloading' && item.download_speed ? formatBytes(item.download_speed) + '/s' : '—' }}
              </div>
              <div class="eta-text">剩余 {{ eta(item) }}</div>
            </td>
            <td>{{ formatTime(item.started_at) }}</td>
            <td>
              <span class="error-text" :title="item.error || ''">{{ shortError(item) }}</span>
            </td>
            <td>
              <div class="row-actions">
                <button
                  v-if="item.status === 'interrupted'"
                  class="btn tiny primary"
                  :disabled="busy[item.message_id]"
                  @click="resumeTask(item)"
                >继续下载</button>
                <button
                  v-else-if="item.status === 'paused'"
                  class="btn tiny primary"
                  :disabled="busy[item.message_id]"
                  @click="setTaskPause(item, false)"
                >继续</button>
                <button
                  v-else-if="item.status === 'downloading' || item.status === 'queued'"
                  class="btn tiny"
                  :disabled="busy[item.message_id]"
                  @click="setTaskPause(item, true)"
                >暂停</button>
                <button class="btn tiny" :disabled="busy[item.message_id]" @click="cancelTask(item)">取消</button>
                <button class="btn tiny danger" :disabled="busy[item.message_id]" @click="deleteTask(item)">删除</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      </div>

      <div class="table-wrap" v-else>
      <table>
        <thead>
          <tr>
            <th class="check-col"></th>
            <th>状态</th>
            <th>文件</th>
            <th>聊天 / 消息</th>
            <th>大小</th>
            <th>类型</th>
            <th>完成时间</th>
            <th>错误原因</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="`c-${item.chat_id}-${item.message_id}`">
            <td class="check-col">
              <input type="checkbox" :checked="isSelected(item)" @change="toggleSelect(item)" />
            </td>
            <td>
              <span class="badge" :class="statusClass[item.status] || 'neutral'">
                {{ statusLabel(item.status) }}
              </span>
              <span v-if="item.instant" class="badge instant">秒传</span>
            </td>
            <td :title="item.file_name || ''">{{ displayName(item) || '—' }}</td>
            <td>{{ chatSource(item) }}</td>
            <td>{{ formatBytes(item.down_byte || item.file_size) }}</td>
            <td>{{ item.media_type || '—' }}</td>
            <td>{{ formatTime(item.finished_at) }}</td>
            <td>
              <span class="error-text" :title="item.error || ''">{{ shortError(item) }}</span>
            </td>
            <td>
              <div class="row-actions">
                <button
                  v-if="item.status === 'interrupted' || item.status === 'failed'"
                  class="btn tiny primary"
                  :disabled="busy[item.message_id]"
                  @click="resumeTask(item)"
                >继续下载</button>
                <button class="btn tiny danger" :disabled="busy[item.message_id]" @click="deleteTask(item)">删除</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      </div>
    </div>
  </div>
</template>
