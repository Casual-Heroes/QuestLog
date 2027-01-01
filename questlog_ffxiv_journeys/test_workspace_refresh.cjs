// Exercise the shipped polling code with a deterministic browser clock.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function element() {
  return {
    textContent: '', dataset: {}, childNodes: [], classList: { toggle() {} },
    replaceChildren(...children) { this.childNodes = children; },
    append(...children) { this.childNodes.push(...children); },
    prepend(child) { this.childNodes.unshift(child); },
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
const nodes = new Map(['xiv-companion-character', 'xiv-source-status', 'xiv-sync-message', 'xiv-job', 'xiv-level', 'xiv-area',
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
const pending = [];
let now = 0, scheduled, tick, response;
vm.runInNewContext(fs.readFileSync('app/ffxiv/static/ffxiv_journeys/workspace.20261113-1.js', 'utf8'), {
  document, window: { location: { origin: 'https://example.test' }, addEventListener() {} },
  URL, AbortController, location: {href: 'https://example.test/journey/'}, performance: { now: () => now },
  setInterval: fn => { tick = fn; }, clearTimeout() {},
  setTimeout: fn => { if (fn.name === 'poll') scheduled = fn; },
  fetch: async url => String(url).endsWith('/gear/') ? new Promise(resolve => pending.push(resolve)) : response,
});
async function poll(status, value) {
  response = { status, ok: status === 200, json: async () => value, headers: { get: () => null } };
  await scheduled();
}

process.exitCode = 1;
(async () => {
  const original = rows.childNodes[0];
  assert.equal(gearRows.childNodes[0]?.childNodes[1]?.textContent, 'Verified rapier');
  assert.equal(status('xiv-companion-gear-status'), 'Current loadout');
  const slots = [
    {slot: 'main_hand', label: 'Main hand', item: {name: 'Verified rapier',
      icon_href: '/ffxiv/companion/assets/item/1/', detail_href: '/ffxiv/items/1/'}},
    {slot: 'off_hand', label: 'Off hand', item: null},
  ];
  await checkCadence(slots);
  async function deliver(at = 100) {
    pending.shift()({ok: true, json: async () => ({
      schema: 'questlog.ffxiv-companion-presentation.v1', view: 'character', server_now: at,
      data: {gear: {...companion.gear, observed_at: at, slots}},
    })});
    await new Promise(resolve => setImmediate(resolve));
    tick();
  }
  assert.equal(pending.length, 1);
  await deliver();
  const initial = gearRows.childNodes;
  assert.equal(initial[0].childNodes[1].childNodes[0].src, '/ffxiv/companion/assets/item/1/');
  assert.equal(initial[0].childNodes[1].href, '/ffxiv/items/1/');
  assert.equal(initial[1].childNodes[1].textContent, 'Empty');
  const inline = (at, details) => ({...live, server_now: at, clock: {...live.clock, seconds: at}, revision: String(at),
    companion: {...companion, gear: {...companion.gear, character_label: 'Fixture',
      observed_at: at, display_slots: details}}});
  for (const at of [104, 105]) {
    now = (at - 100) * 1000;
    await poll(200, inline(at, slots));
    assert.equal(gearRows.childNodes, initial);
    assert.equal(pending.length, 0);
    assert.equal(status('xiv-companion-character'), 'Fixture');
  }
  const invalid = ['0', '01', '-1', '1.5', '1e3', '12?x', '12#x', '12/extra', '%31', '9007199254740993'];
  const paths = invalid.map(id => ['/ffxiv/items/' + id + '/', '/ffxiv/companion/assets/item/' + id + '/']);
  paths.push(['https://example.invalid/1/', '//example.invalid/1/'],
    [['/ffxiv/items/1/'], ['/ffxiv/companion/assets/item/1/']]);
  const malformed = paths.map(([detail_href, icon_href]) => ({
    ...slots[0], item: {name: 'Unlinked item', detail_href, icon_href},
  }));
  await poll(200, inline(105, malformed));
  assert.equal(gearRows.childNodes.length, malformed.length);
  for (const row of gearRows.childNodes) {
    assert.equal(row.childNodes[1].textContent, 'Unlinked item');
    assert.equal(row.childNodes[1].href, undefined);
    assert.equal(row.childNodes[1].childNodes.length, 0);
  }
  now = 6000;
  await poll(200, {...live, revision:'legacy', server_now:106, companion:{...companion,
    gear:{...companion.gear, observed_at:106}}});
  assert.equal(pending.length, 1);
  now = 7000;
  await poll(200, inline(107, [{...slots[0], item:{name:'New weapon'}}, slots[1]]));
  await deliver(106);
  assert.equal(gearRows.childNodes[0].childNodes[1].textContent, 'New weapon');
  now = 8000;
  await poll(200, inline(108, slots));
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
  assert.equal(gearRows.childNodes.length, 0);
  assert.equal(status('xiv-companion-character'), '');
  assert.equal(rows.childNodes.length, 0);
  assert.equal(status('xiv-source-status'), 'Connection interrupted');
  process.exitCode = 0;
  console.log('PASS Journey polling, refresh grace, clock cap, recovery, pause and access loss');
})().catch(error => { console.error(error); process.exitCode = 1; });

// Reproduce a three-second remaining lease and two 680 ms state reads.
// A delayed Watchlist response must not hold the next sample or repaint it.
async function checkCadence(slots) {
  let ms = 0, due, next, clockTick, respond, detail;
  const calls = [];
  const cards = element();
  const local = new Map([...nodes.keys()].map(key => [key, element()]));
  local.set('xiv-goal-cards', cards);
  local.get('xiv-companion-gear').dataset.presentationUrl = '/gear/';
  const reading = (at, observed, key) => ({
    ...live, server_now: at, revision: String(at), goal_revision: key, goal_lease: 10,
    clock: {...live.clock, seconds: at, valid_until: observed + 10},
    quest_journal: {...sample, valid_until: observed + 10},
    companion: {...companion, gear: {...companion.gear, observed_at: observed,
      valid_until: observed + 10, display_slots: slots}},
  });
  local.get('xiv-journey-data').textContent = JSON.stringify({...reading(105, 100, 'a'), goals: []});
  const fake = {...document, getElementById: id => local.get(id),
    createDocumentFragment: element};
  vm.runInNewContext(fs.readFileSync('app/ffxiv/static/ffxiv_journeys/workspace.20261113-1.js', 'utf8'), {
    location: {href: 'https://example.test/journey/'},
    document: fake, window: {location: {origin: 'https://example.test'}, addEventListener() {}},
    URL, AbortController, performance: {now: () => ms}, Date: {now: () => ms},
    setInterval: fn => { clockTick = fn; }, clearTimeout() {},
    setTimeout: (fn, delay) => { if (fn.name === 'poll') { due = ms + delay; next = fn; } },
    fetch: url => new Promise(resolve => {
      if (new URL(url).pathname === '/gear/') { calls.push('gear'); return; }
      const view = new URL(url).searchParams.get('view');
      calls.push(view);
      if (view === 'goals') detail = resolve;
      else respond = resolve;
    }),
  });
  const ok = data => ({ok: true, status: 200, json: async () => data});
  const gear = local.get('xiv-companion-gear-list').childNodes;
  assert.equal(due, 2000);
  ms = due;
  const first = next();
  ms = 2680;
  const sampleB = reading(107, 100, 'b');
  if (calls.includes(null)) sampleB.goals = [];  // Legacy full state read.
  respond(ok(sampleB));
  await first;
  assert.equal(due, 4000);
  assert.equal(gear[0].childNodes[1].childNodes.length, 1);
  ms = due;
  const second = next();
  await next(); // Single flight.
  ms = 4680;
  respond(ok(reading(109, 104, 'c')));
  await second;
  assert.deepEqual(calls, ['live', 'goals', 'live']);
  const saved = cards.childNodes;
  detail(ok({schema: 'questlog.ffxiv-workspace-goals.v1', source_id: 1,
    goal_revision: 'b', goals: [{name: 'Old result'}]}));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(cards.childNodes, saved);
  for (ms = 4750; ms <= 5750; ms += 250) {
    clockTick();
    assert.equal(local.get('xiv-source-status').textContent, 'Receiving game data');
    assert.equal(local.get('xiv-quest-journal-status').textContent, '1 reported · Partial snapshot');
    assert.equal(local.get('xiv-companion-gear-status').textContent, 'Current loadout');
    assert.equal(local.get('xiv-companion-gear-list').childNodes, gear);
  }
  const third = next();
  ms = 6680;
  respond(ok(reading(111, 108, 'c')));
  await third;
  detail(ok({schema: 'questlog.ffxiv-workspace-goals.v1', source_id: 1,
    goal_revision: 'c', goals: [{name: 'Latest result'}]}));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(cards.childNodes[0].childNodes[0].childNodes[1].textContent, 'Latest result');
  ms = 8000;
  const limited = next();
  respond({ok: false, status: 429, headers: {get: () => '60'}});
  await limited;
  assert.equal(due, 68000);
  ms = 14000;
  clockTick();
  assert.notEqual(local.get('xiv-source-status').textContent, 'Receiving game data');
  console.log('PASS two 680 ms reads, stable icons, delayed goals, stale rejection, Retry-After and expiry');
}
