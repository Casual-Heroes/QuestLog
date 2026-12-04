'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE);
const [fixture, assets, fallbackAssets] = process.argv.slice(2);
const origin = 'https://dashboard.test';

async function sample(page) {
  return page.evaluate(() => ({
    ribbon: getComputedStyle(document.querySelector('.dashboard-ribbons span')).translate,
    alfador: getComputedStyle(document.querySelector('.avatar')).transform,
    janus: getComputedStyle(document.querySelector('.janus-tail')).transform,
  }));
}

async function verifyMotion(page, moving) {
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const before = await sample(page);
  await page.waitForTimeout(600);
  const after = await sample(page);
  for (const part of ['ribbon', 'alfador', 'janus']) {
    assert.equal(before[part] !== after[part], moving, part);
  }
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM });
  try {
    for (const viewport of [{ width: 1920, height: 1080 }, { width: 390, height: 844 }]) {
      for (const reducedMotion of ['no-preference', 'reduce']) {
        const page = await browser.newPage({ viewport, reducedMotion });
        const errors = [];
        page.on('pageerror', (error) => errors.push(error.message));
        await page.route(origin + '/**', (route) => {
          const url = new URL(route.request().url());
          if (url.pathname === '/alfador/') return route.fulfill({ path: fixture, contentType: 'text/html' });
          if (url.pathname === '/alfador/dashboard/quotes/') {
            return route.fulfill({ json: { status: 'ready', feed: 'IEX', rows: [] } });
          }
          if (url.pathname.startsWith('/static/')) {
            for (const directory of [assets, fallbackAssets]) {
              const file = path.join(directory, url.pathname.slice(8));
              if (fs.existsSync(file)) return route.fulfill({ path: file });
            }
          }
          return route.fulfill({ status: 404, body: '' });
        });
        await page.goto(origin + '/alfador/');
        const toggle = page.locator('#dashboard-motion-toggle');
        await toggle.waitFor({ state: 'visible' });
        const artwork = page.locator('.hero-art');
        await artwork.scrollIntoViewIfNeeded();
        const current = reducedMotion === 'no-preference';
        await verifyMotion(page, current);
        assert.equal(await toggle.textContent(), current ? 'Pause motion' : 'Play motion');
        if (current) await toggle.click();
        assert.equal(await toggle.textContent(), 'Play motion');
        await artwork.scrollIntoViewIfNeeded();
        await verifyMotion(page, false);
        await toggle.click();
        assert.equal(await toggle.textContent(), 'Pause motion');
        await artwork.scrollIntoViewIfNeeded();
        await verifyMotion(page, true);
        const background = page.locator('.dashboard-ribbons span').first();
        assert.ok((await background.evaluate((node) => getComputedStyle(node).backgroundImage)).includes('dashboard-ribbons.'));
        const travel = await background.evaluate(async (node) => {
          const animation = node.getAnimations()[0];
          const before = Number.parseFloat(getComputedStyle(node).translate);
          await new Promise((resolve) => setTimeout(resolve, 500));
          const after = Number.parseFloat(getComputedStyle(node).translate);
          return {
            distance: (after - before + 50) % 50,
            frames: animation.effect.getKeyframes().map((frame) => frame.translate),
            iterations: animation.effect.getTiming().iterations === Infinity,
            direction: animation.effect.getTiming().direction,
            tile: getComputedStyle(node).backgroundSize,
          };
        });
        assert.ok(travel.distance > 0 && travel.distance < 5, 'Ribbons travel left to right');
        assert.deepEqual(travel.frames.map(Number.parseFloat), [-50, 0]);
        assert.equal(travel.direction, 'normal');
        assert.equal(travel.iterations, true);
        assert.equal(travel.tile, '50% 100%', 'One pass advances exactly one repeating tile');
        if (viewport.width === 1920 && current) {
          const range = await page.locator('.hero').evaluate((hero) => new Promise((resolve) => {
            const started = performance.now();
            let low = Infinity;
            let high = -Infinity;
            function sampleFloat(now) {
              const lift = Number.parseFloat(hero.style.getPropertyValue('--wizard-lift'));
              low = Math.min(low, lift);
              high = Math.max(high, lift);
              if (now - started >= 6000) resolve(high - low);
              else requestAnimationFrame(sampleFloat);
            }
            requestAnimationFrame(sampleFloat);
          }));
          assert.ok(range > 23 && range < 25, 'Alfador floats through 24px while idle');
        }
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
        await page.evaluate(() => {
          Object.defineProperty(document, 'hidden', { configurable: true, value: true });
          document.dispatchEvent(new Event('visibilitychange'));
        });
        assert.equal(await background.evaluate((node) => getComputedStyle(node).animationPlayState), 'paused');
        await verifyMotion(page, false);
        await page.evaluate(() => {
          delete document.hidden;
          document.dispatchEvent(new Event('visibilitychange'));
        });
        await verifyMotion(page, true);
        assert.deepEqual(errors, []);
        await page.close();
        console.log('PASS Dashboard motion layers', viewport.width, reducedMotion);
      }
    }
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
