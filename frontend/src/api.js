import axios from 'axios'
import router, { goPortalLogin } from './router'
import { ElMessage } from 'element-plus'

const api = axios.create({ baseURL: '/api', timeout: 15000 })

// 请求自动带 token
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('nl2sql_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

// 401 统一处理（登录/注册接口的错误由页面提示，不跳转）
api.interceptors.response.use(
  (resp) => resp,
  (err) => {
    const status = err.response?.status
    const msg = err.response?.data?.detail || '请求失败'
    const url = err.config?.url || ''
    const isAuthPageReq = url.includes('/auth/login') || url.includes('/auth/register')
    if (status === 401 && !isAuthPageReq) {
      localStorage.removeItem('nl2sql_token')
      localStorage.removeItem('nl2sql_user')
      localStorage.removeItem('nl2sql_role')
      if (import.meta.env.DEV) router.push({ name: 'login' })
      else goPortalLogin()
      ElMessage.error('登录已过期，请重新登录')
    } else if (isAuthPageReq) {
      ElMessage.error(typeof msg === 'string' ? msg : '用户名或密码错误')
    } else {
      ElMessage.error(typeof msg === 'string' ? msg : '请求失败')
    }
    return Promise.reject(err)
  }
)

export default api
