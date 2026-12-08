import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  // The Plotly chunk (~390 kB gzip) is loaded only by pages with charts.
  build: { chunkSizeWarningLimit: 1300 },
  server: {
    port: 5173,
    proxy: { '/api': 'http://localhost:8000' },
  },
})
