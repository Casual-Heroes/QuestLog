// Exercise the shipped polling code with a deterministic browser clock.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function element() {
  return {
    textContent: '', dataset: {}, childNodes: [], classList: { toggle() {} },
    replaceChildren(...children) { this.childNodes = children; },
    append(...children) { this.childNodes.push(...children); },
    contains() { return false; },
  };
}

const context = { job: 'Red Mage', level: 92, area: 'Kozama’uka' };
const sample = { status: 'partial', valid_until: 110, normal: [{ work_id: 5061, title: 'Molting Season' }] };
const companion = { gear_enabled: true, gear: {job_id: 35, job_epoch: 1, observed_at: 100, valid_until: 110, slots: {main_hand: 'Verified rapier'}} };
const live = {
  schema: 'questlog.ffxiv-workspace.v1', source_id: 1, server_now: 100, revision: 'a',
  source_connected: true, source_enrolled: true, context, quest_journal: sample, companion,
  clock: { mode: 'tracker', running: true, valid_until: 110, seconds: 100 }, lifetime_seconds: 200,
};
const waiting = {
  ...live, revision: 'b', server_now: 111, context: {}, source_connected: false, source_refreshing: true,
  journal_refreshing: true, quest_journal: { status: 'unavailable' },
  companion: {...companion, gear: null},
  clock: { ...live.clock, running: false, seconds: 110 }, lifetime_seconds: 210,
};
const status = id => nodes.get(id).textContent;
const nodes = new Map(['xiv-source-status', 'xiv-sync-message', 'xiv-job', 'xiv-level', 'xiv-area',
  'xiv-clock', 'xiv-quest-journal-status', 'xiv-quest-journal-rows', 'xiv-companion-gear',
  'xiv-companion-gear-list', 'xiv-companion-gear-status'].map(id => [id, element()]));
const rows = nodes.get('xiv-quest-journal-rows');
const gearRows = nodes.get('xiv-companion-gear-list');
nodes.get('xiv-companion-gear').dataset.presentationUrl = '/gear/';
nodes.set('xiv-journey-data', { textContent: JSON.stringify(live) });
const document = {
  getElementById: id => nodes.get(id), addEventListener() {}, createElement: element,
  querySelector: () => ({
    dataset: { sourceId: '1', snapshotUrl: '/api/ffxiv/journeys/1/state/' },
    querySelector: () => null, querySelectorAll: () => [],
  }),
};
let now = 0, scheduled, tick, response;
vm.runInNewContext(fs.readFileSync('app/ffxiv/static/ffxiv_journeys/workspace.20261113-1.js', 'utf8'), {
  document, window: { location: { origin: 'https://example.test' }, addEventListener() {} },
  URL, AbortController, location: {href: 'https://example.test/journey/'}, performance: { now: () => now },
  setInterval: fn => { tick = fn; }, clearTimeout() {},
  setTimeout: fn => { if (fn.name === 'poll') scheduled = fn; },
  fetch: async url => url.endsWith('/gear/') ? new Promise(() => {}) : response,
});
async function poll(status, value) {
  response = { status, ok: status === 200, json: async () => value, headers: { get: () => null } };
  await scheduled();
}

(async () => {
  const original = rows.childNodes[0];
  assert.equal(gearRows.childNodes[0]?.childNodes[1]?.textContent, 'Verified rapier');
  assert.equal(status('xiv-companion-gear-status'), 'Current loadout');
  now = 9000;
  await poll(503);
  assert.equal(rows.childNodes[0], original);
  assert.equal(status('xiv-clock'), '00:01:49');
  assert.equal(status('xiv-sync-message'), '');
  now = 11000;
  await poll(200, waiting);
  assert.equal(status('xiv-source-status'), 'Updating game data');
  assert.equal(status('xiv-job'), 'Red Mage');
  assert.equal(rows.childNodes[0], original);
  assert.equal(status('xiv-quest-journal-status'), 'Updating journal');
  assert.equal(status('xiv-companion-gear-status'), 'Last synced');
  assert.equal(gearRows.childNodes[0]?.childNodes[1]?.textContent, 'Verified rapier');
  assert.equal(status('xiv-clock'), '00:01:50');
  now = 17000;
  tick();
  assert.equal(status('xiv-clock'), '00:01:50');
  now = 18000;
  tick();
  assert.equal(status('xiv-source-status'), 'Waiting for game data');
  assert.equal(rows.childNodes.length, 0);
  assert.equal(gearRows.childNodes.length, 0);
  await poll(200, { ...live, context: { ...context, job: 'Paladin', area: 'Tuliyollal' },
    server_now: 118, clock: { ...live.clock, valid_until: 128, seconds: 110 },
    quest_journal: { ...sample, valid_until: 128 },
    companion: {...companion, gear: {...companion.gear, job_id: 19, job_epoch: 2,
      observed_at: 118, valid_until: 128, slots: {main_hand: 'Verified sword'}}} });
  assert.equal(status('xiv-companion-gear-status'), 'Current loadout');
  assert.equal(gearRows.childNodes[0]?.childNodes[1]?.textContent, 'Verified sword');
  assert.equal(status('xiv-job'), 'Paladin');
  assert.equal(status('xiv-area'), 'Tuliyollal');
  assert.equal(rows.childNodes.length, 1);
  await poll(200, { ...waiting, source_refreshing: false, journal_refreshing: false });
  assert.equal(status('xiv-job'), 'Waiting for character data');
  assert.equal(rows.childNodes.length, 0);
  await poll(200, { ...live, source_connected: true, server_now: 118,
    clock: { ...live.clock, valid_until: 128 }, quest_journal: { ...sample, valid_until: 128 } });
  await poll(403);
  assert.equal(rows.childNodes.length, 0);
  assert.equal(status('xiv-source-status'), 'Connection interrupted');
  console.log('PASS Journey polling, refresh grace, clock cap, recovery, pause and access loss');
})().catch(error => { console.error(error); process.exitCode = 1; });
