import { defineConfig } from '@playwright/test';

const baseURL = 'http://127.0.0.1:4173';
export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.ts',
  workers: 1,
  timeout: 85_000,
  use: { baseURL, channel: process.env.CAW_BROWSER_CHANNEL || undefined, trace: 'retain-on-failure' },
  webServer: { command: 'npm run dev -- --port 4173', url: baseURL, reuseExistingServer: false, timeout: 30_000 },
});
