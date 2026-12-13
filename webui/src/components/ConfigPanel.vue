<script setup>
import { computed, h, onMounted, ref } from 'vue'
import { api } from '../api'

// Small inline help bubble used next to every config label.
const Help = (props) =>
  h(
    'span',
    {
      class: 'help',
      tabindex: '0',
      'data-tip': props.tip,
      title: props.tip,
      'aria-label': props.tip,
    },
    '?',
  )
Help.props = ['tip']

// Keep every field the template dereferences defined from the very first
// render. The proxy inputs use v-model="config.proxy.xxx", so a missing proxy
// object crashes the whole page before load() finishes.
const defaultProxy = {
  scheme: 'socks5',
  hostname: '127.0.0.1',
  port: 10808,
  username: '',
  password: '',
}

const config = ref({ proxy: { ...defaultProxy } })
const mediaTypes = ref([])
const formatTypes = ['audio', 'document', 'video']
const fileFormats = ref({ audio: 'all', document: 'all', video: 'all' })
const chatText = ref('[]')
const groupText = ref('{}')
const uploadDrive = ref({
  enable_upload_file: false,
  upload_adapter: 'rclone',
  rclone_path: '',
  remote_dir: '',
  before_upload_file_zip: false,
  after_upload_file_delete: false,
})
const adminPassword = ref('')
const hasPassword = ref(false)
const instantMinMb = ref(8)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const proxyBusy = ref(false)
const proxyResult = ref(null)
const proxyError = ref('')

const allMediaTypes = [
  'audio', 'photo', 'video', 'document', 'voice', 'video_note', 'animation',
]

function splitList(value) {
  return String(value || '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

function formatText(value) {
  if (Array.isArray(value)) return value.join(', ')
  return value ? String(value) : 'all'
}

// Comma-separated inputs must never write a plain string back into config:
// the template renders these fields with .join(), which would throw on the
// next keystroke. The setter always normalises to an array.
function listModel(key) {
  return computed({
    get() {
      const value = config.value[key]
      if (Array.isArray(value)) return value.join(', ')
      return value == null ? '' : String(value)
    },
    set(value) {
      config.value[key] = splitList(value)
    },
  })
}

const filePrefixText = listModel('file_path_prefix')
const namePrefixText = listModel('file_name_prefix')
const allowedUsersText = listModel('allowed_user_ids')
const filterAdsText = listModel('filter_advertisement_list')
const replaceAdsText = listModel('replace_advertisement_list')

const proxyRowLabels = {
  direct_cn: '国内直连',
  direct_global: '国外直连 · Appspot',
  direct_x: 'X 直连',
  proxy_cn: '国内代理',
  proxy_global: '国外代理 · Appspot',
  proxy_x: 'X 代理',
}

function proxyLabel(key) {
  return proxyRowLabels[key] || key
}

async function testProxy() {
  if (proxyBusy.value) return
  proxyBusy.value = true
  proxyError.value = ''
  proxyResult.value = null
  try {
    const proxy = { ...(config.value.proxy || {}) }
    proxy.port = Number(proxy.port || 0)
    proxyResult.value = await api.post('/api/proxy/test', { proxy })
  } catch (e) {
    proxyError.value = e.message
  } finally {
    proxyBusy.value = false
  }
}

async function load() {
  error.value = ''
  try {
    const data = await api.get('/api/config')
    config.value = { ...data }

    mediaTypes.value = Array.isArray(data.media_types) ? [...data.media_types] : []
    for (const type of formatTypes) {
      fileFormats.value[type] = formatText(
        (data.file_formats || {})[type] || 'all',
      )
    }

    chatText.value = JSON.stringify(data.chat || [], null, 2)
    groupText.value = JSON.stringify(data.group_add_advertisement || {}, null, 2)

    uploadDrive.value = {
      enable_upload_file: false,
      upload_adapter: 'rclone',
      rclone_path: '',
      remote_dir: '',
      before_upload_file_zip: false,
      after_upload_file_delete: false,
      ...(data.upload_drive || {}),
    }

    config.value.max_download_task = Math.min(
      5,
      Math.max(1, Number(data.max_download_task || 5)),
    )
    config.value.file_name_prefix_split =
      data.file_name_prefix_split ?? ' - '
    config.value.start_timeout = Number(data.start_timeout || 60)
    config.value.forward_limit = Number(data.forward_limit || 33)
    config.value.date_format = data.date_format || '%Y_%m'
    config.value.enable_instant_download = data.enable_instant_download !== false
    instantMinMb.value = Math.round(
      Number(data.min_instant_size || 0) / (1024 * 1024),
    ) || 8

    // Backend may return older configs where these are strings or missing.
    // Normalise once here so all list fields stay arrays in the form state.
    for (const key of [
      'file_path_prefix',
      'file_name_prefix',
      'allowed_user_ids',
      'filter_advertisement_list',
      'replace_advertisement_list',
    ]) {
      const value = config.value[key]
      config.value[key] = Array.isArray(value) ? [...value] : splitList(value)
    }

    config.value.proxy = {
      ...defaultProxy,
      ...((data.proxy && typeof data.proxy === 'object') ? data.proxy : {}),
    }

    try {
      const status = await api.get('/api/admin/password/status')
      hasPassword.value = !!status.has_password
    } catch (_) {
      hasPassword.value = false
    }
  } catch (e) {
    error.value = e.message
  }
}

async function save() {
  error.value = ''
  notice.value = ''
  busy.value = true
  try {
    const payload = JSON.parse(JSON.stringify(config.value))

    payload.api_id = Number(payload.api_id)
    payload.web_port = Number(payload.web_port || 5505)
    payload.max_download_task = Math.min(
      5,
      Math.max(1, Number(payload.max_download_task || 5)),
    )
    delete payload.max_concurrent_transmissions

    payload.start_timeout = Math.max(5, Number(payload.start_timeout || 60))
    payload.forward_limit = Math.max(1, Number(payload.forward_limit || 33))
    payload.enable_instant_download = !!payload.enable_instant_download
    payload.min_instant_size = Math.max(
      0,
      Math.round(Number(instantMinMb.value || 0) * 1024 * 1024),
    )

    payload.media_types = mediaTypes.value
    payload.file_formats = { ...(payload.file_formats || {}) }
    for (const type of formatTypes) {
      payload.file_formats[type] = splitList(fileFormats.value[type] || 'all')
    }

    payload.file_path_prefix = splitList(
      Array.isArray(payload.file_path_prefix)
        ? payload.file_path_prefix.join(',')
        : payload.file_path_prefix,
    )
    payload.file_name_prefix = splitList(
      Array.isArray(payload.file_name_prefix)
        ? payload.file_name_prefix.join(',')
        : payload.file_name_prefix,
    )
    payload.allowed_user_ids = splitList(
      Array.isArray(payload.allowed_user_ids)
        ? payload.allowed_user_ids.join(',')
        : payload.allowed_user_ids,
    )
    payload.filter_advertisement_list = splitList(
      Array.isArray(payload.filter_advertisement_list)
        ? payload.filter_advertisement_list.join(',')
        : payload.filter_advertisement_list,
    )
    payload.replace_advertisement_list = splitList(
      Array.isArray(payload.replace_advertisement_list)
        ? payload.replace_advertisement_list.join(',')
        : payload.replace_advertisement_list,
    )

    payload.upload_drive = {
      ...uploadDrive.value,
      enable_upload_file: !!uploadDrive.value.enable_upload_file,
      before_upload_file_zip: !!uploadDrive.value.before_upload_file_zip,
      after_upload_file_delete: !!uploadDrive.value.after_upload_file_delete,
    }
    payload.group_add_advertisement = JSON.parse(groupText.value || '{}')

    payload.hide_file_name = !!payload.hide_file_name
    payload.drop_no_audio_video = !!payload.drop_no_audio_video
    payload.enable_download_txt = !!payload.enable_download_txt
    payload.after_upload_telegram_delete = !!payload.after_upload_telegram_delete
    payload.debug_web = !!payload.debug_web

    payload.proxy = {
      ...defaultProxy,
      ...((payload.proxy && typeof payload.proxy === 'object') ? payload.proxy : {}),
    }
    payload.proxy.port = Number(payload.proxy.port) || defaultProxy.port
    payload.proxy.username = String(payload.proxy.username || '')
    payload.proxy.password = String(payload.proxy.password || '')

    const chats = JSON.parse(chatText.value || '[]')
    if (chats.length) payload.chat = chats
    else delete payload.chat

    const result = await api.post('/api/config', payload)
    if (result.auto_restart) {
      notice.value = '配置已保存，正在重启下载任务，几秒后自动刷新页面。'
      setTimeout(() => window.location.reload(), 3000)
    } else if (result.restart_required) {
      notice.value = '配置已保存。api_id / 代理 / 端口等关键项需要重启程序后生效。'
    } else {
      notice.value = '配置已保存并立即生效。'
    }
  } catch (e) {
    error.value = `保存失败：${e.message}`
  } finally {
    busy.value = false
  }
}

async function savePassword() {
  error.value = ''
  notice.value = ''
  if (adminPassword.value.length < 4) {
    error.value = '管理密码至少 4 位'
    return
  }
  try {
    await api.post('/api/admin/password', { password: adminPassword.value })
    adminPassword.value = ''
    hasPassword.value = true
    notice.value = '管理密码已设置，下次登录生效。'
  } catch (e) {
    error.value = e.message
  }
}

async function clearPassword() {
  error.value = ''
  notice.value = ''
  try {
    await api.post('/api/admin/password/clear')
    adminPassword.value = ''
    hasPassword.value = false
    notice.value = '管理密码已清除，现在访问后台无需登录。'
  } catch (e) {
    error.value = e.message
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div v-if="error" class="notice error">{{ error }}</div>
    <div v-if="notice" class="notice success">{{ notice }}</div>
    <div v-if="!config.api_id || !config.api_hash" class="notice warn">
      当前 Telegram API ID / Hash 尚未配置。程序已停留在管理后台等待配置，填写并保存后会自动重启下载器。
    </div>

    <div class="card">
      <h3>Telegram 与后台</h3>
      <p class="card-subtitle">连接 Telegram 和访问管理后台所需的基础信息。</p>
      <div class="form-grid">
        <div class="field">
          <label>API ID <Help tip="从 https://my.telegram.org/apps 获取的 api_id，必须填写。" /></label>
          <input v-model="config.api_id" />
        </div>
        <div class="field">
          <label>API Hash <Help tip="从 https://my.telegram.org/apps 获取的 api_hash，必须填写。" /></label>
          <input v-model="config.api_hash" />
        </div>
        <div class="field full">
          <label>Bot Token <Help tip="可选。只有需要用 Telegram Bot 提交下载任务时才填写。" /></label>
          <input v-model="config.bot_token" placeholder="123456:ABC..." />
        </div>
        <div class="field">
          <label>后台监听地址 <Help tip="0.0.0.0 表示允许局域网访问；127.0.0.1 表示仅本机访问。" /></label>
          <input v-model="config.web_host" />
        </div>
        <div class="field">
          <label>后台端口 <Help tip="浏览器访问后台的端口。修改后需要完整重启程序。" /></label>
          <input v-model="config.web_port" type="number" />
        </div>
        <div class="field">
          <label>语言 <Help tip="程序日志和 Bot 提示的语言，不影响后台界面中文显示。" /></label>
          <select v-model="config.language">
            <option value="EN">English</option>
            <option value="ZH">中文</option>
            <option value="RU">Russian</option>
            <option value="UA">Ukrainian</option>
          </select>
        </div>
        <div class="field">
          <label>后台管理密码 <Help tip="设置后登录后台需要输入密码；至少 4 位，单独保存。要取消密码保护，直接点“清除密码”，立即生效、无需重启。忘记密码无法登录时，可在 config.yaml 添加 reset_admin_password: true 并重启程序清除。" /></label>
          <div style="display: flex; gap: 10px; align-items: center">
            <input v-model="adminPassword" type="password" placeholder="至少 4 位" />
            <button class="btn" @click="savePassword">设置密码</button>
            <button v-if="hasPassword" class="btn danger" @click="clearPassword">清除密码</button>
          </div>
          <p v-if="hasPassword" class="field-hint">当前已启用密码保护，点击“清除密码”后访问后台将不再需要登录。</p>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>下载任务</h3>
      <p class="card-subtitle">控制同时下载多少个任务，以及下载前等待 Telegram 的时间。</p>
      <div class="form-grid">
        <div class="field">
          <label>最大并发下载任务 <Help tip="同时真正下载的任务数，范围 1-5。修改并保存后会自动重启下载任务。" /></label>
          <select v-model.number="config.max_download_task">
            <option v-for="n in 5" :key="n" :value="n">{{ n }} 个任务</option>
          </select>
        </div>
        <div class="field">
          <label>Telegram 连接超时（秒） <Help tip="连接 Telegram 时等待的最长时间。网络慢或代理较慢时可适当增大。" /></label>
          <input v-model.number="config.start_timeout" type="number" min="5" />
        </div>
        <div class="field">
          <label>秒传（复用本地相同文件） <Help tip="同一 Telegram 文件或内容指纹相同的本地文件不再重复下载，会自动生成硬链接或副本到目标文件名。" /></label>
          <select v-model="config.enable_instant_download">
            <option :value="true">开启</option>
            <option :value="false">关闭</option>
          </select>
        </div>
        <div class="field">
          <label>秒传指纹扫描最小文件（MB） <Help tip="旧文件没有 Telegram 文件 ID 时，只取前 1MB 内容做比对。小于该值的文件不扫描，避免为小文件额外请求网络。" /></label>
          <input v-model.number="instantMinMb" type="number" min="0" step="1" />
        </div>
        <div class="field">
          <label>隐藏文件名 <Help tip="开启后 Bot 和日志里不再显示完整文件名，适合分享场景。" /></label>
          <select v-model="config.hide_file_name">
            <option :value="false">显示</option>
            <option :value="true">隐藏</option>
          </select>
        </div>
        <div class="field">
          <label>跳过无音视频消息 <Help tip="开启后只下载音频/视频/文档，跳过纯文本消息。" /></label>
          <select v-model="config.drop_no_audio_video">
            <option :value="false">不跳过</option>
            <option :value="true">跳过</option>
          </select>
        </div>
        <div class="field">
          <label>保存纯文本消息 <Help tip="开启后会把没有媒体的文字消息保存为 txt 文件。" /></label>
          <select v-model="config.enable_download_txt">
            <option :value="false">关闭</option>
            <option :value="true">开启</option>
          </select>
        </div>
        <div class="field">
          <label>上传后删除本地文件 <Help tip="开启云上传后，上传成功是否删除本地已下载文件。" /></label>
          <select v-model="config.after_upload_telegram_delete">
            <option :value="true">删除</option>
            <option :value="false">保留</option>
          </select>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>保存位置与文件名</h3>
      <p class="card-subtitle">决定文件保存在哪里，以及目录和文件名怎么生成。</p>
      <div class="form-grid">
        <div class="field full">
          <label>保存根目录 <Help tip="所有下载文件的根目录，修改后需要完整重启程序。Docker 中请填容器内路径，默认是 /app/downloads；NAS 上的实际位置由 compose 的 volume 映射决定。" /></label>
          <input v-model="config.save_path" />
        </div>
        <div class="field full">
          <label>目录层级 <Help tip="逗号分隔。可用值：chat_title（聊天标题）、media_datetime（日期）、media_type（媒体类型）。" /></label>
          <input v-model="filePrefixText" />
        </div>
        <div class="field full">
          <label>文件名组成 <Help tip="逗号分隔。可用值：message_id（消息 ID）、file_name（文件名）、caption（说明文字）。" /></label>
          <input v-model="namePrefixText" />
        </div>
        <div class="field">
          <label>文件名分隔符 <Help tip="拼接文件名组成部分时使用的文字，默认是 ' - '。" /></label>
          <input v-model="config.file_name_prefix_split" />
        </div>
        <div class="field">
          <label>日期目录格式 <Help tip="用于 media_datetime 目录名。例如 %Y_%m 表示 2026_12。" /></label>
          <input v-model="config.date_format" placeholder="%Y_%m" />
        </div>
      </div>
    </div>

    <div class="card">
      <h3>下载内容</h3>
      <p class="card-subtitle">选择要下载的媒体类型、文件格式，以及要监听的频道。</p>
      <div class="form-grid">
        <div class="field full">
          <label>媒体类型 <Help tip="勾选需要下载的类型。取消勾选后该类型会被跳过。" /></label>
          <div class="checks">
            <label v-for="type in allMediaTypes" :key="type" class="check">
              <input type="checkbox" :value="type" v-model="mediaTypes" />
              {{ type }}
            </label>
          </div>
        </div>
        <div class="field">
          <label>音频格式 <Help tip="例如 mp3, m4a；填写 all 表示下载全部格式。" /></label>
          <input v-model="fileFormats.audio" />
        </div>
        <div class="field">
          <label>文档格式 <Help tip="例如 pdf, zip；填写 all 表示下载全部格式。" /></label>
          <input v-model="fileFormats.document" />
        </div>
        <div class="field">
          <label>视频格式 <Help tip="例如 mp4, mkv；填写 all 表示下载全部格式。" /></label>
          <input v-model="fileFormats.video" />
        </div>
        <div class="field full">
          <label>订阅频道 / 群组（JSON） <Help tip="数组形式。chat_id 必填；download_filter 可写过滤表达式；last_read_message_id 通常由程序自动维护，不建议手改。" /></label>
          <textarea v-model="chatText" spellcheck="false"></textarea>
          <div class="stat-hint" style="margin-top: 6px">
            示例：[{"chat_id": 123456, "download_filter": "", "last_read_message_id": 0}]
          </div>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>Bot 与消息处理</h3>
      <p class="card-subtitle">控制谁能使用 Bot，以及广告文字如何过滤或替换。</p>
      <div class="form-grid">
        <div class="field full">
          <label>允许使用 Bot 的用户 <Help tip="逗号分隔。用户名带 @，例如 @alice, @bob；留空则默认允许登录账号。" /></label>
          <input v-model="allowedUsersText" />
        </div>
        <div class="field">
          <label>转发频率限制（次/分钟） <Help tip="每分钟最多转发多少次，默认 33，通常不需要修改。" /></label>
          <input v-model.number="config.forward_limit" type="number" min="1" />
        </div>
        <div class="field full">
          <label>过滤广告关键词 <Help tip="逗号分隔。包含这些文字的消息会被跳过。" /></label>
          <input v-model="filterAdsText" />
        </div>
        <div class="field full">
          <label>替换广告关键词 <Help tip="逗号分隔。命中后会按 Bot 中配置的替换规则处理文字。" /></label>
          <input v-model="replaceAdsText" />
        </div>
        <div class="field full">
          <label>按频道添加广告文字（JSON） <Help tip="对象形式，键是目标聊天 ID，值是要追加的文字。例如：123456 对应 来源：频道。" /></label>
          <textarea v-model="groupText" spellcheck="false"></textarea>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>云上传（可选）</h3>
      <p class="card-subtitle">下载完成后可自动上传到 rclone 或阿里云盘；不需要就保持关闭。</p>
      <div class="form-grid">
        <div class="field">
          <label>启用云上传 <Help tip="开启后，下载完成的文件会继续上传到下方配置的云盘。" /></label>
          <select v-model="uploadDrive.enable_upload_file">
            <option :value="false">关闭</option>
            <option :value="true">开启</option>
          </select>
        </div>
        <div class="field">
          <label>上传方式 <Help tip="rclone 支持众多网盘；aligo 用于阿里云盘。" /></label>
          <select v-model="uploadDrive.upload_adapter">
            <option value="rclone">rclone</option>
            <option value="aligo">aligo</option>
          </select>
        </div>
        <div class="field">
          <label>rclone 可执行文件路径 <Help tip="使用 rclone 时填写，例如 /usr/bin/rclone 或 C:\\rclone\\rclone.exe。" /></label>
          <input v-model="uploadDrive.rclone_path" />
        </div>
        <div class="field">
          <label>远端目录 <Help tip="文件上传到网盘后的目标目录，例如 drive:Telegram。" /></label>
          <input v-model="uploadDrive.remote_dir" />
        </div>
        <div class="field">
          <label>上传前压缩 <Help tip="开启后会先把文件打包压缩再上传。" /></label>
          <select v-model="uploadDrive.before_upload_file_zip">
            <option :value="false">不压缩</option>
            <option :value="true">压缩</option>
          </select>
        </div>
        <div class="field">
          <label>上传后删除本地文件 <Help tip="上传成功后删除本地文件，节省磁盘空间。" /></label>
          <select v-model="uploadDrive.after_upload_file_delete">
            <option :value="false">保留</option>
            <option :value="true">删除</option>
          </select>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>代理</h3>
      <p class="card-subtitle">国内网络通常需要配置 SOCKS5 代理才能连接 Telegram。</p>
      <div class="form-grid">
        <div class="field">
          <label>协议 <Help tip="常见为 socks5；也可以使用 http 或 socks4。" /></label>
          <select v-model="config.proxy.scheme">
            <option>socks5</option>
            <option>socks4</option>
            <option>http</option>
          </select>
        </div>
        <div class="field">
          <label>地址 <Help tip="代理主机地址，例如 127.0.0.1。" /></label>
          <input v-model="config.proxy.hostname" />
        </div>
        <div class="field">
          <label>端口 <Help tip="代理端口，例如 10808。修改后需要完整重启程序。" /></label>
          <input v-model="config.proxy.port" type="number" />
        </div>
        <div class="field">
          <label>用户名（可选） <Help tip="代理需要认证时填写。" /></label>
          <input v-model="config.proxy.username" />
        </div>
        <div class="field">
          <label>密码（可选） <Help tip="代理需要认证时填写。" /></label>
          <input v-model="config.proxy.password" type="password" />
        </div>
      </div>
      <div class="proxy-test-bar">
        <button class="btn primary" :disabled="proxyBusy" @click="testProxy">
          {{ proxyBusy ? '测试中...' : '测试代理连通性' }}
        </button>
        <span class="proxy-test-hint">
          使用上方当前填写的代理测试，不会保存配置。国内检测 Cloudflare CN，国外检测 Appspot 与 X。
        </span>
      </div>
      <div v-if="proxyError" class="notice error">{{ proxyError }}</div>
      <div v-if="proxyResult" class="proxy-results">
        <div
          v-for="(item, key) in proxyResult.results"
          :key="key"
          class="proxy-result"
          :class="item.ok ? 'ok' : 'bad'"
        >
          <span class="proxy-result-name">{{ proxyLabel(key) }}</span>
          <span v-if="item.ok">
            IP {{ item.ip || '—' }}<span v-if="item.location"> · {{ item.location }}</span>
            · {{ item.latency_ms }} ms
          </span>
          <span v-else>
            失败 · {{ item.error || '未知错误' }} · {{ item.latency_ms }} ms
          </span>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>日志与调试</h3>
      <p class="card-subtitle">一般保持默认即可，排查问题时再调整。</p>
      <div class="form-grid">
        <div class="field">
          <label>日志级别 <Help tip="DEBUG 信息最详细；日常使用建议 INFO。" /></label>
          <select v-model="config.log_level">
            <option>DEBUG</option>
            <option>INFO</option>
            <option>WARNING</option>
            <option>ERROR</option>
          </select>
        </div>
        <div class="field">
          <label>开发服务器模式 <Help tip="开启后使用 Flask 开发服务器并输出访问日志；生产环境建议关闭。" /></label>
          <select v-model="config.debug_web">
            <option :value="true">开启</option>
            <option :value="false">关闭</option>
          </select>
        </div>
      </div>
      <div style="margin-top: 18px">
        <button class="btn primary" :disabled="busy" @click="save">
          {{ busy ? '保存中...' : '保存配置' }}
        </button>
      </div>
    </div>
  </div>
</template>
