import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

// The backend (FastAPI, 127.0.0.1 only) serves the build output `frontend/dist`.
const backend = process.env.FOLIOSIMLAB_BACKEND ?? 'http://127.0.0.1:8765'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      '@brand': fileURLToPath(new URL('../assets/brand', import.meta.url)),
    },
  },
  server: {
    host: '127.0.0.1',
    fs: { allow: ['..'] }, // assets/brand/ lives next to frontend/
    proxy: { '/api': { target: backend, changeOrigin: false } },
  },
  // No proxy in `vite preview` (the browser tests): it must not reach a running app.
  preview: { proxy: {} },
  build: { outDir: 'dist', emptyOutDir: true },
  test: { environment: 'jsdom', include: ['tests/**/*.test.ts'] },
})
