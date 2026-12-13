<script setup>
import { onMounted, onUnmounted, ref, watch } from 'vue'
import QRCode from 'qrcode'
import { api } from '../api'

const emit = defineEmits(['refresh'])
const props = defineProps({ pingTick: { type: Number, default: 0 } })

const tab = ref('qr')
const authorized = ref(false)
const userInfo = ref(null)
const authUserId = ref(null)
const accountValid = ref(null)
const invalidReason = ref('')
const qrUrl = ref('')
const qrLoginUrl = ref('')
const qrWebUrl = ref('')
const qrStatus = ref('')
const phone = ref('')
const code = ref('')
const password = ref('')
const needPassword = ref(false)
const hint = ref('')
const error = ref('')
const notice = ref('')
const busy = ref(false)
let timer = null

async function refreshAuth() {
  try {
    const data = await api.get('/api/auth/status')
    authorized.value = data.authorized
    userInfo.value = data.user || null
    authUserId.value = data.user_id || null
    accountValid.value = data.account_valid
    invalidReason.value = data.account_valid === false
      ? (data.invalid_reason || data.reason || 'session_expired')
      : ''
    if (data.authorized) stopPolling()
  } catch (e) {
    error.value = e.message
  }
}

watch(() => props.pingTick, () => refreshAuth())

function stopPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

async function startQr() {
  error.value = ''
  qrStatus.value = '正在生成二维码...'
  busy.value = true
  try {
    const data = await api.post('/api/auth/qr/start')
    // Telegram's scanner only recognises the tg://login deep link, not the
    // https://t.me/login/... fallback URL.
    qrUrl.value = await QRCode.toDataURL(data.url, {
      width: 260,
      margin: 2,
      color: { dark: '#000000', light: '#ffffff' },
    })
    qrLoginUrl.value = data.url
    qrWebUrl.value = data.web_url
    qrStatus.value = '等待手机 Telegram 扫码...'
    stopPolling()
    timer = setInterval(pollQr, 2500)
  } catch (e) {
    error.value = e.message
    qrStatus.value = ''
  } finally {
    busy.value = false
  }
}

async function pollQr() {
  try {
    const data = await api.get('/api/auth/qr/status')
    if (data.status === 'success') {
      stopPolling()
      qrStatus.value = '登录成功'
      await refreshAuth()
      emit('refresh')
    } else if (data.status === 'error') {
      stopPolling()
      qrStatus.value = ''
      error.value = data.message || '二维码已失效'
    } else if (data.url && data.url !== qrLoginUrl.value) {
      // Token rotated: regenerate from the tg:// deep link again.
      qrLoginUrl.value = data.url
      qrWebUrl.value = data.web_url
      qrUrl.value = await QRCode.toDataURL(data.url, {
        width: 260,
        margin: 2,
        color: { dark: '#000000', light: '#ffffff' },
      })
      qrStatus.value = '二维码已刷新，请重新扫码'
    }
  } catch (e) {
    stopPolling()
    error.value = e.message
  }
}

async function sendCode() {
  error.value = ''
  needPassword.value = false
  busy.value = true
  try {
    const data = await api.post('/api/auth/phone/send', { phone_number: phone.value })
    hint.value = `验证码已通过 ${data.type} 发送`
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function verifyCode() {
  error.value = ''
  busy.value = true
  try {
    const data = await api.post('/api/auth/phone/verify', {
      code: code.value,
      password: password.value || null,
    })
    if (data.need_password) {
      needPassword.value = true
      hint.value = `需要两步验证密码${data.hint ? `（提示：${data.hint}）` : ''}`
    } else {
      await refreshAuth()
      emit('refresh')
    }
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function logoutTelegram() {
  if (!window.confirm('确定退出 Telegram 登录吗？需要重新扫码或输入验证码。')) return
  error.value = ''
  try {
    await api.post('/api/auth/logout')
    notice.value = '已发送退出指令，程序正在重启并进入登录状态'
    setTimeout(() => window.location.reload(), 6000)
  } catch (e) {
    error.value = e.message
  }
}

onMounted(refreshAuth)
onUnmounted(stopPolling)
</script>

<template>
  <div>
    <div v-if="error" class="notice error">{{ error }}</div>
    <div v-if="notice" class="notice success">{{ notice }}</div>

    <div v-if="authorized" class="card">
      <h3>Telegram 已登录</h3>
      <div class="notice success">
        当前账号：{{ userInfo?.first_name || userInfo?.username || userInfo?.id || authUserId || '未知' }}
        <span v-if="userInfo?.username"> (@{{ userInfo.username }})</span>
        <span v-if="userInfo?.phone"> · {{ userInfo.phone }}</span>
        <span v-if="userInfo?.id"> · ID {{ userInfo.id }}</span>
        <span v-else-if="authUserId"> · ID {{ authUserId }}</span>
      </div>
      <div v-if="!userInfo && accountValid !== false" class="notice warn">
        本地 Session 已存在，但尚未从 Telegram 获取账号资料。可能是程序刚启动或网络暂时不可达；点击顶部「测试 Telegram 连通」可重新验证。
      </div>
      <p class="card-subtitle">无需重复登录。如需切换账号，点击下方按钮退出，程序会自动清除 session 并重启到登录页。</p>
      <button class="btn danger" @click="logoutTelegram">退出 Telegram 登录</button>
    </div>

    <template v-else>
      <div v-if="invalidReason" class="notice error">
        已保存的 Telegram Session 已被服务器拒绝（{{ invalidReason }}），请重新扫码或输入验证码登录。
      </div>
      <div class="notice warn">
        程序正在等待 Telegram 授权。完成登录后下载任务会自动继续启动。
      </div>

      <div class="card">
        <div class="tabs">
          <button class="tab" :class="{ active: tab === 'qr' }" @click="tab = 'qr'">二维码登录</button>
          <button class="tab" :class="{ active: tab === 'phone' }" @click="tab = 'phone'">手机号登录</button>
        </div>

        <div v-if="tab === 'qr'" class="qr-wrap">
          <div class="qr-box">
            <img v-if="qrUrl" :src="qrUrl" alt="Telegram QR code" />
            <span v-else style="color: var(--muted); font-size: 13px">未生成</span>
          </div>
          <div class="qr-steps">
            <p><b>1.</b> 点击「生成二维码」</p>
            <p><b>2.</b> 打开手机 Telegram → 设置 → 设备 / 已登录设备 → 扫码登录</p>
            <p><b>3.</b> 扫码并在手机上确认，页面会自动检测登录状态</p>
            <p v-if="qrStatus" class="notice info" style="margin-top: 10px">{{ qrStatus }}</p>
            <p v-if="qrWebUrl" style="margin-top: 10px; font-size: 12px; word-break: break-all">
              <a :href="qrWebUrl" target="_blank">在手机端打开登录链接</a>
            </p>
            <button class="btn primary" style="margin-top: 16px" :disabled="busy" @click="startQr">
              {{ busy ? '生成中...' : '生成二维码' }}
            </button>
          </div>
        </div>

        <div v-else class="form-grid">
          <div class="field full">
            <label>手机号（带国家区号，例如 +8613...）</label>
            <input v-model="phone" placeholder="+8613000000000" />
          </div>
          <div class="field">
            <button class="btn primary" :disabled="busy || !phone" @click="sendCode">发送验证码</button>
          </div>
          <div class="field full">
            <label>验证码</label>
            <input v-model="code" placeholder="Telegram 收到的验证码" />
          </div>
          <div v-if="needPassword" class="field full">
            <label>两步验证密码</label>
            <input v-model="password" type="password" placeholder="可选，仅在需要时填写" />
          </div>
          <div class="field full">
            <button class="btn primary" :disabled="busy || !code" @click="verifyCode">确认登录</button>
          </div>
          <div v-if="hint" class="notice info full">{{ hint }}</div>
        </div>
      </div>
    </template>
  </div>
</template>
