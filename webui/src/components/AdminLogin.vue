<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'

const password = ref('')
const error = ref('')
const busy = ref(false)
const hasPassword = ref(true)

onMounted(async () => {
  try {
    const data = await api.get('/api/admin/password/status')
    hasPassword.value = data.has_password
  } catch (_) {
    hasPassword.value = true
  }
})

async function submit() {
  error.value = ''
  busy.value = true
  try {
    await api.post('/login', { password: password.value })
    window.location.href = '/'
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <div class="card login-card">
      <h2>Telegram Media Downloader</h2>
      <p>{{ hasPassword ? '请输入管理后台密码' : '当前未设置管理密码，请设置后再进入' }}</p>

      <div v-if="error" class="notice error">{{ error }}</div>

      <form @submit.prevent="submit">
        <div class="field">
          <label>管理密码</label>
          <input v-model="password" type="password" autocomplete="current-password" autofocus />
        </div>
        <div style="margin-top: 18px">
          <button class="btn primary" type="submit" :disabled="busy || !password">
            {{ busy ? '登录中...' : '进入后台' }}
          </button>
        </div>
      </form>
    </div>
  </div>
</template>
