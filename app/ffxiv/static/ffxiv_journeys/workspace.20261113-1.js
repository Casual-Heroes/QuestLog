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
  document.addEventListener('input', event => {
    const form = event.target.form;
    if (form?.matches('[data-plan-form]')) form.dataset.dirty = 'yes';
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
  const goalUrl = new URL(endpoint.href);
  goalUrl.searchParams.set('view', 'goals');
  endpoint.searchParams.set('view', 'live');
  let goalRequest = null, goalRetryAt = 0, loadedGoals = null;
  let generation = 0, busy = false, timer = null, controller = null;
  let anchor = performance.now(), duration = 0, stale = false, failures = 0, retryAt = 0, terminal = false;
  // Presentation only. These deadlines never extend the QuestLog tracking lease.
  const refreshGrace = 8000;
  let lastContext = null, contextDeadline = 0, journalDeadline = 0;
  const node = id => document.getElementById(id);
  const text = (id, value) => {
    const element = node(id);
    if (element && element.textContent !== String(value)) element.textContent = value;
  };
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
  // Goal history is never awaited by the clock or observation poll.
  async function refreshGoals() {
    const key = current.goal_revision;
    if (!key || loadedGoals === key || goalRequest || document.hidden || terminal ||
        Date.now() < goalRetryAt) return;
    const mine = generation;
    const request = new AbortController();
    goalRequest = request;
    const timeout = setTimeout(() => request.abort(), 8000);
    goalRetryAt = Date.now() + 4000;
    try {
      const response = await fetch(goalUrl.href, {credentials: 'same-origin', cache: 'no-store',
        redirect: 'error', referrerPolicy: 'no-referrer', headers: {'Accept': 'application/json'},
        signal: request.signal});
      if (mine !== generation || terminal) return;
      if (!response.ok) {
        const retry = Number(response.headers.get('Retry-After'));
        if (Number.isFinite(retry) && retry > 0) goalRetryAt = Date.now() + retry * 1000;
        if ([401, 403, 404].includes(response.status)) {
          current.goals = [];
          goals(current);
        }
        return;
      }
      const body = await response.json();
      if (mine !== generation || terminal || current.goal_revision !== key ||
          body.schema !== 'questlog.ffxiv-workspace-goals.v1' || String(body.source_id) !== sourceId ||
          body.goal_revision !== key || !Array.isArray(body.goals) || body.goals.length > 3) return;
      current.goals = body.goals;
      loadedGoals = key;
      goals(current);
    } catch {
      // Keep saved values. A later successful live poll retries missing details.
    } finally {
      clearTimeout(timeout);
      if (goalRequest === request) goalRequest = null;
    }
  }
  function goalFresh(value, goal) {
    const seconds = value.server_now + duration + (performance.now() - anchor) / 1000;
    return goal.fresh && !stale && value.source_connected && seconds < value.clock.valid_until &&
      seconds < goal.observed_at + value.goal_lease && loadedGoals === value.goal_revision;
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
      card.append(make('p', 'xiv-mini-label', goal.requires_attention ? 'Needs attention' : goal.completed === true ? 'Completion reported' : goalFresh(value, goal) ? 'From your watchlist' : 'Last saved progress'));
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
      // Visibility actions are based on the objective text and flags in the
      // rendered form. Only accept edits against that same revision.
      if (input.form.matches('[data-plan-form], [data-objective-visibility]')) return;
      if (input.form.dataset.dirty !== 'yes' && input.form.dataset.submitting !== 'yes') input.value = value.planning_revision;
    });
    text('xiv-connection-description', value.source_enrolled ? 'A Tracker is linked. Received game facts remain separate from your written plans.' : 'No character is linked to this Journey yet. Your objectives and notes still work without AI.');
    const endForm = node('xiv-end-form');
    if (endForm) endForm.hidden = value.ended;
    const unlink = node('xiv-unlink-form');
    if (unlink) unlink.hidden = !value.source_enrolled;
    text('xiv-watchlist-count', value.watchlist_count === null ? 'Not imported' : value.watchlist_count + ' imported');
    sessionControl(value);
  }
  function sessionControl(value) {
    const form = root.querySelector('[data-control-form]');
    if (!form || form.dataset.submitting === 'yes') return;
    let action, title;
    if (value.ended) { action = 'reopen'; title = 'Reopen Journey'; }
    else if (!terminal && ((value.clock.running && !value.source_enrolled) ||
        (lastContext && performance.now() < contextDeadline))) { action = 'pause'; title = 'Pause session'; }
    else if (!value.source_enrolled) { action = 'start'; title = 'Start manual session'; }
    else { action = 'wait'; title = 'Resume your linked Tracker in Desktop.'; }
    if (form.dataset.renderedAction === action) return;
    form.dataset.renderedAction = action;
    form.querySelectorAll('button,p').forEach(element => element.remove());
    if (action === 'wait') { form.append(make('p', 'xiv-help', title)); return; }
    const button = make('button', 'xiv-button' + (action === 'pause' ? ' secondary' : ''), title);
    button.type = 'submit'; button.name = 'action'; button.value = action; form.append(button);
  }
  function questJournal(delta) {
    const list = node('xiv-quest-journal-rows');
    if (!list) return;
    const sample = current.quest_journal;
    if (terminal || !sample || sample.status !== 'partial' || !number(sample.valid_until)
        || delta + duration >= sample.valid_until - current.server_now) {
      if (!terminal && list.renderedRows && performance.now() < journalDeadline
          && (current.journal_refreshing || sample?.status === 'partial')) {
        text('xiv-quest-journal-status', 'Updating journal');
        return;
      }
      if (list.childNodes.length) list.replaceChildren();
      list.renderedRows = null;
      text('xiv-quest-journal-status', 'Quest journal unavailable');
      return;
    }
    const rows = JSON.stringify(sample.normal);
    text('xiv-quest-journal-status', sample.normal.length + ' reported · Partial snapshot');
    if (list.renderedRows === rows) return;
    const focusedWorkId = list.contains(document.activeElement)
      ? document.activeElement.closest('[data-work-id]')?.dataset.workId : null;
    const scroll = list.scrollTop;
    let focusLink;
    list.replaceChildren(...sample.normal.map(quest => {
      const row = make('li', 'xiv-quest-row flex items-center justify-between gap-2');
      row.dataset.workId = quest.work_id;
      const questPath = typeof quest.url === 'string' && /^\/ffxiv\/quests\/([1-9]\d*)\/$/.exec(quest.url);
      const questId = questPath ? Number(questPath[1]) : 0;
      const hasLink = Number.isSafeInteger(questId) && questId > 0;
      const title = document.createElement(hasLink ? 'a' : 'span');
      title.className = 'xiv-quest-title' + (hasLink ? ' underline' : '');
      title.textContent = quest.title || 'Quest title unavailable';
      if (hasLink) {
        title.href = '/ffxiv/quests/' + questId + '/';
        if (row.dataset.workId === focusedWorkId) focusLink = title;
      }
      row.append(title);
      if (quest.step > 0 && quest.step < 255) row.append(make('span', 'xiv-chip', 'Step ' + quest.step));
      return row;
    }));
    list.scrollTop = scroll;
    focusLink?.focus({preventScroll: true});
    list.renderedRows = rows;
  }
  function character(fresh) {
    const refreshing = !terminal && lastContext && performance.now() < contextDeadline;
    const context = fresh ? current.context : refreshing ? lastContext : null;
    text('xiv-source-status', fresh ? 'Receiving game data' : refreshing ? 'Updating game data'
      : stale ? 'Connection interrupted' : current.source_enrolled ? 'Waiting for game data' : 'Desktop not linked');
    node('xiv-source-status').classList.toggle('is-fresh', fresh);
    text('xiv-job', context?.job || 'Waiting for character data');
    text('xiv-level', context?.level ? 'Level ' + context.level + (context.synced_level ? ' · Synced ' + context.synced_level : '')
      : 'Waiting for fresh character data.');
    text('xiv-area', context?.area || 'Location unknown');
  }
  let gearRequest = null, gearResult = null, lastGear = null, gearRendered = '';
  function gearItemId(path, prefix) {
    if (typeof path !== 'string' || !path.startsWith(prefix) || !path.endsWith('/')) return null;
    const digits = path.slice(prefix.length, -1);
    if (!/^[1-9][0-9]*$/.test(digits)) return null;
    const id = Number(digits);
    return Number.isSafeInteger(id) ? id : null;
  }

  function companion(fresh) {
    const value = current.companion;
    const collections = node('xiv-companion-collections');
    if (collections) collections.hidden = !value;
    const panel = node('xiv-companion-gear');
    if (!panel) return;
    panel.hidden = !value?.gear_enabled;
    const gear = value?.gear;
    const now = performance.now();
    const seconds = current.server_now + duration + (now - anchor) / 1000;
    const live = fresh && gear?.slots && gear.valid_until > seconds;
    const inline = live && value.gear_enabled && Array.isArray(gear.display_slots);
    const jobKey = gear ? [gear.job_id, gear.job_epoch].join(':') : null;
    if (!value?.gear_enabled || terminal || !current.source_enrolled || current.ended ||
        (jobKey && lastGear?.jobKey !== jobKey)) lastGear = null;
    if (live && value.gear_enabled) {
      const slots = inline ? gear.display_slots : Object.entries(gear.slots).map(([slot, name]) => ({
        label: slot.replaceAll('_', ' '), item: {name},
      }));
      lastGear = {jobKey, validUntil: anchor + (gear.valid_until - current.server_now - duration) * 1000,
        slots, observedAt: gear.observed_at};
    }
    if (inline) text('xiv-companion-character', gear.character_label || '');
    // A legacy detail response must never overwrite an inline observation.
    const epoch = live && !inline ? [current.control_revision, gear.job_id, gear.job_epoch].join(':') : '';
    if (!epoch || (gearResult && (gearResult.epoch !== epoch
        || gearResult.expiresAt <= now || gearResult.gear.valid_until <= seconds))) {
      gearResult = null;
    }
    if (!epoch || gearRequest?.epoch !== epoch) gearRequest = null;
    if (epoch && gear.observed_at > (gearResult?.gear.observed_at ?? -1)
        && gear.observed_at !== gearRequest?.observedAt && !document.hidden) {
      const request = {epoch, observedAt: gear.observed_at, startedAt: now};
      gearRequest = request;
      const url = new URL(panel.dataset.presentationUrl, location.href);
      fetch(url, {credentials:'same-origin', cache:'no-store', redirect:'error', referrerPolicy:'no-referrer'})
        .then(response => {
          if (gearRequest === request && [401, 403, 404].includes(response.status)) {
            gearResult = null;
            lastGear = null;
          }
          return response.ok ? response.json() : null;
        })
        .then(body => {
          const sample = body?.data?.gear;
          if (gearRequest !== request || body?.schema !== 'questlog.ffxiv-companion-presentation.v1'
              || body.view !== 'character' || sample?.job_id !== gear.job_id
              || sample?.job_epoch !== gear.job_epoch || !Array.isArray(sample.slots)
              || !number(body.server_now) || !number(sample.observed_at) || !number(sample.valid_until)
              || sample.observed_at < request.observedAt || sample.observed_at > body.server_now
              || sample.valid_until <= body.server_now) return;
          const expiresAt = request.startedAt + (sample.valid_until - body.server_now) * 1000;
          if (expiresAt <= performance.now()) return;
          gearResult = {epoch, gear:sample, expiresAt};
          text('xiv-companion-character', body.data.character?.label || '');
        })
        .catch(() => {});
    }
    if (live && lastGear && gearResult?.gear.observed_at === lastGear.observedAt) {
      lastGear.slots = gearResult.gear.slots;
    }
    const retained = lastGear && now < lastGear.validUntil + refreshGrace
      && (live || stale || current.source_connected || current.source_refreshing);
    if (!retained) text('xiv-companion-character', '');
    const slots = retained ? lastGear.slots : [];
    text('xiv-companion-gear-status', retained ? (live ? 'Current loadout' : 'Last synced')
      : 'Waiting for verified gear for this job.');
    const renderKey = retained ? JSON.stringify(slots) : '';
    if (gearRendered === renderKey) return;
    gearRendered = renderKey;
    node('xiv-companion-gear-list').replaceChildren(...slots.map(slot => {
      const row = make('li', 'xiv-item-card');
      const item = slot.item;
      row.append(make('strong', '', slot.label));
      const detail = gearItemId(item?.detail_href, '/ffxiv/items/');
      const icon = gearItemId(item?.icon_href, '/ffxiv/companion/assets/item/');
      const name = make(detail ? 'a' : 'span', 'xiv-item-card-link',
        item ? item.name || 'Item name unavailable' : 'Empty');
      if (detail) name.href = '/ffxiv/items/' + detail + '/';
      if (icon) {
        const art = make('img', '');
        art.src = '/ffxiv/companion/assets/item/' + icon + '/';
        art.alt = ''; art.height = 36; art.width = 36;
        name.prepend(art);
      }
      row.append(name);
      return row;
    }));
  }
  function paint(value, roundTrip = 0) {
    if (value.schema !== 'questlog.ffxiv-workspace.v1' || String(value.source_id) !== sourceId || !value.clock) throw new Error('Journey response mismatch');
    const changed = current.revision !== value.revision || stale;
    const oldPlan = current.planning_revision;
    if (current.control_revision !== value.control_revision || value.ended || !value.source_enrolled) {
      lastContext = null; contextDeadline = 0; journalDeadline = 0;
      gearRequest = null; gearResult = null; lastGear = null;
    }
    if (Array.isArray(value.goals)) loadedGoals = value.goal_revision;
    else value.goals = current.control_revision === value.control_revision ? current.goals || [] : [];
    current = value; anchor = performance.now(); duration = roundTrip / 1000;
    const until = deadline => anchor + (deadline - value.server_now - duration) * 1000 + refreshGrace;
    const fresh = !!value.source_connected;
    if (fresh) {
      lastContext = value.context; contextDeadline = until(value.clock.valid_until);
    } else if (!value.source_refreshing) {
      lastContext = null; contextDeadline = 0;
    }
    if (value.quest_journal?.status === 'partial') journalDeadline = until(value.quest_journal.valid_until);
    else if (!value.journal_refreshing) journalDeadline = 0;
    text('xiv-clock-mode', value.clock.mode === 'manual' ? 'Manual session timer' : 'Tracked session time');
    text('xiv-session-deaths', value.session_deaths); text('xiv-deaths', value.deaths);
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
    refreshGoals();
    controls(value);
    if (oldPlan !== value.planning_revision && root.querySelector('[data-plan-form][data-dirty="yes"]')) message('The saved plan changed elsewhere. Your draft has been kept. Reload before saving.');
    clocks();
  }
  function clocks() {
    let delta = Math.max(0, (performance.now() - anchor) / 1000);
    questJournal(delta);
    if (current.clock.valid_until !== null) delta = Math.min(delta, Math.max(0, current.clock.valid_until - current.server_now - duration));
    if (terminal || !current.clock.running || (stale && current.clock.valid_until === null)) delta = 0;
    text('xiv-clock', time(current.clock.seconds + delta));
    text('xiv-lifetime', time(current.lifetime_seconds + delta));
    text('xiv-duty-time', current.duty ? time(current.duty.played_seconds + (current.duty.live && current.source_connected ? delta : 0)) : '—');
    const fresh = current.source_connected && !terminal && !stale
      && performance.now() - anchor < Math.max(0, current.clock.valid_until - current.server_now - duration) * 1000;
    character(fresh);
    companion(fresh);
    sessionControl(current);
    if (current.duty && !current.duty.completed) text('xiv-duty-status', current.duty.live && fresh ? 'In progress' : 'Last saved duty');
    if (stale && !terminal && performance.now() >= contextDeadline && failures) {
      message('Connection interrupted. Showing last saved values; updates will retry automatically.');
    }
    root.querySelectorAll('.xiv-goal-card .xiv-mini-label').forEach((element, index) => {
      const goal = current.goals?.[index];
      if (element.textContent === 'From your watchlist' && (!goal || !goalFresh(current, goal))) {
        element.textContent = 'Last saved progress';
      }
    });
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
      if (terminal) {
        lastContext = null; contextDeadline = 0; journalDeadline = 0;
        goalRequest?.abort();
        current.goals = [];
        goals(current);
        message(error.message);
      }
      clocks();
    } finally {
      clearTimeout(deadline);
      if (mine === generation) { busy = false; controller = null; schedule(failures
        ? Math.min(30000, 2000 * Math.pow(2, Math.min(failures, 4)))
        : Math.max(0, 2000 - (performance.now() - start))); }
    }
  }
  document.addEventListener('visibilitychange', () => {
    generation += 1; goalRequest?.abort(); clearTimeout(timer); if (controller) controller.abort(); busy = false;
    if (!document.hidden && !terminal) poll();
  });
  window.addEventListener('pagehide', () => { generation += 1; goalRequest?.abort(); clearTimeout(timer); if (controller) controller.abort(); });
  root.querySelectorAll('time[data-epoch]').forEach(element => { element.textContent = safeDate(Number(element.dataset.epoch)); });
  paint(current); setInterval(clocks, 250); schedule();
})();
