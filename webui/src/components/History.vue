<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { api, chatSource, formatBytes, formatTime, statusLabel } from '../api'

const items = ref([])
const total = ref(0)
const keyword = ref('')
const statusFilter = ref('')
const offset = ref(0)
const limit = 50
const error = ref('')

const statusClass = {
  success: 'success',
  failed: 'danger',
  skipped: 'neutral',
  downloading: 'warning',
  interrupted: 'warning',
  cancelled: 'neutral',
}

let loading = false
async function load() {
  if (loading) return
  loading = true
  error.value = ''
  try {
    const params = new URLSearchParams({
      limit: String(limit),
      offset: String(offset.value),
    })
    if (keyword.value) params.set('keyword', keyword.value)
    if (statusFilter.value) params.set('status', statusFilter.value)
    const data = await api.get(`/api/history?${params}`)
    items.value = data.items
    total.value = data.total
  } catch (e) {
    error.value = e.message
  } finally {
    loading = false
  }
}

function prev() {
  offset.value = Math.max(0, offset.value - limit)
  load()
}
function next() {
  if (offset.value + limit < total.value) {
    offset.value += limit
    load()
  }
}
function reset() {
  offset.value = 0
  load()
}

// History rows used to be fetched only once when the tab was opened, so new
// downloads did not appear until a manual refresh. Poll while visible.
let timer = null
onMounted(() => {
  load()
  timer = setInterval(() => {
    if (!document.hidden) load()
  }, 3000)
})
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <div>
    <div v-if="error" class="notice error">{{ error }}</div>
    <div class="card">
      <div class="toolbar">
        <input v-model="keyword" placeholder="搜索文件名、聊天标题或 ID" @keyup.enter="reset" />
        <select v-model="statusFilter" @change="reset">
          <option value="">全部状态</option>
          <option value="success">成功</option>
          <option value="failed">失败</option>
          <option value="skipped">跳过</option>
          <option value="interrupted">已中断</option>
          <option value="cancelled">已取消</option>
        </select>
        <button class="btn" @click="reset">查询</button>
        <div class="spacer"></div>
        <span style="font-size: 13px; color: var(--muted)">共 {{ total }} 条</span>
      </div>

      <div v-if="!items.length" class="empty">暂无下载记录</div>
      <div class="table-wrap" v-else>
      <table>
        <thead>
          <tr>
            <th>状态</th>
            <th>文件</th>
            <th>聊天 / 消息</th>
            <th>已下载 / 大小</th>
            <th>类型</th>
            <th>完成时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="item.id">
            <td>
              <span class="badge" :class="statusClass[item.status] || 'neutral'">
                {{ statusLabel(item.status) }}
              </span>
              <span v-if="item.instant" class="badge instant">秒传</span>
            </td>
            <td>{{ item.file_name || '—' }}</td>
            <td>{{ chatSource(item) }}</td>
            <td>{{ formatBytes(item.down_byte || 0) }} / {{ formatBytes(item.file_size) }}</td>
            <td>{{ item.media_type || '—' }}</td>
            <td>{{ formatTime(item.finished_at) }}</td>
          </tr>
        </tbody>
      </table>
      </div>

      <div class="toolbar" style="margin-top: 16px; margin-bottom: 0">
        <button class="btn small" :disabled="offset === 0" @click="prev">上一页</button>
        <button class="btn small" :disabled="offset + limit >= total" @click="next">下一页</button>
      </div>
    </div>
  </div>
</template>
