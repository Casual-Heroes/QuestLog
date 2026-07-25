(() => {
  'use strict';

  const API = 'https://questlog.casual-heroes.com/api/stream-panel/data/';
  const select = document.getElementById('config-run');
  const save = document.getElementById('config-save');
  const help = document.getElementById('config-help');
  const status = document.getElementById('config-status');
  let channelId = '';
  let savedToken = '';

  function readSavedConfiguration() {
    const current = window.Twitch.ext.configuration.broadcaster;
    if (!current || !current.content) return;
    try {
      savedToken = JSON.parse(current.content).run_ref || '';
    } catch (_) {
      savedToken = '';
    }
  }

  async function loadRuns() {
    try {
      const response = await fetch(`${API}?channel_id=${encodeURIComponent(channelId)}`, {
        headers: { Accept: 'application/json' }
      });
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || 'Could not load QuestLog');
      select.innerHTML = '<option value="">Choose a public active run</option>';
      (data.runs || []).forEach(run => {
        const option = document.createElement('option');
        option.value = run.ref;
        option.textContent = `${run.name} · ${run.mode === 'err' ? 'ERR' : 'Elden Ring'} · ${run.deaths} deaths`;
        option.selected = run.token === savedToken;
        select.appendChild(option);
      });
      help.textContent = data.runs.length
        ? 'Only public active runs can be featured.'
        : 'No public active runs found. Start or publish a run on QuestLog first.';
      save.disabled = !select.value;
    } catch (error) {
      select.innerHTML = '<option value="">QuestLog is not connected</option>';
      help.textContent = error.message;
      save.disabled = true;
    }
  }

  select.addEventListener('change', () => {
    save.disabled = !select.value;
    status.textContent = '';
  });

  save.addEventListener('click', () => {
    if (!select.value) return;
    window.Twitch.ext.configuration.set(
      'broadcaster',
      '1',
      JSON.stringify({ run_ref: select.value })
    );
    status.textContent = 'Saved. Your panel will update shortly.';
  });

  if (window.Twitch && window.Twitch.ext) {
    window.Twitch.ext.configuration.onChanged(readSavedConfiguration);
    window.Twitch.ext.onAuthorized(auth => {
      channelId = auth.channelId || '';
      readSavedConfiguration();
      loadRuns();
    });
  }
})();
