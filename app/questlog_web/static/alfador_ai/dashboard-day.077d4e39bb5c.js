(() => {
  'use strict';
  const day = document.getElementById('day-weather');
  if (!day) return;
  const element = (id) => document.getElementById(id);
  const time = element('local-clock');
  const date = element('local-date');
  const today = element('today-workout');
  const weather = element('weather-summary');
  const places = element('city-results');
  const form = element('day-form');
  const csrf = document.querySelector('input[name="csrfmiddlewaretoken"]')?.value;
  let requestNumber = 0;
  let refreshSavedCity = false;
  function format(options, locale) {
    try {
      return new Intl.DateTimeFormat(locale, { ...options, timeZone: day.dataset.zone || undefined });
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      return new Intl.DateTimeFormat(locale, options);
    }
  }

  function updateClock() {
    const now = new Date();
    time.textContent = format({ hour: 'numeric', minute: '2-digit', timeZoneName: 'short' }).format(now);
    date.textContent = format({ dateStyle: 'full' }).format(now);
    const weekday = format({ weekday: 'long' }, 'en-US').format(now);
    const workout = Array.from(document.querySelectorAll('[data-workout-day]'))
      .find((item) => item.dataset.workoutDay === weekday);
    today.textContent = workout
      ? 'Workout today: ' + workout.querySelector('strong').textContent
      : 'No workout planned for today.';
    today.hidden = false;
  }

  async function request(url, values) {
    if (!csrf || !url) throw new Error('Unavailable');
    const response = await fetch(url, {
      method: 'POST', mode: 'same-origin', credentials: 'same-origin',
      body: new URLSearchParams({ csrfmiddlewaretoken: csrf, ...values }),
      signal: AbortSignal.timeout(8000),
    });
    if (!response.ok) throw new Error('Request failed');
    return response.json();
  }

  async function forecast(values, fromDevice = false) {
    const ticket = ++requestNumber;
    refreshSavedCity = !fromDevice;
    weather.textContent = 'Loading weather…';
    try {
      const data = await request(day.dataset.forecast, values);
      if (ticket !== requestNumber) return;
      weather.textContent = data.label + ' · ' + data.temperature + data.units +
        ' · ' + (data.condition || 'Conditions unavailable');
    } catch {
      if (ticket === requestNumber) weather.textContent = 'Weather is unavailable right now.';
    }
  }

  const quoteTimeFormat = format({
    year: 'numeric', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
  });
  for (const time of document.querySelectorAll('time[data-quote-time]')) {
    const captured = new Date(time.dateTime);
    if (Number.isFinite(captured.getTime())) time.textContent = quoteTimeFormat.format(captured);
  }

  updateClock();
  window.setInterval(() => { if (!document.hidden) updateClock(); }, 1000);
  document.addEventListener('visibilitychange', updateClock);

  if (day.dataset.forecast) {
    element('weather-device')?.addEventListener('click', () => {
      if (!navigator.geolocation) {
        weather.textContent = 'Device location is unavailable. Choose a city in settings.';
        return;
      }
      const ticket = ++requestNumber;
      weather.textContent = 'Requesting device location…';
      navigator.geolocation.getCurrentPosition(({ coords }) => {
        if (ticket === requestNumber) forecast({
          latitude: coords.latitude.toFixed(1), longitude: coords.longitude.toFixed(1),
        }, true);
      }, () => {
        if (ticket !== requestNumber) return;
        if (day.dataset.savedCity === 'true') forecast({});
        else weather.textContent = 'Device location is unavailable. Choose a city in settings.';
      }, { enableHighAccuracy: false, timeout: 6000, maximumAge: 300000 });
    });
    element('weather-city')?.addEventListener('click', () => forecast({}));
    if (day.dataset.savedCity === 'true') forecast({});
    // Refresh only the saved city. Device coordinates are used for one explicit request.
    window.setInterval(() => {
      if (!document.hidden && refreshSavedCity) forecast({});
    }, 600000);
  }

  const week = day.querySelector('.weather-week');
  if (week) {
    const status = week.querySelector('p');
    const list = week.querySelector('ol');
    const dateLabel = new Intl.DateTimeFormat('en-US', {
      weekday: 'long', month: 'long', day: 'numeric', timeZone: 'UTC',
    });
    let busy = false;
    week.addEventListener('toggle', async () => {
      if (!week.open || busy) return;
      busy = true;
      status.textContent = 'Loading seven days…';
      list.replaceChildren();
      try {
        const data = await request(week.dataset.week, { view: 'week' });
        if (data.status !== 'ready' || data.days.length !== 7) throw new Error('Incomplete');
        const metric = data.units === 'celsius';
        const unit = metric ? '°C' : '°F';
        const show = (value, suffix, divisor = 1) =>
          value == null ? 'Unavailable' : (value > 0 && value / divisor < 0.01
            ? '<0.01' : Number((value / divisor).toFixed(2))) + suffix;
        const cards = data.days.map((row) => {
          const card = document.createElement('li');
          const heading = document.createElement('strong');
          heading.textContent = dateLabel.format(new Date(row.date + 'T12:00:00Z'));
          const range = document.createElement('b');
          range.textContent = row.high + unit + ' / ' + row.low + unit;
          const conditions = document.createElement('span');
          conditions.textContent = row.conditions.join(', ');
          const chance = document.createElement('span');
          chance.className = 'weather-chance';
          chance.textContent = 'Chance of precipitation: ' + show(row.peak_hourly_chance, '%');
          const amounts = document.createElement('dl');
          const unitLabel = metric ? ' mm' : ' in';
          const divisor = metric ? 1 : 25.4;
          for (const [label, value] of [
            ['Total precipitation', show(row.precipitation_mm, unitLabel, divisor)],
            ['Rain', show(row.rain_mm, unitLabel, divisor)],
            ['Snow', show(row.snow_cm, metric ? ' cm' : ' in', metric ? 1 : 2.54)],
            ['Ice', show(row.ice_mm, unitLabel, divisor)],
          ]) {
            const term = document.createElement('dt');
            const amount = document.createElement('dd');
            term.textContent = label;
            amount.textContent = value;
            amounts.append(term, amount);
          }
          const wind = document.createElement('span');
          wind.textContent = 'Gusts ' + show(row.peak_gust, metric ? ' km/h' : ' mph')
            + ' · Humidity ' + show(row.peak_humidity, '%')
            + ' · Visibility ' + show(row.min_visibility_km, metric ? ' km' : ' mi', metric ? 1 : 1.609344);
          card.append(heading, range, conditions, chance, amounts, wind);
          return card;
        });
        list.replaceChildren(...cards);
        status.textContent = 'High / low · ' + data.time_zone +
          ' · Chance of precipitation is the highest hourly chance shown for each day.';
      } catch {
        status.textContent = 'A complete seven-day forecast is unavailable. Reopen to try again.';
      } finally {
        busy = false;
      }
    });
  }

  const picker = element('city-picker');
  if (picker && places && form) {
    const search = element('city-search');
    const status = element('city-status');
    const button = element('city-find');
    button.addEventListener('click', async () => {
      button.disabled = true;
      places.hidden = true;
      places.replaceChildren();
      status.textContent = 'Looking for cities…';
      try {
        const data = await request(picker.dataset.search, { city: search.value.trim() });
        for (const location of data.results) places.add(new Option(location.label, location.place));
        const found = places.length > 0;
        if (found) places.add(new Option('Choose a city…', '', true, true), 0);
        places.hidden = !found;
        status.textContent = found ? 'Choose a result and save settings.' : 'No matches. Try a US city with its state abbreviation or a five-digit ZIP.';
        if (found) places.focus();
      } catch {
        status.textContent = 'City search is temporarily unavailable.';
      } finally {
        button.disabled = false;
      }
    });
  }
})();
