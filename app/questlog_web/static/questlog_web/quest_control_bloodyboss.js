(function () {
  'use strict';

  const states = {};
  const CONFIG_LAYOUT = [
    ['Main.Enabled', 'Encounter timer enabled', 'checkbox', 'Master switch for scheduled BloodyBoss encounters.'],
    ['Main.SpawnMessageBossTemplate', 'Spawn announcement', 'text', 'BloodyBoss 2.1.3 inserts a number of minutes for #time#. Keep both #worldbossname# and #time# in the message.'],
    ['Main.RandomBoss', 'Random scheduled boss', 'checkbox', 'Choose a random configured boss when a schedule fires.'],
    ['Main.PlayersOnlineMultiplier', 'Legacy player multiplier', 'checkbox', 'Also multiply health using BloodyBoss’s legacy online-player formula.'],
    ['Main.ClearDropTable', 'Clear original drops', 'checkbox', 'Only configured encounter rewards will drop.'],
    ['Main.MinionDamage', 'Minions damage bosses', 'checkbox', 'Allow player minions and summons to damage encounters.'],
    ['Main.TeamBossEnable', 'Boss team mode', 'checkbox', 'Multiple active bosses cooperate instead of attacking one another.'],
    ['Dynamic Scaling.Enable', 'Dynamic scaling', 'checkbox', 'Scale health and damage to the online population.'],
    ['Dynamic Scaling.BaseHealthMultiplier', 'Base health multiplier', 'number', 'Base health applied before per-player scaling.', 0.1, 10, 0.05],
    ['Dynamic Scaling.HealthPerPlayer', 'Health per player', 'number', '0.25 means +25% health for each counted player.', 0, 5, 0.05],
    ['Dynamic Scaling.DamagePerPlayer', 'Damage per player', 'number', '0.15 means +15% damage for each counted player.', 0, 5, 0.05],
    ['Dynamic Scaling.MaxPlayersForScaling', 'Scaling player cap', 'number', 'Maximum online players included in scaling.', 1, 100, 1],
    ['Progressive Difficulty.Enable', 'Progressive difficulty', 'checkbox', 'Increase challenge after consecutive undefeated spawns.'],
    ['Progressive Difficulty.DifficultyIncrease', 'Increase per failure', 'number', '0.10 means +10% for each consecutive spawn.', 0, 5, 0.05],
    ['Progressive Difficulty.MaxDifficultyMultiplier', 'Progressive cap', 'number', 'Maximum progressive difficulty multiplier.', 1, 20, 0.1],
    ['Progressive Difficulty.ResetDifficultyOnKill', 'Reset after victory', 'checkbox', 'Return progression to normal after players defeat the boss.'],
    ['Castle Detection.Enable', 'Avoid player castles', 'checkbox', 'Relocate unsafe spawns away from castle territory.'],
    ['Phase Announcements.Enable', 'Difficulty tier announcements', 'checkbox', 'Broadcast spawn-time scaling tiers. These are not health-based combat phases.'],
  ];

  function state(slug) {
    if (!states[slug]) states[slug] = {loaded: false, encounters: [], deployedEncounters: [], vbloods: [], locationCatalog: {locations: []}, selected: -1, dirty: false, rconConfigured: false, liveReady: false, bridgeVersion: '', nearSchedule: null, reconnectTimer: null, reconnectAttempts: 0};
    return states[slug];
  }

  function byId(slug, suffix) { return document.getElementById(slug + '-bb-' + suffix); }
  function esc(value) {
    if (typeof window.escapeHtml === 'function') return window.escapeHtml(String(value == null ? '' : value));
    const node = document.createElement('div'); node.textContent = String(value == null ? '' : value); return node.innerHTML;
  }
  function clone(value) { return JSON.parse(JSON.stringify(value)); }
  function versionAtLeast(current, required) {
    const left = String(current || '').split('.').map(value => Number(value) || 0);
    const right = String(required || '').split('.').map(value => Number(value) || 0);
    for (let index = 0; index < Math.max(left.length, right.length); index += 1) {
      if ((left[index] || 0) !== (right[index] || 0)) return (left[index] || 0) > (right[index] || 0);
    }
    return true;
  }
  function uid() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID().replace(/-/g, '');
    return Date.now().toString(16) + Math.random().toString(16).slice(2);
  }

  function message(slug, text, error) {
    const box = byId(slug, 'message');
    if (!box) return;
    if (!text) { box.classList.add('hidden'); box.textContent = ''; return; }
    box.className = 'mb-4 rounded-lg border px-4 py-3 text-sm ' + (error
      ? 'bg-red-500/10 border-red-500/30 text-red-300'
      : 'bg-green-500/10 border-green-500/30 text-green-300');
    box.textContent = text;
    box.classList.remove('hidden');
  }

  function setDirty(slug, dirty) {
    const s = state(slug); s.dirty = Boolean(dirty);
    const badge = byId(slug, 'dirty');
    if (badge) badge.classList.toggle('hidden', !s.dirty);
  }

  async function api(url, options) {
    const requestOptions = Object.assign({}, options || {});
    requestOptions.headers = Object.assign({}, requestOptions.headers || {});
    if (requestOptions.body && !requestOptions.headers['Content-Type']) {
      requestOptions.headers['Content-Type'] = 'application/json';
    }
    const response = await window.csrfFetch(url, requestOptions);
    const data = await response.json();
    if (!response.ok || !data.ok) {
      const error = new Error(data.error || 'BloodyBoss operation failed.');
      error.status = response.status;
      throw error;
    }
    return data;
  }

  async function load(slug, force) {
    const s = state(slug);
    if (s.loaded && !force) return;
    if (force && s.dirty && !window.confirm('Discard unsaved BloodyBoss changes and reload from the server?')) return;
    const loading = byId(slug, 'loading');
    const workspace = byId(slug, 'workspace');
    if (loading) loading.classList.remove('hidden');
    if (workspace) workspace.classList.add('hidden');
    message(slug, '', false);
    try {
      const data = await api('/api/admin/quest-control/bloodyboss/?bot=' + encodeURIComponent(window._instanceName(slug)));
      s.loaded = true;
      s.encounters = Array.isArray(data.encounters) ? data.encounters : [];
      s.deployedEncounters = clone(s.encounters);
      s.revision = data.revision || '';
      s.config = data.config || {};
      s.configRevision = data.config_revision || '';
      s.vbloods = Array.isArray(data.vbloods) ? data.vbloods : [];
      s.locationCatalog = data.location_catalog && Array.isArray(data.location_catalog.locations)
        ? data.location_catalog : {locations: []};
      s.rconConfigured = Boolean(data.rcon_configured);
      if (typeof window._setModsRestartRequired === 'function') window._setModsRestartRequired(slug, Boolean(data.restart_required));
      s.selected = s.encounters.length ? 0 : -1;
      setDirty(slug, false);
      renderList(slug);
      renderSettings(slug);
      renderLocations(slug);
      if (s.selected >= 0) edit(slug, s.selected); else showEmpty(slug);
      if (workspace) workspace.classList.remove('hidden');
      probeLive(slug, 5);
    } catch (error) {
      message(slug, error.message, true);
    } finally {
      if (loading) loading.classList.add('hidden');
    }
  }

  function showEmpty(slug) {
    const form = byId(slug, 'form');
    const empty = byId(slug, 'empty');
    if (form) form.classList.add('hidden');
    if (empty) empty.classList.remove('hidden');
  }

  function renderList(slug) {
    const s = state(slug);
    const list = byId(slug, 'list');
    const count = byId(slug, 'count');
    const query = String(byId(slug, 'list-search')?.value || '').trim().toLowerCase();
    if (count) count.textContent = s.encounters.length + ' configured';
    if (!list) return;
    const rows = s.encounters.map((boss, index) => ({boss, index})).filter(({boss}) =>
      !query || String(boss.name || '').toLowerCase().includes(query) || String(boss.AssetName || '').toLowerCase().includes(query)
    );
    if (!rows.length) {
      list.innerHTML = '<p class="px-3 py-8 text-center text-xs text-neutral-600">' + (s.encounters.length ? 'No matching encounters.' : 'No encounters yet.') + '</p>';
      return;
    }
    list.innerHTML = rows.map(({boss, index}) => {
      const active = index === s.selected;
      const schedule = boss.Hour ? '<span><i class="fas fa-clock mr-1"></i>' + esc(boss.Hour) + '</span>' : '<span>Manual</span>';
      const live = boss.bossSpawn ? '<span class="text-green-300"><i class="fas fa-circle text-[7px] mr-1"></i>Active</span>' : schedule;
      return '<button type="button" data-bb-select="' + index + '" data-bb-slug="' + esc(slug) + '" class="w-full text-left rounded-lg border px-3 py-2.5 transition ' + (active ? 'bg-red-500/15 border-red-500/35' : 'bg-neutral-900 border-transparent hover:border-neutral-700 hover:bg-neutral-800') + '">' +
        '<span class="block text-sm font-semibold truncate ' + (active ? 'text-red-200' : 'text-neutral-200') + '">' + esc(boss.name || 'Unnamed') + '</span>' +
        '<span class="mt-1 flex items-center justify-between gap-2 text-[11px] text-neutral-500"><span>Lv ' + esc(boss.level) + ' · ' + esc(boss.multiplier) + 'x HP</span>' + live + '</span></button>';
    }).join('');
  }

  function current(slug) {
    const s = state(slug);
    return s.selected >= 0 ? s.encounters[s.selected] : null;
  }

  function edit(slug, index) {
    const s = state(slug);
    if (index < 0 || index >= s.encounters.length) return;
    s.selected = index;
    const boss = s.encounters[index];
    byId(slug, 'empty')?.classList.add('hidden');
    byId(slug, 'form')?.classList.remove('hidden');
    const values = {
      name: boss.name || '', prefab: boss.PrefabGUID ?? '', asset: boss.AssetName || '',
      level: boss.level ?? 1, multiplier: boss.multiplier ?? 1,
      lifetime: Math.max(1, Math.round(Number(boss.Lifetime || 60) / 60)), hour: boss.Hour || '',
      x: boss.x ?? 0, y: boss.y ?? 0, z: boss.z ?? 0,
    };
    Object.entries(values).forEach(([key, value]) => { const el = byId(slug, key); if (el) el.value = value; });
    const known = s.vbloods.find(item => Number(item.prefab_guid) === Number(boss.PrefabGUID));
    const search = byId(slug, 'vblood-search');
    if (search) search.value = known ? known.name : (boss.AssetName || boss.name || '');
    const title = byId(slug, 'editor-title'); if (title) title.textContent = boss.name || 'New encounter';
    renderRewards(slug);
    renderMechanics(slug);
    renderList(slug);
  }

  function makeBoss() {
    return {
      name: 'New Encounter', nameHash: uid(), AssetName: 'Select a VBlood', Hour: '', HourDespawn: '',
      PrefabGUID: 0, level: 30, multiplier: 1, items: [], bossSpawn: false, Lifetime: 1800,
      x: 0, y: 0, z: 0, unitStats: {}, ConsecutiveSpawns: 0, LastSuccessfulKill: null,
      CurrentDifficultyMultiplier: 1, IsPaused: false, PausedAt: null, LastSpawn: null,
      LastAnnouncedPhase: 0, Mechanics: [], AbilitySwaps: {},
    };
  }

  function addNew(slug) {
    const s = state(slug); s.encounters.push(makeBoss()); s.selected = s.encounters.length - 1;
    setDirty(slug, true); edit(slug, s.selected);
    byId(slug, 'name')?.focus();
  }

  function capture(slug, strict) {
    const boss = current(slug); if (!boss) return null;
    const get = key => byId(slug, key)?.value;
    boss.name = String(get('name') || '').trim();
    boss.PrefabGUID = Number(get('prefab'));
    boss.AssetName = String(get('asset') || '').trim();
    boss.level = Number(get('level'));
    boss.multiplier = Number(get('multiplier'));
    boss.Lifetime = Number(get('lifetime')) * 60;
    boss.Hour = String(get('hour') || '');
    boss.x = Number(get('x')); boss.y = Number(get('y')); boss.z = Number(get('z'));
    if (strict) {
      const form = byId(slug, 'form');
      if (form && !form.reportValidity()) throw new Error('Complete the required encounter fields.');
      if (!boss.PrefabGUID) throw new Error('Select a VBlood or enter a valid PrefabGUID.');
      if (!boss.AssetName || boss.AssetName === 'Select a VBlood') throw new Error('Select a VBlood or enter its asset name.');
    }
    const title = byId(slug, 'editor-title'); if (title) title.textContent = boss.name || 'New encounter';
    return boss;
  }

  function applyDraft(slug) {
    try {
      capture(slug, true); setDirty(slug, true); renderList(slug);
      message(slug, 'Draft applied in the browser. Use Deploy All when you are ready to write the server file.', false);
    } catch (error) { message(slug, error.message, true); }
  }

  function cloneBoss(slug) {
    const s = state(slug), boss = current(slug); if (!boss) return;
    capture(slug, false);
    const copy = clone(boss); copy.name = (boss.name || 'Encounter') + ' Copy'; copy.nameHash = uid();
    copy.bossSpawn = false; copy.ConsecutiveSpawns = 0; copy.LastSuccessfulKill = null; copy.LastSpawn = null;
    copy.Mechanics = (copy.Mechanics || []).map(item => Object.assign(item, {Id: uid(), HasTriggered: false, LastTriggered: null, TriggerCount: 0}));
    s.encounters.push(copy); s.selected = s.encounters.length - 1; setDirty(slug, true); edit(slug, s.selected);
  }

  function deleteBoss(slug) {
    const s = state(slug), boss = current(slug); if (!boss) return;
    if (boss.bossSpawn) { message(slug, 'This encounter is active. Despawn it before deleting it.', true); return; }
    if (!window.confirm('Delete "' + (boss.name || 'this encounter') + '" from the draft?')) return;
    s.encounters.splice(s.selected, 1); s.selected = Math.min(s.selected, s.encounters.length - 1);
    setDirty(slug, true); renderList(slug);
    if (s.selected >= 0) edit(slug, s.selected); else showEmpty(slug);
  }

  function renderRewards(slug) {
    const boss = current(slug), wrap = byId(slug, 'rewards'); if (!boss || !wrap) return;
    boss.items = Array.isArray(boss.items) ? boss.items : [];
    if (!boss.items.length) { wrap.innerHTML = '<p class="rounded-lg border border-dashed border-neutral-700 px-3 py-5 text-center text-xs text-neutral-600">No custom rewards. The original drop table follows the global setting below.</p>'; return; }
    wrap.innerHTML = boss.items.map((item, index) => '<div class="qc-bb-reward-row grid grid-cols-[minmax(8rem,1.5fr),minmax(7rem,1fr),6rem,6rem,3rem] gap-2 rounded-lg border border-neutral-700 bg-neutral-950/60 p-2" data-bb-reward="' + index + '">' +
      '<input data-field="name" value="' + esc(item.name || '') + '" placeholder="Reward name" class="bg-neutral-900 border border-neutral-700 rounded px-2 py-2 text-white text-xs">' +
      '<input data-field="ItemID" type="number" value="' + esc(item.ItemID ?? '') + '" placeholder="Item GUID" class="bg-neutral-900 border border-neutral-700 rounded px-2 py-2 text-white text-xs font-mono">' +
      '<input data-field="Stack" type="number" min="1" value="' + esc(item.Stack ?? 1) + '" title="Quantity" class="bg-neutral-900 border border-neutral-700 rounded px-2 py-2 text-white text-xs">' +
      '<input data-field="Chance" type="number" min="0" max="100" value="' + esc(item.Chance ?? 100) + '" title="Drop chance %" class="bg-neutral-900 border border-neutral-700 rounded px-2 py-2 text-white text-xs">' +
      '<button type="button" data-bb-remove-reward="' + index + '" data-bb-slug="' + esc(slug) + '" class="rounded bg-red-950 text-red-300 border border-red-900 hover:bg-red-900" title="Remove reward"><i class="fas fa-trash"></i></button></div>').join('');
  }

  function syncRewardInputs(slug) {
    const boss = current(slug); if (!boss) return;
    byId(slug, 'rewards')?.querySelectorAll('[data-bb-reward]').forEach(row => {
      const item = boss.items[Number(row.dataset.bbReward)]; if (!item) return;
      row.querySelectorAll('[data-field]').forEach(input => {
        item[input.dataset.field] = ['ItemID', 'Stack', 'Chance'].includes(input.dataset.field) ? Number(input.value) : input.value;
      });
      item.Color = item.Color || '#daa520';
    });
  }

  function addReward(slug) {
    const boss = current(slug); if (!boss) return; syncRewardInputs(slug);
    boss.items.push({name: '', ItemID: 0, Stack: 1, Chance: 100, Color: '#daa520'});
    setDirty(slug, true); renderRewards(slug);
  }

  function renderMechanics(slug) {
    const boss = current(slug), wrap = byId(slug, 'mechanics'); if (!boss || !wrap) return;
    boss.Mechanics = Array.isArray(boss.Mechanics) ? boss.Mechanics : [];
    if (!boss.Mechanics.length) { wrap.innerHTML = '<p class="rounded-lg border border-dashed border-neutral-700 px-3 py-5 text-center text-xs text-neutral-600">No special mechanics configured.</p>'; renderPhasePreview(slug); return; }
    wrap.innerHTML = boss.Mechanics.map((item, index) => {
      const trigger = item.Trigger || {};
      return '<div class="qc-bb-mechanic-row grid grid-cols-[8rem,9rem,7rem,minmax(12rem,1fr),3rem] gap-2 rounded-lg border border-neutral-700 bg-neutral-950/60 p-2" data-bb-mechanic="' + index + '">' +
        '<select data-field="Type" class="bg-neutral-900 border border-neutral-700 rounded px-2 py-2 text-white text-xs">' + ['stun','aoe','slow','absorb','enrage','shield','summon','fear','root','silence','heal','clone','trap','curse','weaken','reflect','pull','knockback','dot','dispel','phase','vision','buffsteal'].map(type => '<option value="' + type + '" ' + (item.Type === type ? 'selected' : '') + '>' + type + '</option>').join('') + '</select>' +
        '<select data-trigger-field="Type" class="bg-neutral-900 border border-neutral-700 rounded px-2 py-2 text-white text-xs">' + [['hp_threshold','HP threshold'],['time','Time'],['player_count','Player count']].map(option => '<option value="' + option[0] + '" ' + (trigger.Type === option[0] || (trigger.Type === 'players' && option[0] === 'player_count') ? 'selected' : '') + '>' + option[1] + '</option>').join('') + '</select>' +
        '<input data-trigger-field="Value" type="number" step="0.1" value="' + esc(trigger.Value ?? 50) + '" title="Trigger value" class="bg-neutral-900 border border-neutral-700 rounded px-2 py-2 text-white text-xs">' +
        '<textarea data-field="Parameters" rows="1" title="Advanced parameters as JSON" class="bg-neutral-900 border border-neutral-700 rounded px-2 py-2 text-white text-xs font-mono resize-y" placeholder="{&quot;duration&quot;:3}">' + esc(JSON.stringify(item.Parameters || {})) + '</textarea>' +
        '<button type="button" data-bb-remove-mechanic="' + index + '" data-bb-slug="' + esc(slug) + '" class="rounded bg-red-950 text-red-300 border border-red-900 hover:bg-red-900" title="Remove mechanic"><i class="fas fa-trash"></i></button></div>';
    }).join('');
    renderPhasePreview(slug);
  }

  function renderPhasePreview(slug) {
    const boss = current(slug), wrap = byId(slug, 'phase-preview');
    if (!boss || !wrap) return;
    const mechanics = Array.isArray(boss.Mechanics) ? boss.Mechanics : [];
    const thresholds = [...new Set(mechanics
      .filter(item => item.Enabled !== false && item.Trigger?.Type === 'hp_threshold')
      .map(item => Number(item.Trigger?.Value))
      .filter(value => Number.isFinite(value) && value > 0 && value < 100))]
      .sort((a, b) => b - a);
    if (!thresholds.length) {
      wrap.innerHTML = '<span class="text-amber-300/80">One combat stage:</span> no HP-threshold mechanics are configured.';
      return;
    }
    const stages = [{label:'Stage 1', range:'100% → ' + thresholds[0] + '%', trigger:'Opening moveset'}];
    thresholds.forEach((threshold, index) => {
      const next = thresholds[index + 1];
      const stageMechanics = mechanics.filter(item => item.Enabled !== false && item.Trigger?.Type === 'hp_threshold' && Number(item.Trigger?.Value) === threshold).map(item => item.Type);
      stages.push({label:'Stage ' + (index + 2), range:'below ' + threshold + '%' + (next ? ' → ' + next + '%' : ' → defeat'), trigger:stageMechanics.join(', ') || 'threshold mechanic'});
    });
    wrap.innerHTML = '<div class="flex flex-wrap gap-1.5">' + stages.map(stage => '<span class="rounded-md border border-violet-500/20 bg-violet-500/10 px-2 py-1" title="' + esc(stage.trigger) + '"><strong class="text-violet-200">' + esc(stage.label) + '</strong> · ' + esc(stage.range) + '</span>').join('') + '</div>';
  }

  function syncMechanicInputs(slug, strict) {
    const boss = current(slug); if (!boss) return;
    byId(slug, 'mechanics')?.querySelectorAll('[data-bb-mechanic]').forEach(row => {
      const item = boss.Mechanics[Number(row.dataset.bbMechanic)]; if (!item) return;
      const type = row.querySelector('[data-field="Type"]'); if (type) item.Type = type.value;
      const triggerType = row.querySelector('[data-trigger-field="Type"]');
      const triggerValue = row.querySelector('[data-trigger-field="Value"]');
      item.Trigger = Object.assign({Comparison:'less_than', OneTime:true, RepeatInterval:0, CompoundConditions:null, CompoundOperator:'AND', TimeWindow:0, AddName:null, AddCount:1}, item.Trigger || {}, {
        Type: triggerType?.value || 'hp_threshold', Value: Number(triggerValue?.value || 0),
      });
      const params = row.querySelector('[data-field="Parameters"]');
      if (params) {
        try { item.Parameters = JSON.parse(params.value || '{}'); params.classList.remove('border-red-600'); }
        catch (_error) { params.classList.add('border-red-600'); if (strict) throw new Error('Mechanic parameters must contain valid JSON.'); }
      }
    });
  }

  function addMechanic(slug) {
    const boss = current(slug); if (!boss) return; syncMechanicInputs(slug, false);
    boss.Mechanics.push({Id:uid(), Type:'stun', Enabled:true, Trigger:{Type:'hp_threshold',Value:50,Comparison:'less_than',OneTime:true,RepeatInterval:0,CompoundConditions:null,CompoundOperator:'AND',TimeWindow:0,AddName:null,AddCount:1},Parameters:{duration:3},HasTriggered:false,LastTriggered:null,TriggerCount:0});
    setDirty(slug, true); renderMechanics(slug);
  }

  function renderVBloodResults(slug) {
    const s = state(slug), input = byId(slug, 'vblood-search'), wrap = byId(slug, 'vblood-results');
    if (!input || !wrap) return;
    const query = input.value.trim().toLowerCase();
    if (!query) { wrap.classList.add('hidden'); return; }
    const rows = s.vbloods.filter(item => item.name.toLowerCase().includes(query) || String(item.prefab_guid).includes(query) || (item.features || []).join(' ').toLowerCase().includes(query)).slice(0, 30);
    wrap.innerHTML = rows.length ? rows.map(item => '<button type="button" data-bb-vblood="' + item.prefab_guid + '" data-bb-slug="' + esc(slug) + '" class="w-full px-3 py-2.5 text-left hover:bg-red-500/15 border-b border-neutral-800 last:border-0"><span class="block text-sm text-neutral-200">' + esc(item.name) + '</span><span class="block text-[11px] text-neutral-500">Level ' + esc(item.level) + ' · ' + esc(item.prefab_guid) + ' · ' + esc((item.features || []).slice(0,4).join(', ')) + '</span></button>').join('') : '<p class="px-3 py-4 text-xs text-neutral-600">No matching VBlood prefabs.</p>';
    wrap.classList.remove('hidden');
  }

  function selectVBlood(slug, guid) {
    const s = state(slug), item = s.vbloods.find(row => Number(row.prefab_guid) === Number(guid)); if (!item) return;
    byId(slug, 'vblood-search').value = item.name; byId(slug, 'prefab').value = item.prefab_guid;
    byId(slug, 'asset').value = item.asset_hint || item.name; byId(slug, 'level').value = item.level || 1;
    byId(slug, 'vblood-results').classList.add('hidden'); setDirty(slug, true); capture(slug, false);
  }

  function renderLocations(slug) {
    const s = state(slug), catalog = s.locationCatalog || {locations: []};
    const rows = Array.isArray(catalog.locations) ? catalog.locations : [];
    const regionSelect = byId(slug, 'location-region');
    const gradeSelect = byId(slug, 'location-grade');
    const selectedRegion = regionSelect?.value || '';
    if (regionSelect) {
      const regions = [...new Set(rows.map(item => String(item.region || '')).filter(Boolean))].sort();
      regionSelect.innerHTML = '<option value="">All regions</option>' + regions.map(region =>
        '<option value="' + esc(region) + '" ' + (region === selectedRegion ? 'selected' : '') + '>' + esc(region) + '</option>'
      ).join('');
    }
    const region = regionSelect?.value || '';
    const grade = gradeSelect?.value || '';
    const filtered = rows.filter(item => (!region || item.region === region) && (!grade || item.grade === grade));
    const status = byId(slug, 'location-status');
    if (status) {
      let generated = '';
      if (catalog.generated_utc) {
        const parsed = new Date(catalog.generated_utc);
        if (!Number.isNaN(parsed.getTime())) generated = ' · scanned ' + parsed.toLocaleString();
      }
      const scanExists = Boolean(catalog.generated_utc);
      status.textContent = rows.length
        ? filtered.length + ' of ' + rows.length + ' ranked locations' + generated + ' · ' + Number(catalog.scanned_spawn_points || 0).toLocaleString() + ' game spawn points checked'
        : (scanExists
          ? 'Scan completed with no ranked locations' + generated + ' · ' + Number(catalog.scanned_spawn_points || 0).toLocaleString() + ' game spawn points checked'
          : 'No scan exists yet. Start the server with ql 0.2.6, then choose Scan Live Map.');
    }
    const list = byId(slug, 'location-list');
    if (!list) return;
    if (!filtered.length) {
      const diagnostics = catalog.scan_diagnostics || {};
      let emptyText = 'Run the first live map scan to build the location catalog.';
      if (rows.length) emptyText = 'No locations match these filters.';
      else if (catalog.generated_utc && !Number(catalog.scanned_spawn_points || 0)) {
        emptyText = 'The scan completed, but the game exposed no spawn points. Confirm ql 0.2.6 is loaded and scan again with a player in the world.';
      } else if (catalog.generated_utc) {
        emptyText = Number(catalog.scanned_spawn_points || 0).toLocaleString() + ' spawn points were checked, but none passed every safety and arena-quality filter. Rejections: ' +
          Number(diagnostics.rejected_unmapped_region || 0).toLocaleString() + ' unmapped, ' +
          Number(diagnostics.rejected_protected_area || 0).toLocaleString() + ' protected, ' +
          Number(diagnostics.rejected_low_density || 0).toLocaleString() + ' low-density, ' +
          Number(diagnostics.rejected_narrow_layout || 0).toLocaleString() + ' narrow, ' +
          Number(diagnostics.rejected_uneven_terrain || 0).toLocaleString() + ' uneven.';
      }
      list.innerHTML = '<p class="col-span-full rounded-lg border border-dashed border-neutral-700 p-5 text-center text-xs text-neutral-500">' + esc(emptyText) + '</p>';
      return;
    }
    list.innerHTML = filtered.map(item => {
      const gradeClass = item.grade === 'A' ? 'text-green-300 border-green-800 bg-green-950/40' : (item.grade === 'B' ? 'text-cyan-300 border-cyan-800 bg-cyan-950/40' : 'text-amber-300 border-amber-800 bg-amber-950/40');
      const disabled = s.liveReady ? '' : ' disabled';
      return '<article class="rounded-lg border border-neutral-700 bg-neutral-950/70 p-3">' +
        '<div class="flex items-start gap-3"><span class="shrink-0 rounded-md border px-2 py-1 text-xs font-bold ' + gradeClass + '">' + esc(item.grade) + '</span>' +
        '<div class="min-w-0 flex-1"><p class="text-sm font-semibold text-neutral-200 truncate">' + esc(item.region) + '</p><p class="text-[11px] text-neutral-500">Safety score ' + esc(item.score) + '/100 · ~' + esc(item.arena_radius) + 'm arena</p></div>' +
        '<button type="button" data-bb-use-location="' + esc(item.id) + '" data-bb-slug="' + esc(slug) + '"' + disabled + ' class="shrink-0 rounded-lg bg-cyan-800 hover:bg-cyan-700 px-3 py-2 text-xs text-white disabled:bg-neutral-800 disabled:text-neutral-600 disabled:cursor-not-allowed">Use</button></div>' +
        '<p class="mt-2 text-[11px] font-mono text-neutral-500">X ' + esc(item.x) + ' · Y ' + esc(item.y) + ' · Z ' + esc(item.z) + '</p>' +
        '<p class="mt-1 text-[11px] text-neutral-600">' + esc(item.nearby_spawn_points) + ' nearby spawn anchors · elevation spread ' + esc(item.elevation_spread) + 'm</p></article>';
    }).join('');
  }

  async function scanLocations(slug) {
    const s = state(slug);
    if (!s.liveReady) { message(slug, 'The ql bridge must be connected before scanning the live map.', true); return; }
    if (!window.confirm('Scan the live V Rising world for encounter locations? This reads map data and will not spawn anything.')) return;
    try {
      setLiveState(slug, false, 'Scanning game-authored spawn regions…', false);
      const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST',body:JSON.stringify({bot:window._instanceName(slug),action:'locations',operation:'scan'})});
      s.locationCatalog = data.location_catalog || {locations: []};
      renderLocations(slug);
      const count = Number(s.locationCatalog.locations?.length || 0);
      const checked = Number(s.locationCatalog.scanned_spawn_points || 0);
      const scanMessage = count
        ? 'Map scan complete: ' + count + ' ranked encounter locations are available from ' + checked.toLocaleString() + ' checked spawn points.'
        : (checked
          ? 'Map scan complete: ' + checked.toLocaleString() + ' spawn points were checked, but none passed every safety filter. Review the diagnostics below.'
          : 'Map scan completed, but the server exposed no spawn-point buffers. Confirm ql 0.2.6 is loaded and retry with a player in the world.');
      message(slug, scanMessage, count === 0);
      setLiveState(slug, true, 'Live controls connected.', false);
    } catch (error) {
      message(slug, error.message, true);
      setLiveState(slug, true, 'Live controls connected; the map scan failed.', true);
    }
  }

  async function useLocation(slug, locationId) {
    const s = state(slug);
    if (!s.liveReady) { message(slug, 'The live server must be connected to revalidate this location.', true); return; }
    try {
      setLiveState(slug, false, 'Revalidating the selected arena…', false);
      const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST',body:JSON.stringify({bot:window._instanceName(slug),action:'locations',operation:'validate',location_id:locationId})});
      const location = data.result?.data;
      if (!location || !Number.isFinite(Number(location.x)) || !Number.isFinite(Number(location.y)) || !Number.isFinite(Number(location.z))) throw new Error('The server returned an invalid location.');
      if (!current(slug)) addNew(slug);
      byId(slug, 'x').value = location.x; byId(slug, 'y').value = location.y; byId(slug, 'z').value = location.z;
      capture(slug, false); setDirty(slug, true);
      message(slug, 'Location revalidated and applied to the encounter draft. Deploy All when the encounter is ready.', false);
      setLiveState(slug, true, 'Live controls connected.', false);
    } catch (error) {
      message(slug, error.message, true);
      setLiveState(slug, true, 'Live controls connected; that location did not pass revalidation.', true);
    }
  }

  function renderSettings(slug) {
    const s = state(slug), grid = byId(slug, 'settings-grid'); if (!grid) return;
    grid.innerHTML = CONFIG_LAYOUT.map(field => {
      const [key, label, type, help, min, max, step] = field, value = s.config[key];
      if (type === 'checkbox') return '<label class="rounded-lg border border-neutral-700 bg-neutral-950/60 p-3 flex items-start gap-3 cursor-pointer"><input type="checkbox" data-bb-config="' + esc(key) + '" ' + (value ? 'checked' : '') + ' class="mt-0.5 accent-red-500 w-4 h-4"><span><span class="block text-sm text-neutral-200 font-medium">' + esc(label) + '</span><span class="block text-xs text-neutral-500 mt-0.5">' + esc(help) + '</span></span></label>';
      if (type === 'text') return '<label class="rounded-lg border border-neutral-700 bg-neutral-950/60 p-3 md:col-span-2 xl:col-span-3"><span class="block text-sm text-neutral-200 font-medium">' + esc(label) + '</span><span class="block text-xs text-neutral-500 mt-0.5 mb-2">' + esc(help) + '</span><input type="text" maxlength="240" data-bb-config="' + esc(key) + '" value="' + esc(value || '') + '" class="w-full bg-neutral-900 border border-neutral-700 rounded-lg px-3 py-2 text-white text-sm"></label>';
      return '<label class="rounded-lg border border-neutral-700 bg-neutral-950/60 p-3"><span class="block text-sm text-neutral-200 font-medium">' + esc(label) + '</span><span class="block text-xs text-neutral-500 mt-0.5 mb-2">' + esc(help) + '</span><input type="number" data-bb-config="' + esc(key) + '" value="' + esc(value) + '" min="' + min + '" max="' + max + '" step="' + step + '" class="w-full bg-neutral-900 border border-neutral-700 rounded-lg px-3 py-2 text-white text-sm"></label>';
    }).join('');
  }

  function captureConfig(slug) {
    const s = state(slug);
    byId(slug, 'settings-grid')?.querySelectorAll('[data-bb-config]').forEach(input => {
      s.config[input.dataset.bbConfig] = input.type === 'checkbox' ? input.checked : (input.type === 'number' ? Number(input.value) : input.value);
    });
  }

  async function deploy(slug) {
    const s = state(slug);
    try {
      capture(slug, true); syncRewardInputs(slug); syncMechanicInputs(slug, true);
      if (!window.confirm('Deploy all ' + s.encounters.length + ' BloodyBoss encounter definitions? A backup will be kept and the server will not restart yet.')) return;
      message(slug, 'Validating, backing up, and deploying Bosses.json...', false);
      const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST', body:JSON.stringify({bot:window._instanceName(slug),action:'save_encounters',encounters:s.encounters,revision:s.revision})});
      s.encounters = data.encounters || s.encounters; s.revision = data.revision || s.revision;
      s.deployedEncounters = clone(s.encounters);
      renderList(slug);
      if (s.encounters.length) edit(slug, Math.min(s.selected, s.encounters.length - 1)); else showEmpty(slug);
      setDirty(slug, false);
      if (typeof window._setModsRestartRequired === 'function') window._setModsRestartRequired(slug, Boolean(data.restart_required));
      if (data.live_reload_error) {
        message(slug, 'The server file was deployed, but BloodyBoss could not reload it live: ' + data.live_reload_error, true);
        if (typeof window.logAction === 'function') window.logAction(slug, 'BloodyBoss encounters saved, but live reload failed: ' + data.live_reload_error, true);
      } else {
        message(slug, data.message || 'Encounters deployed successfully.', false);
        if (typeof window.logAction === 'function') window.logAction(slug, data.message || 'BloodyBoss encounters saved and deployed.', false);
      }
    } catch (error) {
      message(slug, error.message, true);
      if (typeof window.logAction === 'function') window.logAction(slug, 'BloodyBoss deploy failed: ' + error.message, true);
    }
  }

  async function saveConfig(slug) {
    const s = state(slug); captureConfig(slug);
    if (!window.confirm('Deploy the global BloodyBoss settings? The server will not restart automatically.')) return;
    try {
      message(slug, 'Backing up and deploying BloodyBoss.cfg...', false);
      const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST',body:JSON.stringify({bot:window._instanceName(slug),action:'save_config',config:s.config,config_revision:s.configRevision})});
      s.config = data.config || s.config; s.configRevision = data.config_revision || s.configRevision;
      if (typeof window._setModsRestartRequired === 'function') window._setModsRestartRequired(slug, Boolean(data.restart_required));
      message(slug, data.message || 'BloodyBoss settings deployed successfully.', false);
    } catch (error) { message(slug, error.message, true); }
  }

  function setLiveState(slug, ready, text, error) {
    const s = state(slug); s.liveReady = Boolean(ready);
    document.querySelectorAll('[data-bb-live][data-bb-slug="' + CSS.escape(slug) + '"]').forEach(button => {
      button.disabled = !s.liveReady || (button.dataset.bbRequires && !versionAtLeast(s.bridgeVersion, button.dataset.bbRequires));
    });
    const nearStatus = byId(slug, 'near-status');
    if (nearStatus) nearStatus.textContent = s.liveReady && !versionAtLeast(s.bridgeVersion, '0.2.6') ? 'Requires ql 0.2.6 and one chosen restart.' : '';
    const scheduleStatus = byId(slug, 'schedule-status');
    if (scheduleStatus && s.liveReady && !versionAtLeast(s.bridgeVersion, '0.3.0')) scheduleStatus.textContent = 'Requires ql 0.3.0 and one chosen restart.';
    renderLocations(slug);
    const status = byId(slug, 'live-status');
    if (!status) return;
    status.className = 'text-xs mt-2 ' + (error ? 'text-red-300' : (ready ? 'text-green-300' : 'text-amber-300'));
    status.innerHTML = '<i class="fas ' + (ready ? 'fa-circle-check' : (error ? 'fa-circle-exclamation' : 'fa-circle-notch fa-spin')) + ' mr-1"></i>' + esc(text);
  }

  function setVampState(slug, available, version, message) {
    const badge = byId(slug, 'vamp-status');
    if (!badge) return;
    if (available === true) {
      badge.className = 'inline-flex items-center gap-1.5 rounded-full border border-green-500/30 bg-green-500/10 px-2.5 py-1 text-[11px] text-green-300';
      badge.innerHTML = '<i class="fas fa-circle-check"></i>Loaded' + (version ? ' · v' + esc(version) : '');
      return;
    }
    if (available === false) {
      badge.className = 'inline-flex items-center gap-1.5 rounded-full border border-red-500/30 bg-red-500/10 px-2.5 py-1 text-[11px] text-red-300';
      badge.innerHTML = '<i class="fas fa-circle-exclamation"></i>Not loaded';
      return;
    }
    badge.className = 'inline-flex items-center gap-1.5 rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-[11px] text-amber-300';
    badge.innerHTML = '<i class="fas fa-circle-question"></i>' + esc(message || 'Runtime unknown');
  }

  async function probeLive(slug, attempts) {
    const s = state(slug);
    const maxAttempts = Math.max(1, Number(attempts || 1));
    if (!s.rconConfigured) {
      setLiveState(slug, false, 'RCON credentials are not configured for Quest Control.', true);
      setVampState(slug, null, null, 'Runtime check unavailable');
      return false;
    }
    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      setLiveState(slug, false, attempt === 1 ? 'Checking the ql bridge…' : 'Server is starting; waiting for ql… (' + attempt + '/' + maxAttempts + ')', false);
      try {
        const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST', body:JSON.stringify({bot:window._instanceName(slug),action:'live',operation:'probe'})});
        const bridge = data.result?.data;
        s.bridgeVersion = String(bridge?.version || '');
        if (typeof bridge?.vampAvailable === 'boolean') {
          setVampState(slug, bridge.vampAvailable, bridge.vampVersion || '', '');
        } else {
          setVampState(slug, null, null, 'Restart to update ql');
        }
        if (!bridge?.bloodyBossAvailable) throw new Error('ql is loaded, but BloodyBoss is unavailable on the server.');
        if (s.reconnectTimer) { window.clearTimeout(s.reconnectTimer); s.reconnectTimer = null; }
        s.reconnectAttempts = 0;
        setLiveState(slug, true, 'Live controls connected.', false);
        if (versionAtLeast(s.bridgeVersion, '0.3.0')) await refreshNearSchedule(slug);
        return true;
      } catch (error) {
        if (attempt < maxAttempts) {
          await new Promise(resolve => window.setTimeout(resolve, 3000));
          continue;
        }
        setLiveState(slug, false, error.message, true);
        setVampState(slug, null, null, 'Runtime check unavailable');
        queueLiveReconnect(slug);
      }
    }
    return false;
  }

  function queueLiveReconnect(slug) {
    const s = state(slug);
    if (!s.loaded || !s.rconConfigured || s.reconnectTimer || s.reconnectAttempts >= 18) return;
    s.reconnectAttempts += 1;
    s.reconnectTimer = window.setTimeout(async () => {
      s.reconnectTimer = null;
      await probeLive(slug, 1);
    }, 10000);
  }

  async function afterServerRestart(slug) {
    const s = state(slug);
    s.reconnectAttempts = 0;
    if (s.reconnectTimer) { window.clearTimeout(s.reconnectTimer); s.reconnectTimer = null; }
    const connected = await probeLive(slug, 40);
    if (connected) message(slug, 'Server restart complete. Live controls reconnected.', false);
    return connected;
  }

  function applyRuntimeSnapshot(slug, snapshot) {
    if (!snapshot || !snapshot.name) return false;
    const s = state(slug);
    const deployedIndex = s.deployedEncounters.findIndex(item => String(item.name).toLowerCase() === String(snapshot.name).toLowerCase());
    const deployedRecord = deployedIndex >= 0 ? s.deployedEncounters[deployedIndex] : null;
    const index = s.encounters.findIndex(item =>
      (deployedRecord && deployedRecord.nameHash && item.nameHash === deployedRecord.nameHash) ||
      String(item.name).toLowerCase() === String(snapshot.name).toLowerCase()
    );
    [deployedRecord, index >= 0 ? s.encounters[index] : null].filter(Boolean).forEach(record => {
      record.bossSpawn = Boolean(snapshot.active);
      record.IsPaused = Boolean(snapshot.paused);
      record.ConsecutiveSpawns = Number(snapshot.consecutiveSpawns || 0);
      record.CurrentDifficultyMultiplier = Number(snapshot.difficultyMultiplier || 1);
    });
    renderList(slug);
    return Boolean(snapshot.active);
  }

  async function refreshRuntime(slug, name, waitForActive) {
    if (!name) return null;
    const attempts = waitForActive ? 8 : 1;
    let snapshot = null;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      if (attempt) await new Promise(resolve => window.setTimeout(resolve, 750));
      try {
        const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST',body:JSON.stringify({bot:window._instanceName(slug),action:'live',operation:'status',name:name})});
        snapshot = data.result?.data || null;
        const active = applyRuntimeSnapshot(slug, snapshot);
        if (!waitForActive || active) break;
      } catch (_error) {
        break;
      }
    }
    return snapshot;
  }

  function renderNearSchedule(slug) {
    const schedule = state(slug).nearSchedule;
    const status = byId(slug, 'schedule-status');
    if (!status || !schedule) return;
    const mode = byId(slug, 'schedule-mode');
    const interval = byId(slug, 'schedule-interval');
    if (mode) mode.value = schedule.mode === 'random' ? 'random' : 'selected';
    if (interval) interval.value = Number(schedule.intervalMinutes || 60);
    if (!schedule.enabled) {
      status.className = 'mt-2 text-[11px] text-neutral-500';
      status.textContent = 'Schedule is disabled.';
      return;
    }
    const encounter = schedule.mode === 'random' ? 'a random encounter' : ('"' + String(schedule.bossName || '') + '"');
    let due = 'after the next interval';
    if (schedule.nextRunUtc) {
      const parsed = new Date(schedule.nextRunUtc);
      if (!Number.isNaN(parsed.getTime())) due = parsed.toLocaleString();
    }
    status.className = 'mt-2 text-[11px] text-green-300';
    status.textContent = 'Enabled: ' + encounter + ' every ' + Number(schedule.intervalMinutes || 0) + ' minutes. Next attempt: ' + due + '.';
  }

  async function refreshNearSchedule(slug) {
    try {
      const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST',body:JSON.stringify({bot:window._instanceName(slug),action:'live',operation:'schedule-status'})});
      state(slug).nearSchedule = data.result?.data || null;
      renderNearSchedule(slug);
      return state(slug).nearSchedule;
    } catch (error) {
      const status = byId(slug, 'schedule-status');
      if (status) { status.className = 'mt-2 text-[11px] text-red-300'; status.textContent = error.message; }
      return null;
    }
  }

  function deployedSelection(slug) {
    const s = state(slug), boss = current(slug);
    if (!boss) return null;
    return s.deployedEncounters.find(item =>
      (boss.nameHash && item.nameHash === boss.nameHash) ||
      String(item.name || '').toLowerCase() === String(boss.name || '').toLowerCase()
    ) || null;
  }

  async function saveNearSchedule(slug) {
    const s = state(slug);
    if (!s.liveReady || !versionAtLeast(s.bridgeVersion, '0.3.0')) return;
    const mode = byId(slug, 'schedule-mode')?.value === 'random' ? 'random' : 'selected';
    const selected = deployedSelection(slug);
    if (mode === 'selected' && !selected) {
      message(slug, 'Select and deploy an encounter before scheduling it.', true);
      return;
    }
    const interval = Number(byId(slug, 'schedule-interval')?.value);
    const minimum = Number(byId(slug, 'near-min')?.value);
    const maximum = Number(byId(slug, 'near-max')?.value);
    const target = mode === 'random' ? 'random encounters' : '"' + String(selected.name || '') + '"';
    if (!window.confirm('Schedule ' + target + ' near a random online player every ' + interval + ' minutes?')) return;
    try {
      const payload = {bot:window._instanceName(slug),action:'live',operation:'schedule-' + mode,name:mode === 'selected' ? selected.name : '',interval_minutes:interval,minimum_distance:minimum,maximum_distance:maximum};
      const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST',body:JSON.stringify(payload)});
      s.nearSchedule = data.result?.data || null;
      renderNearSchedule(slug);
      message(slug, data.result?.message || 'Near-player schedule enabled.', false);
    } catch (error) { message(slug, error.message, true); }
  }

  async function disableNearSchedule(slug) {
    const s = state(slug);
    if (!s.liveReady || !versionAtLeast(s.bridgeVersion, '0.3.0')) return;
    if (!window.confirm('Disable the recurring near-player schedule? Active encounters will not be despawned.')) return;
    try {
      const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST',body:JSON.stringify({bot:window._instanceName(slug),action:'live',operation:'schedule-disable'})});
      s.nearSchedule = data.result?.data || null;
      renderNearSchedule(slug);
      message(slug, data.result?.message || 'Near-player schedule disabled.', false);
    } catch (error) { message(slug, error.message, true); }
  }

  async function runLive(slug, operation) {
    const s = state(slug), boss = current(slug);
    if (!s.liveReady) return;
    if (operation !== 'random' && !boss) { message(slug, 'Select an encounter first.', true); return; }
    const labels = {spawn:'spawn', 'near-player':'spawn near a random online player', random:'spawn a random encounter',despawn:'despawn',pause:'pause',resume:'resume'};
    let deployedBoss = boss;
    if (operation !== 'random' && s.dirty) {
      deployedBoss = s.deployedEncounters.find(item =>
        (boss.nameHash && item.nameHash === boss.nameHash) ||
        String(item.name || '').toLowerCase() === String(boss.name || '').toLowerCase()
      );
      if (!deployedBoss) {
        message(slug, 'This encounter has not been deployed yet. Deploy it before using live controls.', true);
        return;
      }
      if (!window.confirm('This draft has unsaved changes. Run the live action against the last deployed version of "' + String(deployedBoss.name || '') + '"?')) return;
    }
    const target = operation === 'random' ? '' : String(deployedBoss.name || '');
    if (!window.confirm('Run live action: ' + labels[operation] + (target ? ' "' + target + '"' : '') + '?')) return;
    try {
      setLiveState(slug, false, 'Running live encounter action…', false);
      const payload = {bot:window._instanceName(slug),action:'live',operation:operation,name:target};
      if (operation === 'near-player') {
        payload.minimum_distance = Number(byId(slug, 'near-min')?.value);
        payload.maximum_distance = Number(byId(slug, 'near-max')?.value);
      }
      const data = await api('/api/admin/quest-control/bloodyboss/action/', {method:'POST',body:JSON.stringify(payload)});
      const result = data.result || {};
      const snapshot = result.data;
      applyRuntimeSnapshot(slug, snapshot);
      const runtimeName = String(snapshot?.name || target || '');
      if (operation === 'spawn' || operation === 'near-player' || operation === 'random') await refreshRuntime(slug, runtimeName, true);
      const successMessage = result.message || 'Live encounter action completed.';
      message(slug, successMessage, false);
      if (typeof window.logAction === 'function') window.logAction(slug, 'BloodyBoss ' + labels[operation] + (runtimeName ? ' "' + runtimeName + '"' : '') + ': ' + successMessage, false);
      setLiveState(slug, true, 'Live controls connected.', false);
    } catch (error) {
      if (/already active/i.test(String(error.message || ''))) {
        await refreshRuntime(slug, target, false);
        const activeMessage = '"' + target + '" is already active; no duplicate spawn was created.';
        message(slug, activeMessage, false);
        if (typeof window.logAction === 'function') window.logAction(slug, 'BloodyBoss: ' + activeMessage, false);
        setLiveState(slug, true, 'Live controls connected.', false);
        return;
      }
      message(slug, error.message, true);
      if (typeof window.logAction === 'function') window.logAction(slug, 'BloodyBoss ' + labels[operation] + ' failed: ' + error.message, true);
      setLiveState(slug, true, 'Live controls connected; the last action failed.', true);
    }
  }

  function bind() {
    document.addEventListener('click', event => {
      const action = event.target.closest('[data-bb-action]');
      if (action) {
        const slug = action.dataset.bbSlug, name = action.dataset.bbAction;
        if (name === 'reload') load(slug, true);
        else if (name === 'new') addNew(slug);
        else if (name === 'deploy') deploy(slug);
        else if (name === 'clone') cloneBoss(slug);
        else if (name === 'delete') deleteBoss(slug);
        else if (name === 'add-reward') addReward(slug);
        else if (name === 'add-mechanic') addMechanic(slug);
        else if (name === 'save-config') saveConfig(slug);
        else if (name === 'scan-locations') scanLocations(slug);
        else if (name === 'schedule-save') saveNearSchedule(slug);
        else if (name === 'schedule-disable') disableNearSchedule(slug);
        else if (name.startsWith('live-')) runLive(slug, name.slice(5));
        else if (name === 'toggle-settings') byId(slug, 'settings')?.classList.toggle('hidden');
        else if (name === 'restart') {
          if (typeof window.restartModsServer === 'function') window.restartModsServer(slug, event);
          else if (typeof window.serverAction === 'function') window.serverAction(slug, 'restart', event);
          // AMP acknowledges a restart before ScarletRCON and ql are ready.
          // Begin reconnect polling from this static module so recovery also
          // works when the surrounding Django template is still cached.
          window.setTimeout(() => afterServerRestart(slug), 1500);
        }
      }
      const select = event.target.closest('[data-bb-select]'); if (select) edit(select.dataset.bbSlug, Number(select.dataset.bbSelect));
      const vblood = event.target.closest('[data-bb-vblood]'); if (vblood) selectVBlood(vblood.dataset.bbSlug, Number(vblood.dataset.bbVblood));
      const locationButton = event.target.closest('[data-bb-use-location]');
      if (locationButton) useLocation(locationButton.dataset.bbSlug, locationButton.dataset.bbUseLocation);
      const removeReward = event.target.closest('[data-bb-remove-reward]');
      if (removeReward) { const slug=removeReward.dataset.bbSlug,boss=current(slug); syncRewardInputs(slug); boss.items.splice(Number(removeReward.dataset.bbRemoveReward),1); setDirty(slug,true); renderRewards(slug); }
      const removeMechanic = event.target.closest('[data-bb-remove-mechanic]');
      if (removeMechanic) { const slug=removeMechanic.dataset.bbSlug,boss=current(slug); syncMechanicInputs(slug,false); boss.Mechanics.splice(Number(removeMechanic.dataset.bbRemoveMechanic),1); setDirty(slug,true); renderMechanics(slug); }
      if (!event.target.closest('[id$="-bb-vblood-search"], [id$="-bb-vblood-results"]')) document.querySelectorAll('[id$="-bb-vblood-results"]').forEach(node => node.classList.add('hidden'));
    });
    document.addEventListener('input', event => {
      const search = event.target.closest('[id$="-bb-list-search"]'); if (search) renderList(search.id.slice(0, -'-bb-list-search'.length));
      const vblood = event.target.closest('[id$="-bb-vblood-search"]'); if (vblood) renderVBloodResults(vblood.id.slice(0, -'-bb-vblood-search'.length));
      const form = event.target.closest('[id$="-bb-form"]'); if (form) { const slug=form.id.slice(0,-'-bb-form'.length); setDirty(slug,true); if (event.target.closest('[data-bb-mechanic]')) { syncMechanicInputs(slug, false); renderPhasePreview(slug); } }
      const settings = event.target.closest('[data-bb-config]'); if (settings) { const slug=settings.closest('[id$="-bb-settings-grid"]').id.slice(0,-'-bb-settings-grid'.length); captureConfig(slug); }
    });
    document.addEventListener('change', event => {
      const filter = event.target.closest('[id$="-bb-location-region"], [id$="-bb-location-grade"]');
      if (filter) {
        const suffix = filter.id.endsWith('-bb-location-region') ? '-bb-location-region' : '-bb-location-grade';
        renderLocations(filter.id.slice(0, -suffix.length));
      }
      const mechanic = event.target.closest('[data-bb-mechanic]');
      if (mechanic) { const form=mechanic.closest('[id$="-bb-form"]'); const slug=form.id.slice(0,-'-bb-form'.length); syncMechanicInputs(slug, false); renderPhasePreview(slug); }
    });
    document.querySelectorAll('[id$="-bb-form"]').forEach(form => form.addEventListener('submit', event => { event.preventDefault(); applyDraft(form.id.slice(0, -'-bb-form'.length)); }));
    window.addEventListener('beforeunload', event => { if (Object.values(states).some(item => item.dirty)) { event.preventDefault(); event.returnValue = ''; } });
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState !== 'visible') return;
      Object.keys(states).forEach(slug => {
        const s = state(slug);
        if (s.loaded && s.rconConfigured) probeLive(slug, 1);
      });
    });
  }

  window.QuestControlBloodyBoss = {load, probeLive, afterServerRestart};
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind); else bind();
})();
