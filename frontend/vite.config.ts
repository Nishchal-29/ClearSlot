
import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import type { Connect } from 'vite';

const loopbackPlanning: Connect.NextHandleFunction = (request, response, next) => {
  const { url, headers, socket } = request as {
    url?: string; headers: { host?: string; origin?: string }; socket: { remoteAddress?: string };
  };
  if (!url?.startsWith('/planner-api/')) return next();
  const loopback = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1']);
  const localHost = /^(localhost|127\.0\.0\.1):(5173|4173)$/.test(headers.host ?? '');
  const sameOrigin = !headers.origin || headers.origin === `http://${headers.host}`;
  if (localHost && sameOrigin && loopback.has(socket.remoteAddress ?? '')) return next();
  response.writeHead(403).end();
};

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const live = env.VITE_PUBLIC_API_URL && env.VITE_DATA_MODE !== 'local' && env.VITE_DATA_MODE !== 'recorded'
    ? new URL(env.VITE_PUBLIC_API_URL)
    : null;
  const target = live?.origin ?? (env.VITE_DATA_MODE === 'aws' ? 'http://127.0.0.1:8787' : 'http://127.0.0.1:8000');
  const proxy = {
    '/planner-api/': {
      target: 'http://127.0.0.1:8000',
      changeOrigin: true,
      rewrite: (path: string) => path.slice('/planner-api'.length),
    },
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
    plugins: [react(), {
      name: 'local-conversation',
      configureServer(server) {
        server.middlewares.use(loopbackPlanning);
      },
      configurePreviewServer(server) {
        server.middlewares.use(loopbackPlanning);
      },
    }],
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
