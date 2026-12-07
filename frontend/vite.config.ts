import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // `npm run dev` serves the UI; the API comes from a running `tracker serve`. Set TRACKER_PORT
    // when `[server] port` in config.toml is not 8000. The server refuses changes from this page
    // until its origin is in `[server] dev_origins`; with `[server] token`, open the link of
    // `tracker url` once in the browser (docs/development.md).
    proxy: { '/api': `http://127.0.0.1:${process.env.TRACKER_PORT ?? '8000'}` },
  },
})
