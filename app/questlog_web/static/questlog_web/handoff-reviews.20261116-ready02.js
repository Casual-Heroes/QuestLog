/* Text-only handoff explanations. No Markdown HTML, packet evaluation or execution. */
(() => {
  'use strict';
  function start() {
    const el = id => document.getElementById(id);
    if (!el('handoff-review-panel')) return;
    let rows = [], selected = null, config = null, offset = 0, timer = null, busy = false, settingsLoaded = false;
    let view = new URLSearchParams(window.location.search).get('handoff_status') || 'pending', generation = 0, focusConsumed = false;
    if (!['pending', 'approved', 'rejected'].includes(view)) view = 'pending';
    const viewHelp = {
      pending: 'Awaiting your decision or missing details. Expired approvals return here.',
      approved: 'Approved actions and acknowledged information. Acknowledgement is not installation or completion.',
      rejected: 'Rejected, revoked and replaced handoffs. Their original decisions and history are preserved.'
    };
    function renderTabs(counts = {}) {
      for (const name of ['pending', 'approved', 'rejected']) {
        const tab = el('handoff-tab-' + name);
        tab.setAttribute('aria-selected', String(name === view));
        tab.tabIndex = name === view ? 0 : -1;
        tab.textContent = name[0].toUpperCase() + name.slice(1) + (Number.isInteger(counts[name]) ? ` (${counts[name]})` : '');
      }
      el('handoff-results').setAttribute('aria-labelledby', 'handoff-tab-' + view);
      el('handoff-view-help').textContent = viewHelp[view];
    }
    const cards = new Map(), pending = new Set();
    const feedback = (row, text) => {
      const card = cards.get(row.id), output = card?.querySelector('[data-handoff-feedback]');
      if (output) output.textContent = text;
      else status(text);
    };
    const status = text => { el('handoff-status').textContent = text; };
    const labels = {server_a: 'Server A — QuestLog', server_b: 'Server B — Core', desktop: 'Windows Desktop', addon: 'FFXIV add-on', none: 'No installation target'};
    const request = async (url, options = {}) => {
      const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 15000);
      try {
        const response = await csrfFetch(url, {cache: 'no-store', ...options, signal: controller.signal, headers: {Accept: 'application/json', ...(options.headers || {})}});
        let value; try { value = await response.json(); } catch (_) { throw Error(`QuestLog returned HTTP ${response.status}; refresh your Admin sign-in if needed`); }
        if (!response.ok) throw Error(value.error || `Request failed (HTTP ${response.status})`); return value;
      } catch (error) { if (error.name === 'AbortError') throw Error('Request timed out. No automatic action retry was made'); throw error; }
      finally { clearTimeout(timeout); }
    };
    const node = (tag, text, className = '') => { const value = document.createElement(tag); value.textContent = text; value.className = className; return value; };
    const button = (title, fn) => { const value = node('button', title); value.type = 'button'; value.addEventListener('click', fn); return value; };
    const details = (title, text) => { const value = document.createElement('details'); value.appendChild(node('summary', title)); value.appendChild(node('pre', text)); return value; };
    const field = (grid, label, value) => { const box = node('div', '', 'handoff-field'); box.appendChild(node('strong', label)); box.appendChild(node('span', value || 'Not supplied')); grid.appendChild(box); };
    const decide = (row, action) => {
      const card = cards.get(row.id); if (!card || pending.has(row.id)) return;
      card.querySelector('[data-handoff-confirmation]')?.remove();
      const info = row.context?.description;
      const prompt = action === 'approve' ? `Approve only this action?\n${info?.title || row.path}\n${labels[info?.target] || 'Unknown target'}\n${info?.install_location || 'Location not supplied'}\n${row.plan?.command || ''}\n${row.execution?.task_id ? 'This queues the exact linked task '+row.execution.task_id+'. Completion requires a separate verified receipt.' : 'This is review permission only. No installation or automatic work will start.'}` : `${action.replaceAll('_', ' ')}: ${info?.title || row.context?.document_title || row.path}?`;
      const confirmation = node('div', '', 'handoff-warning'); confirmation.dataset.handoffConfirmation = '';
      confirmation.appendChild(node('pre', prompt));
      let reason;
      if (['reject', 'request_info'].includes(action)) {
        const label = node('label', 'Explain what needs changing — sent back to the responsible team');
        reason = document.createElement('textarea');reason.maxLength = 1200;reason.required = true;
        label.appendChild(reason);confirmation.appendChild(label);
      }
      const confirmButton = button(action === 'approve' ? 'Confirm approval' : `Confirm ${action.replaceAll('_', ' ')}`, async () => {
        if (pending.has(row.id)) return;
        if (reason && !reason.value.trim()) { reason.focus();feedback(row, 'Please explain what needs changing.');return; }
        pending.add(row.id); confirmButton.disabled = true;
        feedback(row, 'Saving your decision…');
        try { await request(`/api/admin/handoff-reviews/${row.id}/`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({
          action, expected_revision: row.revision, sha256: row.sha256, plan_digest: row.plan_digest, ...(reason ? {reason:reason.value.trim()} : {})})});
          confirmation.remove(); await load();document.dispatchEvent(new Event('questlog-workflow-changed'));
          feedback(row, action === 'approve' ? (row.execution?.task_id ? 'Exact linked action queued. See Work approvals and progress for its receipt.' : 'Review decision saved. No installation or automatic work was started.') : 'Decision and feedback saved.'); }
        catch (error) { feedback(row, `${error.message}. Reload the review; no automatic retry was made.`); }
        finally { pending.delete(row.id); confirmButton.disabled = false; }
      });
      confirmation.appendChild(confirmButton); confirmation.appendChild(button('Cancel', () => confirmation.remove()));
      card.appendChild(confirmation); confirmation.scrollIntoView({block: 'nearest'}); confirmButton.focus({preventScroll: true});
    };
    const openPlan = row => {
      selected = row; const info = row.context?.description;
      el('handoff-plan-form').classList.remove('hidden');
      cards.get(row.id)?.appendChild(el('handoff-plan-form'));
      el('handoff-selected').textContent = `${info?.title || row.path}\n${labels[info?.target] || 'Unknown target'} — ${info?.install_location || 'No location supplied'}`;
      el('handoff-summary').value = row.plan?.summary || info?.summary || '';
      el('handoff-command').value = row.plan?.command || info?.proposed_command || '';
      el('handoff-action').value = row.plan?.action || info?.requested_action || '';
      el('handoff-target').value = row.plan?.target || info?.target || '';
      const workerSelect=el('handoff-dispatch-worker');workerSelect.replaceChildren(node('option','Decision delivery only — no execution'));workerSelect.options[0].value='';
      el('handoff-dispatch-checks').value='';
      request('/api/admin/questlog-dispatcher/').then(value=>{
        if(selected?.id!==row.id)return;
        for(const worker of value.workers||[])if(worker.enabled){const option=node('option',worker.team+' — '+worker.worktree);option.value=worker.id;workerSelect.appendChild(option);}
      }).catch(error=>feedback(row,'Worker list unavailable: '+error.message));
      el('handoff-plan-form').scrollIntoView({block: 'nearest'}); el('handoff-summary').focus({preventScroll: true});
      feedback(row, 'Review the populated action below, then save it for approval.');
    };
    function renderCard(row) {
      const ctx = row.context, info = ctx?.description;
      const kind = ctx?.kind || 'unknown';
      const card = node('article', '', 'handoff-card');
      cards.set(row.id, card); card.dataset.reviewId = row.id;
      card.appendChild(node('h4', info?.title || ctx?.document_title || row.path.split('/').pop()));
      if (!ctx) {
        card.appendChild(node('p', 'Received. Reading the handoff automatically — no form to fill in and no approval needed to capture its details.', 'handoff-info'));
        card.appendChild(details('Arrival identity', `File: ${row.path}\nSHA-256: ${row.sha256}`));
        return card;
      }
      card.appendChild(node('p', info?.summary || ctx.document_summary || (kind === 'receipt' ? 'Installation or verification evidence. This is not another request to install.' : 'Received. Waiting for readable sender context; no installation is authorized.'), 'handoff-summary'));
      const grid = node('div', '', 'handoff-grid');
      field(grid, 'From (declared)', info?.publisher || ctx?.declared_publisher || 'Delivered through Server B; original publisher not identified');
      if ((info?.recipients || ctx.declared_recipients || []).length) field(grid, 'For', (info?.recipients || ctx.declared_recipients).join(', '));
      field(grid, 'Purpose', {action_request: 'Action requested', receipt: 'Receipt / evidence — no installation requested', report: 'Report — no installation requested', documentation: 'Supporting instructions', unknown: 'Purpose not supplied'}[kind]);
      field(grid, 'Required action', ['receipt','documentation','report'].includes(kind) ? 'Read / acknowledge — nothing to install' : info?.requested_action?.replaceAll('_', ' ') || 'Sender must provide installation instructions');
      if (info?.target || ctx.document_target) field(grid, 'Target machine / application', labels[info?.target || ctx.document_target]);
      if (info?.install_location || ctx.document_location) field(grid, 'Install location / working directory', info?.install_location || ctx.document_location);
      if (ctx.reported_status) field(grid, 'Reported state', ctx.reported_status);
      field(grid, 'Review decision', row.status.replaceAll('_', ' '));
      if(row.execution){
        field(grid,'Execution status',row.execution.label);
        if(row.execution.task_id)field(grid,'Exact queued / proposed task',row.execution.task_id);
        if(row.execution.state==='approved_not_queued')card.appendChild(node('p',
          'You already approved this. That decision is preserved, but it did not create an execution job. The responsible team must supply the missing native setup; do not guess checks or procedures. Changed installation details require a new exact review.', 'handoff-warning'));
      }
      const followup = row.followup;
      if (followup) {
        if (followup.progress?.label) field(grid, 'Work / receipt status', followup.progress.label);
        field(grid, 'Decision return to teams', followup.delivery.length ? 'Published to shared exchange; team receipt is separate' : followup.routing_missing ? 'Cannot route: publisher / recipient must be identified' : ['approved','acknowledged','needs_info','rejected','revoked'].includes(row.status) ? 'Queued for automatic return to the named teams' : 'No owner decision to send yet');
        for (const report of followup.team_reports) {
          field(grid, `${labels[report.recipient] || report.recipient} — team report`, `${report.status.replaceAll('_', ' ')}: ${report.summary}`);
          if (report.status === 'completed') field(grid, 'Completion evidence — reported, not independently verified', report.result_artifacts.map(item => `${item.name}\nSHA-256: ${item.sha256}`).join('\n'));
        }
      }
      if (info) {
        field(grid, 'What changes', info.changes.join('\n') || 'Explicitly no changes');
        field(grid, 'Prerequisites', info.prerequisites.join('\n') || 'Publisher declares none');
        field(grid, 'Restart / disruption', info.restart_impact);
        field(grid, 'Rollback', info.rollback);
      }
      card.appendChild(grid);
      if (!ctx) card.appendChild(node('p', 'Waiting for readable context. No installation approval is available.', 'handoff-warning'));
      else if (kind === 'action_request' && !ctx.approval_ready) card.appendChild(node('p', 'Approval blocked — missing: ' + ctx.missing_fields.join(', '), 'handoff-warning'));
      else if (kind === 'unknown') card.appendChild(node('p', 'Waiting for sender details. No installation is authorized; you do not need to write those details.', 'handoff-warning'));
      if (ctx?.errors?.length) card.appendChild(node('p', ctx.errors.join(' '), 'handoff-info'));
      if (ctx?.reported_status) card.appendChild(node('p', 'Reported state is publisher evidence, not an independently verified runtime check.', 'handoff-info'));
      if (ctx?.document_text) card.appendChild(details('Read handoff document (literal text; file hash verified)', ctx.document_text));
      else card.appendChild(node('p', ctx?.document_state === 'not_text' ? (kind === 'documentation' ? 'Source archive — not an installer. Sender instructions are shown above; archive contents were not executed.' : 'Archive not extracted. Installation details must come from its publisher description and linked documents.') : 'Document preview is unavailable or withheld. Request a bounded, credential-free handoff.', 'handoff-info'));
      if (info?.related?.length) {
        const related = info.related.map(item => `${item.label}\nSHA-256: ${item.artifact_sha256}`).join('\n\n');
        card.appendChild(details('Related supporting files (explicit publisher references)', related));
      }
      if (ctx.document_sections?.length) card.appendChild(details('Topics covered in this handoff', ctx.document_sections.join('\n')));
      if (row.plan) card.appendChild(details('Exact reviewed plan', `${row.plan.summary}\n${row.plan.command}`));
      card.appendChild(details('Technical details', `File: ${row.path}\nSHA-256: ${row.sha256}\nDelivery: ${ctx?.delivery_source || 'Server B watcher over SSH'}\nPublisher identity is declared, not authenticated by a filename.\nRevision: ${row.revision}`));
      const actions = node('div', '', 'handoff-actions');
      const output = node('p', '', 'handoff-info'); output.dataset.handoffFeedback = ''; output.setAttribute('role', 'status'); output.setAttribute('aria-live', 'polite'); output.tabIndex = -1;
      card.appendChild(output);
      const terminal = ['superseded', 'rejected'].includes(row.status);
      const executionNeeded=row.execution?.requires_execution ?? ['implement','test','package','install','update','activate','restart','rollback'].includes(row.plan?.action || info?.requested_action);
      const executableReady=Boolean(row.execution?.approval_available && row.execution?.task_id);
      if (!terminal && row.approval_context_ready && !executionNeeded) actions.appendChild(button('Review proposed action', () => openPlan(row)));
      if (!terminal && executionNeeded && !executableReady && row.execution?.state!=='approved_not_queued')card.appendChild(node('p',
        'Waiting for developer setup — no installation approval is available yet. Required checks and the exact local procedure must come from the sender, not from you.', 'handoff-warning'));
      if (!terminal && row.status === 'ready' && row.approval_context_ready && (!executionNeeded || executableReady)) {
        const approve = button('Approve exact action', () => decide(row, 'approve')); approve.className = 'handoff-approve'; actions.appendChild(approve);
      }
      if (!terminal && kind !== 'action_request' && ctx && (kind === 'receipt' || kind === 'report' || kind === 'documentation' || ctx.document_text) && row.status !== 'acknowledged') actions.appendChild(button('Acknowledge — no installation', () => decide(row, 'acknowledge')));
      if (!terminal && !row.approval_context_ready && (kind === 'unknown' || kind === 'action_request' || ctx?.errors?.length)) actions.appendChild(button('Request missing details', () => decide(row, 'request_info')));
      if (!terminal) actions.appendChild(button('Refresh document / description', () => decide(row, 'refresh_context')));
      if (row.status === 'approved') actions.appendChild(button('Revoke approval', () => decide(row, 'revoke')));
      if (['pending_review', 'ready', 'needs_info'].includes(row.status)) actions.appendChild(button('Reject', () => decide(row, 'reject')));
      const loadHistory = async (identity, label) => {
        try { const value = await request(`/api/admin/handoff-reviews/${identity}/history/`);
          const text = value.events.map(item => `${new Date(item.created_at * 1000).toLocaleString()} — ${item.action.replaceAll('_', ' ')} — revision ${item.revision}\n${item.followup ? JSON.stringify(item.followup, null, 2) : item.plan?.schema === 'questlog.handoff-feedback.v1' ? item.plan.reason : item.plan ? item.plan.summary + '\n' + item.plan.command : item.context ? 'Handoff context updated; no execution authorized.' : ''}`).join('\n\n');
          const history = details(label || (value.truncated ? 'Latest 100 history entries' : 'History'), text || 'No history entries yet.'); history.open = true;
          card.appendChild(history); history.scrollIntoView({block: 'nearest'}); feedback(row, 'History loaded below.');
        } catch (error) { feedback(row, error.message); }
      };
      actions.appendChild(button('History', () => loadHistory(row.id)));
      if (row.supporting_metadata?.length) {
        const metadata = node('details'); metadata.appendChild(node('summary', 'Supporting metadata — no separate approval'));
        for (const item of row.supporting_metadata) {
          metadata.appendChild(node('p', `${item.path}\nSHA-256: ${item.sha256}\nRecorded state: ${item.status.replaceAll('_', ' ')}`));
          metadata.appendChild(button('Metadata history', () => loadHistory(item.id, 'Metadata history: ' + item.path)));
        }
        card.appendChild(metadata);
      }
      card.appendChild(actions);
      if (selected?.id === row.id) card.appendChild(el('handoff-plan-form'));
      return card;
    }
    function render() {
      // Preserve the actual form node and unsaved inputs across summary polls.
      el('handoff-review-panel').appendChild(el('handoff-plan-form')); cards.clear();
      el('handoff-rows').replaceChildren(); const groups = new Map();
      for (const row of rows) {
        const info = row.context?.description;
        const key = info?.handoff_id ? `${info.publisher}\n${info.handoff_id}` : row.id;
        if (!groups.has(key)) groups.set(key, []); groups.get(key).push(row);
      }
      for (const group of groups.values()) {
        const section = node('section', '', 'handoff-group');
        if (group.length > 1) section.appendChild(node('h3', `${group[0].context.description.handoff_id} — ${group.length} related files, separate decisions`));
        for (const row of group) section.appendChild(renderCard(row));
        el('handoff-rows').appendChild(section);
      }
    }
    const visible = () => !document.hidden && !el('panel-handoff-reviews').classList.contains('hidden');
    const schedule = () => { clearTimeout(timer); timer = setTimeout(() => { if (visible()) load(); else schedule(); }, 30000); };
    async function load() {
      if (busy) return; busy = true; clearTimeout(timer);
      const requestGeneration = generation;
      try {
        const focus = focusConsumed ? null : new URLSearchParams(window.location.search).get('handoff');
        const suffix = '?offset=' + offset + '&view=' + view + (/^[a-f0-9-]{36}$/.test(focus || '') ? '&selected=' + encodeURIComponent(focus) : '');
        const result = await request('/api/admin/handoff-reviews/' + suffix);
        if (requestGeneration !== generation) return;
        focusConsumed = true;
        if (['pending', 'approved', 'rejected'].includes(result.view)) view = result.view;
        rows = result.reviews; renderTabs(result.counts);
        const location = new URL(window.location.href); location.searchParams.set('tab', 'handoff-reviews'); location.searchParams.set('handoff_status', view);
        window.history.replaceState(null, '', location);
        el('handoff-pending-count').textContent = `(${result.pending_count} awaiting review or acknowledgement)`;
        el('handoff-prev').disabled = offset === 0; el('handoff-next').disabled = !result.has_more;
        render();
        if (!rows.length) el('handoff-rows').appendChild(node('p', `No ${view} handoffs.`, 'handoff-info'));
        const last = result.last_poll_at ? new Date(result.last_poll_at * 1000).toLocaleString() : 'not checked yet';
        status(`Monitor ${result.monitor_enabled ? 'enabled' : 'paused'}; last intake ${last}; document context ${result.context_enabled ? 'enabled' : 'awaiting deployment activation'}. Only a ready, explicitly linked task can run after approval. Acknowledgements never install anything.`);
      } catch (error) { if (requestGeneration === generation) status(error.message); }
      finally { busy = false; if (requestGeneration !== generation && visible()) load(); else schedule(); }
    }
    for (const name of ['pending', 'approved', 'rejected']) {
      const choose = () => {
        view = name; generation++; offset = 0; focusConsumed = true;
        const location = new URL(window.location.href); location.searchParams.delete('handoff');
        location.searchParams.set('handoff_status', view); window.history.replaceState(null, '', location);
        selected = null; el('handoff-plan-form').classList.add('hidden'); renderTabs();
        load();
      };
      el('handoff-tab-' + name).addEventListener('click', choose);
      el('handoff-tab-' + name).addEventListener('keydown', event => {
        const names = ['pending', 'approved', 'rejected'], direction = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
        if (!direction) return; event.preventDefault(); const next = names[(names.indexOf(name) + direction + 3) % 3];
        el('handoff-tab-' + next).click(); el('handoff-tab-' + next).focus();
      });
    }
    renderTabs();
    const fill = (id, values, chosen) => {
      el(id).replaceChildren();
      for (const value of [{id: '', name: 'Not configured'}, ...values]) {
        const option = node('option', value.name || value.channel_name || value.id || 'Not configured');
        option.value = value.id ?? value.channel_id ?? ''; option.selected = String(option.value) === String(chosen || ''); el(id).appendChild(option);
      }
    };
    const channels = async chosen => {
      fill('handoff-channel', [], ''); if (!el('handoff-guild').value) return;
      const result = await request(`/api/admin/fluxer-guild/${encodeURIComponent(el('handoff-guild').value)}/channels/`); fill('handoff-channel', result.channels || [], chosen);
    };
    async function settings() {
      try {
        const [configs, guilds] = await Promise.all([request('/api/admin/fluxer-webhooks/'), request('/api/admin/fluxer-guilds/')]);
        config = configs.configs.find(item => item.event_type === 'handoff_review');
        fill('handoff-guild', guilds.guilds || [], config?.guild_id); await channels(config?.channel_id);
        el('handoff-enabled').checked = Boolean(config?.is_enabled);
        if (config?.discord_webhook_configured) el('handoff-discord').placeholder = 'Configured — leave blank to preserve';
      } catch (error) { status(error.message); }
    }
    el('handoff-guild').addEventListener('change', () => channels('').catch(error => status(error.message)));
    el('handoff-prev').addEventListener('click', () => { offset = Math.max(0, offset - 50); load(); });
    el('handoff-next').addEventListener('click', () => { offset += 50; load(); });
    el('handoff-save-alerts').addEventListener('click', async () => {
      if (!config) { status('Run the handoff review setup first.'); return; }
      const option = el('handoff-channel').selectedOptions[0];
      const value = {guild_id: el('handoff-guild').value, channel_id: el('handoff-channel').value, channel_name: option?.value ? option.textContent : '', is_enabled: el('handoff-enabled').checked};
      if (el('handoff-discord').value) value.discord_webhook_url = el('handoff-discord').value;
      try { await request(`/api/admin/fluxer-webhooks/${config.id}/`, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(value)}); el('handoff-discord').value = ''; status('Alert destinations saved.'); }
      catch (error) { status(error.message); }
    });
    el('handoff-plan-form').addEventListener('submit', async event => {
      event.preventDefault(); if (!selected) return;
      const row = selected; if (pending.has(row.id)) return; pending.add(row.id);
      feedback(row, 'Saving the reviewed plan…');
      try { const workerId=el('handoff-dispatch-worker').value;
        const checks=el('handoff-dispatch-checks').value.split('\n').map(value=>value.trim()).filter(Boolean);
        if(workerId && !checks.length)throw Error('Specify the checks required for worker completion.');
        const taskAction={review_only:'review',implement:'implement',test:'test',package:'package'}[el('handoff-action').value];
        if(workerId && !taskAction)throw Error('Bind installations through the exact registered deployment proposal. Document commands cannot become executable procedures.');
        const prepared=await request(`/api/admin/handoff-reviews/${selected.id}/`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'prepare', expected_revision: selected.revision, sha256: selected.sha256,
        plan: {summary: el('handoff-summary').value, target: el('handoff-target').value, action: el('handoff-action').value, command: el('handoff-command').value}})});
        if(workerId)await request('/api/admin/questlog-dispatcher/workflow/',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
          operation:'bind_review',review_id:prepared.review.id,expected_review_revision:prepared.review.revision,plan_digest:prepared.review.plan_digest,
          candidate:{worker_id:workerId,action:taskAction,artifact_sha256:prepared.review.sha256,instructions:prepared.review.plan.command,
            checks,dependencies:[],timeout_seconds:300,recipe_id:null,recipe_sha256:null,deployment:null}})});
        selected = null; el('handoff-plan-form').classList.add('hidden'); await load();
        document.dispatchEvent(new Event('questlog-workflow-changed'));
        feedback(row, 'Plan saved. Use “Approve exact action” on this card to approve it.');
      } catch (error) { feedback(row, error.message); }
      finally { pending.delete(row.id); }
    });
    el('handoff-cancel-plan').addEventListener('click', () => {
      selected = null; el('handoff-plan-form').classList.add('hidden');
    });
    const onVisible = () => { if (visible()) { if (!settingsLoaded) { settingsLoaded = true; settings(); } load(); } };
    new MutationObserver(onVisible).observe(el('panel-handoff-reviews'), {attributes: true, attributeFilter: ['class']});
    document.addEventListener('visibilitychange', onVisible); onVisible();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
