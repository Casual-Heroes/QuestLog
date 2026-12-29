// Exercise the actual dashboard asset with synthetic data and a minimal DOM.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { test } = require('node:test');
const view = fs.readFileSync('app/alfador_ai/dashboard_preview.py', 'utf8');
const asset = view.match(/'day_script': '(alfador_ai\/dashboard-day\.[a-f0-9]+\.js)'/)[1];
const code = fs.readFileSync('app/questlog_web/static/' + asset, 'utf8');

function element() {
  return {
    children: [],
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
  };
}

for (const units of ['fahrenheit', 'celsius']) {
  test('Weekly precipitation chance and amounts in ' + units, async () => {
    const ol = element();
    const p = element();
    const week = {
      open: true, dataset: { week: '/week' },
      querySelector: key => ({ ol, p })[key],
      addEventListener(name, handler) { this[name] = handler; },
    };
    const day = { dataset: {}, querySelector: () => week };
    const document = {
      getElementById: id => id === 'day-weather' ? day : id === 'city-picker' ? null : element(),
      querySelector: () => ({ value: 'synthetic' }),
      querySelectorAll: () => [], createElement: element, addEventListener() {},
    };
    const days = Array.from({ length: 7 }, (_, i) => ({
      date: '2027-01-0' + (i + 1), high: 4, low: 0, conditions: ['Cloudy'],
      peak_hourly_chance: [1, 0, null, 67, 100, 30, 4][i],
      precipitation_mm: i ? 25.4 : null, rain_mm: null, snow_cm: 2.54, ice_mm: 0,
    }));
    const fetch = async () => ({
      ok: true, json: async () => ({ days, units, status: 'ready', time_zone: 'UTC' }),
    });
    vm.runInNewContext(code, { document, window: { setInterval() {} }, fetch, URLSearchParams, AbortSignal });
    await week.toggle();
    assert.equal(ol.children.length, 7);
    assert.match(p.textContent, /highest hourly chance/);
    for (const [i, expected] of ['1%', '0%', 'Unavailable', '67%', '100%'].entries()) {
      const card = ol.children[i];
      assert.ok(card.children.some(node => node.textContent === 'Chance of precipitation: ' + expected));
    }
    const amounts = i => ol.children[i].children.find(node => node.children.length).children.map(node => node.textContent);
    assert.deepEqual(amounts(0), ['Total precipitation', 'Unavailable', 'Rain', 'Unavailable',
      'Snow', units === 'celsius' ? '2.54 cm' : '1 in', 'Ice', units === 'celsius' ? '0 mm' : '0 in']);
    assert.equal(amounts(1)[1], units === 'celsius' ? '25.4 mm' : '1 in');
  });
}
