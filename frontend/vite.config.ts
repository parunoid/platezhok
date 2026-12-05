import type { IncomingMessage, ServerResponse } from 'node:http'

import vue from '@vitejs/plugin-vue'
import type { PreviewServer, ViteDevServer } from 'vite'
import { defineConfig } from 'vite'

function securityHeaders() {
  return {
    name: 'security-headers',
    configureServer(server: ViteDevServer) {
      server.middlewares.use(applySecurityHeaders)
    },
    configurePreviewServer(server: PreviewServer) {
      server.middlewares.use(applySecurityHeaders)
    },
  }
}

function applySecurityHeaders(req: IncomingMessage, res: ServerResponse, next: () => void) {
  const url = req.url ?? ''
  if (!url.startsWith('/support')) {
    res.setHeader('X-Frame-Options', 'DENY')
    res.setHeader('Content-Security-Policy', "frame-ancestors 'none'")
  }
  res.setHeader('X-Content-Type-Options', 'nosniff')
  res.setHeader('Referrer-Policy', 'no-referrer')
  next()
}

export default defineConfig({
  plugins: [vue(), securityHeaders()],
  server: {
    proxy: {
      '/health': { target: 'http://127.0.0.1:8000', timeout: 10_000 },
      '/api': { target: 'http://127.0.0.1:8000', timeout: 70_000 },
      '/support': { target: 'http://127.0.0.1:8000', timeout: 10_000 },
    },
  },
})
