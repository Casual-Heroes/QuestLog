// Exercise the shipped queue script's tab visibility and selected-task behavior.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const elements = new Map(), events = new Map(), timers = new Map();
let hidden = true, observer, requests = 0, timerId = 0, scrolls = 0;
class Element {
  set innerHTML(_value) { throw new Error('Untrusted findings must render as text.'); }
  constructor() { this.children = []; this.dataset = {}; this.listeners = {}; this.attrs = {}; this.value = ''; this.classList = {contains: () => hidden}; }
  get options() { return this.children; }
  set id(value) { this._id = value; elements.set(value, this); }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren(...children) { this.children = children; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  setAttribute(name, value) { this.attrs[name] = value; }
  focus() {}
  click() { this.listeners.click?.(); }
  querySelector() { return null; }
  remove() {}
  scrollIntoView() { scrolls++; }
}
const element = id => { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); };
const taskId = '00000000-0000-4000-8000-000000000001';
const data = {policy: {enabled: true}, workers: [], tasks: [{id: taskId, action: 'review', team: 'server_b',
  worker_id: 'core', state: 'completed', display_state: 'completed', queue_order: 1, instructions: 'Synthetic review.',
  checks: ['result'], worktree: '/synthetic', artifact_sha256: 'a'.repeat(64), approval_revision: 2,
  delivered_artifacts: [{name:'fixture-result.json',sha256:'f'.repeat(64),findings:{text:'<script>literal finding</script>',truncated:false}}]},
  {id: 'older-unresolved', action: 'review', team: 'server_a', worker_id: 'server-a', state: 'reconcile_required',
    display_state: 'reconcile_required', queue_order: 0, instructions: 'Needs reconciliation.', checks: ['result'],
    worktree: '/synthetic-server-a', artifact_sha256: 'b'.repeat(64)}]};
for (const [id, state, workflow] of [['pending','pending_approval',{state:'awaiting_decision'}],
  ['rejected','cancelled',{state:'rejected'}],['approved-active','queued',{state:'approved'}],['policy-active','queued',null]]) {
  data.tasks.push({...data.tasks[0], id, state, display_state: state, workflow, approval_revision: null});
}
data.tasks.push({...data.tasks[1],id:'revoked-unresolved',queue_order:-1,authorized_until:0,workflow:{state:'approved'}});
let cancellations=0;
vm.runInNewContext(fs.readFileSync('app/questlog_web/static/questlog_web/questlog-dispatcher.20261122-reviewed02.js', 'utf8'), {
  document: {getElementById: element, createElement: () => new Element(), readyState: 'complete', hidden: false,
    addEventListener(name, fn) { events.set(name, fn); }},
  location: {search: '?tab=work-approvals&dispatcher_task=' + taskId}, URLSearchParams, AbortController,
  setTimeout(fn, delay) { const id = ++timerId; timers.set(id, {fn, delay}); return id; },
  clearTimeout(id) { timers.delete(id); },
  MutationObserver: class { constructor(fn) { observer = fn; } observe() {} },
  async csrfFetch(_url, options) {
    if(options.method==='POST'){
      const body=JSON.parse(options.body);assert.equal(body.operation,'cancel');assert.equal(body.task_id,'older-unresolved');
      const task=data.tasks.find(task=>task.id===body.task_id);task.authorized_until=0;
      task.last_report='Owner cancelled/revoked this task.';cancellations++;
      return {ok:true,json:async()=>({task})};
    }
    assert.equal(options.method, 'GET'); requests++; return {ok: true, json: async () => data};
  }
});
const settle = () => new Promise(resolve => setImmediate(resolve));
await settle(); assert.equal(requests, 0, 'hidden tab makes no queue requests');
hidden = false; observer(); await settle();
assert.equal(requests, 1); assert.equal(scrolls, 1, 'selected task is scrolled into view in its own tab');
assert.equal(element('dispatcher-tasks').children.length, 1, 'selected completed task opens its own status');
assert.equal(element('work-tab-completed').attrs['aria-selected'], 'true');
assert.ok(JSON.stringify(element('dispatcher-tasks')).includes('Worker findings'));
assert.ok(JSON.stringify(element('dispatcher-tasks')).includes('<script>literal finding</script>'));
for (const [view, expected] of [['pending',1],['approved',2],['active',2],['completed',1],['rejected',2],['attention',1],['all',7]]) {
  element('work-tab-' + view).click();
  assert.equal(element('dispatcher-tasks').children.length, expected, view + ' filters actual task states');
  assert.equal(element('work-tab-' + view).attrs['aria-selected'], 'true');
}
assert.equal(element('dispatcher-tasks').children[0]._id, 'dispatcher-task-pending');
assert.equal(element('dispatcher-tasks').children[1]._id, 'dispatcher-task-older-unresolved');
assert.equal(requests, 1, 'status changes filter locally without extra requests or mutations');
assert.ok([...timers.values()].some(timer => timer.delay === 15000));
hidden = true; observer();
assert.ok(![...timers.values()].some(timer => timer.delay === 15000), 'closing the tab stops its poll timer');
events.get('questlog-workflow-changed')(); await settle();
assert.equal(requests, 1, 'background workflow updates do not load a hidden tab');
hidden = false; observer(); await settle();
assert.equal(requests, 2); assert.equal(scrolls, 1, 'reopening refreshes without repeatedly moving focus');
element('work-tab-rejected').click();
const revokedCard=element('dispatcher-task-revoked-unresolved');
assert.ok(element('dispatcher-tasks').children.includes(revokedCard));
assert.ok(JSON.stringify(revokedCard).includes('Revoked — reconciliation pending'));
assert.ok(!revokedCard.children.some(child=>child.textContent==='Cancel / revoke task'));
element('work-tab-attention').click();
const original=data.tasks.find(task=>task.id==='older-unresolved');
original.workflow={state:'approved'};original.authorized_until=9999999999;original.revision=5;
events.get('questlog-workflow-changed')();await settle();
const card=element('dispatcher-task-older-unresolved');
card.children.find(child=>child.textContent==='Cancel / revoke task').click();
const confirmation=card.children.find(child=>child.dataset.dispatcherConfirm);
confirmation.children.find(child=>child.textContent==='Confirm action').click();await settle();
assert.equal(cancellations,1,'one confirmation sends exactly one cancellation');
assert.equal(original.state,'reconcile_required','cancellation preserves unresolved dispatch history');
assert.equal(element('work-tab-attention').textContent,'Needs attention (0)');
assert.ok(!element('dispatcher-tasks').children.some(child=>child._id==='dispatcher-task-older-unresolved'));
element('work-tab-rejected').click();
const updated=element('dispatcher-task-older-unresolved');
assert.ok(element('dispatcher-tasks').children.includes(updated));
assert.ok(JSON.stringify(updated).includes('Revoked — reconciliation pending'));
assert.ok(JSON.stringify(updated).includes('no further cancellation is needed'));
assert.ok(!updated.children.some(child=>child.textContent==='Cancel / revoke task'));
element('work-tab-approved').click();
assert.ok(!element('dispatcher-tasks').children.some(child=>child._id==='dispatcher-task-older-unresolved'));
data.tasks.push({...data.tasks[0],id:'reviewed-failed',state:'failed',display_state:'failed',
  failure_acknowledged:true,last_report:'Original failure retained'}, {...data.tasks[0],id:'new-failed',
  state:'failed',display_state:'failed',failure_acknowledged:false});
events.get('questlog-workflow-changed')();await settle();
element('work-tab-attention').click();
assert.deepEqual(element('dispatcher-tasks').children.map(card=>card._id).sort(),
  ['dispatcher-task-new-failed']);
assert.ok(element('dispatcher-task-new-failed').children.some(child=>child.textContent==='Acknowledge failure'));
assert.ok(!element('dispatcher-task-revoked-unresolved').children.some(child=>child.textContent==='Acknowledge failure'));
element('work-tab-reviewed').click();
assert.equal(element('dispatcher-tasks').children.length,1);
assert.ok(JSON.stringify(element('dispatcher-tasks')).includes('Original failure retained'));
console.log('Work approvals tab visibility, refresh and selected-task checks passed.');
