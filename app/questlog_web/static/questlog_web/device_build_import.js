(function () {
  'use strict';

  function csrfToken() {
    return document.querySelector('meta[name="csrf-token"]')?.content || '';
  }

  async function jsonImport(record, endpoint) {
    const payload = {
      ...record.payload,
      build_id: null,
      share_token: '',
      is_public: false,
      device_local_import: true,
    };
    const response = await fetch(endpoint, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken(),
        'Accept': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    const result = await response.json().catch(() => ({}));
    return response.ok && result.ok === true;
  }

  async function mortalShellImport(record) {
    const body = new FormData();
    Object.entries(record.payload || {}).forEach(([key, values]) => {
      if (['build_id', 'is_public', 'csrfmiddlewaretoken'].includes(key)) return;
      (Array.isArray(values) ? values : [values]).forEach(value => body.append(key, String(value)));
    });
    body.append('is_public', '0');
    const response = await fetch('/soulslike/builder/?game=mortal_shell_2', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {'X-CSRFToken': csrfToken()},
      body,
    });
    return response.ok && /[?&](saved|unchanged)=1(?:&|$)/.test(response.url);
  }

  async function importRecord(record) {
    if (record.game === 'elden_ring' || record.game === 'err') {
      return jsonImport(record, '/api/soulslike/builds/?game=' + encodeURIComponent(record.game));
    }
    if (record.game === 'nrftw') return jsonImport(record, '/api/soulslike/nrftw/builds/');
    if (record.game === 'remnant_2') return jsonImport(record, '/api/r2/builds/');
    if (record.game === 'mortal_shell_2') return mortalShellImport(record);
    return false;
  }

  async function run() {
    const vault = window.QuestLogDeviceBuildVault;
    if (!vault || window.sessionStorage.getItem('questlog.device-build-import.running') === '1') return;
    window.sessionStorage.setItem('questlog.device-build-import.running', '1');
    let imported = 0;
    try {
      for (const record of vault.list()) {
        try {
          if (!await importRecord(record)) continue;
          vault.remove(record.id, record.game);
          imported += 1;
        } catch (_) {
          // A failed or ambiguous request keeps its private local copy.
        }
      }
    } finally {
      window.sessionStorage.removeItem('questlog.device-build-import.running');
    }
    if (imported) {
      window.dispatchEvent(new CustomEvent('questlog:device-builds-imported', {detail: {count: imported}}));
    }
  }

  document.addEventListener('DOMContentLoaded', run, {once: true});
})();
