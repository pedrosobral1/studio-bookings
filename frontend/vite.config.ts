import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Node's process, typed here so the browser-only tsconfig needs no @types/node.
declare const process: { env: Record<string, string | undefined> };

export default defineConfig({
  plugins: [react()],
  // Keep the browser's Host header: the API refuses writes from another origin.
  // API_PORT must match the backend's --port (default 8010).
  server: { proxy: { '/api': { target: `http://127.0.0.1:${process.env.API_PORT ?? '8010'}`, changeOrigin: false } } },
});
