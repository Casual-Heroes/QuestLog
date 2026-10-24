(function () {
  'use strict';

  const STORAGE_KEY = 'questlog.device-build-vault.v1';
  const SCHEMA = 'questlog.device-build.v1';
  const ALLOWED_GAMES = new Set(['elden_ring', 'err', 'nrftw', 'remnant_2', 'mortal_shell_2', 'crimson_desert']);
  const MAX_PER_GAME = 20;
  const MAX_RECORD_BYTES = 256 * 1024;

  function readAll() {
    try {
      const parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || '[]');
      return Array.isArray(parsed) ? parsed.filter(validRecord) : [];
    } catch (_) {
      return [];
    }
  }

  function writeAll(records) {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(records));
  }

  function validRecord(record) {
    return !!record && record.schema === SCHEMA && typeof record.id === 'string' &&
      ALLOWED_GAMES.has(record.game) && record.private === true &&
      record.payload && typeof record.payload === 'object';
  }

  function newId() {
    if (window.crypto?.randomUUID) return window.crypto.randomUUID();
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('');
  }

  function save(game, name, payload, snapshot, existingId) {
    if (!ALLOWED_GAMES.has(game)) throw new Error('This game cannot be saved on this device.');
    const now = new Date().toISOString();
    const records = readAll();
    const prior = existingId ? records.find(record => record.id === existingId && record.game === game) : null;
    const record = {
      schema: SCHEMA,
      id: prior?.id || newId(),
      game,
      name: String(name || 'Untitled Build').slice(0, 200),
      private: true,
      created_at: prior?.created_at || now,
      updated_at: now,
      payload: {...payload, build_id: null, is_public: false},
      snapshot: snapshot && typeof snapshot === 'object' ? snapshot : null,
    };
    if (new Blob([JSON.stringify(record)]).size > MAX_RECORD_BYTES) {
      throw new Error('This build is too large to save safely on this device.');
    }
    const others = records.filter(item => item.id !== record.id);
    const sameGame = others.filter(item => item.game === game);
    if (!prior && sameGame.length >= MAX_PER_GAME) {
      throw new Error(`This device already has ${MAX_PER_GAME} private builds for this game.`);
    }
    others.push(record);
    writeAll(others);
    return record;
  }

  function list(game) {
    return readAll()
      .filter(record => !game || record.game === game)
      .sort((left, right) => String(right.updated_at).localeCompare(String(left.updated_at)));
  }

  function get(id, game) {
    return readAll().find(record => record.id === id && (!game || record.game === game)) || null;
  }

  function remove(id, game) {
    const records = readAll();
    const next = records.filter(record => !(record.id === id && (!game || record.game === game)));
    if (next.length === records.length) return false;
    writeAll(next);
    return true;
  }

  const EXPORT_GAME_KEYS = {
    elden_ring: 'ER',
    err: 'ERR',
    nrftw: 'NRFTW',
    remnant_2: 'Rem2',
    mortal_shell_2: 'MS2',
    crimson_desert: 'CD',
  };

  function exportFile(game) {
    if (game && !ALLOWED_GAMES.has(game)) throw new Error('This game cannot be exported.');
    const builds = readAll().filter(record => !game || record.game === game);
    if (!builds.length) throw new Error('There are no private builds for this game to download.');
    const envelope = {
      schema: 'questlog.device-build-export.v1',
      exported_at: new Date().toISOString(),
      game: game || null,
      builds,
    };
    const blob = new Blob([JSON.stringify(envelope, null, 2)], {type: 'application/json'});
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    const gameKey = game ? EXPORT_GAME_KEYS[game] : 'all-games';
    link.download = `questlog-${gameKey}-private-builds-${new Date().toISOString().slice(0, 10)}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  async function importFile(file) {
    if (!file || file.size > 5 * 1024 * 1024) throw new Error('Choose a QuestLog backup smaller than 5 MB.');
    let envelope;
    try {
      envelope = JSON.parse(await file.text());
    } catch (_) {
      throw new Error('That file is not valid JSON.');
    }
    if (envelope?.schema !== 'questlog.device-build-export.v1' || !Array.isArray(envelope.builds)) {
      throw new Error('That file is not a QuestLog private-build backup.');
    }
    const existing = readAll();
    const imported = [];
    envelope.builds.forEach(source => {
      if (!validRecord(source)) return;
      const record = JSON.parse(JSON.stringify(source));
      if (new Blob([JSON.stringify(record)]).size > MAX_RECORD_BYTES) return;
      const withoutSame = existing.filter(item => item.id !== record.id);
      const gameCount = withoutSame.filter(item => item.game === record.game).length;
      if (gameCount >= MAX_PER_GAME) return;
      existing.splice(0, existing.length, ...withoutSame, record);
      imported.push(record.id);
    });
    writeAll(existing);
    return imported.length;
  }

  window.QuestLogDeviceBuildVault = {save, list, get, remove, exportFile, importFile};
})();
