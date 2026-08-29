import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // FastAPI backend: `uv run uvicorn market_lab.dashboard_api.app:app --reload --port 8000`
      '/api': 'http://localhost:8000',
    },
  },
})
