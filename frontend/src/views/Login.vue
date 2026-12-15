<template>
  <div class="login-page">
    <el-card class="login-card">
      <h2 class="brand">🤖 NL2SQL 流式查询</h2>
      <p class="sub">ReAct 推理过程实时可见 · 思考 → 调工具 → SQL → 结果</p>

      <el-tabs v-model="mode" class="tabs">
        <el-tab-pane label="登录" name="login" />
        <el-tab-pane label="注册" name="register" />
      </el-tabs>

      <el-form size="large" @submit.prevent="submit">
        <el-form-item>
          <el-input v-model="form.username" placeholder="用户名（2~32位）" clearable />
        </el-form-item>
        <el-form-item>
          <el-input v-model="form.password" type="password" placeholder="密码（至少6位）"
                    show-password @keyup.enter="submit" />
        </el-form-item>
        <el-form-item v-if="mode === 'register'">
          <el-input v-model="form.confirm" type="password" placeholder="确认密码"
                    show-password @keyup.enter="submit" />
        </el-form-item>

        <!-- 蜜罐：对用户不可见，机器人若填了服务端直接拒 -->
        <input v-if="mode === 'register'" v-model="form.website" type="text"
               name="website" tabindex="-1" autocomplete="off"
               aria-hidden="true" class="honeypot" />

        <el-button type="primary" class="btn" :loading="loading"
                   :disabled="mode === 'register' && waiting" @click="submit">
          {{ submitLabel }}
        </el-button>
      </el-form>

      <p class="hint" v-if="mode === 'login'">
        演示账号：admin / 2769531645 · 没有账号点上方「注册」
      </p>
      <p class="hint" v-else-if="waiting">
        为防机器人，{{ waitSec }} 秒后可提交 · 各账户历史/数据源互相隔离
      </p>
      <p class="hint" v-else>注册成功自动登录 · 各账户历史/数据源互相隔离</p>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import api from '../api'

const router = useRouter()
const loading = ref(false)
const mode = ref('login')
const form = reactive({ username: 'admin', password: '', confirm: '', website: '' })

// ---- 注册挑战（防脚本秒提） ----
const challenge = reactive({ token: '', minInterval: 8, issuedAt: 0 })
const nowTick = ref(Date.now())
let tickTimer = null

const waitSec = computed(() => {
  if (mode.value !== 'register' || !challenge.issuedAt) return 0
  const left = challenge.minInterval - (nowTick.value - challenge.issuedAt) / 1000
  return left > 0 ? Math.ceil(left) : 0
})
const waiting = computed(() => waitSec.value > 0)

const submitLabel = computed(() => {
  if (mode.value === 'login') return '登 录'
  return waiting.value ? `请等待 ${waitSec.value}s` : '注 册'
})

async function fetchChallenge() {
  try {
    const { data } = await api.get('/auth/challenge')
    challenge.token = data.token
    challenge.minInterval = data.min_interval || 8
    challenge.issuedAt = Date.now()
    nowTick.value = challenge.issuedAt
  } catch { /* 拦截器已提示；提交时服务端会再校验 */ }
}

function startTick() {
  stopTick()
  tickTimer = setInterval(() => { nowTick.value = Date.now() }, 300)
}
function stopTick() {
  if (tickTimer) { clearInterval(tickTimer); tickTimer = null }
}

// 切到注册页：清空表单 + 签发挑战 + 启动倒计时
watch(mode, (m) => {
  form.password = ''
  form.confirm = ''
  form.website = ''
  if (m === 'register') {
    form.username = ''
    fetchChallenge()
    startTick()
  } else {
    form.username = 'admin'
    stopTick()
  }
})

async function login() {
  const { data } = await api.post('/auth/login', {
    username: form.username.trim(),
    password: form.password,
  })
  localStorage.setItem('nl2sql_token', data.access_token)
  localStorage.setItem('nl2sql_user', data.username || form.username.trim())
  localStorage.setItem('nl2sql_role', data.role || 'user')
  ElMessage.success('登录成功')
  router.push({ name: 'home' })
}

async function submit() {
  if (!form.username || !form.password) {
    return ElMessage.warning('请输入用户名和密码')
  }
  if (mode.value === 'register') {
    if (form.password.length < 6) return ElMessage.warning('密码至少6位')
    if (form.password !== form.confirm) return ElMessage.warning('两次密码不一致')
    if (waiting.value) return ElMessage.warning(`请等待 ${waitSec.value} 秒`)
    if (!challenge.token) await fetchChallenge()
  }
  loading.value = true
  try {
    if (mode.value === 'register') {
      await api.post('/auth/register', {
        username: form.username.trim(),
        password: form.password,
        website: form.website || '',              // 蜜罐（正常恒空）
        challenge_token: challenge.token,
      })
      await login()                               // 注册成功 → 自动登录
      stopTick()
    } else {
      await login()
    }
  } catch {
    // 4xx 由拦截器提示；挑战过期则重新签发便于重试
    if (mode.value === 'register') fetchChallenge()
  } finally {
    loading.value = false
  }
}

onBeforeUnmount(stopTick)
</script>

<style scoped>
.login-page {
  height: 100vh; display: flex; align-items: center; justify-content: center;
  background: url('/nl2.jpg') center / cover no-repeat;
}
/* 登录/注册卡片：仅边框勾勒；上半段磨砂、下半段透明（渐变） */
.login-card {
  width: 400px; padding: 10px 24px 20px;
  position: relative;
  isolation: isolate;            /* 让伪元素的 z-index:-1 只在卡片内生效 */
  background: transparent;
  border: 1px solid rgba(255, 255, 255, 0.55);
  border-radius: 8px;
  box-shadow: 0 2px 16px rgba(0, 0, 0, 0.25);
}
/* 磨砂层：背景色与模糊都从上往下渐隐 */
.login-card::before {
  content: "";
  position: absolute;
  inset: 0;
  z-index: -1;
  border-radius: inherit;
  pointer-events: none;
  background: linear-gradient(180deg,
    rgba(15, 23, 42, 0.45) 0%,
    rgba(15, 23, 42, 0.18) 55%,
    rgba(15, 23, 42, 0.02) 100%);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  -webkit-mask-image: linear-gradient(180deg, #000 0%, #000 40%, transparent 95%);
  mask-image: linear-gradient(180deg, #000 0%, #000 40%, transparent 95%);
}
/* 文字提亮，保证在浅背景图上也看得清 */
.brand { text-align: center; font-size: 22px; margin-bottom: 6px; color: #fff; text-shadow: 0 1px 4px rgba(0,0,0,0.6); }
.sub { text-align: center; color: #dbeafe; font-size: 13px; margin-bottom: 8px; text-shadow: 0 1px 3px rgba(0,0,0,0.5); }
.tabs { margin-bottom: 8px; }
.btn { width: 100%; }
.hint { text-align: center; color: #e2e8f0; font-size: 12px; margin-top: 12px; text-shadow: 0 1px 3px rgba(0,0,0,0.5); }
/* 蜜罐：视觉隐藏但仍在 DOM（不用 display:none，部分脚本会跳过） */
.honeypot {
  position: absolute; left: -9999px; top: auto; width: 1px; height: 1px;
  overflow: hidden; opacity: 0; border: 0; padding: 0; margin: 0;
}
</style>
