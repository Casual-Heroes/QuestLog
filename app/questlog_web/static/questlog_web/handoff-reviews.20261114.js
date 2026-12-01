/* Durable approval UI. Packet text is always literal data; no eval/HTML/command execution. */
(() => {
  'use strict';
  const start = () => {
    const el = id => document.getElementById(id);
    if (!el('handoff-review-panel')) return;
    let current = [], selected = null, config = null, timer = null, busy = false, offset = 0;
    const status = text => { el('handoff-status').textContent = text; };
    const request = async (url, options = {}) => {
      const response = await csrfFetch(url, {cache: 'no-store', ...options, headers: {Accept: 'application/json', ...(options.headers || {})}});
      const value = await response.json();
      if (!response.ok) throw Error(value.error || 'Request failed');
      return value;
    };
    const button = (text, callback) => {
      const node = document.createElement('button'); node.type = 'button'; node.textContent = text;
      node.className = 'bg-neutral-700 text-white px-3 py-2 mr-2 rounded';
      node.addEventListener('click', callback); return node;
    };
    const decide = async (row, action) => {
      if (!confirm(`${action.toUpperCase()} this exact plan?\n${row.path}\nSHA-256: ${row.sha256}\nNo command executes from this page.`)) return;
      try {
        await request(`/api/admin/handoff-reviews/${row.id}/`, {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({action, expected_revision: row.revision, sha256: row.sha256, plan_digest: row.plan_digest})});
        await load();
      } catch (error) { status(`${error.message}. Reload before trying again.`); }
    };
    const render = () => {
      el('handoff-rows').replaceChildren();
      for (const row of current) {
        const card = document.createElement('article'); card.className = 'border border-neutral-700 rounded p-3';
        const text = document.createElement('p'); text.className = 'text-sm break-all';
        text.textContent = `${row.path} — ${row.status}\nSHA-256: ${row.sha256}`; card.appendChild(text);
        if (row.plan) {
          const plan = document.createElement('pre'); plan.className = 'text-sm whitespace-pre-wrap break-all my-2';
          plan.textContent = `${row.plan.summary}\n${row.plan.target} / ${row.plan.action}\n${row.plan.command}`; card.appendChild(plan);
        }
        if (!['superseded', 'rejected'].includes(row.status)) card.appendChild(button('Review / edit plan', () => {
          selected = row; el('handoff-plan-form').classList.remove('hidden');
          el('handoff-selected').textContent = `${row.path}\n${row.sha256}`;
          el('handoff-summary').value = row.plan?.summary || ''; el('handoff-command').value = row.plan?.command || '';
          el('handoff-action').value = row.plan?.action || 'review_only'; el('handoff-target').value = row.plan?.target || 'server_a';
        }));
        if (row.status === 'ready') card.appendChild(button('Approve exact plan', () => decide(row, 'approve')));
        if (['pending_review', 'ready'].includes(row.status)) card.appendChild(button('Reject', () => decide(row, 'reject')));
        if (row.status === 'approved') card.appendChild(button('Revoke approval', () => decide(row, 'revoke')));
        card.appendChild(button('History', async () => {
          try {
            const value = await request(`/api/admin/handoff-reviews/${row.id}/history/`);
            const text = document.createElement('pre'); text.className = 'text-xs whitespace-pre-wrap break-all mt-2';
            text.textContent = value.events.map(item => `${new Date(item.created_at * 1000).toLocaleString()} — ${item.action} — revision ${item.revision} — ${item.actor_id === null ? 'system' : 'admin ID ' + item.actor_id}\n${item.plan_digest || ''}\n${item.plan ? item.plan.summary + '\n' + item.plan.command : ''}`).join('\n\n');
            card.appendChild(text);
          } catch (error) { status(error.message); }
        }));
        el('handoff-rows').appendChild(card);
      }
    };
    async function load() {
      if (busy) return; busy = true; clearTimeout(timer);
      try {
        const focus = new URLSearchParams(window.location.search).get('handoff');
        const suffix = '?offset=' + offset + (/^[a-f0-9-]{36}$/.test(focus || '') ? '&selected=' + encodeURIComponent(focus) : '');
        const result = await request('/api/admin/handoff-reviews/' + suffix); current = result.reviews;
        el('handoff-prev').disabled = offset === 0; el('handoff-next').disabled = !result.has_more;
        el('handoff-pending-count').textContent = `(${result.pending_count} awaiting review)`; render();
        const last = result.last_poll_at ? new Date(result.last_poll_at * 1000).toLocaleString() : 'not checked yet';
        status(`Monitor: ${result.monitor_enabled ? 'enabled' : 'paused'}; last successful intake: ${last}. Approvals never execute commands.` +
          (result.rejected_metadata_rows ? ` ${result.rejected_metadata_rows} invalid metadata rows quarantined by hash; operator review needed.` : ''));
      } catch (error) { status(error.message); }
      finally { busy = false; schedule(); }
    }
    const schedule = () => { clearTimeout(timer); timer = setTimeout(() => {
      if (!document.hidden && !el('panel-broadcasts').classList.contains('hidden')) load(); else schedule();
    }, 30000); };
    const fill = (id, rows, selectedValue) => {
      el(id).replaceChildren();
      for (const row of [{id: '', name: 'Not configured'}, ...rows]) {
        const option = document.createElement('option'); option.value = row.id ?? row.channel_id ?? ''; option.textContent = row.name || row.channel_name || option.value || 'Not configured';
        option.selected = option.value === String(selectedValue || ''); el(id).appendChild(option);
      }
    };
    const channels = async selectedChannel => {
      fill('handoff-channel', [], '');
      if (!el('handoff-guild').value) return;
      const value = await request(`/api/admin/fluxer-guild/${encodeURIComponent(el('handoff-guild').value)}/channels/`);
      fill('handoff-channel', value.channels || [], selectedChannel);
    };
    const settings = async () => {
      try {
        const [configs, guilds] = await Promise.all([request('/api/admin/fluxer-webhooks/'), request('/api/admin/fluxer-guilds/')]);
        config = configs.configs.find(c => c.event_type === 'handoff_review');
        fill('handoff-guild', guilds.guilds || [], config?.guild_id); await channels(config?.channel_id);
        el('handoff-enabled').checked = Boolean(config?.is_enabled);
        if (config?.discord_webhook_configured) el('handoff-discord').placeholder = 'Configured — leave blank to preserve';
      } catch (error) { status(error.message); }
    };
    el('handoff-guild').addEventListener('change', () => channels('').catch(error => status(error.message)));
    el('handoff-prev').addEventListener('click', () => { offset = Math.max(0, offset - 50); load(); });
    el('handoff-next').addEventListener('click', () => { offset += 50; load(); });
    el('handoff-save-alerts').addEventListener('click', async () => {
      if (!config) { status('Run the handoff review setup command first.'); return; }
      const selectedOption = el('handoff-channel').selectedOptions[0];
      const value = {guild_id: el('handoff-guild').value, channel_id: el('handoff-channel').value,
        channel_name: selectedOption?.value ? selectedOption.textContent : '', is_enabled: el('handoff-enabled').checked};
      if (el('handoff-discord').value) value.discord_webhook_url = el('handoff-discord').value;
      try { await request(`/api/admin/fluxer-webhooks/${config.id}/`, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(value)});
        el('handoff-discord').value = ''; status('Review alert destinations saved.');
      } catch (error) { status(error.message); }
    });
    el('handoff-plan-form').addEventListener('submit', async event => {
      event.preventDefault(); if (!selected) return;
      try { await request(`/api/admin/handoff-reviews/${selected.id}/`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action: 'prepare', expected_revision: selected.revision, sha256: selected.sha256,
          plan: {summary: el('handoff-summary').value, action: el('handoff-action').value, target: el('handoff-target').value, command: el('handoff-command').value}})});
        selected = null; el('handoff-plan-form').classList.add('hidden'); await load();
      } catch (error) { status(`${error.message}. Reload before trying again.`); }
    });
    let loaded = false;
    const visible = () => { if (!document.hidden && !el('panel-broadcasts').classList.contains('hidden')) { if (!loaded) { loaded = true; settings(); } load(); } };
    new MutationObserver(visible).observe(el('panel-broadcasts'), {attributes: true, attributeFilter: ['class']});
    document.addEventListener('visibilitychange', visible); visible();
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
