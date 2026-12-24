import { createRouter, createWebHashHistory } from 'vue-router'

// Hash 模式：静态托管无需服务端 SPA 回退，部署到任何静态服务器都能跑
// 生产环境：账户登录由门户统一负责（两个项目共用 / 下的登录页），SQL 不单独展示登录页
export function goPortalLogin() {
  window.location.replace('/')
}

const routes = [
  { path: '/login', name: 'login', component: () => import('./views/Login.vue') },
  { path: '/', name: 'home', component: () => import('./views/Home.vue') },
]

const router = createRouter({ history: createWebHashHistory(), routes })

router.beforeEach((to) => {
  const token = localStorage.getItem('nl2sql_token')
  if (import.meta.env.DEV) {
    // 本地开发保留 SQL 自己的登录页便于调试
    if (to.name !== 'login' && !token) return { name: 'login' }
    if (to.name === 'login' && token) return { name: 'home' }
    return
  }
  // 线上共用登录：无 token 或显式访问 /login 时回到门户登录页
  if (to.name === 'login') {
    if (token) return { name: 'home' }
    goPortalLogin()
    return false
  }
  if (!token) {
    goPortalLogin()
    return false
  }
})

export default router
