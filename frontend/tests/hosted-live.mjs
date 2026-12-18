/** Verify the public live dashboard from a browser with no cookies or saved login. */
import { chromium, expect } from '@playwright/test';

const url = process.env.CAW_HOSTED_URL;
if (!url || !/^https:\/\/[a-z0-9.-]+\.amplifyapp\.com\/?$/.test(url)) throw new Error('Expected a hosted Amplify URL.');

const browser = await chromium.launch({ channel: process.env.CAW_BROWSER_CHANNEL || 'chrome', headless: true });
try {
  const page = await browser.newPage();
  const responses = [];
  const signInRequests = [];
  page.on('request', request => {
    if (/cognito/i.test(new URL(request.url()).hostname)) signInRequests.push(request.url());
  });
  page.on('response', response => {
    const address = new URL(response.url());
    if (address.pathname.startsWith('/dev/public/')) responses.push({ path: address.pathname, status: response.status() });
  });

  await page.goto(url);
  await expect(page.getByRole('button', { name: /^(Sign in|Renew sign-in)$/i })).toHaveCount(0);
  await page.getByRole('button', { name: 'Set location' }).click();
  await page.getByLabel('Campus, area or city').fill('New Delhi');
  await page.getByRole('button', { name: 'Search places' }).click();
  try {
    await page.locator('.location-search-results button').first().click({ timeout: 16_000 });
  } catch {
    throw new Error(JSON.stringify({ step: 'place search', responses, alerts: await page.getByRole('alert').allTextContents() }));
  }
  await expect(page.locator('.nearby-ground-option').first()).toBeVisible({ timeout: 20_000 });

  const map = page.getByLabel('Interactive map of venues and monitoring coordinates');
  await map.scrollIntoViewIfNeeded();
  const tileZooms = () => map.locator('img.leaflet-tile-loaded').evaluateAll(tiles => tiles.map(tile => Number(new URL(tile.src).pathname.split('/')[1])));
  await expect.poll(async () => (await tileZooms()).includes(14), { timeout: 16_000 }).toBe(true);
  await map.hover({ position: { x: 125, y: 120 } });
  await page.mouse.wheel(0, -240);
  await expect.poll(async () => (await tileZooms()).some(zoom => zoom > 14), { timeout: 14_000 }).toBe(true);

  await page.getByRole('button', { name: 'Add a ground by pin' }).click();
  await map.click({ position: { x: 125, y: 120 } });
  const name = page.getByRole('textbox', { name: 'Ground name' });
  await expect(name).not.toHaveValue('');
  await name.fill('ClearSlot guest test field');
  await page.getByRole('button', { name: 'Add ground', exact: true }).click();
  await page.getByRole('button', { name: /ClearSlot guest test field Added by you/ }).click();
  await page.getByRole('button', { name: 'Use selected grounds' }).click();
  await expect(page.getByRole('heading', { name: 'Plan an outdoor activity' })).toBeVisible();
  const customReply = page.waitForResponse(reply => new URL(reply.url()).pathname.endsWith('/api/v1/recommendations'));
  await page.getByRole('button', { name: 'Compare activity windows' }).click();
  expect((await customReply).status()).toBe(200);

  await page.getByRole('button', { name: 'ClearSlot home' }).click();
  await page.getByRole('button', { name: /Delhi cricket/ }).click();
  await expect(page.getByRole('heading', { name: /Anand Vihar|R K Puram/, level: 1 })).toBeVisible({ timeout: 38_000 });
  await expect(page.getByText('Balanced cost', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Generate AI insights' }).click();
  await expect(page.getByText(/^(Amazon Bedrock|Deterministic explanation)$/)).toBeVisible({ timeout: 22_000 });
  const novaDelhi = await page.getByText('Amazon Bedrock', { exact: true }).isVisible();
  await page.getByRole('button', { name: 'Monitoring evidence' }).click();
  await expect(page.getByText('Observation time', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: 'ClearSlot home' }).click();
  await page.getByRole('button', { name: /Dhanbad Regional forecast example/ }).click();
  await expect(page.getByRole('heading', { name: 'Dhanbad', exact: true, level: 1 })).toBeVisible({ timeout: 38_000 });
  await expect(page.getByText(/outside our trained North India model region/)).toBeVisible();
  await expect(page.getByText('PM2.5 score', { exact: true })).toBeVisible();
  await expect(page.getByText('Lower estimate', { exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'Generate AI insights' }).click();
  await expect(page.getByText(/^(Amazon Bedrock|Deterministic explanation)$/)).toBeVisible({ timeout: 22_000 });
  const novaRegional = await page.getByText('Amazon Bedrock', { exact: true }).isVisible();

  await page.getByRole('button', { name: 'ClearSlot home' }).click();
  await page.getByRole('button', { name: /Delhi \+ Dhanbad/ }).click();
  await expect(page.getByRole('heading', { name: 'Forecast groups need separate comparisons' })).toBeVisible({ timeout: 38_000 });
  await page.getByRole('button', { name: 'Model insights' }).click();
  await expect(page.getByText(/Historical evidence for the forecast/)).toBeVisible();
  expect(signInRequests).toEqual([]);
  console.log(JSON.stringify({ url, signIn: false, nearbyVenues: true, editablePin: true, mapZoom: true, customPlan: true,
    delhi: true, regional: true, mixed: true, monitoring: true, explanation: true, genuineBedrock: novaDelhi || novaRegional, responses }));
} finally {
  await browser.close();
}
