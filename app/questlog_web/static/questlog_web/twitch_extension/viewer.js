(() => {
  'use strict';

  const POLL_MS = 5000;
  const params = new URLSearchParams(window.location.search);
  const preview = params.get('preview') === '1';
  const previewUsername = params.get('username') || '';
  const previewRunRef = params.get('run_ref') || '';
  const previewDemo = params.get('demo') === '1';
  const apiOrigin = preview ? window.location.origin : 'https://questlog.casual-heroes.com';

  let channelId = '';
  let selectedRunRef = previewRunRef;
  let pollTimer = null;
  let fetchInFlight = false;

  const byId = id => document.getElementById(id);

  function showState(name) {
    ['loading-state', 'error-state', 'profile-state', 'run-state'].forEach(id => {
      byId(id).classList.toggle('is-hidden', id !== name);
    });
  }

  function showError(title, copy) {
    byId('error-title').textContent = title;
    byId('error-copy').textContent = copy;
    showState('error-state');
  }

  function renderProfile(data) {
    const profile = data.profile || {};
    byId('panel-profile-link').href = profile.profile_url || 'https://questlog.casual-heroes.com';
    byId('profile-initials').textContent = profile.initials || 'QL';
    byId('profile-name').textContent = profile.display_name || profile.username || 'QuestLog player';
    byId('profile-game').textContent = profile.current_game || 'Public gaming profile';
    byId('profile-link-empty').href = profile.profile_url || 'https://questlog.casual-heroes.com';
    byId('live-pill').classList.toggle('is-hidden', !profile.is_live);
    byId('empty-title').textContent = data.selection_required ? 'Choose a journey' : 'No public journey is active';
    byId('empty-copy').textContent = data.selection_required
      ? 'This channel has public runs, but the broadcaster has not featured one yet.'
      : 'Visit the profile to see builds, activity, and completed journeys.';
    showState('profile-state');
  }

  function renderRun(data) {
    const profile = data.profile || {};
    const run = data.selected_run;
    byId('panel-profile-link').href = profile.profile_url || 'https://questlog.casual-heroes.com';
    byId('live-pill').classList.toggle('is-hidden', !profile.is_live);
    byId('run-mode').textContent = run.mode === 'err' ? 'Elden Ring Reforged' : 'Elden Ring';
    byId('run-name').textContent = run.name;
    byId('current-boss').textContent = run.boss ? `Facing ${run.boss}` : 'Exploring the Lands Between';
    byId('death-count').textContent = run.deaths.toLocaleString();
    byId('session-deaths').textContent = run.session_deaths.toLocaleString();
    byId('session-time').textContent = run.session_time;
    byId('boss-progress').textContent = `${run.bosses_defeated}/${run.bosses_total}`;
    byId('item-progress').textContent = `${run.items_collected}/${run.items_total}`;
    byId('fury-name').textContent = run.rage_name;
    const furyBar = byId('fury-bar');
    const furyStep = Math.round(Math.max(0, Math.min(100, run.rage_pct)) / 5) * 5;
    furyBar.className = `fury-width-${furyStep}`;
    byId('hollow-copy').textContent = run.hollow_streak > 0 ? `Gone Hollow ×${run.hollow_streak}` : '';
    byId('current-streak').textContent = run.current_streak;
    showState('run-state');
  }

  async function refresh() {
    if (fetchInFlight || (!preview && !channelId)) return;
    fetchInFlight = true;
    const query = new URLSearchParams();
    if (preview) query.set('username', previewUsername);
    else query.set('channel_id', channelId);
    if (previewDemo) query.set('demo', '1');
    if (selectedRunRef) query.set('run_ref', selectedRunRef);

    try {
      const response = await fetch(`${apiOrigin}/api/stream-panel/data/?${query.toString()}`, {
        headers: { Accept: 'application/json' },
        cache: 'no-store'
      });
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || 'Panel data unavailable');
      if (data.selected_run) renderRun(data);
      else renderProfile(data);
    } catch (error) {
      showError('Panel unavailable', error.message || 'Try again in a moment.');
    } finally {
      fetchInFlight = false;
    }
  }

  function startPolling() {
    if (pollTimer) window.clearInterval(pollTimer);
    refresh();
    pollTimer = window.setInterval(refresh, POLL_MS);
  }

  function applyTwitchConfiguration() {
    const config = window.Twitch.ext.configuration.broadcaster;
    if (!config || !config.content) return;
    try {
      const parsed = JSON.parse(config.content);
      selectedRunRef = parsed.run_ref || '';
    } catch (_) {
      selectedRunRef = '';
    }
  }

  if (preview) {
    if (!previewUsername) showError('Preview needs a profile', 'Open this preview from QuestLog creator tools.');
    else startPolling();
  } else if (window.Twitch && window.Twitch.ext) {
    window.Twitch.ext.configuration.onChanged(() => {
      applyTwitchConfiguration();
      refresh();
    });
    window.Twitch.ext.onAuthorized(auth => {
      channelId = auth.channelId || '';
      applyTwitchConfiguration();
      startPolling();
    });
  } else {
    showError('Twitch did not authorize this panel', 'Reload the channel page to try again.');
  }
})();
