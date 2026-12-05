import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

const frameHeaders = {
  'X-Frame-Options': 'DENY',
  'Content-Security-Policy': "frame-ancestors 'none'",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
}

export default defineConfig({
  plugins: [vue()],
  server: {
    headers: frameHeaders,
    proxy: {
      '/health': { target: 'http://127.0.0.1:8000', timeout: 10_000 },
      '/api': { target: 'http://127.0.0.1:8000', timeout: 70_000 },
    },
  },
  preview: {
    headers: frameHeaders,
  },
})
