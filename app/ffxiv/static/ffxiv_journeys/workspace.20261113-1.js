/* Owner-bound FFXIV Journey UI. No sample data, tokens, game commands or private AI forwarding. */
(() => {
  'use strict';
  document.addEventListener('submit', event => {
    const form = event.target;
    if (!form.matches('.xiv-journey form[method="post"]') || event.defaultPrevented) return;
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) { event.preventDefault(); return; }
    if (form.dataset.submitting === 'yes') { event.preventDefault(); return; }
    form.dataset.submitting = 'yes';
    // Keep the named submit button enabled until form serialization.
    form.setAttribute('aria-busy', 'true');
  });
  document.querySelectorAll('[data-plan-form]').forEach(form => {
    form.addEventListener('input', () => { form.dataset.dirty = 'yes'; });
  });
  const root = document.querySelector('[data-xiv-workspace]');
  if (!root) return;
  const data = document.getElementById('xiv-journey-data');
  if (!data) return;
  let current;
  try { current = JSON.parse(data.textContent); } catch (_) { return; }
  const sourceId = root.dataset.sourceId;
  const endpoint = new URL(root.dataset.snapshotUrl, window.location.origin);
  if (endpoint.origin !== window.location.origin || !endpoint.pathname.startsWith('/api/ffxiv/journeys/') || endpoint.search || endpoint.hash) return;
  let generation = 0, busy = false, timer = null, controller = null;
  let anchor = performance.now(), duration = 0, stale = false, failures = 0, retryAt = 0, terminal = false;
  const node = id => document.getElementById(id);
  const text = (id, value) => { const element = node(id); if (element) element.textContent = value; };
  const number = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
  function time(value) {
    if (!number(value)) return '—';
    const seconds = Math.floor(value);
    return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60].map(part => String(part).padStart(2, '0')).join(':');
  }
  function message(value) {
    const element = node('xiv-sync-message');
    if (element) { element.hidden = !value; element.textContent = value || ''; }
  }
  function safeDate(value) {
    if (!number(value)) return '';
    return new Date(value * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
  }
  function make(tag, className, value) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (value !== undefined) element.textContent = value;
    return element;
  }
  function hidden(form, name, value) {
    const input = document.createElement('input'); input.type = 'hidden'; input.name = name; input.value = String(value); form.append(input);
  }
  function goals(value) {
    const container = node('xiv-goal-cards');
    if (!container) return;
    const entries = value.goals;
    if (!Array.isArray(entries) || entries.length > 3) throw new Error('Invalid goal count');
    const count = root.querySelector('.xiv-goal-count');
    if (count) count.textContent = entries.length + ' / 3';
    const fragment = document.createDocumentFragment();
    if (!entries.length) {
      const empty = make('div', 'xiv-goal-empty');
      empty.append(make('span', '', '◇'), make('h3', '', 'Make room for a long-term goal.'), make('p', '', 'Import your in-game watchlist through Desktop, then choose 1–3 achievements here.'));
      fragment.append(empty);
    }
    entries.forEach(goal => {
      const card = make('article', 'xiv-goal-card');
      card.append(make('p', 'xiv-mini-label', goal.requires_attention ? 'Needs attention' : goal.completed === true ? 'Completion reported' : goal.fresh && !stale ? 'From your watchlist' : 'Last saved progress'));
      card.append(make('h3', '', goal.name || 'Achievement name unavailable'));
      if (number(goal.current) && number(goal.target)) {
        const amount = make('p', 'xiv-goal-value', String(goal.current) + ' ');
        amount.append(make('small', '', '/ ' + goal.target)); card.append(amount);
        if (goal.target > 0) {
          const progress = document.createElement('progress'); progress.max = goal.target; progress.value = goal.current; progress.setAttribute('aria-label', 'Achievement progress'); card.append(progress);
        }
        card.append(make('p', 'xiv-help', goal.remaining + ' remaining' + (typeof goal.session_progress === 'number' ? ' · ' + goal.session_progress + ' this session' : '')));
      } else card.append(make('p', 'xiv-help', 'Progress unavailable—not zero.'));
      if (goal.requires_attention) card.append(make('p', 'xiv-help warning-text', 'No longer on the in-game watchlist. Last saved values are retained.'));
      if (goal.reward) card.append(make('p', 'xiv-help', 'Reward: ' + goal.reward));
      const csrf = root.querySelector('input[name="csrfmiddlewaretoken"]');
      if (csrf && number(value.source_revision)) {
        const form = document.createElement('form'); form.method = 'post';
        hidden(form, 'csrfmiddlewaretoken', csrf.value); hidden(form, 'expected_revision', value.source_revision); hidden(form, 'achievement_id', goal.achievement_id);
        const button = make('button', 'xiv-text-button', 'Remove from tracker'); button.type = 'submit'; button.name = 'action'; button.value = 'remove_goal'; form.append(button); card.append(form);
      }
      fragment.append(card);
    });
    container.replaceChildren(fragment);
  }
  function controls(value) {
    root.querySelectorAll('[name="control_revision"]').forEach(input => { if (input.form.dataset.submitting !== 'yes') input.value = value.control_revision; });
    root.querySelectorAll('[name="expected_revision"]').forEach(input => { if (input.form.dataset.submitting !== 'yes' && number(value.source_revision)) input.value = value.source_revision; });
    root.querySelectorAll('[name="planning_revision"]').forEach(input => {
      if (input.form.dataset.dirty !== 'yes' && input.form.dataset.submitting !== 'yes') input.value = value.planning_revision;
    });
    text('xiv-connection-description', value.source_enrolled ? 'A Tracker is linked. Received game facts remain separate from your written plans.' : 'No character is linked to this Journey yet. Your objectives and notes still work without AI.');
    const endForm = node('xiv-end-form');
    if (endForm) endForm.hidden = value.ended;
    const unlink = node('xiv-unlink-form');
    if (unlink) unlink.hidden = !value.source_enrolled;
    text('xiv-watchlist-count', value.watchlist_count === null ? 'Not imported' : value.watchlist_count + ' imported');
    const form = root.querySelector('[data-control-form]');
    if (!form || form.dataset.submitting === 'yes') return;
    form.querySelectorAll('button,p').forEach(element => element.remove());
    let action, title;
    if (value.ended) { action = 'reopen'; title = 'Reopen Journey'; }
    else if (value.clock.running) { action = 'pause'; title = 'Pause session'; }
    else if (!value.source_enrolled) { action = 'start'; title = 'Start manual session'; }
    else { form.append(make('p', 'xiv-help', 'Resume your linked Tracker in Desktop.')); return; }
    const button = make('button', 'xiv-button' + (action === 'pause' ? ' secondary' : ''), title);
    button.type = 'submit'; button.name = 'action'; button.value = action; form.append(button);
  }
  function paint(value, roundTrip = 0) {
    if (value.schema !== 'questlog.ffxiv-workspace.v1' || String(value.source_id) !== sourceId || !value.clock) throw new Error('Journey response mismatch');
    const changed = current.revision !== value.revision || stale;
    const oldPlan = current.planning_revision;
    current = value; anchor = performance.now(); duration = roundTrip / 1000;
    const fresh = !!value.source_connected && !stale;
    text('xiv-source-status', fresh ? 'Receiving game data' : stale ? 'Connection interrupted' : value.source_enrolled ? 'Waiting for game data' : 'Desktop not linked');
    node('xiv-source-status').classList.toggle('is-fresh', fresh);
    text('xiv-clock-mode', value.clock.mode === 'manual' ? 'Manual session timer' : 'Tracked session time');
    text('xiv-session-deaths', value.session_deaths); text('xiv-deaths', value.deaths);
    text('xiv-job', fresh && value.context.job ? value.context.job : 'Waiting for character data');
    text('xiv-level', fresh && value.context.level ? 'Level ' + value.context.level + (value.context.synced_level ? ' · Synced ' + value.context.synced_level : '') : 'Connect the FFXIV add-on through Desktop.');
    text('xiv-area', fresh && value.context.area ? value.context.area : 'Location unknown');
    const duty = value.duty;
    text('xiv-duty-name', duty ? duty.name || 'Duty name unavailable' : 'Ready when you enter a duty.');
    text('xiv-duty-status', duty ? duty.completed ? 'Completion reported' : duty.live && fresh ? 'In progress' : 'Last saved duty' : 'No duty received');
    text('xiv-duty-deaths', duty ? duty.personal_deaths : '—'); text('xiv-duty-wipes', duty ? duty.reported_wipes : '—');
    if (changed) {
      goals(value);
      const timeline = node('xiv-timeline');
      if (timeline) {
        const fragment = document.createDocumentFragment();
        (value.timeline || []).forEach(moment => {
          const li = make('li', ''); li.append(make('span', 'xiv-timeline-dot'), make('strong', '', moment.title), make('time', '', safeDate(moment.recorded_at))); fragment.append(li);
        });
        if (!fragment.childNodes.length) fragment.append(make('li', 'xiv-empty-line', 'No game moments received yet. Deaths and duty events appear here once tracking is connected.'));
        timeline.replaceChildren(fragment);
      }
    }
    controls(value);
    if (oldPlan !== value.planning_revision && root.querySelector('[data-plan-form][data-dirty="yes"]')) message('The saved plan changed elsewhere. Your draft has been kept. Reload before saving.');
    clocks();
  }
  function clocks() {
    let delta = Math.max(0, (performance.now() - anchor) / 1000);
    if (current.clock.valid_until !== null) delta = Math.min(delta, Math.max(0, current.clock.valid_until - current.server_now - duration));
    if (stale || !current.clock.running) delta = 0;
    text('xiv-clock', time(current.clock.seconds + delta));
    text('xiv-lifetime', time(current.lifetime_seconds + delta));
    text('xiv-duty-time', current.duty ? time(current.duty.played_seconds + (current.duty.live && current.source_connected && !stale ? delta : 0)) : '—');
    if (current.clock.valid_until !== null && performance.now() - anchor >= Math.max(0, current.clock.valid_until - current.server_now - duration) * 1000 && current.source_connected) {
      text('xiv-source-status', 'Waiting for game data'); node('xiv-source-status').classList.remove('is-fresh');
      text('xiv-job', 'Waiting for character data'); text('xiv-area', 'Location unknown');
      text('xiv-level', 'Waiting for fresh character data.');
      if (current.duty && !current.duty.completed) text('xiv-duty-status', 'Last saved duty');
      root.querySelectorAll('.xiv-goal-card .xiv-mini-label').forEach(element => {
        if (element.textContent === 'From your watchlist') element.textContent = 'Last saved progress';
      });
    }
  }
  function schedule(delay = 2000) {
    clearTimeout(timer);
    if (!document.hidden && !terminal) timer = setTimeout(poll, Math.max(delay, retryAt - Date.now()));
  }
  async function poll() {
    if (busy || document.hidden || terminal) return;
    if (retryAt > Date.now()) { schedule(); return; }
    busy = true; const mine = generation; const start = performance.now(); controller = new AbortController();
    const activeController = controller;
    const deadline = setTimeout(() => activeController.abort(), 8000);
    try {
      const response = await fetch(endpoint.href, {credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer', headers: {'Accept': 'application/json'}, signal: controller.signal});
      if (mine !== generation) return;
      if (response.status === 401 || response.status === 403 || response.status === 404) {
        terminal = true; throw new Error('Access unavailable. Sign in or return to Journeys. Your saved data is kept.');
      }
      if (!response.ok) {
        const retry = Number(response.headers.get('Retry-After'));
        if (Number.isFinite(retry) && retry > 0) retryAt = Date.now() + Math.min(retry, 300) * 1000;
        throw new Error('QuestLog is temporarily unavailable. Retrying; saved values are kept.');
      }
      const value = await response.json();
      if (mine !== generation) return;
      const wasStale = stale; stale = false; failures = 0;
      if (wasStale) current = {...current, revision: ''};
      message(''); paint(value, performance.now() - start);
    } catch (error) {
      if (mine !== generation) return;
      stale = true; failures += 1;
      text('xiv-source-status', 'Connection interrupted'); node('xiv-source-status').classList.remove('is-fresh');
      text('xiv-job', 'Waiting for fresh character data'); text('xiv-area', 'Location unknown');
      text('xiv-level', 'Waiting for fresh character data.');
      if (current.duty && !current.duty.completed) text('xiv-duty-status', 'Last saved duty');
      message(terminal ? error.message : 'Connection interrupted. Showing last saved values; updates will retry automatically.'); clocks();
    } finally {
      clearTimeout(deadline);
      if (mine === generation) { busy = false; controller = null; schedule(Math.min(30000, 2000 * Math.pow(2, Math.min(failures, 4)))); }
    }
  }
  document.addEventListener('visibilitychange', () => {
    generation += 1; clearTimeout(timer); if (controller) controller.abort(); busy = false;
    if (!document.hidden) { terminal = false; stale = true; poll(); }
  });
  window.addEventListener('pagehide', () => { generation += 1; clearTimeout(timer); if (controller) controller.abort(); });
  root.querySelectorAll('time[data-epoch]').forEach(element => { element.textContent = safeDate(Number(element.dataset.epoch)); });
  paint(current); setInterval(clocks, 250); schedule();
})();
