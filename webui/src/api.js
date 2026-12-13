async function request(path, options = {}) {
  const response = await fetch(path, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })

  if (response.status === 401 || response.status === 403) {
    if (window.location.pathname !== '/login') {
      window.location.href = '/login'
    }
    throw new Error('未登录或登录已过期')
  }

  const contentType = response.headers.get('content-type') || ''
  const data = contentType.includes('application/json')
    ? await response.json()
    : await response.text()

  if (!response.ok) {
    throw new Error(data?.error || data?.message || `请求失败: ${response.status}`)
  }
  return data
}

export const api = {
  get: (path) => request(path),
  post: (path, body = {}) =>
    request(path, { method: 'POST', body: JSON.stringify(body) }),
}

// "张三（454444）/#1232" is much easier to scan than a bare chat id.
export function chatSource(item) {
  const chatId = item?.chat_id ?? ''
  const messageId = item?.message_id ?? ''
  const title = String(item?.chat_title || '').trim()
  const chat = title && title !== String(chatId) ? `${title}（${chatId}）` : String(chatId)
  return messageId === '' || messageId == null ? chat : `${chat}/#${messageId}`
}

export function formatBytes(value) {
  const bytes = Number(value || 0)
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
  return `${(bytes / Math.pow(1024, index)).toFixed(index ? 1 : 0)} ${units[index]}`
}

export function formatTime(value) {
  if (!value) return '—'
  return new Date(Number(value) * 1000).toLocaleString()
}

export const statusText = {
  queued: '排队中',
  downloading: '下载中',
  interrupted: '已中断',
  paused: '已暂停',
  success: '成功',
  failed: '失败',
  skipped: '已跳过',
  cancelled: '已取消',
  unknown: '未知',
}

export function statusLabel(value) {
  return statusText[value] || value || '未知'
}
