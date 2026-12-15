import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';

const sidecarHost = `127.0.0.1:${process.env.ED_PORT || '18765'}`;

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    proxy: {
      '/api': {
        target: `http://${sidecarHost}`,
        changeOrigin: true,
      },
      '/ws': {
        target: `ws://${sidecarHost}`,
        ws: true,
      },
    },
  },
  build: {
    target: 'esnext',
  },
});
