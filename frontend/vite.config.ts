import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  // Keep the browser's Host header: the API refuses writes from another origin.
  server: { proxy: { '/api': { target: 'http://127.0.0.1:8010', changeOrigin: false } } },
});
