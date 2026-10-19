import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 3000,
    host: true,
    proxy: {
      '/media': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  // The dev proxy above must NOT follow us into `vite preview`: preview stands
  // in for Cloudflare, and there every file has to come from dist/. Inheriting
  // it silently served missing media straight from the live backend, so the
  // demo looked complete locally while 404ing in production.
  preview: {
    port: 4173,
    proxy: {},
  },
})
