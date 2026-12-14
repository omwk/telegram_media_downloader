<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, formatBytes, formatTime } from '../api'

const currentPath = ref('')
const entries = ref([])
const library = ref([])
const view = ref('browser')
const filterKind = ref('')
const keyword = ref('')
const selected = ref({})
const error = ref('')
const notice = ref('')
const busy = ref(false)
const deleteDialog = ref(null)
const confirmText = ref('')
const preview = ref(null)
const deleteBusy = ref(false)

const kindLabels = {
  directory: '目录',
  video: '视频',
  image: '图片',
  audio: '音频',
  text: '文本',
  archive: '压缩包',
  other: '其他',
}

const currentItems = computed(() => (view.value === 'browser' ? entries.value : library.value))
const visibleItems = computed(() => {
  if (!filterKind.value) return currentItems.value
  return currentItems.value.filter((item) => item.kind === filterKind.value)
})

function rowKey(item) {
  return item.path
}

function isSelected(item) {
  return Boolean(selected.value[rowKey(item)])
}

function toggleSelect(item) {
  const next = { ...selected.value }
  if (next[rowKey(item)]) delete next[rowKey(item)]
  else next[rowKey(item)] = true
  selected.value = next
}

const allSelected = computed(
  () => visibleItems.value.length > 0 && visibleItems.value.every(isSelected),
)

function toggleSelectAll() {
  const next = { ...selected.value }
  visibleItems.value.forEach((item) => {
    if (allSelected.value) delete next[rowKey(item)]
    else next[rowKey(item)] = true
  })
  selected.value = next
}

const selectedItems = computed(() => visibleItems.value.filter(isSelected))

function clearSelection() {
  selected.value = {}
}

function expectedConfirm(item) {
  if (item.require_confirm) return item.require_confirm
  if (item.type === 'directory' || (view.value === 'library' && !item.kind)) {
    return `DELETE ${item.name || item.path.split('/').pop()}`
  }
  return ''
}

function notify(message, isError = false) {
  if (isError) error.value = message
  else notice.value = message
  setTimeout(() => {
    if (notice.value === message) notice.value = ''
    if (error.value === message) error.value = ''
  }, 4000)
}

async function load(path = '') {
  error.value = ''
  try {
    const data = await api.get(`/api/files?path=${encodeURIComponent(path)}`)
    currentPath.value = data.path
    entries.value = data.entries
    clearSelection()
  } catch (e) {
    error.value = e.message
  }
}

async function loadLibrary() {
  error.value = ''
  busy.value = true
  try {
    const params = new URLSearchParams()
    if (filterKind.value) params.set('type', filterKind.value)
    if (keyword.value.trim()) params.set('keyword', keyword.value.trim())
    library.value = await api.get(`/api/files/index?${params}`)
    clearSelection()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

function switchView(next) {
  view.value = next
  filterKind.value = ''
  keyword.value = ''
  clearSelection()
  if (next === 'browser') load(currentPath.value)
  else loadLibrary()
}

function open(item) {
  if (item.type === 'directory') load(item.path)
}

function goUp() {
  if (!currentPath.value) return
  const parts = currentPath.value.split('/')
  parts.pop()
  load(parts.join('/'))
}

function askDeleteSingle(item) {
  deleteDialog.value = {
    mode: 'single',
    items: [item],
    expected: expectedConfirm(item),
  }
  confirmText.value = ''
  error.value = ''
}

function askDeleteBatch() {
  if (!selectedItems.value.length) {
    notify('请先勾选要删除的项目', true)
    return
  }
  const needing = selectedItems.value.filter((item) => expectedConfirm(item))
  deleteDialog.value = {
    mode: 'batch',
    items: [...selectedItems.value],
    expected: needing.length ? `DELETE ${needing.length} ITEMS` : '',
  }
  confirmText.value = ''
  error.value = ''
}

function closeDelete() {
  deleteDialog.value = null
  confirmText.value = ''
}

async function confirmDelete() {
  const dialog = deleteDialog.value
  if (!dialog || deleteBusy.value) return
  if (dialog.expected && confirmText.value.trim() !== dialog.expected) {
    notify(`请输入 ${dialog.expected} 以确认删除`, true)
    return
  }
  deleteBusy.value = true
  error.value = ''
  try {
    if (dialog.mode === 'single') {
      await api.post('/api/files/delete', {
        path: dialog.items[0].path,
        confirm: confirmText.value,
      })
      notify(`已删除 ${dialog.items[0].name || dialog.items[0].path}`)
    } else {
      const confirms = {}
      dialog.items.forEach((item) => {
        const phrase = expectedConfirm(item)
        if (phrase) confirms[item.path] = phrase
      })
      const result = await api.post('/api/files/delete/batch', {
        items: dialog.items.map((item) => item.path),
        confirms,
      })
      if (result.failures?.length) {
        notify(`部分删除失败：${result.failures.join('；')}`, true)
      } else {
        notify(`已删除 ${result.processed || dialog.items.length} 项`)
      }
    }
    closeDelete()
    clearSelection()
    if (view.value === 'browser') await load(currentPath.value)
    else await loadLibrary()
  } catch (e) {
    error.value = e.message
  } finally {
    deleteBusy.value = false
  }
}

async function openPreview(item) {
  if (item.type === 'directory') return
  error.value = ''
  try {
    const data = await api.get(
      `/api/files/preview?path=${encodeURIComponent(item.path)}`,
    )
    preview.value = {
      name: item.name || item.path.split('/').pop(),
      type: data.type,
      content: data.content || '',
      url: data.url || '',
      kind: item.kind,
    }
  } catch (e) {
    error.value = e.message
  }
}

async function scan() {
  busy.value = true
  error.value = ''
  try {
    const data = await api.post('/api/files/scan')
    notify(`已索引 ${data.indexed} 个文件`)
    if (view.value === 'library') await loadLibrary()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

function sizeText(item) {
  if (item.size_text) return item.size_text
  return item.size ? formatBytes(item.size) : '—'
}

function timeValue(item) {
  return item.modified ?? item.modified_at
}

const crumbs = () => (currentPath.value ? currentPath.value.split('/') : [])
const fileUrl = (item) =>
  `/api/files/download?path=${encodeURIComponent(item.path)}`

onMounted(() => load())
</script>

<template>
  <div>
    <div v-if="error" class="notice error">{{ error }}</div>
    <div v-if="notice" class="notice success">{{ notice }}</div>

    <div class="card">
      <div class="toolbar file-toolbar">
        <div class="view-switch">
          <button class="tab" :class="{ active: view === 'browser' }" @click="switchView('browser')">目录浏览</button>
          <button class="tab" :class="{ active: view === 'library' }" @click="switchView('library')">资源库</button>
        </div>
        <button v-if="view === 'browser'" class="btn small" @click="goUp" :disabled="!currentPath">返回上级</button>
        <div v-if="view === 'browser'" class="breadcrumb">
          <a @click="load('')">根目录</a>
          <span v-for="(crumb, index) in crumbs()" :key="index"> / <a @click="load(crumbs().slice(0, index + 1).join('/'))">{{ crumb }}</a></span>
        </div>
        <div v-else class="library-search">
          <input v-model="keyword" placeholder="搜索文件名" @keyup.enter="loadLibrary" />
          <button class="btn small" :disabled="busy" @click="loadLibrary">搜索</button>
        </div>
        <select v-model="filterKind" @change="view === 'library' && loadLibrary()">
          <option value="">全部类型</option>
          <option v-for="(label, key) in kindLabels" :key="key" :value="key">{{ label }}</option>
        </select>
        <div class="spacer"></div>
        <button class="btn small" :disabled="busy" @click="scan">{{ busy ? '索引中...' : '重建文件索引' }}</button>
      </div>

      <div class="toolbar batch-bar">
        <label class="select-all">
          <input type="checkbox" :checked="allSelected" :disabled="!visibleItems.length" @change="toggleSelectAll" />
          全选当前列表
        </label>
        <span class="selected-count">已选 {{ selectedItems.length }} 项</span>
        <button class="btn tiny danger" :disabled="!selectedItems.length" @click="askDeleteBatch">批量删除</button>
      </div>

      <div v-if="!visibleItems.length" class="empty">
        {{ filterKind ? '当前列表没有该类型的资源' : '此目录为空' }}
      </div>
      <div class="table-wrap" v-else>
      <table>
        <thead>
          <tr>
            <th class="check-col"></th>
            <th>名称</th>
            <th>类型</th>
            <th>大小</th>
            <th>修改时间</th>
            <th style="width: 220px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in visibleItems" :key="item.path">
            <td class="check-col">
              <input type="checkbox" :checked="isSelected(item)" @change="toggleSelect(item)" />
            </td>
            <td :title="item.path">
              <a v-if="view === 'browser' && item.type === 'directory'" @click="open(item)">{{ item.name }}/</a>
              <span v-else>{{ item.name || item.path.split('/').pop() }}</span>
            </td>
            <td>
              <span class="badge neutral">{{ kindLabels[item.kind] || (item.type === 'directory' ? '目录' : '文件') }}</span>
              <span v-if="item.children" class="child-count">{{ item.children }} 项</span>
            </td>
            <td>{{ sizeText(item) }}</td>
            <td>{{ formatTime(timeValue(item)) }}</td>
            <td>
              <div class="row-actions">
                <button v-if="view === 'library' && item.type !== 'directory'" class="btn tiny" @click="load(item.path.split('/').slice(0, -1).join('/'))">所在目录</button>
                <button v-if="item.type !== 'directory'" class="btn tiny" @click="openPreview(item)">查看</button>
                <a v-if="item.type !== 'directory'" class="btn tiny" :href="fileUrl(item)">下载</a>
                <button class="btn tiny danger" @click="askDeleteSingle(item)">删除</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      </div>
    </div>

    <div v-if="deleteDialog" class="modal-backdrop" @click.self="closeDelete">
      <div class="modal">
        <h3>{{ deleteDialog.mode === 'batch' ? '批量删除确认' : '删除确认' }}</h3>
        <p v-if="deleteDialog.mode === 'single'">
          确定删除 <strong>{{ deleteDialog.items[0].name || deleteDialog.items[0].path }}</strong>？此操作不可恢复。
        </p>
        <template v-else>
          <p>确定删除选中的 {{ deleteDialog.items.length }} 项？此操作不可恢复。</p>
          <ul class="delete-list">
            <li v-for="item in deleteDialog.items.slice(0, 10)" :key="item.path">{{ item.name || item.path }}</li>
            <li v-if="deleteDialog.items.length > 10">… 等共 {{ deleteDialog.items.length }} 项</li>
          </ul>
        </template>
        <p v-if="deleteDialog.expected" class="danger-text">
          其中包含非空目录。请输入 <code>{{ deleteDialog.expected }}</code> 后才能删除。
        </p>
        <input v-if="deleteDialog.expected" v-model="confirmText" class="confirm-input" :placeholder="deleteDialog.expected" />
        <div class="modal-actions">
          <button class="btn small" @click="closeDelete">取消</button>
          <button class="btn small danger" :disabled="deleteBusy" @click="confirmDelete">
            {{ deleteBusy ? '删除中...' : '确认删除' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="preview" class="modal-backdrop" @click.self="preview = null">
      <div class="modal preview-modal">
        <div class="preview-head">
          <strong>{{ preview.name }}</strong>
          <button class="btn tiny" @click="preview = null">关闭</button>
        </div>
        <img v-if="preview.type === 'image'" class="preview-media" :src="preview.url" :alt="preview.name" />
        <video v-else-if="preview.type === 'video'" class="preview-media" controls :src="preview.url"></video>
        <audio v-else-if="preview.type === 'audio'" controls :src="preview.url"></audio>
        <pre v-else-if="preview.type === 'text'" class="preview-text">{{ preview.content }}</pre>
        <p v-else class="muted">该类型暂不支持在线查看，请使用下载功能。</p>
      </div>
    </div>
  </div>
</template>
