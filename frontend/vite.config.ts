
import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const live = env.VITE_PUBLIC_API_URL && env.VITE_DATA_MODE !== 'local' && env.VITE_DATA_MODE !== 'recorded'
    ? new URL(env.VITE_PUBLIC_API_URL)
    : null;
  const target = live?.origin ?? (env.VITE_DATA_MODE === 'aws' ? 'http://127.0.0.1:8787' : 'http://127.0.0.1:8000');
  const proxy = {
    '/bridge': {
      target,
      changeOrigin: true,
      rewrite: (path: string) => (live?.pathname.replace(/\/$/, '') ?? '') + path.slice('/bridge'.length),
    },
    ...(live && { '/live-api/': {
      target: live.origin,
      changeOrigin: true,
      rewrite: (path: string) => live.pathname.replace(/\/$/, '') + path.slice('/live-api'.length),
    } }),
  };

  return {
    plugins: [react()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy,
    },
    preview: {
      host: '127.0.0.1',
      port: 4173,
      strictPort: true,
      proxy,
    },
  };
});
