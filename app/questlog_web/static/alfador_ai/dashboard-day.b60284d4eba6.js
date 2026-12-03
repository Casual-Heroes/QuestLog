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
  const descriptions = {
    0: 'Clear', 1: 'Mostly clear', 2: 'Partly cloudy', 3: 'Overcast', 45: 'Fog', 48: 'Freezing fog',
    51: 'Light drizzle', 53: 'Drizzle', 55: 'Heavy drizzle', 56: 'Freezing drizzle', 57: 'Freezing drizzle',
    61: 'Light rain', 63: 'Rain', 65: 'Heavy rain', 66: 'Freezing rain', 67: 'Freezing rain',
    71: 'Light snow', 73: 'Snow', 75: 'Heavy snow', 77: 'Snow grains', 80: 'Light showers',
    81: 'Showers', 82: 'Heavy showers', 85: 'Snow showers', 86: 'Heavy snow showers',
    95: 'Thunderstorms', 96: 'Thunderstorms with hail', 99: 'Thunderstorms with hail',
  };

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
        ' · ' + (data.condition || descriptions[data.weather_code] || 'Conditions unavailable');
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
        status.textContent = found ? 'Choose a result and save settings.' : 'No matches. Add the region or country.';
        if (found) places.focus();
      } catch {
        status.textContent = 'City search is temporarily unavailable.';
      } finally {
        button.disabled = false;
      }
    });
  }
})();
