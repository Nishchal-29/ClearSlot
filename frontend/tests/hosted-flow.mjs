/** Smoke test the read-only demo from a fresh browser, with external requests blocked. */
import { chromium, expect } from '@playwright/test';

const base = process.env.CAW_HOSTED_URL;
if (!base || !/^https:\/\/[a-z0-9.-]+\.amplifyapp\.com\/?$|^http:\/\/127\.0\.0\.1:4173\/?$/.test(base)) {
  throw new Error('Expected the Amplify URL or the local public preview URL.');
}
const origin = new URL(base).origin;
const browser = await chromium.launch({ channel: process.env.CAW_BROWSER_CHANNEL || 'chrome', headless: true });
try {
  const page = await browser.newPage();
  const external = [];
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === origin && !url.pathname.startsWith('/bridge/')) await route.continue();
    else {
      external.push(url.origin + url.pathname);
      await route.abort();
    }
  });

  await page.goto(base);
  await expect(page.getByRole('button', { name: /^(Sign in|Renew sign-in)$/i })).toHaveCount(0);
  await expect(page.getByLabel('Data mode')).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Explore recorded forecasts' })).toBeVisible();
  await page.getByRole('button', { name: /Delhi cricket/ }).click();
  await expect(page.getByRole('heading', { name: 'Anand Vihar', exact: true })).toBeVisible();
  await expect(page.getByText(/Forecasts and observations are historical/)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Score breakdown' })).toBeVisible();
  await expect(page.getByText('Amazon Bedrock', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Generate AI insights' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Monitoring evidence' }).click();
  await expect(page.getByRole('heading', { name: 'Monitoring intelligence' })).toBeVisible();
  await expect(page.getByText('Observation time', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'ClearSlot home' }).click();
  await page.getByRole('button', { name: /Dhanbad Regional forecast example/ }).click();
  await expect(page.getByRole('heading', { name: 'Dhanbad', exact: true })).toBeVisible();
  await expect(page.getByText('PM2.5 score', { exact: true })).toBeVisible();
  await expect(page.getByText('Lower estimate', { exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'ClearSlot home' }).click();
  await page.getByRole('button', { name: /Delhi \+ Dhanbad/ }).click();
  await expect(page.getByRole('heading', { name: 'Forecast groups need separate comparisons' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Local ML', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Model insights' }).click();
  await expect(page.getByRole('heading', { name: /Model insights|Model performance/i }).first()).toBeVisible();
  expect(external).toEqual([]);
  console.log(JSON.stringify({ url: base, signIn: false, recorded: true, delhi: true, regional: true, mixed: true,
    monitoring: true, recordedExplanation: true, externalRequests: external.length }));
} finally { await browser.close(); }
