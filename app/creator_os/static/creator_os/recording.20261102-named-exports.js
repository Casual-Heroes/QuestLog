(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const csrf = document.querySelector('[name=csrfmiddlewaretoken]').value;
  const base = '/api/creatoros/recordings/';
  let state = null, receivedAt = 0, busy = false, polling = false, historyLimit = 100, emergencyPending = false;
  const shortcuts = {b: 'boss', d: 'death', i: 'item', m: 'story', f: 'funny', c: 'clip'};
  const captureForm = $('recording-setup');
  const startButton = $('recording-start');
  function markReady() {
    $('recording-app').dataset.recordingReady = 'true';
    startButton.disabled = false;
  }
  // Support an older cached template during a rolling static/template update.
  const hoursInput = captureForm.elements.namedItem('capture_hours');
  const captureInput = hoursInput || captureForm.elements.namedItem('capture_minutes');
  const captureSettings = () => {
    const mode = captureForm.elements.namedItem('capture_mode').value;
    const hours = Number(captureInput.value) / (hoursInput ? 1 : 60);
    const rawMinutes = hours * 60;
    const minutes = Math.round(rawMinutes);
    const valid = Number.isFinite(hours) && rawMinutes >= 1 && rawMinutes <= 1440
      && Math.abs(rawMinutes - minutes) < 1e-7;
    if (!valid && mode === 'timed') throw new Error('Enter up to 24 hours in whole-minute increments, for example 1.5 hours.');
    return {capture_mode: mode, capture_minutes: valid ? minutes : (state?.capture_minutes ?? 360)};
  };
  function captureModeChanged() {
    const timed = captureForm.elements.namedItem('capture_mode').value === 'timed';
    (hoursInput ? $('capture-hours-label') : $('capture-minutes-label')).hidden = !timed;
    captureInput.disabled = !timed;
  }
  captureForm.elements.namedItem('capture_mode').onchange = captureModeChanged;
  captureModeChanged();
  const message = (text, error = false) => { $('recording-message').textContent = text; $('recording-message').dataset.error = String(error); };
  const hms = (ms) => { const s = Math.floor(ms / 1000); return [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map((n) => String(n).padStart(2, '0')).join(':'); };
  const position = () => state ? state.current_elapsed_ms + (state.status === 'recording' ? performance.now() - receivedAt : 0) : 0;
  const tc = (ms) => {
    const [h, m, s, f] = state.resolve_start.split(':').map(Number);
    const frames = (((h * 60 + m) * 60 + s) * state.fps + f) + Math.floor(ms * state.fps / 1000);
    return hms(Math.floor(frames / state.fps) * 1000) + ':' + String(frames % state.fps).padStart(2, '0');
  };
  async function api(url, body, key) {
    const response = await fetch(url, {method: body ? 'POST' : 'GET', cache: 'no-store', credentials: 'same-origin',
      headers: body ? {'Content-Type': 'application/json', 'X-CSRFToken': csrf, 'Idempotency-Key': key || crypto.randomUUID()} : {},
      body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(12000)});
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.error === 'string' ? result.error : 'CreatorOS could not complete that request.');
    return result;
  }
  function accept(value) {
    if (state?.id === value.id && value.revision < state.revision) return;
    const changedSession = !state || state.id !== value.id;
    state = value; receivedAt = performance.now();
    if (changedSession) {
      const form = $('recording-setup');
      for (const key of ['name', 'game', 'notes', 'fps', 'resolve_start']) form.elements.namedItem(key).value = String(value[key]);
      form.elements.namedItem('capture_mode').value = value.capture_mode || 'timed';
      captureInput.value = String((value.capture_minutes ?? 360) / (hoursInput ? 60 : 1));
      captureModeChanged();
    }
    render();
  }
  async function refresh() {
    if (busy || polling) return;
    polling = true;
    try {
      if (state) {
        const selectedId = state.id;
        const summary = (await api(base + encodeURIComponent(selectedId) + '/?summary=1')).session;
        if (state?.id !== selectedId || summary.revision < state.revision) return;
        if (summary.revision !== state.revision) {
          const detail = (await api(base + encodeURIComponent(selectedId) + '/')).session;
          if (state?.id === selectedId) accept(detail);
        }
        else { state = {...state, ...summary}; receivedAt = performance.now(); }
      } else { await sessionsList(); markReady(); }
    } finally { polling = false; }
  }
  async function command(payload) {
    const emergency = ['pause', 'end', 'disarm'].includes(payload.action);
    if (emergencyPending) return message('Emergency control is already being sent. Waiting for the server.', true);
    if (busy && !emergency) return message('Another change is pending. End, Pause and Disarm remain available.', true);
    if (!state) return message('Start a recording session first.', true);
    if (emergency) emergencyPending = true;
    else busy = true;
    const key = crypto.randomUUID();
    const body = {...payload, expected_revision: state.revision};
    try {
      accept((await api(base + encodeURIComponent(state.id) + '/actions/', body, key)).session);
      message(payload.action === 'boss_toggle' ? 'Boss segment updated.' : 'Saved to CreatorOS.');
    } catch (error) { message(error.message + ' Check the current session before retrying.', true); }
    finally { if (emergency) emergencyPending = false; else busy = false; await refresh().catch(() => {}); if (payload.action === 'end') await sessionsList().catch(() => {}); }
  }
  function quickMark(category) { return command(category === 'boss' ? {action: 'boss_toggle'} : {action: 'mark', category}); }
  function render() {
    if (!state) {
      $('recording-name').textContent = 'Ready when you are'; $('recording-status').textContent = 'No selected session';
      $('recording-details').textContent = ''; $('recording-history').replaceChildren(); return;
    }
    $('recording-name').textContent = state.name;
    renderAuthority();
    $('recording-details').textContent = `${state.game || 'No game set'} · ${state.fps} FPS · Resolve ${state.resolve_start} · ${state.entries.length} entries`;
    const filter = $('history-category').value;
    const query = $('history-search').value.toLowerCase();
    const entries = state.entries.filter((row) => (!filter || row.category === filter) && (row.name + ' ' + row.notes).toLowerCase().includes(query));
    const history = $('recording-history'); history.replaceChildren();
    $('history-more').hidden = entries.length <= historyLimit;
    for (const row of [...entries].sort((a, b) => a.timestamp_ms - b.timestamp_ms).slice(0, historyLimit)) {
      const tr = document.createElement('tr');
      const cell = (text) => { const td = document.createElement('td'); td.textContent = text; tr.append(td); return td; };
      const at = cell(hms(row.timestamp_ms)); const timecode = document.createElement('small'); timecode.textContent = tc(row.timestamp_ms); at.append(timecode);
      cell(row.category.replaceAll('_', ' ').toUpperCase());
      const title = cell(row.name); const note = document.createElement('small'); note.textContent = row.notes; title.append(note);
      cell(row.end_ms !== null ? hms(row.end_ms - row.timestamp_ms) : 'Instant');
      const actions = cell('');
      for (const action of ['edit', 'duplicate', 'delete']) {
        const button = document.createElement('button'); button.type = 'button'; button.textContent = action;
        button.addEventListener('click', () => {
          if (action === 'delete' && !confirm('Delete this recording entry? Linked CreatorOS project moments will be preserved. You can undo it.')) return;
          if (action === 'edit') {
            const name = prompt('Moment name', row.name); if (name === null) return;
            const notes = prompt('Notes', row.notes); if (notes === null) return;
            void command({action, entry_id: row.id, name, notes});
          } else void command({action, entry_id: row.id});
        });
        actions.append(button);
      }
      history.append(tr);
    }
    $('history-empty').hidden = entries.length > 0;
  }
  function renderAuthority() {
    if (!state) return;
    const text = state.status.toUpperCase() + (state.controls_armed ? ' · ALFADOR CONTROLS ARMED' : ' · CONTROLS DISARMED');
    if ($('recording-status').textContent !== text) $('recording-status').textContent = text;
  }
  function tick() {
    renderAuthority();
    $('recording-clock').textContent = hms(position());
    $('recording-sync-status').textContent = state?.pending_inbox_events
      ? 'Recording saved. ' + state.pending_inbox_events + ' inbox update(s) queued for synchronization.'
      : 'Recording moments are saved independently of inbox synchronization.';
    $('active-segment').textContent = state?.active_segment ? `${state.active_segment.name} · started ${hms(state.active_segment.timestamp_ms)} · ${hms(Math.max(0, position() - state.active_segment.timestamp_ms))}` : 'No segment active';
    setTimeout(tick, document.visibilityState === 'visible' ? 250 : 1000);
  }
  let sessionOffset = 0;
  async function sessionsList(append = false) {
    if (!append) sessionOffset = 0;
    const result = await api(base + '?offset=' + sessionOffset);
    const list = $('recording-sessions'); if (!append) list.replaceChildren();
    for (const session of result.sessions) {
      const button = document.createElement('button'); button.type = 'button'; button.textContent = `${session.name} · ${session.game || 'Recording'}${session.active ? ' · active' : ''}`;
      button.onclick = () => { if (!busy && !emergencyPending) void api(base + encodeURIComponent(session.id) + '/').then((r) => accept(r.session)).catch((e) => message(e.message, true)); };
      list.append(button);
      if (!session.active) for (const operation of ['duplicate', 'delete']) {
        const manage = document.createElement('button'); manage.type = 'button'; manage.textContent = operation + ' ' + session.name;
        manage.onclick = async () => {
          if (busy || emergencyPending || !confirm(`${operation} this finished recording? Existing CreatorOS inbox moments remain available.`)) return;
          busy = true;
          try {
            const selected = (await api(base + encodeURIComponent(session.id) + '/')).session;
            const result = await api(base + encodeURIComponent(session.id) + '/manage/', {operation, expected_revision: selected.revision, confirmation: selected.id});
            if (result.session) accept(result.session);
            else if (state?.id === selected.id) { state = null; render(); }
            await sessionsList(); message('Session ' + operation + ' completed.');
          } catch (error) { message(error.message, true); } finally { busy = false; }
        };
        list.append(manage);
      }
    }
    sessionOffset += result.sessions.length;
    $('recording-more').hidden = result.sessions.length < result.limit;
    if (!state && result.active) { accept((await api(base + encodeURIComponent(result.active.id) + '/')).session); message('Session recovered from CreatorOS.'); }
    else if (!state) message('Start a session when your recording begins.');
  }
  $('recording-more').onclick = () => sessionsList(true).catch((e) => message(e.message, true));
  $('recording-setup').onsubmit = async (event) => {
    event.preventDefault(); if (busy || emergencyPending) return;
    busy = true;
    try {
      const data = new FormData(event.target);
      accept((await api(base, {name: data.get('name'), game: data.get('game'), notes: data.get('notes'), fps: Number(data.get('fps')), resolve_start: data.get('resolve_start'), arm_controls: data.get('arm_controls') === 'on', meld_sync: data.get('meld_sync') === 'on', ...captureSettings()})).session);
      message('Recording clock started.'); await sessionsList();
    } catch (error) { message(error.message, true); } finally { busy = false; }
  };
  document.querySelectorAll('[data-mark]').forEach((b) => b.onclick = () => quickMark(b.dataset.mark));
  document.querySelectorAll('[data-segment]').forEach((b) => b.onclick = () => command({action: 'segment_start', category: b.dataset.segment}));
  document.querySelectorAll('[data-transport]').forEach((b) => b.onclick = () => {
    try {
      if (b.dataset.transport !== 'end' || confirm('End this session and close its active segment?'))
        void command({action: b.dataset.transport, ...(b.dataset.transport === 'arm' ? captureSettings() : {})});
    } catch (error) { message(error.message, true); }
  });
  $('stop-segment').onclick = () => command({action: 'segment_stop'});
  $('save-recording-details').onclick = () => {
    const data = new FormData($('recording-setup'));
    try {
      void command({action: 'metadata', name: data.get('name'), game: data.get('game'), notes: data.get('notes'), fps: Number(data.get('fps')), resolve_start: data.get('resolve_start'), ...captureSettings()});
    } catch (error) { message(error.message, true); }
  };
  $('undo-recording').onclick = () => command({action: 'undo'});
  $('recording-refresh').onclick = () => refresh().then(() => message('CreatorOS state is current. Every command is saved immediately.')).catch((e) => message(e.message, true));
  $('custom-marker').onclick = () => { const name = prompt('Moment name'); if (name) void command({action: 'mark', category: 'other', name}); };
  $('history-search').oninput = render; $('history-category').onchange = render;
  $('history-more').onclick = () => { historyLimit += 100; render(); };
  async function exported(format) {
    if (!state) throw new Error('Select a session first.');
    const response = await fetch(base + encodeURIComponent(state.id) + '/export/' + format + '/', {credentials: 'same-origin', cache: 'no-store'});
    if (!response.ok) { const result = await response.json(); throw new Error(result.error || 'Export failed.'); }
    return {text: await response.text(), filename: exportFilename(response, format)};
  }
  function exportFilename(response, format) {
    const disposition = response.headers.get('Content-Disposition') || '';
    const encoded = disposition.match(/filename\*=utf-8''([^;]+)/i);
    const quoted = disposition.match(/filename="([^"\r\n]+)"/i);
    let filename = 'Recording session.' + format;
    try {
      if (encoded) filename = decodeURIComponent(encoded[1]);
      else if (quoted) filename = quoted[1];
    } catch (_) { /* Retain the safe fallback for malformed headers. */ }
    return filename.replace(/[<>:"/\\|?*\u0000-\u001f\u007f]/g, '_');
  }
  const showDialog = (title, text) => { $('dialog-title').textContent = title; $('dialog-content').textContent = text; $('recording-dialog').showModal(); };
  document.querySelectorAll('[data-export]').forEach((b) => b.onclick = async () => {
    try { const result = await exported(b.dataset.export); const url = URL.createObjectURL(new Blob([result.text], {type: 'text/plain;charset=utf-8'})); const a = document.createElement('a'); a.href = url; a.download = result.filename; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
    catch (e) { message(e.message, true); }
  });
  $('preview-edl').onclick = () => exported('edl').then((result) => showDialog('Resolve marker EDL', result.text)).catch((e) => message(e.message, true));
  $('export-guide').onclick = () => showDialog('Resolve import help', 'Match the FPS and timeline start timecode to this session. Stop active segments, export the EDL, then use Timeline Markers from EDL in DaVinci Resolve. Test a short recording before relying on a full stream. JSON retains the complete session.\n\nQuick keys: B Boss toggle, D Death, I Item, M Story, F Funny, C Clip marker. These are page hotkeys; Stream Deck commands come through Alfador Desktop.');
  $('close-dialog').onclick = () => $('recording-dialog').close();
  document.addEventListener('keydown', (event) => {
    if (event.repeat || event.altKey || event.ctrlKey || event.metaKey || event.target.closest('input,textarea,select,[contenteditable=true]') || $('recording-dialog').open) return;
    const category = shortcuts[event.key.toLowerCase()]; if (category) { event.preventDefault(); void quickMark(category); }
  });
  $('recording-app').dataset.recordingScriptLoaded = 'true';
  void sessionsList().then(markReady).catch((e) => message(e.message, true)); tick();
  let pollDelay = 5000;
  async function poll() {
    if (document.visibilityState === 'visible' && state?.status !== 'ended') {
      try { await refresh(); pollDelay = 5000; }
      catch (e) { message(e.message, true); pollDelay = Math.min(60000, pollDelay * 2); }
    }
    setTimeout(poll, pollDelay);
  }
  setTimeout(poll, pollDelay);
})();
