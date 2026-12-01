/* Real integrated Journey page under a disposable loopback fixture only. */
const {chromium} = require(process.env.PLAYWRIGHT_MODULE);
const assert = require('node:assert/strict');
(async () => {
  const origin = process.argv[2], token = process.argv[3];
  const browser = await chromium.launch({headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM ? {executablePath: process.env.PLAYWRIGHT_CHROMIUM} : {})});
  try {
    const page = await browser.newPage({viewport: {width: 1440, height: 1050}});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    await page.goto(origin + '/ffxiv/tools/journeys/' + token + '/');
    await page.locator('[data-plan-form] input[name="current_goal"]').fill('Explore with a saved objective');
    await page.getByRole('button', {name: 'Save objectives & notes'}).click();
    await page.waitForLoadState('domcontentloaded');
    assert.equal(await page.locator('[name="current_goal"]').inputValue(), 'Explore with a saved objective');
    await page.getByRole('button', {name: 'Start manual session', exact: true}).click();
    await page.getByRole('button', {name: 'Pause session', exact: true}).waitFor();
    await page.waitForTimeout(1100);
    await page.getByRole('button', {name: 'Pause session', exact: true}).click();
    await page.getByRole('button', {name: 'Start manual session', exact: true}).waitFor();
    await page.locator('[data-plan-form] input[name="current_goal"]').fill('Unsaved draft must survive polling');
    const priorUrl = page.url();
    const response = await page.request.get(origin + '/_fixture/external');
    assert.equal(response.status(), 200);
    await page.waitForFunction(() => document.getElementById('xiv-deaths').textContent === '1', {timeout: 5000});
    assert.equal(page.url(), priorUrl);
    assert.equal(await page.locator('[name="current_goal"]').inputValue(), 'Unsaved draft must survive polling');
    await page.getByText('Personal death', {exact: true}).waitFor();
    const snapshot = await page.request.get(origin + '/api/ffxiv/journeys/' + token + '/state/');
    assert.match(snapshot.headers()['cache-control'], /no-store/);
    assert.equal((await page.request.get(origin + '/_fixture/watchlist')).status(), 200);
    await page.reload();
    for (let i = 0; i < 3; i++) {
      await page.getByRole('button', {name: 'Show on tracker', exact: true}).filter({visible: true}).first().click();
      await page.waitForLoadState('domcontentloaded');
    }
    assert.equal(await page.locator('.xiv-goal-card').count(), 3);
    assert.equal(await page.getByRole('button', {name: 'Show on tracker', exact: true}).isDisabled(), true);
    assert.equal((await page.request.get(origin + '/_fixture/watchlist?current=5')).status(), 200);
    await page.waitForFunction(() => [...document.querySelectorAll('.xiv-goal-value')].every(el => el.textContent.trim().startsWith('5')), {timeout: 5000});
    assert.equal(await page.locator('.xiv-goal-card').count(), 3);
    await page.screenshot({path: '/tmp/ffxiv-journey-desktop.png', fullPage: true});
    await page.setViewportSize({width: 390, height: 844});
    assert.equal(await page.locator('.xiv-journey').evaluate(el => el.scrollWidth <= el.clientWidth + 1), true);
    await page.screenshot({path: '/tmp/ffxiv-journey-mobile.png', fullPage: true});
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({status: 'passed', canonical_page: true, save_plan: true, manual_start_pause: true,
      external_death_without_reload: true, draft_preserved: true, private_no_store: true, mobile_no_overflow: true,
      three_goal_selection: true, fourth_goal_disabled: true, external_goal_progress_without_reload: true,
      browser_errors: 0, production_data_changed: false}));
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
