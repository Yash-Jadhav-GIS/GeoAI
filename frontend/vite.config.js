import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  test: {
    exclude: ['tests/e2e/**', 'node_modules/**'],
  },
  server: {
    port: 5173,
    proxy: {
      '/geoagent': 'http://localhost:8001',
      '/health': 'http://localhost:8001',
    },
  },
})
