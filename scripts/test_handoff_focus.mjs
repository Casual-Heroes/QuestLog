// Exercise the shipped browser script across refresh and explicit tab changes.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const selected = '00000000-0000-4000-8000-000000000001';
const sidecar = '00000000-0000-4000-8000-000000000002';
const elements = new Map(), calls = [], timers = new Map();
let sequence = 0, focused = 0;
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.listeners = {}; this.classList = {contains: () => false}; }
  appendChild(child) { this.children.push(child); return child; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute() {}
  addEventListener(name, callback) { this.listeners[name] = callback; }
  querySelector() { return null; }
  focus() { focused++; }
  scrollIntoView() {}
}
const element = id => { if (!elements.has(id)) elements.set(id, new Element(id)); return elements.get(id); };
const row = {id: selected, revision: 1, path: 'canary.zip', sha256: 'a'.repeat(64), status: 'ready', approval_context_ready: true,
  context: {kind: 'action_request', approval_ready: true, description: {title: 'Core canary', target: 'server_b', changes: [], prerequisites: []}},
  execution: {requires_execution: true, approval_available: true, task_id: 'exact-task', label: 'Pending approval'}};
const location = new URL('https://example.invalid/admin/?tab=handoff-reviews&handoff=' + sidecar);
const partial = fs.readFileSync('app/admin_operations/templates/questlog_web/partials/handoff_reviews.html', 'utf8');
const asset = partial.match(/static '(questlog_web\/handoff-reviews\.[^']+\.js)'/)[1];
vm.runInNewContext(fs.readFileSync('app/questlog_web/static/' + asset, 'utf8'), {
  document: {getElementById: element, createElement: tag => new Element(tag), readyState: 'complete', addEventListener() {}, contains: () => true},
  window: {location, history: {replaceState(_state, _unused, url) { location.href = String(url); }}},
  URL, URLSearchParams, AbortController, MutationObserver: class { observe() {} },
  setTimeout(callback, delay) { const id = ++sequence; timers.set(id, {callback, delay}); return id; },
  clearTimeout(id) { timers.delete(id); },
  async csrfFetch(url, options) {
    assert.ok(!options.method || options.method === 'GET', 'read-only test must never decide'); calls.push(url);
    let value = {configs: [], guilds: []};
    if (url.startsWith('/api/admin/handoff-reviews/')) {
      const query = new URL(url, 'https://example.invalid').searchParams, view = query.get('view');
      const info = {...row, id: 'acked-info', status: 'acknowledged', approval_context_ready: false,
        context: {...row.context, kind: 'receipt'}, execution: {requires_execution: false, label: 'Acknowledged'}};
      const completed = {...row, id: 'finished-task', status: 'approved', approval_context_ready: false,
        execution: {...row.execution, approval_available: false, state: 'completed', label: 'Completed',
          verified_receipt: {receipt_name: 'synthetic-result.json'}}};
      value = {reviews: view === 'acked' ? [info] : view === 'approved' ? [] : view === 'completed' ? [completed] : [{...row, id: 'other'}, row],
        selected_id: query.has('selected') ? selected : null, counts: {pending: 315, approved: 0, completed: 1, acked: 1, rejected: 0},
        pending_count: 315, has_more: view === 'pending', view};
    }
    return {ok: true, json: async () => value};
  }
});
const settle = () => new Promise(resolve => setImmediate(resolve));
await settle();
assert.equal(element('handoff-rows').children.length, 1, 'focused link shows only its own request');
assert.equal(element('handoff-rows').children[0].children[0].dataset.reviewId, selected);
assert.equal(focused, 1, 'selected card is brought into view');
const timer = [...timers.values()].find(timer => timer.delay === 30000);
assert.ok(timer, 'background refresh is still scheduled'); timer.callback(); await settle();
const loads = calls.filter(url => url.startsWith('/api/admin/handoff-reviews/'));
assert.equal(loads.length, 2);
assert.ok(loads[0].includes('selected=' + sidecar));
assert.ok(loads[1].includes('selected=' + selected));
assert.equal(location.searchParams.get('handoff'), selected, 'supporting-file links resolve to the actual request');
assert.equal(focused, 1, 'background refresh does not steal focus again');
element('handoff-tab-pending').listeners.click(); await settle();
assert.ok(!calls.filter(url => url.startsWith('/api/admin/handoff-reviews/')).at(-1).includes('selected='));
assert.equal(element('handoff-rows').children.length, 2, 'explicit tab choice returns to the full list');
element('handoff-tab-acked').listeners.click(); await settle();
assert.equal(location.searchParams.get('handoff_status'), 'acked');
assert.equal(element('handoff-rows').children[0].children[0].dataset.reviewId, 'acked-info');
assert.ok(JSON.stringify(element('handoff-rows')).includes('Acked'), 'acknowledgement has its own decision label');
element('handoff-tab-approved').listeners.click(); await settle();
assert.ok(!JSON.stringify(element('handoff-rows')).includes('acked-info'), 'acknowledgements never appear under Approved');
element('handoff-tab-completed').listeners.click(); await settle();
assert.equal(location.searchParams.get('handoff_status'), 'completed');
assert.equal(element('handoff-rows').children[0].children[0].dataset.reviewId, 'finished-task');
assert.ok(!JSON.stringify(element('handoff-rows')).includes('Revoke approval'), 'completed cards do not offer revocation');
row.status='approved';row.execution={...row.execution,state:'reconcile_required',approval_available:false,label:'Linked work: reconcile required.'};
row.followup={progress:{label:'Still waiting for team receipt'},delivery:[],team_reports:[]};
element('handoff-tab-pending').listeners.click();await settle();
assert.ok(JSON.stringify(element('handoff-rows')).includes('Your approval is saved.'));
assert.ok(!JSON.stringify(element('handoff-rows')).includes('Waiting for developer setup'));
assert.ok(!JSON.stringify(element('handoff-rows')).includes('Still waiting for team receipt'));
row.followup.message={decision_id:'fixture-decision',decision:'approve',
  recipients:['server_b'],published:false,reason:'handoff_source_timeout',can_retry:true};
element('handoff-tab-bridge').listeners.click();await settle();
assert.equal(location.searchParams.get('handoff_status'),'bridge');
assert.ok(JSON.stringify(element('handoff-rows')).includes('The shared exchange timed out.'));
assert.ok(JSON.stringify(element('handoff-rows')).includes('Retry message delivery'));
row.followup.message.published=true;row.followup.message.can_retry=false;
element('handoff-tab-bridge').listeners.click();await settle();
assert.ok(JSON.stringify(element('handoff-rows')).includes('Waiting for team receipt'));
assert.ok(!JSON.stringify(element('handoff-rows')).includes('Retry message delivery'));
console.log('Handoff selected-request refresh and navigation checks passed.');
