import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const backend = process.env.TERRAFORGE_BACKEND ?? 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { '/api': backend } },
  preview: { port: 4173, proxy: { '/api': backend } },
  test: { environment: 'node', include: ['src/**/*.test.ts'] },
});
