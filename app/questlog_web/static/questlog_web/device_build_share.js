(function () {
  'use strict';

  const SCHEMA = 'questlog.unlisted-build.v1';
  const ALLOWED_GAMES = new Set([
    'elden_ring', 'err', 'nrftw', 'remnant_2', 'mortal_shell_2', 'crimson_desert',
  ]);
  const BUILDER_PATHS = {
    elden_ring: '/soulslike/builder/',
    err: '/soulslike/builder/',
    nrftw: '/soulslike/builder/',
    remnant_2: '/soulslike/builder/',
    mortal_shell_2: '/soulslike/builder/',
    crimson_desert: '/soulslike/crimson-desert/builder/',
  };
  const MAX_ENCODED_LENGTH = 12000;
  const STAT_KEYS = ['vigor', 'mind', 'endurance', 'strength', 'dexterity', 'intelligence', 'faith', 'arcane'];
  const WEAPON_SLOTS = ['rh1', 'rh2', 'rh3', 'lh1', 'lh2', 'lh3'];
  const ARMOR_SLOTS = ['helm', 'chest', 'gauntlet', 'leg'];

  function cleanText(value, maximum) {
    return String(value || '')
      .replace(/[\u0000-\u001f\u007f<>]/g, '')
      .trim()
      .slice(0, maximum);
  }

  function boundedInteger(value, minimum, maximum, fallback) {
    const parsed = Number.parseInt(value, 10);
    return Number.isFinite(parsed) ? Math.min(maximum, Math.max(minimum, parsed)) : fallback;
  }

  function itemReference(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
    const id = typeof value.id === 'number'
      ? boundedInteger(value.id, 1, 2147483647, null)
      : cleanText(value.id, 80);
    const name = cleanText(value.name, 200);
    if (!id && !name) return null;
    return {id: id || null, name};
  }

  function safeStructuredValue(value, depth) {
    if (depth > 8 || value === null) return null;
    if (typeof value === 'boolean') return value;
    if (typeof value === 'number') return Number.isFinite(value) ? value : null;
    if (typeof value === 'string') return cleanText(value, 300);
    if (Array.isArray(value)) {
      return value.slice(0, 100).map(item => safeStructuredValue(item, depth + 1));
    }
    if (typeof value !== 'object') return null;
    const result = {};
    Object.keys(value).slice(0, 100).forEach(key => {
      const safeKey = cleanText(key, 80);
      if (!safeKey || ['__proto__', 'prototype', 'constructor'].includes(safeKey)) return;
      result[safeKey] = safeStructuredValue(value[key], depth + 1);
    });
    return result;
  }

  function sanitizeSnapshot(source) {
    if (!source || typeof source !== 'object' || Array.isArray(source)) {
      throw new Error('The shared build is malformed.');
    }
    const stats = {};
    STAT_KEYS.forEach(key => {
      stats[key] = boundedInteger(source.stats?.[key], 1, 99, 10);
    });
    const weapons = {};
    WEAPON_SLOTS.forEach(slot => {
      weapons[slot] = itemReference(source.weapons?.[slot]);
      weapons[slot + '_aow'] = cleanText(source.weapons?.[slot + '_aow'], 200) || null;
      weapons[slot + '_affinity'] = cleanText(source.weapons?.[slot + '_affinity'], 50) || null;
      weapons[slot + '_upgrade_level'] = boundedInteger(
        source.weapon_upgrade_levels?.[slot] ?? source.weapons?.[slot + '_upgrade_level'], 0, 25, 0
      );
      weapons[slot + '_enkindle_affix'] = cleanText(source.weapons?.[slot + '_enkindle_affix'], 100) || null;
      weapons[slot + '_enkindle_rarity'] = cleanText(source.weapons?.[slot + '_enkindle_rarity'], 50) || null;
    });
    return {
      name: cleanText(source.name, 200) || 'Untitled Build',
      description: cleanText(source.description, 1000),
      class_id: boundedInteger(source.class_id, 1, 2147483647, null),
      stats,
      total_level: boundedInteger(source.total_level ?? source.level, 1, 713, 1),
      level_override_enabled: source.level_override_enabled === true,
      tag: cleanText(source.tag || source.playstyle_tag, 40) || 'pve',
      is_public: false,
      weapons,
      weapon_upgrade_levels: Object.fromEntries(WEAPON_SLOTS.map(slot => [
        slot, weapons[slot + '_upgrade_level'],
      ])),
      armor: Object.fromEntries(ARMOR_SLOTS.map(slot => [slot, itemReference(source.armor?.[slot])])),
      talismans: [0, 1, 2, 3].map(index => itemReference(source.talismans?.[index])),
      spells: (Array.isArray(source.spells) ? source.spells : []).slice(0, 20).map(itemReference).filter(Boolean),
      spirit_ash_name: cleanText(source.spirit_ash_name, 200) || null,
      spirit_ash_upgrade: boundedInteger(source.spirit_ash_upgrade, 0, 10, 0),
      tear_1_name: cleanText(source.tear_1_name, 200) || null,
      tear_2_name: cleanText(source.tear_2_name, 200) || null,
      scadutree_level: boundedInteger(source.scadutree_level, 0, 20, 0),
      fortune_name: cleanText(source.fortune_name, 200) || null,
      minor_fortune_name: cleanText(source.minor_fortune_name, 200) || null,
      curio_selections: safeStructuredValue(source.curio_selections, 0),
      rune_inventory: safeStructuredValue(source.rune_inventory, 0),
    };
  }

  function sanitizeGenericSnapshot(source) {
    if (!source || typeof source !== 'object' || Array.isArray(source)) {
      throw new Error('The shared build is malformed.');
    }
    const result = safeStructuredValue(source, 0);
    if (!result || typeof result !== 'object' || Array.isArray(result)) {
      throw new Error('The shared build is malformed.');
    }
    if (Object.prototype.hasOwnProperty.call(result, 'is_public')) result.is_public = false;
    return result;
  }

  function sanitizeForGame(game, source) {
    return ['elden_ring', 'err'].includes(game)
      ? sanitizeSnapshot(source)
      : sanitizeGenericSnapshot(source);
  }

  function encodeUtf8(value) {
    const bytes = new TextEncoder().encode(value);
    let binary = '';
    bytes.forEach(byte => { binary += String.fromCharCode(byte); });
    return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
  }

  function decodeUtf8(value) {
    if (!/^[A-Za-z0-9_-]+$/.test(value) || value.length > MAX_ENCODED_LENGTH) {
      throw new Error('The shared build link is invalid or too large.');
    }
    const padded = value.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - value.length % 4) % 4);
    const binary = atob(padded);
    const bytes = Uint8Array.from(binary, character => character.charCodeAt(0));
    return new TextDecoder('utf-8', {fatal: true}).decode(bytes);
  }

  function createLink(game, creatorLabel, snapshot, dataVersion) {
    if (!ALLOWED_GAMES.has(game)) throw new Error('This game does not support unlisted build links.');
    const version = cleanText(dataVersion, 80);
    if (!version) throw new Error('The game data version is still loading. Try again in a moment.');
    const envelope = {
      schema: SCHEMA,
      game,
      data_version: version,
      creator: cleanText(creatorLabel, 60),
      build: sanitizeForGame(game, snapshot),
    };
    const encoded = encodeUtf8(JSON.stringify(envelope));
    if (encoded.length > MAX_ENCODED_LENGTH) {
      throw new Error('This build is too large for a safe share link. Download a backup instead.');
    }
    const url = new URL(BUILDER_PATHS[game], window.location.origin);
    if (game !== 'crimson_desert') url.searchParams.set('game', game);
    url.hash = 'local-build=' + encoded;
    return url.toString();
  }

  function readLink(locationValue) {
    const url = new URL(locationValue || window.location.href, window.location.origin);
    const encoded = new URLSearchParams(url.hash.slice(1)).get('local-build');
    if (!encoded) return null;
    let envelope;
    try {
      envelope = JSON.parse(decodeUtf8(encoded));
    } catch (_) {
      throw new Error('This anonymous build link is invalid or damaged.');
    }
    if (envelope?.schema !== SCHEMA || !ALLOWED_GAMES.has(envelope.game) ||
        !cleanText(envelope.data_version, 80)) {
      throw new Error('This anonymous build link uses an unsupported format or game.');
    }
    const requestedGame = url.searchParams.get('game');
    if (requestedGame && requestedGame !== envelope.game) {
      throw new Error('The shared build game does not match the requested game.');
    }
    return {
      game: envelope.game,
      dataVersion: cleanText(envelope.data_version, 80),
      creator: cleanText(envelope.creator, 60),
      build: sanitizeForGame(envelope.game, envelope.build),
    };
  }

  window.QuestLogBuildShare = {createLink, readLink, sanitizeSnapshot, sanitizeGenericSnapshot};
})();
