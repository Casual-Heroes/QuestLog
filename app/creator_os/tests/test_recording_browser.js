// Dependency-free UI regression harness; not a substitute for a real browser.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../static/creator_os/recording.20261103-durable-notes.js'), 'utf8');

function harness(legacyMinutes = false) {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) {
      elements.set(id, {value: '', textContent: '', dataset: {}, children: [], hidden: false,
        get options() { return this.children; }, style: {},
        append(...items) { this.children.push(...items); },
        replaceChildren(...items) { this.children = items; }, addEventListener() {},
        elements: {namedItem(key) { return legacyMinutes && key === 'capture_hours' ? null : element('field-' + key); }}});
    }
    return elements.get(id);
  }
  element('field-capture_mode').value = 'until_end';
  element('field-capture_hours').value = '6';
  element('field-capture_minutes').value = '360';
  const initial = {id: 'test_recording', name: 'Example', notes: '', game: '', fps: 60,
    resolve_start: '01:00:00:00', status: 'recording', revision: 1,
    current_elapsed_ms: 1000, entries: [], active_segment: null, controls_armed: true,
    capture_mode: 'until_end', capture_minutes: 360};
  let server = {...initial};
  let releaseMarker;
  let failSummary = false, releaseSummary = null, deferSummary = false;
  const timers = [], listeners = {};
  const calls = [];
  const response = (session) => ({ok: true, json: async () => ({session})});
  const context = {
    document: {getElementById: element, querySelector: () => ({value: 'csrf-fixture'}),
      querySelectorAll: () => [], visibilityState: 'visible',
      createElement: (tag) => element('new-' + tag + '-' + elements.size),
      addEventListener(name, callback) { listeners[name] = callback; }},
    URLSearchParams, location: {search:''},
    performance: {now: () => 1000}, crypto: {randomUUID: () => 'request-fixture'},
    AbortSignal: {timeout: () => undefined},
    setTimeout(callback, delay) { timers.push({callback, delay}); return timers.length; }, clearTimeout() {}, console,
    fetch: async (url, options = {}) => {
      const body = options.body ? JSON.parse(options.body) : null;
      calls.push({url, body});
      if (body?.action === 'mark') {
        return new Promise((resolve) => { releaseMarker = () => resolve(response({...initial, revision: 2})); });
      }
      if (body) {
        server = {...server, revision: 3, controls_armed: false,
          status: body.action === 'end' ? 'ended' : body.action === 'pause' ? 'paused' : 'recording'};
        return response(server);
      }
      if (url.includes('?summary=1')) {
        if (failSummary) { failSummary = false; throw new Error('Temporary summary failure'); }
        if (deferSummary) {
          deferSummary = false;
          const snapshot = {...server};
          return new Promise(resolve => { releaseSummary = () => resolve(response(snapshot)); });
        }
        return response(server);
      }
      if (url.includes('?offset=')) return {ok: true, json: async () => ({sessions: [], active: null, limit: 25})};
      return response(server);
    },
  };
  const injected = source.replace('void sessionsList().then(markReady).catch((e) => message(e.message, true)); tick();', '')
    .replace(/  void loadMediaSources\(\).*\n/, '')
    .replace(/\}\)\(\);\s*$/, 'globalThis.recordingTest = {accept, command, refresh, poll, renderAuthority, captureSettings, exportFilename}; })();');
  vm.runInNewContext(injected, context);
  context.recordingTest.accept(initial);
  return {api: context.recordingTest, element, calls,
    timers, listeners,
    failNextSummary: () => { failSummary = true; },
    deferNextSummary: () => { deferSummary = true; },
    releaseSummary: () => releaseSummary(),
    releaseMarker: () => releaseMarker(), expire: () => { server = {...server, controls_armed: false}; },
    loadMinutes: (minutes) => context.recordingTest.accept({...initial, id: 'stored-' + minutes,
      capture_mode: 'timed', capture_minutes: minutes}),
    loadWaiting: () => context.recordingTest.accept({...initial, id:'waiting-fixture', status:'paused',
      meld_sync:true, controls_armed:false, arm_on_meld_start:true,
      server_now_ms:100000, capture_grant_until_ms:200000}),
    loadEntries: (count) => context.recordingTest.accept({...initial, entries: Array.from({length: count}, (_, i) => ({
      id: 'entry-' + i, category: 'item', name: 'Item', notes: '', timestamp_ms: i, end_ms: null}))})};
}

(async () => {
  const waiting = harness();
  waiting.loadWaiting();
  assert.equal(waiting.element('field-meld_sync').checked, true, 'Saved Meld preference must restore');
  assert.equal(waiting.element('field-arm_controls').checked, true, 'Pending explicit consent must remain visible');
  assert.match(waiting.element('recording-status').textContent, /WAITING FOR MELD/);
  assert.equal(waiting.element('recording-start').textContent, 'Save setup & wait for Meld');
  const recovering = harness();
  recovering.failNextSummary();
  await recovering.api.poll();
  assert.match(recovering.element('recording-message').textContent, /Retrying automatically/);
  assert.equal(recovering.timers.at(-1).delay, 10000);
  await recovering.api.poll();
  assert.equal(recovering.timers.at(-1).delay, 5000, 'Successful poll restores normal cadence');
  recovering.listeners.visibilitychange();
  assert.equal(recovering.timers.at(-1).delay, 0, 'Visible tabs poll immediately');
  const switched = harness();
  switched.deferNextSummary();
  const oldPoll = switched.api.refresh();
  switched.loadMinutes(90);
  switched.releaseSummary();
  await oldPoll;
  assert.equal(switched.element('field-capture_hours').value, '1.5', 'Late poll must preserve selected-session binding');
  for (const action of ['end', 'pause', 'disarm']) {
    const h = harness();
    const mark = h.api.command({action: 'mark'});
    await h.api.command({action});
    assert.ok(h.calls.some((call) => call.body?.action === action), action + ' must not be discarded');
    h.releaseMarker();
    await mark;
    h.api.renderAuthority();
    assert.match(h.element('recording-status').textContent, /CONTROLS DISARMED/);
  }
  const h = harness();
  assert.match(h.element('recording-status').textContent, /CONTROLS ARMED/);
  assert.equal(h.element('field-arm_controls').checked, true, 'Recovered armed session must display checked consent');
  assert.equal(h.element('field-arm_controls').disabled, true, 'Existing session consent uses explicit Arm/Disarm actions');
  h.expire();
  await h.api.refresh();
  h.api.renderAuthority();
  assert.match(h.element('recording-status').textContent, /CONTROLS DISARMED/);
  assert.equal(h.element('field-arm_controls').checked, false, 'Expiry must clear displayed consent without rearming');
  assert.equal(h.calls.length, 1, 'same-revision expiry should use summary only');
  const history = harness();
  history.loadEntries(1000);
  assert.equal(history.element('recording-history').children.length, 100);
  assert.equal(history.element('history-more').hidden, false);
  const hours = harness();
  assert.equal(hours.element('field-capture_hours').value, '6');
  hours.element('field-capture_mode').value = 'timed';
  for (const [input, minutes] of [['1.5', 90], ['6', 360], ['24', 1440], ['0.25', 15]]) {
    hours.element('field-capture_hours').value = input;
    assert.equal(hours.api.captureSettings().capture_minutes, minutes);
  }
  for (const input of ['', '0', '-1', '25', 'Infinity', 'not-a-number', '1.001']) {
    hours.element('field-capture_hours').value = input;
    assert.throws(() => hours.api.captureSettings(), /Enter up to 24 hours/);
  }
  for (let minutes = 1; minutes <= 1440; minutes++) {
    hours.loadMinutes(minutes);
    assert.equal(hours.api.captureSettings().capture_minutes, minutes, 'preserve existing minute value ' + minutes);
  }
  const legacy = harness(true);
  legacy.element('field-capture_mode').value = 'timed';
  legacy.element('field-capture_minutes').value = '90';
  assert.equal(legacy.api.captureSettings().capture_minutes, 90);
  const header = (value) => ({headers: {get: () => value}});
  assert.equal(h.api.exportFilename(header('attachment; filename="My session.json"'), 'json'), 'My session.json');
  assert.equal(h.api.exportFilename(header("attachment; filename*=utf-8''%C3%89p%C3%A9e%20session.csv"), 'csv'), 'Épée session.csv');
  assert.equal(h.api.exportFilename(header("attachment; filename*=utf-8''%ZZ"), 'edl'), 'Recording session.edl');
  console.log('Passed UI regressions, hours/legacy round trips, and session-named export headers.');
})().catch((error) => { console.error(error); process.exitCode = 1; });
