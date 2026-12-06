<template>
  <div class="login-page">
    <el-card class="login-card">
      <h2 class="brand">🤖 NL2SQL 流式查询</h2>
      <p class="sub">ReAct 推理过程实时可见 · 思考 → 调工具 → SQL → 结果</p>
      <el-form size="large" @submit.prevent="doLogin">
        <el-form-item>
          <el-input v-model="form.username" placeholder="用户名" clearable />
        </el-form-item>
        <el-form-item>
          <el-input v-model="form.password" type="password" placeholder="密码"
                    show-password @keyup.enter="doLogin" />
        </el-form-item>
        <el-button type="primary" class="btn" :loading="loading" @click="doLogin">
          登 录
        </el-button>
      </el-form>
      <p class="hint">演示账号：admin / admin123</p>
    </el-card>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import api from '../api'

const router = useRouter()
const loading = ref(false)
const form = reactive({ username: 'admin', password: '' })

async function doLogin() {
  if (!form.username || !form.password) return ElMessage.warning('请输入用户名和密码')
  loading.value = true
  try {
    const { data } = await api.post('/auth/login', {
      username: form.username.trim(),
      password: form.password,
    })
    localStorage.setItem('nl2sql_token', data.access_token)
    ElMessage.success('登录成功')
    router.push({ name: 'home' })
  } catch {
    // 401 由拦截器提示，这里只关 loading
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page {
  height: 100vh; display: flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
}
.login-card { width: 400px; padding: 10px 24px 20px; }
.brand { text-align: center; font-size: 22px; margin-bottom: 6px; }
.sub { text-align: center; color: #94a3b8; font-size: 13px; margin-bottom: 24px; }
.btn { width: 100%; }
.hint { text-align: center; color: #64748b; font-size: 12px; margin-top: 12px; }
</style>
