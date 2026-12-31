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

export const adminListUsers = () => api.get('/admin/users')
export const adminCreateUser = (payload) => api.post('/admin/users', payload)
export const adminUpdateUserRole = (username, role) =>
  api.patch(`/admin/users/${encodeURIComponent(username)}/role`, { role })
export const adminUpdateUserStatus = (username, disabled) =>
  api.patch(`/admin/users/${encodeURIComponent(username)}/status`, { disabled })
export const adminResetUserPassword = (username, new_password) =>
  api.post(`/admin/users/${encodeURIComponent(username)}/reset-password`, { new_password })
export const adminDeleteUser = (username) =>
  api.delete(`/admin/users/${encodeURIComponent(username)}`)

// P1/P2 新增：Schema 浏览器、CSV 导出、Few-shot 反馈、语义字典、收藏查询、CSV 建库
export const fetchSchemaBrowser = (datasourceId = null) =>
  api.get('/schema', { params: datasourceId != null ? { datasource_id: datasourceId } : {} })

export const exportQueryCsv = (sql, datasourceId = null) =>
  api.post('/export', { sql, datasource_id: datasourceId }, { responseType: 'blob' })

export const submitQueryFeedback = (question, sql, datasourceId = null) =>
  api.post('/feedback', { question, sql, datasource_id: datasourceId })

export const listSemanticRules = (datasourceId = null) =>
  api.get('/semantic', { params: datasourceId != null ? { datasource_id: datasourceId } : {} })
export const addSemanticRule = (payload) => api.post('/semantic', payload)
export const deleteSemanticRule = (id) => api.delete(`/semantic/${id}`)

export const listSavedQueries = () => api.get('/saved-queries')
export const addSavedQuery = (payload) => api.post('/saved-queries', payload)
export const deleteSavedQuery = (id) => api.delete(`/saved-queries/${id}`)

export const uploadCsvSchema = (csv_text, table_name = 'uploaded_data') =>
  api.post('/schema/upload-csv', { csv_text, table_name })

export const uploadDuckdbFile = (file, name = '') => {
  const fd = new FormData()
  fd.append('file', file)
  if (name) fd.append('name', name)
  return api.post('/duckdb/upload', fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 60000,
  })
}

export const transcribeAudio = (blob, filename = 'voice.webm') => {
  const fd = new FormData()
  fd.append('file', blob, filename)
  return api.post('/asr', fd, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 30000,
  })
}

export const previewDatasource = (id, limit = 5) =>
  api.get(`/datasources/${id}/preview`, { params: { limit } })

export default api
