import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  build: {
    // 目标设为 esnext + terser 压缩：
    // 避免 esbuild 0.21/0.25 在部分 Windows 环境清理大临时文件时报 EACCES（Vite 会改用 terser 压缩）
    target: 'esnext',
    minify: 'terser',
    terserOptions: {
      compress: { drop_debugger: true },
      format: { comments: false },
    },
  },
  server: {
    port: 5173,
    proxy: {
      // 开发环境把 /api 与 /health 转发到后端
      '/api': { target: 'http://localhost:8000', changeOrigin: true },
      '/health': { target: 'http://localhost:8000', changeOrigin: true },
    },
  },
})
