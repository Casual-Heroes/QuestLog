'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE);

const assets = process.argv[2];
const css = fs.readdirSync(assets).find((file) => /^dashboard-refresh.*\.css$/.test(file));
const quotes = fs.readdirSync(assets).find((file) => /^dashboard-quotes.*\.js$/.test(file));
const origin = 'https://dashboard.test';
const html = `<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/${css}"><script src="/${quotes}" defer></script></head>
<body data-live-home><div class="dashboard-ribbons"><span></span><span></span><span></span></div>
<main class="dashboard"><section class="panel"><h2>My Stocks</h2>
<div data-stock-quotes="/alfador/dashboard/quotes/" data-zone="America/New_York" class="stock-quotes">
<p data-stock-feed>IEX</p><div class="chart-data" data-stock-table><table><thead><tr><th>Ticker</th><th>Bid</th><th>Ask</th><th>As of</th></tr></thead>
<tbody><tr><th scope="row">MSFT</th><td>25</td><td>—</td><td>Initial quote</td></tr></tbody></table></div>
<p data-stock-status role="status" hidden></p></div><a class="button" href="#manage">Manage tickers</a></section>
<section class="panel"><div class="weather-actions"><button class="button">Use device location</button><button class="button">Use saved city</button></div>
<p class="module-note">Weather by fixture</p><p><a class="button" href="#weather">Time &amp; weather settings</a></p></section>
<textarea aria-label="Draft">Leave this draft alone</textarea></main></body></html>`;

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    let requests = 0;
    let responseStatus = 200;
    await page.route(origin + '/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
      if (url.pathname === '/alfador/dashboard/quotes/') {
        requests++;
        return route.fulfill({ status: responseStatus, json: {
          status: 'ready', feed: 'IEX', rows: [
            { symbol: 'MSFT', quote: { bid: String(25 + requests), ask: null, time: '2026-12-03T21:00:00Z' } },
            { symbol: 'VTI', quote: null },
          ],
        } });
      }
      if ([css, quotes].includes(url.pathname.slice(1))) {
        return route.fulfill({ path: path.join(assets, url.pathname.slice(1)) });
      }
      return route.abort();
    });
    await page.clock.install();
    await page.goto(origin);
    await page.locator('a.button').first().waitFor();
    await page.waitForFunction(() => document.querySelector('.dashboard-ribbons span').getAnimations().length);
    async function assertLayout(width) {
      await page.setViewportSize({ width, height: 900 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      const [table, link, credit, weather] = await Promise.all([
        page.locator('[data-stock-table]').boundingBox(), page.getByText('Manage tickers').boundingBox(),
        page.getByText('Weather by fixture').boundingBox(), page.getByText('Time & weather settings').boundingBox(),
      ]);
      assert.ok(link.y - (table.y + table.height) >= 8, 'Stock actions clear the quote table');
      assert.ok(weather.y - (credit.y + credit.height) >= 8, 'Weather actions clear the provider credit');
    }
    await assertLayout(390);
    await assertLayout(1920);
    await page.clock.runFor(15000);
    await page.waitForFunction(() => document.querySelector('tbody td').textContent === '26');
    assert.equal(requests, 1);
    assert.equal(await page.locator('tbody tr').count(), 2);
    assert.equal(await page.locator('tbody time').getAttribute('datetime'), '2026-12-03T21:00:00.000Z');
    responseStatus = 503;
    await page.clock.runFor(15000);
    await page.getByText('Quotes could not refresh. Retrying automatically.').waitFor();
    assert.equal(await page.locator('tbody td').first().textContent(), '26');
    responseStatus = 200;
    const visibility = (hidden) => page.evaluate((hidden) => {
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
      document.dispatchEvent(new Event('visibilitychange'));
    }, hidden);
    await visibility(true);
    await page.clock.runFor(60000);
    assert.equal(requests, 2);
    await visibility(false);
    await page.clock.runFor(100);
    await page.waitForFunction(() => document.querySelector('tbody td').textContent === '28');
    assert.equal(await page.getByRole('textbox', { name: 'Draft' }).inputValue(), 'Leave this draft alone');
    responseStatus = 404;
    await page.clock.runFor(15000);
    await page.getByText('Sign in again to refresh quotes.').waitFor();
    await page.clock.runFor(30000);
    assert.equal(requests, 4);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    assert.equal(await page.locator('.dashboard-ribbons span').first().evaluate((layer) => getComputedStyle(layer).animationName), 'none');
    assert.deepEqual(errors, []);
    console.log('PASS quote timer, failure preservation, hidden-tab pause, recovery, denial, reduced motion and card spacing at 390px and 1920px');
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
