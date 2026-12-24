import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import App from './App.vue'
import router from './router'
import './style.css'

// 全局启用暗色主题（配合 style.css 的令牌覆盖）
document.documentElement.classList.add('dark')

createApp(App).use(router).use(ElementPlus, { locale: zhCn }).mount('#app')
