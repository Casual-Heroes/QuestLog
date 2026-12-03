(() => {
  'use strict';

  const panels = [...document.querySelectorAll('[data-stock-quotes]')];
  if (panels.length === 0) return;

  const endpoint = new URL(panels[0].dataset.stockQuotes, location.href);
  if (endpoint.origin !== location.origin) return;

  const interval = 15000;
  const visible = new Set();
  let timer;
  let pending = false;
  let stopped = false;
  let failures = 0;
  let next = Date.now() + interval;

  const zone = panels[0].dataset.zone || undefined;
  const options = { year: 'numeric', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', timeZoneName: 'short' };
  let timeFormat;
  try {
    timeFormat = new Intl.DateTimeFormat(undefined, { ...options, timeZone: zone });
  } catch (error) {
    if (!(error instanceof RangeError)) throw error;
    timeFormat = new Intl.DateTimeFormat(undefined, options);
  }

  function status(panel, message) {
    const output = panel.querySelector('[data-stock-status]');
    output.textContent = message;
    output.hidden = !message;
  }

  function showQuotes(data) {
    for (const panel of panels) {
      const table = panel.querySelector('[data-stock-table]');
      const feed = panel.querySelector('[data-stock-feed]');
      const rows = data.rows.map(({ symbol, quote }) => {
        const row = document.createElement('tr');
        const name = document.createElement('th');
        name.scope = 'row';
        name.textContent = symbol;
        row.append(name);
        row.insertCell().textContent = quote?.bid ?? '—';
        row.insertCell().textContent = quote?.ask ?? '—';
        const asOf = row.insertCell();
        const date = new Date(quote?.time ?? '');
        if (Number.isFinite(date.getTime())) {
          const time = document.createElement('time');
          time.dateTime = date.toISOString();
          time.textContent = timeFormat.format(date);
          time.title = time.dateTime;
          asOf.append(time);
        } else {
          asOf.textContent = '—';
        }
        return row;
      });
      table.querySelector('tbody').replaceChildren(...rows);
      table.hidden = rows.length === 0;
      feed.textContent = 'Latest quotes · ' + data.feed + ' · USD';
      feed.hidden = rows.length === 0;
      status(panel, rows.length ? '' : 'Your watchlist is empty.');
    }
  }

  function schedule() {
    clearTimeout(timer);
    if (stopped || pending || document.hidden || visible.size === 0) return;
    timer = setTimeout(refresh, Math.max(0, next - Date.now()));
  }

  async function refresh() {
    if (stopped || pending || document.hidden || visible.size === 0) return;
    pending = true;
    try {
      const response = await fetch(endpoint, {
        credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(8000),
      });
      if ([401, 403, 404].includes(response.status)) {
        stopped = true;
        for (const panel of panels) {
          panel.querySelector('[data-stock-table]').hidden = true;
          panel.querySelector('[data-stock-table] tbody').replaceChildren();
          panel.querySelector('[data-stock-feed]').hidden = true;
          status(panel, 'Sign in again to refresh quotes.');
        }
        return;
      }
      if (!response.ok) {
        if (response.status === 429) next = Date.now() + 60000;
        throw new Error('Quote refresh unavailable');
      }
      const data = await response.json();
      if (data.status !== 'ready' || !Array.isArray(data.rows)) throw new Error('Invalid quote response');
      showQuotes(data);
      failures = 0;
      next = Date.now() + interval;
    } catch {
      failures = Math.min(failures + 1, 3);
      next = Math.max(next, Date.now() + interval * 2 ** failures);
      for (const panel of panels) status(panel, 'Quotes could not refresh. Retrying automatically.');
    } finally {
      pending = false;
      schedule();
    }
  }

  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) visible.add(entry.target);
      else visible.delete(entry.target);
    }
    schedule();
  });
  for (const panel of panels) observer.observe(panel);
  document.addEventListener('visibilitychange', schedule);
  window.addEventListener('pageshow', schedule);
})();
