<template>
  <div class="login-page">
    <div class="login-card">
      <div class="lc-head">
        <div class="lc-logo">N</div>
        <h2 class="brand">NL2SQL <span class="brand-sub">流式查询</span></h2>
      </div>
      <p class="sub">ReAct 推理过程实时可见 · 思考 → 调工具 → SQL → 结果</p>

      <!-- 登录 / 注册切换 -->
      <div class="seg">
        <button type="button" :class="{ on: mode === 'login' }" @click="mode = 'login'">登录</button>
        <button type="button" :class="{ on: mode === 'register' }" @click="mode = 'register'">注册</button>
      </div>

      <el-form size="large" class="login-form" @submit.prevent="submit">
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

        <button type="button" class="btn primary block lg" :disabled="loading || (mode === 'register' && waiting)"
                @click="submit">
          <span v-if="loading" class="dotspin"></span>
          {{ submitLabel }}
        </button>
      </el-form>

      <p class="hint" v-if="mode === 'login'">
        演示账号：admin / 2769531645 · 没有账号点上方<span class="nw">「注册」</span>
      </p>
      <p class="hint" v-else-if="waiting">
        为防机器人，{{ waitSec }} 秒后可提交 · 各账户历史/数据源互相隔离
      </p>
      <p class="hint" v-else>注册成功自动登录 · 各账户历史/数据源互相隔离</p>
    </div>
    <div class="login-foot">NL2SQL · 自然语言查库</div>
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
  min-height: 100dvh;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  padding: 24px 16px calc(24px + env(safe-area-inset-bottom));
  position: relative; overflow: hidden;
  background:
    radial-gradient(900px 500px at 85% -10%, rgba(91, 124, 250, .18), transparent 60%),
    radial-gradient(700px 420px at 0% 100%, rgba(138, 162, 255, .08), transparent 60%),
    var(--bg);
}
/* 背景图弱化为氛围底纹，保证暗色卡片可读 */
.login-page::before {
  content: ""; position: absolute; inset: 0;
  background: url('/nl2.jpg') center / cover no-repeat;
  opacity: .16; filter: saturate(.85);
  pointer-events: none;
}
.login-card {
  position: relative; z-index: 1;
  width: min(400px, 100%);
  background: rgba(21, 24, 35, .86);
  border: 1px solid var(--line);
  border-radius: 20px;
  padding: 26px 24px 22px;
  box-shadow: 0 24px 60px rgba(0, 0, 0, .45);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}
.lc-head { display: flex; align-items: center; gap: 12px; margin-bottom: 8px; }
.lc-logo {
  width: 40px; height: 40px; border-radius: 12px; flex: none;
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  display: flex; align-items: center; justify-content: center;
  font-weight: 800; font-size: 18px; color: #fff;
  box-shadow: 0 8px 22px rgba(91, 124, 250, .35);
}
.brand { font-size: 19px; font-weight: 700; letter-spacing: .5px; color: var(--text); }
.brand-sub { color: var(--muted); font-weight: 500; font-size: 13px; margin-left: 4px; letter-spacing: 0; }
.sub { color: var(--muted); font-size: 12px; line-height: 1.55; margin-bottom: 16px; }

.seg {
  display: flex; background: rgba(255, 255, 255, .05);
  border: 1px solid var(--line); border-radius: 12px; padding: 3px;
  margin-bottom: 16px;
}
.seg button {
  flex: 1; padding: 9px 0; border: none; background: transparent;
  color: var(--muted); font-size: 13.5px; font-weight: 600;
  cursor: pointer; border-radius: 9px; transition: background .15s, color .15s;
}
.seg button.on { background: var(--accent); color: #fff; box-shadow: 0 5px 14px rgba(91, 124, 250, .35); }

.login-form :deep(.el-form-item) { margin-bottom: 12px; }
.login-form :deep(.el-input__wrapper) { padding: 4px 12px; border-radius: 11px !important; }
.login-form :deep(.el-input__inner) { height: 36px; font-size: 14.5px; }
.btn.lg { padding: 13px 16px; font-size: 15px; border-radius: 12px; margin-top: 2px; }
.hint { text-align: center; color: var(--muted); font-size: 12px; margin-top: 14px; line-height: 1.6; }
.nw { white-space: nowrap; }
.login-foot { position: relative; z-index: 1; margin-top: 16px; color: var(--dim); font-size: 11.5px; letter-spacing: 1.2px; }

/* 蜜罐：视觉隐藏但仍在 DOM（不用 display:none，部分脚本会跳过） */
.honeypot {
  position: absolute; left: -9999px; top: auto; width: 1px; height: 1px;
  overflow: hidden; opacity: 0; border: 0; padding: 0; margin: 0;
}

@media (max-width: 560px) {
  .login-card { padding: 22px 18px 18px; border-radius: 18px; }
  .brand { font-size: 17px; }
  .sub { font-size: 11.5px; }
  .lc-logo { width: 36px; height: 36px; border-radius: 11px; font-size: 16px; }
}
</style>
