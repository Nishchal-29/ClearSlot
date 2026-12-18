import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

const fixture = JSON.parse(readFileSync(new URL('../public/recorded-demo.json', import.meta.url), 'utf8'));
const delhi = fixture.scenarios.find((row: {name:string}) => row.name === 'delhi_local');

test('Delhi renders the backend score and monitoring in the live interface', async ({page}) => {
  await page.route('**/bridge/api/v1/recommendations', async route => {
    const request = route.request().postDataJSON();
    expect(request.ranking_strategy).toBe('balanced');
    expect(request.forecast_mode).toBe('auto');
    expect(request.original_plan).toBeUndefined();
    await route.fulfill({json:delhi.result});
  });
  await page.goto('/');
  await expect(page.getByLabel('Data mode')).toHaveCount(0);
  await page.getByRole('button',{name:'Delhi cricket Anand Vihar and R K Puram'}).click();
  await expect(page.getByRole('heading',{name:'Anand Vihar',exact:true})).toBeVisible();
  await expect(page.locator('.hero-value').getByText('133.14',{exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Score breakdown'})).toBeVisible();
  const winner = delhi.result.recommendation;
  expect(Object.values(winner.score_breakdown).reduce((a:number,b) => a + Number(b),0)).toBeCloseTo(winner.balanced_cost,10);
  await page.getByRole('button',{name:'Monitoring evidence'}).click();
  await expect(page.getByRole('heading',{name:'Monitoring intelligence'})).toBeVisible();
  await expect(page.getByText('Observation time',{exact:true})).toBeVisible();
});

test('regional fallback displays its PM2.5 score and hides local uncertainty on mobile', async ({page}) => {
  const regional = fixture.scenarios.find((row: { name: string }) => row.name === 'dhanbad_fallback');
  const mixed = fixture.scenarios.find((row: { name: string }) => row.name === 'mixed_venues');
  await page.route('**/bridge/api/v1/recommendations', route => route.fulfill({
    json:route.request().postDataJSON().locations.length > 1 ? mixed.result : regional.result,
  }));
  await page.setViewportSize({width:390,height:844});
  await page.goto('/');
  await page.getByRole('button',{ name:'Dhanbad Regional forecast example' }).click();
  await expect(page.getByRole('heading',{name:'Dhanbad',exact:true})).toBeVisible();
  await expect(page.getByText('PM2.5 score',{exact:true})).toBeVisible();
  await expect(page.getByText('Lower estimate',{exact:true})).toHaveCount(0);
  await expect(page.getByText(/approximately 45 km grid/)).toBeVisible();
  await page.getByRole('button',{name:'ClearSlot home'}).click();
  await page.getByRole('button',{name:/Delhi \+ Dhanbad/}).click();
  await expect(page.getByRole('heading',{name:'Forecast groups need separate comparisons'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Local ML',exact:true})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
});

test('map discovery returns selectable grounds and suggests an editable pin name', async ({page}) => {
  const places = { ResultItems:[{Position:[77.209,28.6139],Title:'Central Delhi',Address:{Label:'Central Delhi, Delhi'}}] };
  await page.route('**/bridge/places/search-text', route => route.fulfill({json:places}));
  await page.route('**/bridge/places/reverse-geocode', route => route.fulfill({json:places}));
  await page.route('**/bridge/places/search-nearby', route => route.fulfill({json:{
    ResultItems:[{Position:[77.209,28.612],Title:'Central Field'}],
  }}));
  await page.goto('/');
  await page.getByRole('button',{name:'Set location'}).click();
  await page.getByLabel('Campus, area or city').fill('Delhi');
  await page.getByRole('button',{name:'Search places'}).click();
  await page.locator('.location-search-results button').first().click();
  await expect(page.getByRole('button',{name:/Central Field/})).toBeVisible();
  await page.getByRole('button',{name:'Add a ground by pin'}).click();
  await page.getByLabel('Interactive map of venues and monitoring coordinates').click({position:{x:125,y:100}});
  const name = page.getByRole('textbox',{name:'Ground name'});
  await expect(name).toHaveValue(/Central Delhi|Central Field/);
  await name.fill('Practice Field');
  await page.getByRole('button',{name:'Add ground',exact:true}).click();
  await expect(page.getByRole('button',{name:/Practice Field Added by you/})).toBeVisible();
});

test('custom coordinates work without provider or tiles and venue selection is limited to five', async ({page}) => {
  await page.route(/^https?:\/\/(?!127\.0\.0\.1:4173)/, route => route.abort());
  await page.goto('/');
  await page.getByRole('button',{name:'Set location'}).click();
  await page.getByText('Add a venue by coordinates',{exact:true}).click();
  for (let i=1;i<=6;i++) {
    await page.getByLabel('Venue name').fill(`Field ${i}`);
    await page.getByLabel('Latitude',{exact:true}).fill(`28.6${i}`);
    await page.getByLabel('Longitude',{exact:true}).fill('77.2');
    await page.getByRole('button',{name:'Add venue',exact:true}).click();
  }
  for (let i=1;i<=5;i++) await page.getByRole('button',{name:new RegExp(`Field ${i} Added by you`)}).click();
  await expect(page.getByRole('button',{name:/Field 6 Added by you/})).toBeDisabled();
  await page.getByRole('button',{name:'Use selected grounds'}).click();
  await expect(page.getByRole('heading',{name:'Plan an outdoor activity'})).toBeVisible();
  await expect(page.getByText('5 of 5 selected')).toBeVisible();
});

test('missing hourly data and partial outcomes keep a visible coverage explanation', async ({page}) => {
  const next = structuredClone(delhi.result);
  const venue = next.forecast_series[0];
  const removed = venue.forecasts[1];
  venue.forecasts[1] = { ...removed, pm25:null, lower_bound:null, upper_bound:null, source:'insufficient_evidence', reason:'provider_unavailable' };
  next.status = 'partial_success';
  next.eligible_window_count -= 1;
  next.rejected_windows = [{ location_id:venue.location_id,start_time:removed.valid_at,end_time:next.latest_end,
    start_time_ist:removed.valid_at_ist,end_time_ist:next.latest_end_ist,reason:'forecast_unavailable',forecast_completeness:0.5,
    missing_targets:[removed.valid_at],details:['provider_unavailable'],explanation:'A forecast hour is missing.' }];
  await page.route('**/bridge/api/v1/recommendations',route => route.fulfill({json:next}));
  await page.goto('/');
  await page.getByRole('button',{name:/Delhi cricket/}).click();
  await expect(page.getByText(/Recommendation with partial coverage/)).toBeVisible();
  await expect(page.getByText(/forecast unavailable \(provider unavailable\)/)).toBeVisible();
  await page.getByText('Hourly forecast values',{exact:true}).click();
  await expect(page.getByRole('table').first().getByText('Not available',{exact:false}).first()).toBeVisible();
});

test('a recorded no-window API response has no winner', async ({page}) => {
  const unavailable = fixture.scenarios.find((row: {name:string}) => row.name === 'no_feasible_window');
  await page.route('**/bridge/api/v1/recommendations',route => route.fulfill({json:unavailable.result}));
  await page.goto('/');
  await page.getByRole('button',{name:/Delhi cricket/}).click();
  await expect(page.getByRole('heading',{name:'No feasible activity window'})).toBeVisible();
  await expect(page.locator('.big-number')).toHaveCount(0);
});

test('navigating away discards an in-flight result and equivalent-grid venues stay grouped', async ({page}) => {
  let release!: () => void;
  const pause = new Promise<void>(resolve => { release = resolve; });
  const regional = structuredClone(fixture.scenarios.find((row: {name:string}) => row.name === 'dhanbad_fallback').result);
  regional.recommendation.equivalent_location_ids = ['dhanbad','nearby-ground'];
  let delayed = true;
  await page.route('**/bridge/api/v1/recommendations',async route => {
    if (delayed) { await pause; await route.fulfill({json:delhi.result}).catch(() => {}); }
    else await route.fulfill({json:regional});
  });
  await page.goto('/');
  await page.getByRole('button',{name:/Delhi cricket/}).click();
  await expect(page.getByRole('status')).toContainText('Comparing');
  await page.getByRole('button',{name:'ClearSlot home'}).click();
  release();
  await expect(page.getByRole('heading',{name:/Find a better window/})).toBeVisible();
  await expect(page.locator('.big-number')).toHaveCount(0);
  delayed = false;
  await page.getByRole('button',{name:/Dhanbad Regional forecast example/}).click();
  await expect(page.getByText(/Same regional grid · Dhanbad, nearby-ground/)).toBeVisible();
});

test('authentication failures are explicit and a retry never attaches an expired explanation', async ({page}) => {
  let calls = 0;
  await page.route('**/bridge/api/v1/recommendations',async route => {
    calls++;
    if (calls === 1) await route.fulfill({status:403,json:{error:{code:'session_expired'}}});
    else await route.fulfill({json:{...delhi.result,recommendation_id:'example-opaque-id',explanation_available:true}});
  });
  await page.route('**/bridge/api/v1/recommendations/explain',route => route.fulfill({status:404,json:{error:{code:'recommendation_snapshot_not_found'}}}));
  await page.goto('/');
  const button = page.getByRole('button',{name:/Delhi cricket/});
  await button.click();
  await expect(page.getByRole('alert')).toContainText('AWS session');
  await expect(page.getByRole('button',{name:'Open recorded demo'})).toHaveCount(0);
  await button.click();
  await page.getByRole('button',{name:'Generate AI insights'}).click();
  await expect(page.getByRole('alert')).toContainText('snapshot expired');
  await expect(page.getByRole('heading',{name:'Anand Vihar',exact:true})).toBeVisible();
});

test('signed AWS journeys render genuine local, regional and mixed responses', async ({page}) => {
  test.skip(process.env.CAW_LIVE_TEST !== '1','Requires the localhost AWS bridge and a current signing session.');
  test.setTimeout(150_000);
  await page.goto('/');
  await page.getByRole('button',{name:/Delhi cricket/}).click();
  await expect(page.getByRole('heading',{name:/Anand Vihar|R K Puram/}).first()).toBeVisible({timeout:38_000});
  await page.getByRole('button',{name:'Generate AI insights'}).click();
  await expect(page.getByText(/^(Amazon Bedrock|Deterministic explanation)$/)).toBeVisible({timeout:20_000});
  const genuineDelhi = await page.getByText('Amazon Bedrock',{exact:true}).isVisible();
  await page.getByRole('button',{name:'ClearSlot home'}).click();
  await page.getByRole('button',{name:'Dhanbad Regional forecast example'}).click();
  await expect(page.getByRole('heading',{name:'Dhanbad',exact:true})).toBeVisible({timeout:38_000});
  await expect(page.getByText(/approximately 45 km grid/)).toBeVisible();
  await page.getByRole('button',{name:'Generate AI insights'}).click();
  await expect(page.getByText(/^(Amazon Bedrock|Deterministic explanation)$/)).toBeVisible({timeout:20_000});
  expect(genuineDelhi || await page.getByText('Amazon Bedrock',{exact:true}).isVisible()).toBe(true);
  await page.getByRole('button',{name:'ClearSlot home'}).click();
  await page.getByRole('button',{name:/Delhi \+ Dhanbad/}).click();
  await expect(page.getByRole('heading',{name:'Forecast groups need separate comparisons'})).toBeVisible({timeout:38_000});
});
