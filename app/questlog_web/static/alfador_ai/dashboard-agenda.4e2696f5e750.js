(() => {
  const card = document.querySelector('[data-dashboard-agenda]');
  if (!card) return;
  const list = card.querySelector('[data-agenda-events]');
  const status = card.querySelector('[data-agenda-status]');
  const refresh = card.querySelector('[data-agenda-refresh]');
  const panels = card.closest('[data-view]');
  let pending;

  function showAgenda(data) {
    const timed = new Intl.DateTimeFormat(undefined, {
      weekday: 'short', month: 'short', day: 'numeric',
      hour: 'numeric', minute: '2-digit', timeZone: data.time_zone,
    });
    const wholeDay = new Intl.DateTimeFormat(undefined, {
      weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC',
    });
    for (const event of data.events) {
      const item = document.createElement('li');
      const title = document.createElement('strong');
      const when = document.createElement('time');
      const date = new Date(event.all_day ? event.start + 'T00:00:00Z' : event.start);
      title.textContent = event.title;
      when.dateTime = event.start;
      when.textContent = event.all_day ? wholeDay.format(date) + ' · All day' : timed.format(date);
      item.append(title, when);
      list.append(item);
    }
    status.textContent = data.partial ? 'Showing the first events for the next seven days.'
      : data.events.length ? '' : 'No events in the next seven days.';
  }

  async function load() {
    if (document.hidden || (panels && panels.dataset.view !== 'overview')) return;
    pending?.abort();
    const request = new AbortController();
    pending = request;
    refresh.disabled = true;
    list.replaceChildren();
    status.textContent = 'Loading calendar…';
    try {
      const response = await fetch(card.dataset.dashboardAgenda, {
        signal: request.signal, cache: 'no-store', credentials: 'same-origin',
      });
      const data = await response.json();
      if (request.signal.aborted) return;
      if (data.status === 'ready') showAgenda(data);
      else status.textContent = data.status === 'disconnected'
        ? 'Choose a calendar under Read my agenda in Settings.'
        : 'Calendar is temporarily unavailable.';
    } catch {
      if (!request.signal.aborted) {
        list.replaceChildren();
        status.textContent = 'Calendar is temporarily unavailable.';
      }
    } finally {
      if (pending === request) refresh.disabled = false;
    }
  }

  refresh.addEventListener('click', load);
  function viewChanged() {
    if (document.hidden || (panels && panels.dataset.view !== 'overview')) {
      pending?.abort();
      list.replaceChildren();
      status.textContent = '';
    } else {
      load();
    }
  }
  document.addEventListener('visibilitychange', viewChanged);
  if (panels) new MutationObserver(viewChanged).observe(panels, {attributeFilter: ['data-view']});
  viewChanged();
})();
