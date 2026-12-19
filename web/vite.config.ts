import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { fileURLToPath } from 'node:url'

// With Compose, keep FastAPI private and route Vite through the loopback-only
// dashboard gateway. Set RESEARCH_API_URL to a native FastAPI URL for native runs.
const directApiTarget = process.env.RESEARCH_API_URL
const target = directApiTarget || 'http://127.0.0.1:8501'
const apiProxy = () => ({
  target,
  changeOrigin: true,
  ...(directApiTarget ? { rewrite: (path: string) => path.replace(/^\/api/, '') } : {}),
})
const proxy = {
  '/api/research': apiProxy(),
  '/api/chat': apiProxy(),
  '/api/resources': apiProxy(),
  '/api/auth': apiProxy(),
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: { proxy },
  preview: { proxy },
})
