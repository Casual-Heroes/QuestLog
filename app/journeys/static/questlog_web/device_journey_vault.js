(function () {
  'use strict';

  const STORAGE_KEY = 'questlog.device-journey-vault.v1';
  const SCHEMA = 'questlog.device-journey.v1';
  const EXPORT_SCHEMA = 'questlog.device-journey-export.v1';
  const ALLOWED_GAMES = new Set([
    'elden_ring', 'err', 'mortal_shell_2', 'remnant_2', 'nrftw',
    'crimson_desert', 'ffxiv',
  ]);
  const ALLOWED_TYPES = new Set(['session_quest', 'long_term_goal', 'challenge']);
  const ALLOWED_STATUSES = new Set(['active', 'paused', 'completed']);
  const MAX_PER_GAME = 20;
  const MAX_RECORD_BYTES = 128 * 1024;

  function boundedText(value, length) {
    return String(value || '').replace(/[\u0000-\u001f\u007f]/g, ' ').trim().slice(0, length);
  }

  function newId() {
    if (window.crypto?.randomUUID) return window.crypto.randomUUID();
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('');
  }

  function normalizeObjective(source) {
    const text = boundedText(source?.text, 500);
    if (!text) return null;
    return {
      type: ALLOWED_TYPES.has(source?.type) ? source.type : 'session_quest',
      text,
    };
  }

  function normalizeBuildRef(source, game) {
    if (!source || typeof source !== 'object' || source.game !== game) return null;
    const id = boundedText(source.id, 100);
    const name = boundedText(source.name, 200);
    if (!id || !name) return null;
    const buildVault = window.QuestLogDeviceBuildVault;
    if (!buildVault || !buildVault.get(id, game)) return null;
    return {id, game, name};
  }

  function normalizeRecord(source, requireExistingBuild) {
    if (!source || typeof source !== 'object' || source.schema !== SCHEMA) return null;
    if (!ALLOWED_GAMES.has(source.game) || source.private !== true) return null;
    const id = boundedText(source.id, 100);
    const name = boundedText(source.name, 200);
    if (!id || !name) return null;
    const createdAt = boundedText(source.created_at, 40);
    const updatedAt = boundedText(source.updated_at, 40);
    const status = ALLOWED_STATUSES.has(source.status) ? source.status : 'active';
    let buildRef = null;
    if (source.build_ref && typeof source.build_ref === 'object' && source.build_ref.game === source.game) {
      const buildId = boundedText(source.build_ref.id, 100);
      const buildName = boundedText(source.build_ref.name, 200);
      if (buildId && buildName) buildRef = {id: buildId, game: source.game, name: buildName};
    }
    if (requireExistingBuild && buildRef) buildRef = normalizeBuildRef(buildRef, source.game);
    return {
      schema: SCHEMA,
      id,
      game: source.game,
      name,
      private: true,
      status,
      created_at: createdAt || new Date().toISOString(),
      updated_at: updatedAt || new Date().toISOString(),
      current_objective: normalizeObjective(source.current_objective),
      up_next: normalizeObjective(source.up_next),
      build_ref: buildRef,
    };
  }

  function recordSize(record) {
    return new Blob([JSON.stringify(record)]).size;
  }

  function readAll() {
    try {
      const parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || '[]');
      if (!Array.isArray(parsed)) return [];
      return parsed.map(record => normalizeRecord(record, true)).filter(record => record && recordSize(record) <= MAX_RECORD_BYTES);
    } catch (_) {
      return [];
    }
  }

  function writeAll(records) {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(records));
  }

  function save(input, existingId) {
    const game = boundedText(input?.game, 32);
    if (!ALLOWED_GAMES.has(game)) throw new Error('This game cannot use a private Journey yet.');
    const name = boundedText(input?.name, 200);
    if (!name) throw new Error('Give this Journey a name.');
    const records = readAll();
    const prior = existingId ? records.find(record => record.id === existingId && record.game === game) : null;
    const now = new Date().toISOString();
    const record = normalizeRecord({
      schema: SCHEMA,
      id: prior?.id || newId(),
      game,
      name,
      private: true,
      status: input?.status || prior?.status || 'active',
      created_at: prior?.created_at || now,
      updated_at: now,
      current_objective: input?.current_objective,
      up_next: input?.up_next,
      build_ref: input?.build_ref,
    }, true);
    if (!record || recordSize(record) > MAX_RECORD_BYTES) {
      throw new Error('This Journey is too large to save safely on this device.');
    }
    const others = records.filter(item => item.id !== record.id);
    if (!prior && others.filter(item => item.game === game).length >= MAX_PER_GAME) {
      throw new Error(`This device already has ${MAX_PER_GAME} private Journeys for this game.`);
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

  function exportFile() {
    const journeys = readAll();
    if (!journeys.length) throw new Error('There are no private Journeys to download.');
    const envelope = {schema: EXPORT_SCHEMA, exported_at: new Date().toISOString(), journeys};
    const blob = new Blob([JSON.stringify(envelope, null, 2)], {type: 'application/json'});
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `questlog-private-journeys-${new Date().toISOString().slice(0, 10)}.json`;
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
    if (envelope?.schema !== EXPORT_SCHEMA || !Array.isArray(envelope.journeys)) {
      throw new Error('That file is not a QuestLog private-Journey backup.');
    }
    const records = readAll();
    let imported = 0;
    envelope.journeys.slice(0, ALLOWED_GAMES.size * MAX_PER_GAME).forEach(source => {
      const record = normalizeRecord(source, true);
      if (!record || recordSize(record) > MAX_RECORD_BYTES) return;
      const withoutSame = records.filter(item => item.id !== record.id);
      if (withoutSame.filter(item => item.game === record.game).length >= MAX_PER_GAME) return;
      records.splice(0, records.length, ...withoutSame, record);
      imported += 1;
    });
    writeAll(records);
    return imported;
  }

  window.QuestLogDeviceJourneyVault = {save, list, get, remove, exportFile, importFile};
})();
