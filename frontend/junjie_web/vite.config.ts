import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5178,
    strictPort: true,
    // 浏览器验收脚本与截图不参与前端热更新；避免原子写入临时文件触发文件监听异常。
    watch: { ignored: ['**/scripts/**', '**/e2e-artifacts/**'] },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8005',
        changeOrigin: false,
      },
    },
  },
  preview: {
    host: '127.0.0.1',
    port: 4178,
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8005',
        changeOrigin: false,
      },
    },
  },
})
