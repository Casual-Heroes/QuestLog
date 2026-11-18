(function () {
  'use strict';

  // The fixed server runner reuses these exact math functions. It never
  // supplies script text, a browser document, a URL, or an executable module.
  var serverRuntime = typeof module === 'object' && !!module.exports && typeof window === 'undefined';
  var runtimeOptions = {};
  var root = serverRuntime ? {dataset:{}} : document.getElementById('r2-matchup-workspace');
  var bossNode = serverRuntime ? {textContent:'{}'} : document.getElementById('r2-matchup-boss-data');
  if (!root || !bossNode) return;

  var boss = JSON.parse(bossNode.textContent || '{}');
  var BUILD_ID = '16320528';
  var DATA = {weapons:[], mods:[], mutators:[], armor:[], amulets:[], rings:[], relics:[], fragments:[], traits:[], archetypes:[], prisms:null, systems:null};
  var state = null;
  var buildName = 'Manual Mode (No Build)';
  var manualWeaponSourceId = '';
  var activeCategory = 'weapons';
  var previewReplacement = null;
  var categories = [
    ['weapons', 'Weapons'], ['mods', 'Mods'], ['mutators', 'Mutators'],
    ['amulets', 'Amulets'], ['rings', 'Rings'], ['relics', 'Relics']
  ];
  var focusTerms = {
    overall: ['damage','critical','weakspot'],
    corrosive: ['acid','corrod','corros'],
    fire: ['fire','burn'],
    shock: ['shock','overload'],
    bleed: ['bleed'],
    status: ['status','acid','corrod','corros','fire','burn','shock','overload','bleed'],
    mod: ['moddamage','mod damage','mod power'],
    ranged: ['rangeddamage','ranged damage','firearm'],
    melee: ['meleedamage','melee damage'],
    weakspot: ['weakspot','weak spot'],
    critical: ['crit','critical']
  };

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (char) {
      return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char];
    });
  }
  function clean(value) { return String(value || '').replace(/[^a-z0-9]/gi, '').toLowerCase(); }
  function number(value) { value = Number(value); return Number.isFinite(value) ? value : 0; }
  function format(value, places) {
    value = Number(value);
    if (!Number.isFinite(value)) return ' - ';
    if (Number.isInteger(value)) return String(value);
    return value.toFixed(places == null ? 2 : places).replace(/\.?0+$/, '');
  }
  function api(url) {
    return fetch(url, {headers:{Accept:'application/json'}}).then(function (response) {
      if (!response.ok) throw new Error('Request failed');
      return response.json();
    });
  }
  function bySource(rows, sourceId) {
    return (rows || []).find(function (row) { return row.source_id === sourceId; }) || null;
  }
  function traitPointCap() {
    return number((((DATA.systems || {}).traits || {}).spendable_point_cap)) || 85;
  }
  function normalizeBuildTraits() {
    if (!state || !state.traits) return;
    var remaining = traitPointCap();
    Object.keys(state.traits).forEach(function (id) {
      var value = Math.max(0, number(state.traits[id]));
      state.traits[id] = Math.min(value, remaining);
      remaining -= state.traits[id];
    });
  }
  function itemText(item) {
    return ([item.name, item.description, item.damage_type].concat((item.stats || []).map(function (stat) {
      return stat.key + ' ' + stat.label;
    }))).join(' ').toLowerCase();
  }
  function selectedArchetypes() {
    if (!state) return [];
    return ['primary','secondary'].map(function (slot) {
      return {slot:slot, item:bySource(DATA.archetypes, (state.archetypes || {})[slot])};
    }).filter(function (row) { return row.item; });
  }
  function primeTimeActive() {
    return !!(state && state.prism && state.prism.legendary === 'PrimeTime');
  }
  function perkActiveInSlot(perk, slot, level) {
    if (!perk || number(perk.unlock_level) > level) return false;
    return perk.perk_type !== 'prime' || slot === 'primary' || primeTimeActive();
  }
  function standardPrismValue(fragment, level) {
    var endpoint = Number((fragment || {}).effect_value);
    if (!Number.isFinite(endpoint)) return null;
    var rank = Math.max(1, Math.min(10, number(level) || 1));
    var rawMinimum = (fragment || {}).min_value;
    var minimum = Number(rawMinimum);
    if (rawMinimum !== null && rawMinimum !== '' && Number.isFinite(minimum)) return minimum + (endpoint - minimum) * ((rank - 1) / 9);
    return endpoint * rank / 10;
  }
  function fragmentValueText(fragment, value) {
    var key=String((fragment||{}).stat_key||'');
    if (key==='ImpactScalar') return format(value,2)+'×';
    if (key==='HealthRegen') return format(value,2)+' / sec';
    if (key==='WeaponEffectiveRangeBonus') return format(value/100,2)+' m';
    if (/^(HealthMax|Armor|StaminaMax|BleedResistance|FireResistance|ShockResistance|AcidResistance|BlightResistance)$/.test(key)) return format(value,2);
    return format(value,2)+'%';
  }
  function fusionPrismValueText(key, value) {
    var label=key.replace(/_/g,' ');
    if (key==='health_regen') return label+' '+format(value,2)+' / sec';
    if (key==='ideal_range') return label+' '+format(value/100,2)+' m';
    if (/^(health_base|stamina_base|armor_flat|stamina_flat)$/.test(key)) return label+' '+format(value,2);
    return label+' '+format(value,2)+'%';
  }
  function prismSegmentText(segment, level) {
    if (!segment || !DATA.prisms) return '';
    var recipe=(DATA.prisms.fusions||[]).find(function(row){return row.id===segment.id || row.id===segment.display_name;});
    if (recipe) return Object.keys(recipe.level_values||{}).filter(function(key){return key.slice(-4)!=='_inc';}).map(function(key){
      var value=number(recipe.level_values[key])+number(recipe.level_values[key+'_inc'])*Math.max(0,level-1);
      return fusionPrismValueText(key,value);
    }).join(' · ');
    var fragment=(DATA.fragments||[]).find(function(row){return row.package===((segment.class_object||{}).object_path) || row.name===segment.display_name;});
    var value=standardPrismValue(fragment,level);
    if (!fragment || value===null) return segment.description||'';
    return fragment.name+' '+fragmentValueText(fragment,value);
  }
  function archetypeSynergy(focus) {
    if (focus === 'overall') return [];
    var terms = focusTerms[focus] || [];
    return selectedArchetypes().filter(function (row) {
      var level = number((state.archetype_levels || {})[row.slot]);
      var selectedSkillId = (state.skills || {})[row.slot];
      var pieces = [row.item.description || ''];
      (row.item.perks || []).filter(function (perk) { return perkActiveInSlot(perk, row.slot, level); }).forEach(function (perk) { pieces.push(itemText(perk)); });
      (row.item.skills || []).filter(function (skill) { return skill.source_id === selectedSkillId; }).forEach(function (skill) { pieces.push(itemText(skill)); });
      var text = pieces.join(' ').toLowerCase();
      return terms.some(function (term) { return text.indexOf(term) >= 0; });
    }).map(function (row) { return row.item.name; });
  }
  function selectedFocus() { return serverRuntime ? runtimeOptions.focus || 'overall' : document.getElementById('r2m-focus').value || 'overall'; }
  function selectedSlot() { return serverRuntime ? runtimeOptions.slot || 'main' : document.getElementById('r2m-slot').value || 'main'; }
  function selectedMetric() { return serverRuntime ? runtimeOptions.metric || 'hit' : document.getElementById('r2m-metric').value || 'hit'; }
  function includeTriggered() { return serverRuntime ? runtimeOptions.scenario === 'triggered' : document.getElementById('r2m-scenario').value === 'triggered'; }
  function slotWeaponType() { return {main:'long gun', secondary:'hand gun', melee:'melee'}[selectedSlot()]; }
  function targetStatusModel(weapon, replacement) {
    if (!state || !includeTriggered()) return {count:0, corroded:false, inferred:'No triggered status effects'};
    var override = serverRuntime ? {value:runtimeOptions.status_count == null ? 'auto' : String(runtimeOptions.status_count)} : document.getElementById('r2m-status-count');
    var explicit = override && override.value !== 'auto' ? number(override.value) : null;
    var count = 0;
    var corroded = false;
    var reasons = [];
    var selectedSkills = selectedArchetypes().map(function (selected) {
      return (selected.item.skills || []).find(function (skill) { return skill.source_id === (state.skills || {})[selected.slot]; });
    }).filter(Boolean);
    if (selectedSkills.some(function (skill) { return /miasma/.test(clean(skill.internal_name + skill.name)); })) {
      count = 5; corroded = true; reasons.push('Miasma: 5');
    } else {
      var lane = activePrimaryLane(weapon, replacement);
      if (lane === 'fire' || lane === 'shock' || lane === 'acid') { count += 1; reasons.push(lane + ' weapon/mod status'); }
      var selected = (state.weapons || {})[selectedSlot()] || {};
      var mutator = replacement && replacement.category === 'mutators' ? replacement.item : bySource(DATA.mutators, selected.mutator);
      if (mutator && /fetidwounds/.test(clean(mutator.internal_name))) { count += 1; corroded = true; reasons.push('Fetid Wounds'); }
    }
    if (explicit !== null) count = Math.max(0, Math.min(5, explicit));
    if (!count) corroded = false;
    return {count:count, corroded:corroded, inferred:explicit === null ? (reasons.join(' + ') || 'No supported status source') : 'Manual status count'};
  }

  function encounterScaling() {
    var context = state ? (state.context || {}) : {};
    var query = new URLSearchParams(serverRuntime ? runtimeOptions : window.location.search);
    var difficultyOverride = query.get('difficulty');
    var difficultyId = difficultyOverride || context.difficulty || 'survivor';
    var difficulty = (((DATA.systems || {}).difficulty || {}).difficulties || []).find(function (row) { return row.id === difficultyId; }) || {};
    if (!difficulty.id) {
      difficultyId = context.difficulty || 'survivor';
      difficulty = (((DATA.systems || {}).difficulty || {}).difficulties || []).find(function (row) { return row.id === difficultyId; }) || {};
    }
    var multipliers = difficulty.multipliers || {};
    var kind = String(boss.boss_type || boss.type || '').toLowerCase();
    var prefix = root.dataset.encounterType === 'aberrations' || kind.indexOf('aberration') >= 0 ? 'aberration' : kind.indexOf('mini') >= 0 ? 'mini_boss' : 'world_boss';
    var coefficients = (((DATA.systems || {}).world_and_party || {}).shared_character_coefficients || {});
    function boundedQueryNumber(name, fallback, minimum, maximum) {
      var raw = query.get(name);
      var value = raw !== null && raw !== '' ? Number(raw) : Number(fallback);
      if (!Number.isFinite(value)) value = Number(fallback);
      return Math.min(maximum, Math.max(minimum, value));
    }
    var worldLevel = boundedQueryNumber('world_level', context.world_level || 1, 1, 100);
    var powerLevel = boundedQueryNumber('power_level', context.power_level || 0, 0, 20);
    var steps = worldLevel - 1;
    function worldFactor(type) {
      var base = number(coefficients[type + '_scalar_per_level']);
      var increase = number(coefficients[type + '_scalar_per_level_inc']);
      var exponent = number(coefficients[type + '_scalar_per_level_exp']) || 1;
      return 1 + base * steps + increase * Math.pow(steps, exponent);
    }
    var players = boundedQueryNumber('players', context.players || 1, 1, 3);
    var healthScale = number(multipliers[prefix + '_health_scalar']) || 1;
    var damageScale = number(multipliers[prefix + '_damage_scalar']) || 1;
    healthScale *= worldFactor('health') * (1 + number(coefficients.health_scalar_per_player) * (players - 1));
    damageScale *= worldFactor('damage') * (1 + number(coefficients.damage_scalar_per_player) * (players - 1));
    var baseHealth = number((boss.base_defenses || {}).HealthMax);
    return {
      difficultyName:difficulty.name || difficultyId.replace(/^./, function (c) { return c.toUpperCase(); }),
      difficultyId:difficultyId, worldLevel:worldLevel, powerLevel:powerLevel, players:players,
      healthScale:healthScale, damageScale:damageScale,
      scaledHealth:baseHealth ? baseHealth * healthScale : 0
    };
  }

  function bossResistance(lane) {
    var defenses = boss.base_defenses || {};
    var all = number(defenses.AllResistance);
    var keys = {
      physical:'PhysicalResistance', fire:'FireResistance', shock:'ShockResistance',
      acid:'AcidResistance', corrosive:'AcidResistance', bleed:'BleedResistance'
    };
    return all + number(defenses[keys[lane] || 'PhysicalResistance']);
  }
  function damageLane(item) {
    var published = String(item.damage_lane || '').toLowerCase();
    if (/^(physical|fire|shock|acid)$/.test(published)) return published;
    var explicit = String(item.damage_type || '').toLowerCase().replace(/friendly[\s_-]*fire(?:[\s_-]*enabled)?/g, ' ');
    if (/(^|[^a-z0-9])(acid|corroded|corrosive)($|[^a-z0-9])/.test(explicit)) return 'acid';
    if (/(^|[^a-z0-9])(shock|overload)($|[^a-z0-9])/.test(explicit)) return 'shock';
    if (/(^|[^a-z0-9])(fire|burn)($|[^a-z0-9])/.test(explicit)) return 'fire';
    // A resolved weapon without an elemental damage class has a physical
    // direct hit. Its fixed mod is assessed separately from that bullet.
    if (item.upgrade_model) return 'physical';
    var text = itemText(item).replace(/friendly[\s_-]*fire(?:[\s_-]*enabled)?/g, ' ');
    if (/acid|corrod|corros/.test(text)) return 'acid';
    if (/fire|burn/.test(text)) return 'fire';
    if (/shock|overload/.test(text)) return 'shock';
    if (/bleed/.test(text)) return 'bleed';
    return 'physical';
  }
  function activePrimaryLane(item, replacement) {
    var lane = damageLane(item);
    if (!state || !includeTriggered() || selectedSlot() === 'melee' || item.fixed_mod_source_id) return lane;
    var selected = (state.weapons || {})[selectedSlot()] || {};
    var mod = replacement && replacement.category === 'mods' ? replacement.item : bySource(DATA.mods, selected.mod);
    var internal = clean((mod || {}).internal_name);
    if (internal === 'modoverflow') return 'shock';
    if (/hotshot/.test(internal)) return 'fire';
    if (/corrosiverounds|abrasiverounds/.test(internal)) return 'acid';
    return lane;
  }
  function activeAmmoInfusion(item, replacement) {
    if (!state || !includeTriggered() || selectedSlot() === 'melee' || item.fixed_mod_source_id) return null;
    var selected = (state.weapons || {})[selectedSlot()] || {};
    var mod = replacement && replacement.category === 'mods' ? replacement.item : bySource(DATA.mods, selected.mod);
    var internal = clean((mod || {}).internal_name);
    return /^(modoverflow|modhotshot|modcorrosiverounds|modabrasiverounds)$/.test(internal) ? mod : null;
  }
  function laneAssessment(lane) {
    var resistance = bossResistance(lane);
    var name = lane === 'acid' ? 'Acid/Corrosive' : lane.replace(/^./, function (letter) { return letter.toUpperCase(); });
    if (resistance < 0) return {label:'Boss is vulnerable to ' + name + ' (' + format(resistance, 1) + '% resistance)', className:'text-emerald-300'};
    if (resistance > 0) return {label:'Boss resists ' + name + ' (+' + format(resistance, 1) + '% resistance)', className:'text-amber-300'};
    return {label:'Boss has neutral ' + name + ' resistance', className:'text-cyan-200'};
  }
  function isConditional(item, category) {
    if (item && item.internal_name === 'Perk_Wrath') return true;
    if (category === 'mods' || category === 'relics' || category === 'skill') return true;
    var text = itemText(item);
    if ((item.stats || []).some(function (stat) { return clean(stat.key) === 'duration' && number(stat.value) > 0; })) return true;
    return /after |when |while |for every|on (hit|kill|dodge|reload|relic)|below |above |within /.test(text);
  }
  function relevantStat(stat, focus) {
    var key = clean(stat.key + stat.label);
    var general = /damage|critical|critchance|weakspot/.test(key) && !/resistance|taken|received/.test(key);
    if (focus === 'overall') return general;
    return (focusTerms[focus] || []).some(function (term) { return key.indexOf(clean(term)) >= 0; })
      || (/damagemod$|alldamage/.test(key) && !/resistance/.test(key));
  }
  function itemScore(item, category, focus) {
    var text = itemText(item);
    var fixedMod = category === 'weapons' && item.fixed_mod_source_id ? bySource(DATA.mods, item.fixed_mod_source_id) : null;
    if (fixedMod) text += ' ' + itemText(fixedMod);
    var terms = focusTerms[focus] || focusTerms.overall;
    var score = 0;
    var reasons = [];
    (item.stats || []).forEach(function (stat) {
      if (!relevantStat(stat, focus)) return;
      var value = Math.abs(number(stat.value));
      if (!value) return;
      var isPercent = String(stat.suffix || '').indexOf('%') >= 0 || /mod|chance|scalar/.test(clean(stat.key));
      score += Math.log1p(value) * (isPercent ? 6 : 3);
      reasons.push(stat.label + ' ' + format(stat.value) + (stat.suffix || ''));
    });
    var matches = terms.filter(function (term) { return text.indexOf(term) >= 0; });
    score += matches.length * 12;
    var synergies = matches.length ? archetypeSynergy(focus) : [];
    if (synergies.length) {
      score += synergies.length * 8;
      reasons.push('Pairs with ' + synergies.join(' + '));
    }
    if (fixedMod && matches.length) reasons.push('Built-in mod: ' + fixedMod.name);
    if (focus !== 'overall' && matches.length && !reasons.length) reasons.push('Supports ' + focus.replace('corrosive', 'Corrosive / Acid'));
    var lane = damageLane(item);
    var resistance = bossResistance(lane);
    if (category === 'weapons') {
      var projection = weaponEstimate(item);
      reasons = ['+' + projection.level + ' base hit ' + format(projection.base), laneAssessment(lane).label];
      return {score:projectionValue(projection), reasons:reasons, conditional:false, resistance:resistance, lane:lane};
    }
    score *= Math.max(0, 1 - resistance / 100);
    if (focus !== 'overall' || category === 'weapons') reasons.push(lane.charAt(0).toUpperCase() + lane.slice(1) + ' lane: ' + format(resistance) + '% boss resistance');
    var conditional = isConditional(item, category);
    // Scenario controls the projection, not whether compatible equipment can
    // be discovered and compared. Keep conditional candidates ranked by their
    // extracted effect data while clearly labelling the trigger requirement.
    if (conditional && !includeTriggered()) reasons.push('Trigger excluded from the current scenario');
    return {score:score, reasons:reasons.slice(0, 4), conditional:conditional, resistance:resistance, lane:lane};
  }
  function matchesFocus(item, category, focus) {
    if (focus === 'overall') return true;
    var text = itemText(item);
    if (category === 'weapons' && item.fixed_mod_source_id) {
      var fixedMod = bySource(DATA.mods, item.fixed_mod_source_id);
      if (fixedMod) text += ' ' + itemText(fixedMod);
    }
    return (focusTerms[focus] || []).some(function (term) { return text.indexOf(term) >= 0; });
  }

  function equipped(category) {
    if (!state) {
      if (category === 'weapons') {
        return [bySource(DATA.weapons, manualWeaponSourceId)].filter(Boolean);
      }
      return [];
    }
    if (category === 'weapons') {
      var weaponState = (state.weapons || {})[selectedSlot()] || {};
      return [bySource(DATA.weapons, weaponState.weapon)].filter(Boolean);
    }
    if (category === 'mods' || category === 'mutators') {
      var selected = (state.weapons || {})[selectedSlot()] || {};
      return [bySource(DATA[category], selected[category === 'mods' ? 'mod' : 'mutator'])].filter(Boolean);
    }
    if (category === 'rings') return (state.rings || []).map(function (id) { return bySource(DATA.rings, id); }).filter(Boolean);
    return [bySource(DATA[category], state[category.slice(0, -1)])].filter(Boolean);
  }
  function categoryRows(category) {
    var rows = (DATA[category] || []).slice();
    if (category === 'weapons') rows = rows.filter(function (item) { return item.type === slotWeaponType(); });
    if (category === 'mutators') rows = rows.filter(function (item) { return item.type === (selectedSlot() === 'melee' ? 'melee' : 'ranged'); });
    if (category === 'mods') {
      // Fixed mods remain useful matchup information, but are always shown
      // with the weapon they belong to and never as independently equippable.
      var currentWeapon = equipped('weapons')[0];
      if (currentWeapon && currentWeapon.fixed_mod_source_id) {
        rows = rows.filter(function (item) { return item.source_id === currentWeapon.fixed_mod_source_id; });
      } else if (selectedSlot() === 'melee') {
        return [];
      } else {
        rows = rows.filter(function (item) { return item.type === 'ranged' && item.is_equippable !== false && !item.is_fixed; });
      }
    }
    return rows;
  }
  function archetypeNames() {
    return selectedArchetypes().map(function (row) { return row.item.name; });
  }
  function archetypeEffectItems() {
    var rows = [];
    selectedArchetypes().forEach(function (selected) {
      var level = number((state.archetype_levels || {})[selected.slot]);
      (selected.item.perks || []).filter(function (perk) {
        return perkActiveInSlot(perk, selected.slot, level);
      }).forEach(function (perk) { rows.push({item:perk, category:'perk'}); });
      var skillId = (state.skills || {})[selected.slot];
      var skill = (selected.item.skills || []).find(function (row) { return row.source_id === skillId; });
      if (skill) rows.push({item:skill, category:'skill'});
    });
    return rows;
  }
  function damageEffectKind(key) {
    var compact = clean(key);
    if (/incoming|reduction|resistance|taken|received|friendlyfire/.test(compact)) return '';
    var meleeOnly = /melee/.test(compact);
    var rangedOnly = /ranged/.test(compact);
    if ((meleeOnly && selectedSlot() !== 'melee') || (rangedOnly && selectedSlot() === 'melee')) return '';
    if (/rateoffirescalar/.test(compact)) return 'fire_rate_multiplier';
    if (/fireratemod|firespeedmod|rangedfirerate/.test(compact)) return selectedSlot() === 'melee' ? '' : 'fire_rate';
    if (/weakspot/.test(compact) && /damage|mod/.test(compact)) return 'weakspot';
    if (/mod/.test(compact) && /crit/.test(compact) && /chance/.test(compact)) return 'mod_crit_chance';
    if (/skill/.test(compact) && /crit/.test(compact) && /chance/.test(compact)) return 'skill_crit_chance';
    if (/elemental/.test(compact) && /crit/.test(compact) && /chance/.test(compact)) return 'elemental_crit_chance';
    if (/crit/.test(compact)) return /chance/.test(compact) ? 'crit_chance' : 'crit_damage';
    if (/moddamage/.test(compact)) return 'mod_damage';
    if (/skilldamage/.test(compact)) return 'skill_damage';
    if (/explosivedamage|blastdamage/.test(compact) && /mod|bonus|buff/.test(compact)) return 'explosive_damage';
    if (/statuseffectdamage|statusdamage/.test(compact)) return 'status_damage';
    if (/elementaldamage/.test(compact)) return 'elemental_damage';
    if (/firedamage/.test(compact) && compact !== 'firedamage') return 'fire_damage';
    if (/shockdamage/.test(compact) && compact !== 'shockdamage') return 'shock_damage';
    if (/aciddamage|corrosivedamage/.test(compact) && !/^(aciddamage|corrosivedamage)$/.test(compact)) return 'acid_damage';
    if (/rangeddamage/.test(compact)) return 'ranged_damage';
    if (/meleedamage/.test(compact)) return 'melee_damage';
    if (/^(damagemod|damagebuff|damagebonus|weapondamage|weapondamagemod|alldamagemod)/.test(compact)) return 'damage';
    return '';
  }
  function buildDamageProfile(weapon, replacement) {
    var empty = {damage:0, allDamage:0, rangedDamage:0, meleeDamage:0, weakspot:0, critChance:0, elementalCritChance:0, critDamage:0, modCritChance:0, skillCritChance:0, modDamage:0, skillDamage:0, statusDamage:0, statusTargetMultiplier:1, statusExpectedMultiplier:1, explosiveDamage:0, explosiveCritChance:0, explosiveCritDamage:0, elementalDamage:0, fireDamage:0, shockDamage:0, acidDamage:0, fireRate:0, fireRateMultiplier:1, weakspotMultiplier:1, uniqueMultiplier:1};
    if (!state) return empty;
    var lane = activePrimaryLane(weapon, replacement);
    var effectItems = [];
    function add(item, category, scale, progressionLevel) {
      if (item) effectItems.push({item:item, category:category, scale:scale == null ? 1 : scale, progressionLevel:progressionLevel || 0});
    }
    var ringIds = (state.rings || []).slice();
    if (replacement && replacement.category === 'rings') ringIds[replacement.index || 0] = replacement.item.source_id;
    ringIds.forEach(function (id) { add(bySource(DATA.rings, id), 'accessory'); });
    add(replacement && replacement.category === 'amulets' ? replacement.item : bySource(DATA.amulets, state.amulet), 'accessory');
    add(replacement && replacement.category === 'relics' ? replacement.item : bySource(DATA.relics, state.relic), 'relic');
    Object.keys(state.armor || {}).forEach(function (slot) { add(bySource(DATA.armor, state.armor[slot]), 'armor'); });
    (state.fragments || []).forEach(function (id) {
      var fragment = bySource(DATA.fragments, id);
      if (!fragment) return;
      var kind = damageEffectKind(fragment.stat_key || fragment.name);
      if (kind) effectItems.push({syntheticValue:number(fragment.effect_value), syntheticKind:kind});
    });
    Object.keys(state.traits || {}).forEach(function (id) {
      var trait = bySource(DATA.traits, id);
      if (trait) add(trait, 'trait', number(state.traits[id]) / Math.max(1, number(trait.max_points) || 10));
    });
    var selectedWeapon = (state.weapons || {})[selectedSlot()] || {};
    var candidateFixedMod = weapon && weapon.fixed_mod_source_id ? bySource(DATA.mods, weapon.fixed_mod_source_id) : null;
    var selectedMod = replacement && replacement.category === 'mods' ? replacement.item : bySource(DATA.mods, selectedWeapon.mod);
    add(candidateFixedMod || (selectedMod && !selectedMod.is_fixed ? selectedMod : null), 'mods');
    add(replacement && replacement.category === 'mutators' ? replacement.item : bySource(DATA.mutators, selectedWeapon.mutator), 'mutators');
    selectedArchetypes().forEach(function (selected) {
      var level = number((state.archetype_levels || {})[selected.slot]);
      (selected.item.perks || []).filter(function (perk) {
        return perkActiveInSlot(perk, selected.slot, level);
      }).forEach(function (perk) { add(perk, 'perk', 1, level); });
      var skillId = (state.skills || {})[selected.slot];
      add((selected.item.skills || []).find(function (row) { return row.source_id === skillId; }), 'skill');
    });
    var prismState = state.prism || {};
    if (DATA.prisms) {
      (prismState.segments || []).forEach(function (id) {
        var segment = (DATA.prisms.segments || []).find(function (row) { return row.id === id; });
        var recipe = (DATA.prisms.fusions || []).find(function (row) {
          return row.id === id || (segment && row.id === segment.display_name);
        });
        var level = number((prismState.segment_levels || {})[id]) || 1;
        if (recipe) {
          Object.keys(recipe.level_values || {}).filter(function (key) { return key.slice(-4) !== '_inc'; }).forEach(function (key) {
            var kind = damageEffectKind(key);
            if (!kind) return;
            var base = number(recipe.level_values[key]);
            var increase = number(recipe.level_values[key + '_inc']);
            effectItems.push({syntheticValue:base + increase * Math.max(0, level - 1), syntheticKind:kind});
          });
          return;
        }
        // Standard Prism segments share the installed Mythic fragment endpoint
        // at level 10. They are not fusion recipes and were previously skipped
        // entirely in matchup calculations.
        var fragment = (DATA.fragments || []).find(function (row) {
          return row.package === (((segment || {}).class_object || {}).object_path)
            || clean(row.name) === clean((segment || {}).display_name);
        });
        var standardValue = standardPrismValue(fragment, level);
        if (fragment && standardValue !== null) {
          var fragmentKind = damageEffectKind(fragment.stat_key || fragment.name);
          if (fragmentKind) effectItems.push({syntheticValue:standardValue, syntheticKind:fragmentKind});
        }
      });
      var legendaryDamage = {Brutality:100, SharpShooter:selectedSlot() === 'melee' ? 0 : 60, JackOfAllTrades:40};
      if (legendaryDamage[prismState.legendary]) effectItems.push({syntheticValue:legendaryDamage[prismState.legendary], syntheticKind:'damage'});
      if (prismState.legendary === 'MasterKiller') effectItems.push({syntheticValue:1.35, syntheticKind:'weakspot_multiplier'});
      if (prismState.legendary === 'CriticalSituation') {
        var armorWeight=Object.keys(state.armor||{}).reduce(function(total,slot){
          var armor=bySource(DATA.armor,state.armor[slot]);
          var weight=((armor||{}).stats||[]).find(function(stat){return clean(stat.key)==='encumbrance';});
          return total+number((weight||{}).value);
        },0);
        if (armorWeight<=25) effectItems.push({syntheticValue:35, syntheticKind:'crit_chance'});
      }
      if (prismState.legendary === 'WreckingBall') effectItems.push({syntheticValue:100, syntheticKind:'explosive_crit_chance'});
      if (prismState.legendary === 'PowerFantasy') {
        effectItems.push({syntheticValue:30, syntheticKind:'explosive_crit_chance'});
        effectItems.push({syntheticValue:30, syntheticKind:'explosive_crit_damage'});
      }
      if (prismState.legendary === 'Sadistic') effectItems.push({syntheticValue:1.5, syntheticKind:'status_expected_multiplier'});
    }
    var profile = {damage:0, allDamage:0, rangedDamage:0, meleeDamage:0, weakspot:0, critChance:0, elementalCritChance:0, critDamage:0, modCritChance:0, skillCritChance:0, modDamage:0, skillDamage:0, statusDamage:0, statusTargetMultiplier:1, statusExpectedMultiplier:1, explosiveDamage:0, explosiveCritChance:0, explosiveCritDamage:0, elementalDamage:0, fireDamage:0, shockDamage:0, acidDamage:0, fireRate:0, fireRateMultiplier:1, weakspotMultiplier:1, uniqueMultiplier:1};
    function apply(kind, value) {
      if (kind === 'damage') profile.allDamage += value;
      if (kind === 'ranged_damage') profile.rangedDamage += value;
      if (kind === 'melee_damage') profile.meleeDamage += value;
      if (kind === 'elemental_damage') profile.elementalDamage += value;
      if (kind === 'fire_damage') profile.fireDamage += value;
      if (kind === 'shock_damage') profile.shockDamage += value;
      if (kind === 'acid_damage') profile.acidDamage += value;
      if (kind === 'weakspot') profile.weakspot += value;
      else if (kind === 'crit_chance') profile.critChance += value;
      else if (kind === 'elemental_crit_chance') profile.elementalCritChance += value;
      else if (kind === 'crit_damage') profile.critDamage += value;
      else if (kind === 'mod_crit_chance') profile.modCritChance += value;
      else if (kind === 'skill_crit_chance') profile.skillCritChance += value;
      else if (kind === 'mod_damage') profile.modDamage += value;
      else if (kind === 'skill_damage') profile.skillDamage += value;
      else if (kind === 'status_damage') profile.statusDamage += value;
      else if (kind === 'explosive_damage') profile.explosiveDamage += value;
      else if (kind === 'explosive_crit_chance') profile.explosiveCritChance += value;
      else if (kind === 'explosive_crit_damage') profile.explosiveCritDamage += value;
      else if (kind === 'status_expected_multiplier') profile.statusExpectedMultiplier *= value;
      else if (kind === 'status_target_multiplier') profile.statusTargetMultiplier *= value;
      else if (kind === 'fire_rate') profile.fireRate += value;
      else if (kind === 'fire_rate_multiplier') profile.fireRateMultiplier *= value;
      else if (kind === 'weakspot_multiplier') profile.weakspotMultiplier *= value;
    }
    effectItems.forEach(function (entry) {
      if (entry.syntheticKind) { apply(entry.syntheticKind, entry.syntheticValue); return; }
      var item = entry.item;
      var wholeItemConditional = isConditional(item, entry.category);
      if (entry.category === 'perk' && item.perk_type === 'prime') {
        if (item.internal_name === 'PrimePerk_Vile' && targetStatusModel(weapon, replacement).count) {
          apply('status_target_multiplier',1+number(itemCalculationValue(item, 'StatusEffectDamageTaken'))/100);
        }
        if (item.internal_name === 'Perk_ShadowNEW' && includeTriggered()) {
          var shadowIndex=entry.progressionLevel>=10 ? 2 : (entry.progressionLevel>=5 ? 1 : 0);
          apply('damage',number(itemCalculationValue(item,'DamageMod0-5-10['+shadowIndex+']')));
        }
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_LiquidCourage') {
        apply('damage',number(itemCalculationValue(item,'DamageMod'))*entry.progressionLevel);
        if (entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritChanceMod')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Amplify') {
        apply('mod_damage',number(itemCalculationValue(item,'DamageModPerLevel'))*entry.progressionLevel);
        if (entry.progressionLevel>=6) apply('mod_crit_chance',number(itemCalculationValue(item,'CritChanceMod')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_CloseQuarters') {
        if (includeTriggered()) apply('damage',number(itemCalculationValue(item,'MaxDamageBonusPerLevel'))*entry.progressionLevel);
        if (includeTriggered() && entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritChanceBonus')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Metalworker') {
        apply('skill_damage',number(itemCalculationValue(item,'DamageModInc'))*entry.progressionLevel);
        if (entry.progressionLevel>=6) apply('skill_crit_chance',number(itemCalculationValue(item,'SkillCritChance')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Scavenger') {
        if (includeTriggered()) apply('damage',number(itemCalculationValue(item,'DamageBonusPerStack'))*entry.progressionLevel*5);
        if (includeTriggered() && entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritChance')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_SwiftShot') {
        if (selectedSlot()!=='melee') {
          apply('ranged_damage',number(itemCalculationValue(item,'DamageMod'))*entry.progressionLevel);
          apply('fire_rate',number(itemCalculationValue(item,'FireSpeedMod'))*entry.progressionLevel);
          if (entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritChanceMod')));
        }
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_PackHunter') {
        if (includeTriggered()) apply('damage',number(itemCalculationValue(item,'DamageMod'))*entry.progressionLevel);
        if (includeTriggered() && entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritChanceMod')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Deadeye') {
        if (selectedSlot()!=='melee') {
          apply('ranged_damage',number(itemCalculationValue(item,'DamageMod'))*entry.progressionLevel);
          apply('weakspot',number(itemCalculationValue(item,'WeakspotDamageMod'))*entry.progressionLevel);
          if (entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritChanceMod')));
        }
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_SHARK') {
        if (includeTriggered()) apply('damage',number(itemCalculationValue(item,'DamageModPerLevel'))*entry.progressionLevel*5);
        if (includeTriggered() && entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritChanceMod'))*5);
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Invigorated') {
        apply('damage',number(itemCalculationValue(item,'DamageModPerLevel'))*entry.progressionLevel);
        if (entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritMod')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Dominator') {
        if (includeTriggered()) {
          apply('mod_damage',number(itemCalculationValue(item,'DamageModPerLevel'))*entry.progressionLevel);
          apply('skill_damage',number(itemCalculationValue(item,'DamageModPerLevel'))*entry.progressionLevel);
        }
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Galvanize') {
        apply('damage',number(itemCalculationValue(item,'DamageModPerLevel'))*entry.progressionLevel);
        if (entry.progressionLevel>=6) apply('crit_chance',number(itemCalculationValue(item,'CritChanceMod')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Entranced') {
        apply('elemental_damage', number(itemCalculationValue(item, 'ElementalDamageBuff')) * entry.progressionLevel);
        apply('skill_damage', number(itemCalculationValue(item, 'SkillDamageBuff')) * entry.progressionLevel);
        if (entry.progressionLevel >= 6) apply('elemental_crit_chance', number(itemCalculationValue(item, 'Skill/ElementalCritChanceBuff')));
        return;
      }
      if (entry.category === 'perk' && item.internal_name === 'Perk_Wrath') {
        if (!targetStatusModel(weapon, replacement).count) return;
        apply('damage', number(itemCalculationValue(item, 'DamageModPerLevel')) * entry.progressionLevel);
        if (entry.progressionLevel >= 6) apply('crit_chance', number(itemCalculationValue(item, 'BaseCritChanceMod')));
        return;
      }
      // Terrify reduces the affected enemy's outgoing damage. Its extracted
      // DamageMod is not a player outgoing-damage penalty.
      if (entry.category === 'perk' && item.internal_name === 'Perk_Terrify') return;
      if (item.internal_name === 'Ring_PanMageSigil') {
        var statusCount = targetStatusModel(weapon, replacement).count;
        if (statusCount) apply('damage', number(itemCalculationValue(item, 'DamageBonusPerStatusEffect')) * statusCount);
        return;
      }
      (item.stats || []).forEach(function (stat) {
        var kind = damageEffectKind(stat.key);
        if (!kind) return;
        // Mixed-effect gear must retain its permanent stat while its triggered
        // increment stays out of the static scenario (for example Ankh of
        // Power's 15% base bonus versus its 10% Relic-use increase).
        var statKey = clean(stat.key);
        var statConditional = wholeItemConditional;
        if (entry.category === 'accessory' && /^(damagemod|elementaldamagemod|firedamagemod|shockdamagemod|aciddamagemod|rangeddamagemod|meleedamagemod|statuseffectdamage)$/.test(statKey)) statConditional = false;
        if (/inc$|perstatus|relicuse|onhit|onkill|below|above/.test(statKey)) statConditional = true;
        if (statConditional && !includeTriggered()) return;
        var value = number(stat.value) * entry.scale;
        if (/perlevel/.test(clean(stat.key)) && entry.progressionLevel) value *= entry.progressionLevel;
        apply(kind, value);
      });
    });
    // Calculate the primary attack from explicit buckets only. Elemental,
    // Fire, Shock, and Acid pools cannot leak into a Physical weapon such as
    // Sporebloom, and a fixed mod is evaluated through its own damage path.
    profile.damage = profile.allDamage + (selectedSlot() === 'melee' ? profile.meleeDamage : profile.rangedDamage);
    if (lane !== 'physical' && lane !== 'bleed') profile.damage += profile.elementalDamage;
    // Ammo-infusion shots explicitly gain the Mod damage type while active.
    if (activeAmmoInfusion(weapon, replacement)) profile.damage += profile.modDamage;
    if (lane === 'fire') profile.damage += profile.fireDamage;
    if (lane === 'shock') profile.damage += profile.shockDamage;
    if (lane === 'acid') profile.damage += profile.acidDamage;
    // CORRODED adds 10 percentage points to the regular incoming-damage
    // bucket; it is additive, not a separate 1.10x unique multiplier.
    if (targetStatusModel(weapon, replacement).corroded) {
      profile.allDamage += 10;
      profile.damage += 10;
    }
    return profile;
  }
  function weaponEstimate(item, replacement) {
    var levels = ((item.upgrade_model || {}).levels || []);
    // Manual mode is a clean +0 weapon comparison. Saved builds retain the
    // equipped weapon's actual level and supported build bonuses.
    var desired = 0;
    if (state) {
      var current = (state.weapons || {})[selectedSlot()] || {};
      var equippedWeapon = bySource(DATA.weapons, current.weapon);
      if (current.weapon === item.source_id) desired = number(current.level);
      else if (equippedWeapon) desired = Math.round(number(current.level) / Math.max(1, number(equippedWeapon.max_upgrade_level)) * number(item.max_upgrade_level));
    }
    var row = levels.find(function (entry) { return number(entry.level) === desired; }) || levels[levels.length - 1] || {};
    var base = number(row.damage) || number((item.display_stats || {}).damage);
    var lane = activePrimaryLane(item, replacement);
    var afterResistance = base * Math.max(0, 1 - bossResistance(lane) / 100);
    var profile = buildDamageProfile(item, replacement);
    var value = afterResistance * (1 + profile.damage / 100) * profile.uniqueMultiplier;
    var display = item.display_stats || {};
    var fireRateFactor = (1 + profile.fireRate / 100) * profile.fireRateMultiplier;
    // Damage in the ranged weapon table is the complete trigger-pull value.
    // SprayCount describes how that value is distributed, not another damage
    // multiplier. The imported raw product multiplied both and overstated all
    // shotguns, so derive the honest ideal burst index here.
    var rate = number(display.rounds_per_second) * fireRateFactor;
    var output = rate > 0 ? value * rate : null;
    var weakspotBonus = number(display.weak_spot_damage_bonus_percent) + profile.weakspot;
    var weakspot = value * (1 + weakspotBonus / 100) * profile.weakspotMultiplier;
    var critChance = Math.min(100, Math.max(0, number(display.critical_hit_chance_percent) + profile.critChance + (lane !== 'physical' && lane !== 'bleed' ? profile.elementalCritChance : 0)));
    var critMultiplier = 1.5 + profile.critDamage / 100;
    var expected = value * (1 + critChance / 100 * (critMultiplier - 1));
    return {
      level:desired, base:base, value:value, hit:value, expected:expected, output:output, weakspot:weakspot,
      lane:lane, buildBonus:profile.damage, profile:profile, ammoInfused:!!activeAmmoInfusion(item, replacement),
      rate:rate, magazine:number(display.magazine),
      idealRange:number(display.ideal_range_m), falloffRange:number(display.falloff_range_m),
      critChance:critChance, critMultiplier:critMultiplier,
      weakspotBonus:weakspotBonus
    };
  }
  function weaponDamageBreakdown(estimate) {
    if (!estimate || !estimate.profile) return '';
    var profile = estimate.profile;
    var rows = [];
    var weaponClassDamage = profile.allDamage + (selectedSlot() === 'melee' ? profile.meleeDamage : profile.rangedDamage);
    if (weaponClassDamage) rows.push((selectedSlot() === 'melee' ? 'all/melee +' : 'all/ranged +') + format(weaponClassDamage, 1) + '%');
    if (estimate.lane !== 'physical' && estimate.lane !== 'bleed' && profile.elementalDamage) rows.push('elemental +' + format(profile.elementalDamage, 1) + '%');
    if (estimate.ammoInfused && profile.modDamage) rows.push('mod +' + format(profile.modDamage, 1) + '%');
    if (estimate.lane === 'fire' && profile.fireDamage) rows.push('fire +' + format(profile.fireDamage, 1) + '%');
    if (estimate.lane === 'shock' && profile.shockDamage) rows.push('shock +' + format(profile.shockDamage, 1) + '%');
    if (estimate.lane === 'acid' && profile.acidDamage) rows.push('acid +' + format(profile.acidDamage, 1) + '%');
    if (profile.uniqueMultiplier !== 1) rows.push('Corroded ×' + format(profile.uniqueMultiplier, 2));
    return rows.join(' · ');
  }
  function projectionValue(projection) {
    if (!projection) return 0;
    var metric = selectedMetric();
    return metric === 'output' ? number(projection.output) : metric === 'expected' ? number(projection.expected) : metric === 'weakspot' ? number(projection.weakspot) : number(projection.hit);
  }
  function replacementProjection(category, item) {
    if (!state) return null;
    if (category === 'weapons') return weaponEstimate(item);
    var currentState = (state.weapons || {})[selectedSlot()] || {};
    var currentWeapon = bySource(DATA.weapons, currentState.weapon);
    if (!currentWeapon) return null;
    if (category === 'rings') {
      var indexes = [0, 1, 2, 3];
      return indexes.map(function (index) {
        var estimate = weaponEstimate(currentWeapon, {category:category, item:item, index:index});
        estimate.replacementIndex = index;
        return estimate;
      }).sort(function (a, b) { return projectionValue(b) - projectionValue(a); })[0];
    }
    return weaponEstimate(currentWeapon, {category:category, item:item});
  }
  function itemCalculationValue(item, key) {
    var stat = ((item || {}).stats || []).find(function (row) { return row.key === key; });
    if (stat && Number.isFinite(Number(stat.value))) return Number(stat.value);
    var raw = ((item || {}).calculation_fields || {})[key];
    return Number.isFinite(Number(raw)) ? Number(raw) : null;
  }
  function powerScaledEffectHit(category, item) {
    if (!state || category !== 'mods') return null;
    var currentState = (state.weapons || {})[selectedSlot()] || {};
    var weapon = bySource(DATA.weapons, currentState.weapon);
    if (!weapon) return null;
    var damageKeys = ['Damage','ProjectileDamage','BlastDamage','ImpactDamage','FireDamage','ShockDamage','AcidDamage'];
    var total = 0;
    var encounter = encounterScaling();
    damageKeys.forEach(function (key) {
      var base = itemCalculationValue(item, key);
      if (base === null) return;
      var perPower = itemCalculationValue(item, key + 'ModPerPowerLevel');
      if (perPower === null) perPower = itemCalculationValue(item, 'DamageModPerPowerLevel');
      var perWeapon = itemCalculationValue(item, key + 'ModPerWeaponLevel');
      if (perWeapon === null) perWeapon = itemCalculationValue(item, 'DamageModPerWeaponLevel');
      total += base + number(perPower) * encounter.powerLevel + number(perWeapon) * number(currentState.level);
    });
    if (!total) return null;
    var replacement = {category:category, item:item};
    var profile = buildDamageProfile(weapon, replacement);
    var lane = damageLane(item);
    var bonus = profile.allDamage + profile.modDamage;
    var effectText=itemText(item);
    var explosive=/explosive|explosion|blast/.test(effectText);
    if (explosive) bonus += profile.explosiveDamage || 0;
    if (lane !== 'physical' && lane !== 'bleed') bonus += profile.elementalDamage || 0;
    if (lane === 'fire') bonus += profile.fireDamage || 0;
    if (lane === 'shock') bonus += profile.shockDamage || 0;
    if (lane === 'acid') bonus += profile.acidDamage || 0;
    return total * (1 + bonus / 100) * Math.max(0, 1 - bossResistance(lane) / 100);
  }

  function renderManualWeaponChoices(resetSelection) {
    var select = document.getElementById('r2m-manual-weapon');
    if (!select) return;
    var previous = resetSelection ? '' : manualWeaponSourceId;
    var rows = (DATA.weapons || []).filter(function (item) {
      return item.type === slotWeaponType();
    });
    select.innerHTML = '<option value="">No weapon selected</option>' + rows.map(function (item) {
      return '<option value="' + escapeHtml(item.source_id) + '">' + escapeHtml(item.name) + '</option>';
    }).join('');
    select.value = rows.some(function (item) { return item.source_id === previous; }) ? previous : '';
    manualWeaponSourceId = select.value;
    window.QuestLogCombobox && window.QuestLogCombobox.refresh(select);
  }

  function showManualWeaponControl(show) {
    var wrapper = document.getElementById('r2m-manual-weapon-wrap');
    if (wrapper) wrapper.hidden = !show;
  }

  function metricLabel() {
    return {hit:'projected body hit', expected:'expected body shot', output:'ideal burst output', weakspot:'projected weakspot hit'}[selectedMetric()] || 'projected body hit';
  }
  function deltaText(value, baseline, noun, equippedName) {
    if (!baseline) return '';
    var delta = value - baseline;
    var percent = delta / baseline * 100;
    return (delta >= 0 ? '+' : '') + format(delta) + ' ' + noun + ' (' + (percent >= 0 ? '+' : '') + format(percent, 1) + '%) versus equipped ' + equippedName;
  }
  function statDelta(value, baseline, suffix) {
    if (!baseline || value === baseline) return '';
    var delta = value - baseline;
    return ' (' + (delta >= 0 ? '+' : '') + format(delta, 1) + suffix + ')';
  }
  function weaponStatsHtml(estimate, baseline) {
    var encounter = encounterScaling();
    var hits = encounter.scaledHealth && estimate.hit ? Math.ceil(encounter.scaledHealth / estimate.hit) : 0;
    var firingTime = encounter.scaledHealth && estimate.output ? encounter.scaledHealth / estimate.output : 0;
    var stats = [
      ['Body hit', format(estimate.hit), baseline ? statDelta(estimate.hit, baseline.hit, '') : ''],
      ['Expected body shot', format(estimate.expected), baseline ? statDelta(estimate.expected, baseline.expected, '') : ''],
      ['Ideal burst output', estimate.output == null ? 'Not validated' : format(estimate.output), baseline && estimate.output != null ? statDelta(estimate.output, baseline.output, '') : ''],
      ['Fire rate', estimate.rate ? format(estimate.rate, 2) + '/sec' : ' - ', baseline && estimate.rate ? statDelta(estimate.rate, baseline.rate, '/sec') : ''],
      ['Magazine', estimate.magazine || ' - ', baseline && estimate.magazine ? statDelta(estimate.magazine, baseline.magazine, '') : ''],
      ['Ideal range', estimate.idealRange ? format(estimate.idealRange, 1) + ' m' : ' - ', baseline && estimate.idealRange ? statDelta(estimate.idealRange, baseline.idealRange, ' m') : ''],
      ['Falloff ends', estimate.falloffRange ? format(estimate.falloffRange, 1) + ' m' : ' - ', baseline && estimate.falloffRange ? statDelta(estimate.falloffRange, baseline.falloffRange, ' m') : ''],
      ['Critical chance', format(estimate.critChance, 1) + '%', baseline ? statDelta(estimate.critChance, baseline.critChance, '%') : ''],
      ['Weakspot bonus', '+' + format(estimate.weakspotBonus, 1) + '%', baseline ? statDelta(estimate.weakspotBonus, baseline.weakspotBonus, '%') : ''],
      ['Hits for scaled health', hits ? '≈' + hits : ' - ', ''],
      ['Firing-time index', firingTime ? '≈' + format(firingTime, 1) + ' sec' : ' - ', '']
    ];
    return '<div class="r2m-weapon-stats">' + stats.map(function (stat) {
      return '<div class="r2m-weapon-stat"><strong>' + escapeHtml(String(stat[1]) + stat[2]) + '</strong><span>' + escapeHtml(stat[0]) + '</span></div>';
    }).join('') + '</div>';
  }

  function renderTabs() {
    document.getElementById('r2m-tabs').innerHTML = categories.map(function (entry) {
      return '<button type="button" class="r2m-tab" role="tab" data-r2m-category="' + entry[0] + '" aria-selected="' + (activeCategory === entry[0]) + '">' + entry[1] + '</button>';
    }).join('');
    document.querySelectorAll('[data-r2m-category]').forEach(function (button) {
      button.addEventListener('click', function () { activeCategory = button.dataset.r2mCategory; renderTabs(); renderResults(); });
    });
  }
  function renderSummary() {
    var names = archetypeNames();
    var weapon = equipped('weapons')[0];
    var equippedEstimate = weapon ? weaponEstimate(weapon) : null;
    var focus = selectedFocus();
    var resistance = bossResistance(focus === 'corrosive' ? 'acid' : focus);
    var context = state ? (state.context || {}) : {};
    var encounter = encounterScaling();
    var cards = [
      [state ? 'Build' : 'Mode', state ? buildName : 'Base matchup preview', names.length ? names.join(' + ') : 'No Archetype or equipment bonuses'],
      ['Selected weapon', weapon ? weapon.name : 'None', weapon && equippedEstimate ? '+' + equippedEstimate.level + ' · ' + format(projectionValue(equippedEstimate)) + ' ' + metricLabel() : selectedSlot().replace('main','Long gun').replace('secondary','Hand gun').replace('melee','Melee')],
      ['Target lane', focus === 'overall' ? 'Build-wide' : focus.replace('corrosive','Acid / Corrosive'), focus === 'overall' ? 'Each candidate uses its relevant resistance' : format(resistance) + '% boss resistance'],
      ['Encounter', encounter.difficultyName, 'World ' + encounter.worldLevel + ' · Power ' + encounter.powerLevel + ' · ' + encounter.players + ' player' + (encounter.players === 1 ? '' : 's') + ' · health ×' + format(encounter.healthScale, 2) + ' · enemy damage ×' + format(encounter.damageScale, 2) + (encounter.scaledHealth ? ' · ≈' + Math.round(encounter.scaledHealth).toLocaleString() + ' HP' : '')]
    ];
    document.getElementById('r2m-build-summary').innerHTML = cards.map(function (card) {
      return '<article class="r2m-card"><span class="r2m-label">' + escapeHtml(card[0]) + '</span><strong class="mt-2 block break-words text-lg text-white">' + escapeHtml(card[1]) + '</strong><span class="mt-1 block text-sm leading-5 text-neutral-400">' + escapeHtml(card[2]) + '</span></article>';
    }).join('');
  }
  function overviewItem(item, label, extra) {
    if (!item) return '<div class="r2m-overview-item"><span><strong>' + escapeHtml(label) + ':</strong> Empty</span></div>';
    return '<div class="r2m-overview-item">' + (item.image_path ? '<img src="' + escapeHtml(item.image_path) + '" alt="">' : '')
      + '<span><strong>' + escapeHtml(label) + ':</strong> ' + escapeHtml(item.name) + (extra ? '<small class="block text-neutral-500">' + escapeHtml(extra) + '</small>' : '') + '</span></div>';
  }
  function statusPackageText(weapon, estimate) {
    if (!weapon || !estimate) return 'No weapon selected.';
    var rows = [];
    var scale = estimate.base / Math.max(1, number((weapon.display_stats || {}).damage));
    var special = weapon.special_effect_inputs || {};
    var innateFire = Number(special.FireDamage);
    var innateFireDuration = Number(special.FireDuration);
    // Keep the current build immediately useful while older API workers drain;
    // these are the same installed Sparkfire inputs now published by the API.
    if (!Number.isFinite(innateFire) && /weaponsparkfire/.test(clean(weapon.internal_name))) { innateFire = 30; innateFireDuration = 3; }
    var selected = (state.weapons || {})[selectedSlot()] || {};
    var mod = bySource(DATA.mods, selected.mod);
    var mutator = bySource(DATA.mutators, selected.mutator);
    var overflowActive = mod && /modoverflow/.test(clean(mod.internal_name)) && includeTriggered();
    if (Number.isFinite(innateFire)) rows.push('Incendiary Shells: ' + format(innateFire * scale) + ' Fire over ' + format(innateFireDuration) + 's' + (overflowActive ? ' (replaced while Overflow is active)' : ''));
    if (mod && /modoverflow/.test(clean(mod.internal_name))) rows.push('Overflow: ' + format(number(itemCalculationValue(mod, 'ShockDamage')) * scale) + ' Shock per Overloaded burst every 5s for 15s' + (includeTriggered() ? ' (active)' : ' (not in static hit)'));
    if (mutator && /fetidwounds/.test(clean(mutator.internal_name))) rows.push('Fetid Wounds: ' + format(number(itemCalculationValue(mutator, 'CorrosiveDamage')) * scale) + ' Corrosive over ' + format(itemCalculationValue(mutator, 'CorrodedDuration')) + 's on crit/weakspot' + (includeTriggered() ? ' (active assumption)' : ' (not in static hit)'));
    selectedArchetypes().forEach(function (selectedArch) {
      var skill = (selectedArch.item.skills || []).find(function (row) { return row.source_id === (state.skills || {})[selectedArch.slot]; });
      if (skill && /miasma/.test(clean(skill.internal_name))) rows.push('Miasma: Bleed, Burn, Overloaded, Corroded, and Slow · extracted total-effect input ' + format(itemCalculationValue(skill, 'TotalEffectDamage')) + ' (kept separate from firearm output)');
    });
    return rows.length ? rows.join(' · ') : 'No extracted status payload is attached to this weapon package.';
  }
  function renderFullBuildOverview() {
    var target = document.getElementById('r2m-full-build');
    if (!target) return;
    if (!state) {
      target.innerHTML = '<h3 class="text-lg font-black text-white">Full build overview</h3><p class="mt-2 text-sm text-neutral-400">Choose a saved build to see every equipped slot and the complete calculation baseline.</p>';
      return;
    }
    var weaponRows = ['main','secondary','melee'].map(function (slot) {
      var row = (state.weapons || {})[slot] || {};
      var weapon = bySource(DATA.weapons, row.weapon);
      var mod = weapon && weapon.fixed_mod_source_id ? bySource(DATA.mods, weapon.fixed_mod_source_id) : bySource(DATA.mods, row.mod);
      var mutator = bySource(DATA.mutators, row.mutator);
      return overviewItem(weapon, {main:'Long gun',secondary:'Hand gun',melee:'Melee'}[slot], weapon ? '+' + number(row.level) : '')
        + overviewItem(mod, 'Mod', weapon && weapon.fixed_mod_source_id ? 'Fixed to weapon' : '') + overviewItem(mutator, 'Mutator', '');
    }).join('');
    var archetypeRows = selectedArchetypes().map(function (selected) {
      var level = number((state.archetype_levels || {})[selected.slot]);
      var skill = (selected.item.skills || []).find(function (row) { return row.source_id === (state.skills || {})[selected.slot]; });
      var prime=(selected.item.perks||[]).find(function(perk){return perk.perk_type==='prime' && number(perk.unlock_level)<=level;});
      var primeActive=prime && perkActiveInSlot(prime,selected.slot,level);
      var primeDetail=prime ? (primeActive ? (selected.slot==='secondary' ? 'Active through Prime Time' : 'Active') : 'Inactive while secondary') : '';
      return overviewItem(selected.item, selected.slot === 'primary' ? 'Primary' : 'Secondary', 'Level ' + level)
        + overviewItem(prime, 'Prime Perk', primeDetail) + overviewItem(skill, 'Skill', '');
    }).join('');
    var accessoryRows = overviewItem(bySource(DATA.amulets, state.amulet), 'Amulet', '')
      + (state.rings || []).map(function (id, index) { return overviewItem(bySource(DATA.rings, id), 'Ring ' + (index + 1), ''); }).join('');
    var relicRows = overviewItem(bySource(DATA.relics, state.relic), 'Relic', '')
      + (state.fragments || []).map(function (id, index) { var fragment=bySource(DATA.fragments,id); return overviewItem(fragment, 'Fragment ' + (index + 1), fragment ? fragmentValueText(fragment,fragment.effect_value) : ''); }).join('');
    var prism = state.prism || {};
    relicRows += '<div class="r2m-overview-item"><span><strong>Prism:</strong> ' + escapeHtml(prism.prism_id || 'None') + (prism.level ? ' · Level ' + number(prism.level) : '') + (prism.legendary ? '<small class="block text-neutral-500">Legendary: ' + escapeHtml(prism.legendary) + '</small>' : '') + '</span></div>';
    relicRows += (prism.segments||[]).map(function(id,index){var segment=(DATA.prisms.segments||[]).find(function(row){return row.id===id;});var level=number((prism.segment_levels||{})[id])||1;return overviewItem(segment&&{name:segment.display_name,image_path:''},'Prism bonus '+(index+1),'Level '+level+' · '+prismSegmentText(segment,level));}).join('');
    var armorRows = Object.keys(state.armor || {}).map(function (slot) { return overviewItem(bySource(DATA.armor, state.armor[slot]), slot.replace(/^./, function (c) { return c.toUpperCase(); }), ''); }).join('');
    var traits = Object.keys(state.traits || {}).map(function (id) { return {item:bySource(DATA.traits, id), level:number(state.traits[id])}; }).filter(function (row) { return row.item && row.level; });
    var traitRows = '<div class="r2m-overview-item"><span><strong>' + traits.reduce(function (sum, row) { return sum + row.level; }, 0) + ' allocated:</strong> ' + escapeHtml(traits.map(function (row) { return row.item.name + ' ' + row.level; }).join(' · ')) + '</span></div>';
    var weapon = equipped('weapons')[0];
    var estimate = weapon ? weaponEstimate(weapon) : null;
    var formula = estimate ? format(estimate.base) + ' base × ' + format(1 + estimate.profile.damage / 100, 3) + ' regular bucket' + (estimate.profile.uniqueMultiplier !== 1 ? ' × ' + format(estimate.profile.uniqueMultiplier, 3) + ' unique' : '') + ' × ' + format(Math.max(0, 1 - bossResistance(estimate.lane) / 100), 3) + ' resistance = ' + format(estimate.hit) + ' body hit' : 'Select an equipped weapon slot to audit its damage formula.';
    var statuses = weapon ? targetStatusModel(weapon) : {count:0,inferred:''};
    var previewHtml = '';
    if (previewReplacement) {
      var previewProjection = replacementProjection(previewReplacement.category, previewReplacement.item);
      var baselineProjection = weapon ? weaponEstimate(weapon) : null;
      var replaced = previewReplacement.category === 'rings' && previewProjection && Number.isInteger(previewProjection.replacementIndex)
        ? bySource(DATA.rings, (state.rings || [])[previewProjection.replacementIndex]) : equipped(previewReplacement.category)[0];
      previewHtml = '<div class="mt-3 rounded-lg border border-cyan-900/70 bg-cyan-950/15 p-3"><strong class="text-cyan-200">One-slot preview:</strong> ' + escapeHtml(replaced ? replaced.name : 'Empty slot') + ' → <strong class="text-white">' + escapeHtml(previewReplacement.item.name) + '</strong>'
        + (previewProjection && baselineProjection ? ' · ' + escapeHtml(format(projectionValue(baselineProjection)) + ' → ' + format(projectionValue(previewProjection)) + ' ' + metricLabel()) : '')
        + ' <button type="button" id="r2m-clear-preview" class="ml-2 text-xs font-black text-purple-300">Clear preview</button></div>';
    }
    target.innerHTML = '<div class="flex flex-col justify-between gap-2 sm:flex-row sm:items-center"><div><h3 class="text-lg font-black text-white">Full build overview</h3><p class="mt-1 text-sm text-neutral-400">The complete saved loadout used as the baseline. Every candidate below replaces exactly one matching slot.</p></div><span class="r2m-pill">' + escapeHtml(includeTriggered() ? 'Conditional scenario' : 'Always-active scenario') + '</span></div>'
      + '<div class="r2m-overview-grid"><section class="r2m-overview-group"><h4>Weapons, mods & mutators</h4>' + weaponRows + '</section><section class="r2m-overview-group"><h4>Archetypes & skills</h4>' + archetypeRows + '</section><section class="r2m-overview-group"><h4>Accessories</h4>' + accessoryRows + '</section><section class="r2m-overview-group"><h4>Relic, fragments & prism</h4>' + relicRows + '</section><section class="r2m-overview-group"><h4>Armor</h4>' + armorRows + '</section><section class="r2m-overview-group"><h4>Traits</h4>' + traitRows + '</section></div>'
      + previewHtml + '<div class="r2m-formula"><strong class="text-white">Selected-weapon audit:</strong> ' + escapeHtml(formula) + '<br><strong class="text-white">Status assumption:</strong> ' + statuses.count + ' active · ' + escapeHtml(statuses.inferred) + '. Critical expectation uses the game baseline 1.5× critical multiplier.<br><strong class="text-white">Separate status package:</strong> ' + escapeHtml(statusPackageText(weapon, estimate)) + '</div>';
    var clearPreview = document.getElementById('r2m-clear-preview');
    if (clearPreview) clearPreview.addEventListener('click', function () { previewReplacement = null; renderFullBuildOverview(); });
  }
  function equippedSlotLabel(category, index) {
    if (category === 'weapons') return selectedSlot().replace('main', 'Long gun').replace('secondary', 'Hand gun').replace('melee', 'Melee');
    if (category === 'rings') return 'Ring ' + (index + 1);
    return {mods:'Weapon mod', mutators:'Mutator', amulets:'Amulet', relics:'Relic'}[category] || category;
  }
  function renderEquippedBaseline(category, current, baselineProjection) {
    var target = document.getElementById('r2m-equipped-baseline');
    if (!target) return;
    if (!state) {
      target.innerHTML = '<article class="r2m-equipped-card"><span>Comparison baseline</span><strong>Manual +0 mode</strong><small>Select a saved build to compare equipped gear against replacements.</small></article>';
      return;
    }
    if (!current.length) {
      target.innerHTML = '<article class="r2m-equipped-card"><span>Your equipped baseline</span><strong>Empty ' + escapeHtml(equippedSlotLabel(category, 0)) + '</strong><small>Alternatives are compared with this slot empty.</small></article>';
      return;
    }
    target.innerHTML = current.map(function (item, index) {
      var detail = baselineProjection ? format(projectionValue(baselineProjection)) + ' ' + metricLabel() + ' with the current loadout' : 'Current build selection';
      if (category === 'mods') {
        var modHit = powerScaledEffectHit('mods', item);
        if (modHit !== null) detail = format(modHit) + ' projected direct mod hit · ' + detail;
      }
      return '<article class="r2m-equipped-card"><span>Your equipped ' + escapeHtml(equippedSlotLabel(category, index)) + '</span><strong>' + escapeHtml(item.name) + '</strong><small>' + escapeHtml(detail) + '</small></article>';
    }).join('');
  }
  function renderResults() {
    renderSummary();
    renderFullBuildOverview();
    var focus = selectedFocus();
    var current = equipped(activeCategory);
    var currentIds = new Set(current.map(function (item) { return item.source_id; }));
    var baselineWeapon = equipped('weapons')[0];
    var baselineProjection = state && baselineWeapon ? weaponEstimate(baselineWeapon) : null;
    renderEquippedBaseline(activeCategory, current, baselineProjection);
    var rows = categoryRows(activeCategory).map(function (item) {
      return {item:item, fit:itemScore(item, activeCategory, focus), projection:replacementProjection(activeCategory, item), effectHit:powerScaledEffectHit(activeCategory, item)};
    }).filter(function (row) {
      if (state && currentIds.has(row.item.source_id)) return true;
      if (activeCategory === 'mods' && focus === 'overall') return true;
      return row.fit.score > 0 && matchesFocus(row.item, activeCategory, focus);
    });
    rows.sort(function (a, b) {
      var aEquipped = currentIds.has(a.item.source_id), bEquipped = currentIds.has(b.item.source_id);
      if (aEquipped !== bEquipped) return aEquipped ? -1 : 1;
      if (activeCategory === 'mods' && a.effectHit !== null && b.effectHit !== null && b.effectHit !== a.effectHit) return b.effectHit - a.effectHit;
      if (state && a.projection && b.projection && projectionValue(b.projection) !== projectionValue(a.projection)) return projectionValue(b.projection) - projectionValue(a.projection);
      return b.fit.score - a.fit.score || a.item.name.localeCompare(b.item.name);
    });
    rows = rows.slice(0, activeCategory === 'mods' ? rows.length : 15);
    document.getElementById('r2m-heading-copy').textContent = state
      ? (activeCategory === 'mods' ? rows.length + ' compatible mods for ' + (baselineWeapon ? baselineWeapon.name : selectedSlot()) + '. Conditional activation changes projected output, not whether a compatible mod is listed.' : 'Equipped baseline plus alternatives at equal upgrade progress to ' + (baselineWeapon ? baselineWeapon.name + ' +' + baselineProjection.level : buildName) + ' · ranked by ' + metricLabel() + ' against ' + boss.name + '.')
      : 'Base +0 preview against ' + boss.name + '. No Archetype, gear, Prism, Trait, or conditional build bonuses are assumed.';
    var target = document.getElementById('r2m-results');
    if (!rows.length) {
      target.innerHTML = '<div class="p-6 text-sm text-neutral-400">No compatible extracted items match this build direction and slot. Try another direction or weapon slot.</div>';
      return;
    }
    target.innerHTML = rows.map(function (row, index) {
      var item = row.item;
      var fixed = activeCategory === 'mods' && item.is_fixed;
      var equippedNow = currentIds.has(item.source_id);
      var estimate = activeCategory === 'weapons' ? weaponEstimate(item) : null;
      var currentWeaponEstimate = activeCategory === 'weapons' && current[0] ? weaponEstimate(current[0]) : null;
      var stats = (item.stats || []).filter(function (stat) { return relevantStat(stat, focus); }).slice(0, 6);
      var badges = stats.map(function (stat) { return '<span class="r2m-pill">' + escapeHtml(stat.label) + ' ' + escapeHtml(format(stat.value) + (stat.suffix || '')) + '</span>'; }).join('');
      var requirement = fixed ? 'Built into ' + (item.fixed_weapon_names || []).join(', ') + ' · switch to that weapon; this mod cannot be equipped separately' : (equippedNow ? 'Currently equipped' : 'Replaces the matching ' + activeCategory.replace(/s$/, '') + ' slot');
      if (!equippedNow && activeCategory === 'rings' && row.projection && Number.isInteger(row.projection.replacementIndex)) {
        var replacedRing = current[row.projection.replacementIndex];
        requirement = 'Replaces Ring ' + (row.projection.replacementIndex + 1) + (replacedRing ? ': ' + replacedRing.name : '');
      } else if (!equippedNow && current.length === 1 && activeCategory !== 'weapons') {
        requirement = 'Compared against equipped ' + current[0].name + ' · replaces the ' + activeCategory.replace(/s$/, '') + ' slot';
      }
      var comparison = '';
      if (!equippedNow && estimate && currentWeaponEstimate && projectionValue(currentWeaponEstimate)) {
        comparison = deltaText(projectionValue(estimate), projectionValue(currentWeaponEstimate), metricLabel(), current[0].name);
      } else if (!equippedNow && state && row.projection && baselineProjection && projectionValue(baselineProjection)) {
        var projectionDelta = projectionValue(row.projection) - projectionValue(baselineProjection);
        var projectionPercent = projectionDelta / projectionValue(baselineProjection) * 100;
        comparison = projectionDelta
          ? (projectionDelta >= 0 ? '+' : '') + format(projectionDelta) + ' ' + metricLabel() + ' (' + (projectionPercent >= 0 ? '+' : '') + format(projectionPercent, 1) + '%) after replacing the matching slot'
          : 'No supported ' + metricLabel() + ' change; use the extracted effect and trigger details for this candidate.';
      }
      if (activeCategory === 'mods' && !equippedNow && row.effectHit !== null) {
        var equippedModHit = current.length ? powerScaledEffectHit('mods', current[0]) : null;
        comparison += (comparison ? ' · ' : '') + (equippedModHit !== null
          ? deltaText(row.effectHit, equippedModHit, 'projected direct mod hit', current[0].name)
          : format(row.effectHit) + ' projected direct mod hit; the equipped mod has no comparable extracted direct-hit input');
      }
      var assessment = estimate ? laneAssessment(estimate.lane) : null;
      var nonWeaponLabel = row.effectHit !== null ? format(row.effectHit) + ' projected mod hit at Power ' + encounterScaling().powerLevel : state && row.projection ? format(projectionValue(row.projection)) + ' ' + metricLabel() : (state ? 'Build effect candidate' : (activeCategory === 'mods' || activeCategory === 'mutators' ? 'Base effect data' : 'Requires a saved build'));
      var primaryValue = estimate ? projectionValue(estimate) : 0;
      var metric = estimate && estimate.base
        ? '<strong class="r2m-fit">' + escapeHtml(primaryValue ? format(primaryValue) : 'Not validated') + ' ' + escapeHtml(metricLabel()) + '</strong><span class="mt-1 block text-xs ' + assessment.className + '">' + escapeHtml(assessment.label) + '</span>'
        : '<strong class="r2m-fit">' + escapeHtml(nonWeaponLabel) + '</strong>';
      return '<article class="r2m-result">'
        + '<div class="r2m-result-head"><div class="flex min-w-0 flex-wrap items-center gap-2"><span class="text-xs font-black text-purple-300">' + (equippedNow ? 'Equipped baseline' : (activeCategory === 'weapons' ? '#' + (index + 1) : 'Alternative')) + '</span><h4 class="break-words text-lg font-black text-white">' + escapeHtml(item.name) + '</h4>' + (equippedNow ? '<span class="r2m-pill border-emerald-700 text-emerald-300">Equipped</span>' : '') + (fixed ? '<span class="r2m-pill border-amber-700 text-amber-300">Fixed mod</span>' : '') + '</div><div class="r2m-result-head-score shrink-0 text-right">' + metric + '</div></div>'
        + '<div class="r2m-result-body"><div class="min-w-0"><p class="r2m-copy">' + escapeHtml(item.description || 'Installed data exposes the values shown below.') + '</p><div class="mt-2">' + badges + '</div><p class="mt-2 text-xs leading-5 text-neutral-500">' + escapeHtml(row.fit.reasons.join(' · ')) + (row.fit.conditional ? ' · Triggered effect' : '') + '</p></div>'
        + '<div class="min-w-0 border-t border-neutral-800 pt-2 lg:border-l lg:border-t-0 lg:pl-4 lg:pt-0"><span class="text-xs text-neutral-500">' + (estimate ? '+' + estimate.level + ' · ' + format(estimate.base) + ' base damage before ' + format(bossResistance(estimate.lane)) + '% ' + escapeHtml(estimate.lane) + ' resistance' + (state && estimate.buildBonus ? ' · ' + format(estimate.buildBonus) + '% supported damage bonuses' : '') : '') + '</span>' + (estimate && weaponDamageBreakdown(estimate) ? '<p class="mt-2 text-xs font-bold leading-5 text-purple-200">Applied: ' + escapeHtml(weaponDamageBreakdown(estimate)) + ' = +' + escapeHtml(format(estimate.buildBonus, 1)) + '%</p>' : '') + (comparison ? '<p class="mt-2 text-xs font-bold leading-5 text-cyan-200">' + escapeHtml(comparison) + '</p>' : '') + '<p class="mt-2 text-xs leading-5 ' + (fixed ? 'text-amber-300' : 'text-neutral-400') + '">' + escapeHtml(requirement) + '</p>' + (!equippedNow && state && !fixed ? '<button type="button" class="r2m-preview mt-2 rounded-md border border-cyan-800 px-3 py-1.5 text-xs font-black text-cyan-200" data-category="' + escapeHtml(activeCategory) + '" data-source="' + escapeHtml(item.source_id) + '">Preview one-slot swap</button> ' : '') + '<a href="' + escapeHtml(document.getElementById('r2m-open-builder').getAttribute('href')) + '" class="mt-2 inline-flex rounded-md border border-purple-700 px-3 py-1.5 text-xs font-black text-purple-200 hover:border-purple-400">Open in Builder</a></div></div>'
        + (estimate ? weaponStatsHtml(estimate, currentWeaponEstimate && !equippedNow ? currentWeaponEstimate : null) : '') + '</article>';
    }).join('');
    target.querySelectorAll('.r2m-preview').forEach(function (button) {
      button.addEventListener('click', function () {
        var category = button.dataset.category;
        var item = bySource(DATA[category], button.dataset.source);
        if (!item) return;
        previewReplacement = {category:category, item:item};
        renderFullBuildOverview();
        document.getElementById('r2m-full-build').scrollIntoView({behavior:'smooth', block:'start'});
      });
    });
  }

  function loadBuild(token) {
    if (!token) {
      state = null; buildName = 'Manual Mode (No Build)';
      showManualWeaponControl(true);
      var manualBuilder = new URL(root.dataset.builderUrl, window.location.origin);
      manualBuilder.searchParams.delete('load');
      document.getElementById('r2m-open-builder').href = manualBuilder.pathname + manualBuilder.search;
      var manualUrl = new URL(window.location.href); manualUrl.searchParams.delete('build');
      window.history.replaceState({}, '', manualUrl.pathname + manualUrl.search + manualUrl.hash);
      renderResults(); return Promise.resolve();
    }
    return api('/api/r2/builds/' + encodeURIComponent(token) + '/').then(function (payload) {
      if (!payload.build || !payload.build.state || payload.build.game_build_id !== BUILD_ID) throw new Error('This saved build belongs to a different Remnant 2 data release.');
      state = payload.build.state;
      normalizeBuildTraits();
      buildName = payload.build.name || 'Saved build';
      showManualWeaponControl(false);
      root.dataset.buildToken = token;
      var builder = new URL(root.dataset.builderUrl, window.location.origin);
      builder.searchParams.set('load', token);
      document.getElementById('r2m-open-builder').href = builder.pathname + builder.search;
      var pageUrl = new URL(window.location.href); pageUrl.searchParams.set('build', token);
      window.history.replaceState({}, '', pageUrl.pathname + pageUrl.search + pageUrl.hash);
      renderResults();
    }).catch(function (error) {
      document.getElementById('r2m-notice').textContent = error.message || 'The selected build could not be loaded.';
    });
  }
  function loadBuildChoices() {
    return api('/api/r2/builds/').then(function (payload) {
      var select = document.getElementById('r2m-build');
      var active = root.dataset.buildToken || '';
      var builds = payload.builds || [];
      select.innerHTML = '<option value="">Manual Mode (No Build)</option>' + (builds.length ? '<optgroup label="Saved Builds">' + builds.map(function (build) {
        return '<option value="' + escapeHtml(build.share_token) + '"' + (build.share_token === active ? ' selected' : '') + '>' + escapeHtml(build.name + (build.primary_arch ? ' · ' + build.primary_arch : '')) + '</option>';
      }).join('') + '</optgroup>' : '');
      window.QuestLogCombobox && window.QuestLogCombobox.refresh(select);
    }).catch(function () { /* Guests retain the manual baseline. */ });
  }

  if (serverRuntime) {
    module.exports = function (context) {
      DATA = context.data;
      state = context.state;
      boss = context.boss || {};
      runtimeOptions = context.options || {};
      root.dataset.encounterType = context.encounterType || 'bosses';
      var weapons = ['main', 'secondary', 'melee'].map(function(slot) {
        runtimeOptions.slot = slot;
        var selected = (state.weapons || {})[slot] || {};
        var item = bySource(DATA.weapons, selected.weapon);
        if (!item) return {slot:slot, weapon:null};
        var mod = bySource(DATA.mods, item.fixed_mod_source_id || selected.mod);
        return {slot:slot, weapon:{source_id:item.source_id,name:item.name},
          estimate:weaponEstimate(item),
          status:targetStatusModel(item),
          mod:mod ? {source_id:mod.source_id,name:mod.name,hit:powerScaledEffectHit('mods',mod)} : null};
      });
      function selectedItem(category, id) {
        return bySource(DATA[category], id);
      }
      var equipped = {
        armor:Object.keys(state.armor || {}).map(function(slot) {
          return {slot:slot,item:selectedItem('armor',state.armor[slot])};
        }),
        amulet:selectedItem('amulets',state.amulet),
        relic:selectedItem('relics',state.relic),
        rings:(state.rings || []).map(function(id) { return selectedItem('rings',id); }),
        fragments:(state.fragments || []).map(function(id) { return selectedItem('fragments',id); }),
        archetypes:selectedArchetypes().map(function(row) {
          var level=(state.archetype_levels || {})[row.slot];
          return {slot:row.slot,item:row.item,level:level,
            skill:bySource(row.item.skills,(state.skills || {})[row.slot]),
            active_perks:(row.item.perks || []).filter(function(perk) { return perkActiveInSlot(perk,row.slot,level); })};
        }),
        traits:Object.keys(state.traits || {}).map(function(id) {
          return {item:selectedItem('traits',id),rank:state.traits[id]};
        })
      };
      return {weapons:weapons, equipped:equipped, encounter:encounterScaling(),
        assumptions:{scenario:runtimeOptions.scenario || 'static',status_count:runtimeOptions.status_count == null ? 'auto' : runtimeOptions.status_count},
        limitations:['Same supported effect model as QuestLog matchup; not a full combat simulation.',
          'Burst output is an ideal index, not sustained DPS; unknown effects are not invented.']};
    };
    return;
  }

  renderTabs();
  Promise.all([
    api('/api/r2/weapons/'), api('/api/r2/mods/'), api('/api/r2/mutators/'),
    api('/api/r2/amulets/'), api('/api/r2/rings/'), api('/api/r2/relics/'),
    api('/api/r2/archetypes/'), api('/api/r2/armor/'), api('/api/r2/relic-fragments/'),
    api('/api/r2/traits/'), api('/api/r2/prisms/'), api('/api/r2/systems/'), loadBuildChoices()
  ]).then(function (payloads) {
    DATA.weapons = payloads[0].weapons || [];
    DATA.mods = payloads[1].mods || [];
    DATA.mutators = payloads[2].mutators || [];
    DATA.amulets = payloads[3].amulets || [];
    DATA.rings = payloads[4].rings || [];
    DATA.relics = payloads[5].relics || [];
    DATA.archetypes = payloads[6].archetypes || [];
    DATA.armor = payloads[7].armor || [];
    DATA.fragments = payloads[8].fragments || [];
    DATA.traits = payloads[9].traits || [];
    DATA.prisms = payloads[10] || null;
    DATA.systems = payloads[11] || null;
    renderManualWeaponChoices(false);
    document.getElementById('r2m-notice').innerHTML = '<strong class="text-white">Saved encounter context applied.</strong> Difficulty, World Level, Power Level, and party size carry over from the build. Difficulty and extracted world/party coefficients feed the scaled-health and enemy-damage preview; Power Level is reserved for effects with an explicit per-Power-Level input and never silently multiplies normal weapon damage.';
    return loadBuild(root.dataset.buildToken || '');
  }).catch(function () {
    document.getElementById('r2m-notice').textContent = 'The matchup datasets could not be loaded.';
  });

  document.getElementById('r2m-build').addEventListener('change', function (event) { loadBuild(event.target.value); });
  document.getElementById('r2m-manual-weapon').addEventListener('change', function (event) {
    manualWeaponSourceId = event.target.value;
    renderResults();
  });
  document.getElementById('r2m-slot').addEventListener('change', function () {
    renderManualWeaponChoices(true);
    renderResults();
  });
  ['r2m-focus','r2m-metric','r2m-scenario','r2m-status-count'].forEach(function (id) {
    document.getElementById(id).addEventListener('change', renderResults);
  });
}());
