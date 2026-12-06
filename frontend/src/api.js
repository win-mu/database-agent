import axios from 'axios'
import router from './router'
import { ElMessage } from 'element-plus'

const api = axios.create({ baseURL: '/api', timeout: 15000 })

// 请求自动带 token
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('nl2sql_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

// 401 统一处理（登录接口本身除外，它的错误由页面提示）
api.interceptors.response.use(
  (resp) => resp,
  (err) => {
    const status = err.response?.status
    const msg = err.response?.data?.detail || '请求失败'
    const isLoginReq = err.config?.url?.includes('/auth/login')
    if (status === 401 && !isLoginReq) {
      localStorage.removeItem('nl2sql_token')
      router.push({ name: 'login' })
      ElMessage.error('登录已过期，请重新登录')
    } else if (isLoginReq) {
      ElMessage.error(typeof msg === 'string' ? msg : '用户名或密码错误')
    } else {
      ElMessage.error(typeof msg === 'string' ? msg : '请求失败')
    }
    return Promise.reject(err)
  }
)

export default api
