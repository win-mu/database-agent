import { createRouter, createWebHashHistory } from 'vue-router'

// Hash 模式：静态托管无需服务端 SPA 回退，部署到任何静态服务器都能跑
const routes = [
  { path: '/login', name: 'login', component: () => import('./views/Login.vue') },
  { path: '/', name: 'home', component: () => import('./views/Home.vue') },
]

const router = createRouter({ history: createWebHashHistory(), routes })

router.beforeEach((to) => {
  const token = localStorage.getItem('nl2sql_token')
  if (to.name !== 'login' && !token) return { name: 'login' }
  if (to.name === 'login' && token) return { name: 'home' }
})

export default router
