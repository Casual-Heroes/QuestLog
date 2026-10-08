(() => {
  'use strict';

  const CATALOG_URL = '/api/soulslike/nrftw/builder/catalog/';
  const CALCULATE_URL = '/api/soulslike/nrftw/builder/calculate/';
  const BUILDS_URL = '/api/soulslike/nrftw/builds/';
  const PROGRESSION_BASE = '/api/soulslike/nrftw/builder/weapons/';
  const NON_PLAYER_RUNE_IDS = new Set([
    '188065174498153963', '565977864064423183', '959019902052665792',
    '1524758168645108249', '2160606268309502004', '2521376681474687373',
    '2732087268654029007', '3876313629377318510', '4341968543321769936',
    '4408421902141782894', '4436657265679010306', '4509037407149065910',
  ]);
  const CHARACTER_ATTRIBUTES = [
    ['health', 'Health'], ['stamina', 'Stamina'],
    ['strength', 'Strength'], ['dexterity', 'Dexterity'],
    ['intelligence', 'Intelligence'], ['faith', 'Faith'],
    ['focus', 'Focus'], ['equip_load', 'Equip Load'],
  ];
  const STAT_LABELS = {
    '0':'Damage', '1':'Poise damage', '2':'Stamina cost',
    '3':'Focus gain', '4':'Weight', '5':'Durability',
    '10':'Stagger', '11':'Critical chance', '12':'Critical damage',
  };
  const ARMOR_STAT_LABELS = {
    armor:'Armor', poise_defense:'Poise defense', weight:'Weight',
    durability:'Durability', fire_defense:'Fire defense',
    cold_defense:'Cold defense', lightning_defense:'Lightning defense',
    plague_defense:'Plague defense', focus_gain:'Focus gain',
    stamina_regeneration:'Stamina regeneration',
  };
  const OFFHAND_STAT_LABELS = {
    shield_armor:'Shield armor', poise_defense:'Poise defense',
    weight:'Weight', focus_gain_on_block:'Focus gain on block',
    poise_damage_on_block:'Poise damage on block', durability:'Durability',
    attack_stamina_cost:'Attack stamina cost', focus_gain_on_hit:'Focus gain on hit',
  };
  const RING_STAT_LABELS = {
    fire_damage_taken:'Fire damage taken', cold_damage_taken:'Cold damage taken',
    lightning_damage_taken:'Lightning damage taken', plague_damage_taken:'Plague damage taken',
    durability:'Durability',
  };
  const GEM_TARGETS = {
    weapon_0:{context:0, label:'Weapon Set 1'}, shield_0:{context:1, label:'Shield Set 1'},
    weapon_1:{context:0, label:'Weapon Set 2'}, shield_1:{context:1, label:'Shield Set 2'},
    weapon_2:{context:0, label:'Weapon Set 3'}, shield_2:{context:1, label:'Shield Set 3'},
    armor_body:{context:3, label:'Body Armor'}, armor_helm:{context:4, label:'Helmet'},
    armor_legs:{context:5, label:'Leg Armor'}, armor_gloves:{context:6, label:'Gloves'},
  };
  const RARITY_RULES = {
    common:{label:'Common', gemSlots:4, description:'Four gem slots and no magical enchantments.'},
    rare:{label:'Rare', gemSlots:1, description:'One gem slot and up to three magical enchantments.'},
    plagued:{label:'Plagued', gemSlots:1, description:'One gem slot, positive enchantments, and one mandatory negative enchantment.'},
    unique:{label:'Unique', gemSlots:1, description:'One gem slot with fixed exclusive enchantments.'},
  };
  const defaultSet = () => ({weapon:'', level:1, offhand:'', runes:['','','','']});
  const defaultArmor = () => ({helm:'', body:'', gloves:'', legs:''});
  const defaultArmorLevels = () => ({helm:1, body:1, gloves:1, legs:1});
  const defaultRingRolls = () => [[], [], []];
  const defaultGems = () => Object.fromEntries(
    Object.keys(GEM_TARGETS).map(key => [key, ['', '', '', '']]),
  );
  const defaultRarities = () => Object.fromEntries(
    Object.keys(GEM_TARGETS).map(key => [key, 'common']),
  );
  const defaultCharacter = () => ({
    level:30,
    attributes:Object.fromEntries(CHARACTER_ATTRIBUTES.map(([key]) => [key, 10])),
  });
  let catalog = null;
  let initialization = null;
  let builderVisible = false;
  let activeSet = 0;
  let sectionMode = 'armament';
  let pickerType = 'weapons';
  let pickerFilter = '';
  let pickerRarity = '';
  let pickerSlot = {kind:'weapon', index:0};
  let pickerIconObserver = null;
  let state = {id:null, shareToken:'', historyPublic:false, sourceSnapshot:'', sourceStatus:'current', tag:'pve', runMode:'leveling', echoes:[], character:defaultCharacter(), sets:[defaultSet(), defaultSet(), defaultSet()], armor:defaultArmor(), armorLevels:defaultArmorLevels(), rings:['','',''], ringRolls:defaultRingRolls(), utility:['','','',''], rarities:defaultRarities(), gems:defaultGems()};
  const progressionCache = new Map();
  let calculationTimer = null;
  let calculationSequence = 0;
  let latestCalculation = null;
  let latestCalculationKey = '';

  const byId = id => document.getElementById(id);
  const itemById = (rows, id) => rows.find(row => row.id === id);
  const offhandById = id => itemById(catalog.shields, id) || itemById(catalog.quivers, id);

  function syncNrftwHistoryButton() {
    const button = byId('build-history-button');
    if (button && builderVisible) button.classList.toggle('hidden', !state.shareToken);
    window.syncCurrentBuildDeleteButton?.();
  }

  function setPickerType(nextType) {
    if (pickerType === nextType) return;
    pickerType = nextType;
    pickerFilter = '';
    pickerRarity = '';
    const search = byId('nrftw-picker-search');
    if (search) search.value = '';
  }

  function openEquipmentPicker() {
    const picker = byId('nrftw-equipment-picker');
    if (!picker) return;
    document.body.classList.add('nrftw-picker-open');
    picker.classList.remove('hidden');
    window.setTimeout(() => byId('nrftw-picker-search')?.focus(), 0);
  }

  function closeEquipmentPicker() {
    document.body.classList.remove('nrftw-picker-open');
    byId('nrftw-equipment-picker')?.classList.add('hidden');
  }

  function playerLabel(value) {
    const special = {
      one_handed_melee:'One-Handed Melee', two_handed_melee:'Two-Handed Melee',
      ranged_main_hand:'Ranged Main Hand', off_hand:'Off Hand',
      equip_load:'Equip Load',
    };
    const key = String(value || '');
    if (special[key]) return special[key];
    return key.replaceAll('_', ' ').replace(/\b\w/g, letter => letter.toUpperCase());
  }

  function numberText(value, digits = 2) {
    if (value == null || Number.isNaN(Number(value))) return 'Unknown';
    return Number(value).toLocaleString(undefined, {maximumFractionDigits:digits});
  }

  function statValueText(statType, value) {
    if (value == null) return 'Unknown';
    if (statType === '11' || statType === '12') return `${numberText(Number(value) * 100, 1)}%`;
    return numberText(value);
  }

  function runeActionSummary(rune) {
    const schools = new Map((catalog?.damage_schools || []).map(row => [row.value, playerLabel(row.name)]));
    const strikes = (rune?.actions || []).flatMap(action => [
      ...(action.damage || []),
      ...(action.spawned_payloads || []).flatMap(payload => payload.damage || []),
    ]).filter(row => Number(row.base_damage));
    if (!strikes.length) return '';
    return [...new Set(strikes.map(row => `${numberText(row.base_damage)}× ${schools.get(row.damage_school) || 'action'} payload`))].join(', ');
  }

  function requirementSummary(weapon) {
    return (weapon?.requirements || []).map(row => `${playerLabel(row.attribute).slice(0, 3).toUpperCase()} ${row.value}`).join(' · ');
  }

  function conciseRuneDescription(rune) {
    const raw = rune?.presentation?.description?.locales?.en || '';
    const plain = String(raw).replace(/<[^>]*>/g, '').replace(/\s+/g, ' ').trim();
    if (!plain) return '';
    const concise = plain.replace(/^Slot this Rune into a Utility Slot to gain the .+? Spell\.\s*/i, '').trim();
    const name = rune?.presentation?.name?.locales?.en || '';
    return concise || (name ? `Grants the ${name} spell.` : '');
  }

  async function enrichRuneDescriptions() {
    if (!catalog?.runes?.some(row => !row.description)) return;
    const manifestResponse = await fetch('/api/soulslike/data/manifest/', {credentials:'same-origin'});
    if (!manifestResponse.ok) return;
    const manifest = await manifestResponse.json();
    const datasetUrl = manifest?.datasets?.nrftw_modifiers?.url;
    if (!datasetUrl) return;
    const modifierResponse = await fetch(datasetUrl, {credentials:'same-origin'});
    if (!modifierResponse.ok) return;
    const modifierData = await modifierResponse.json();
    const descriptions = new Map((modifierData.runes || []).map(rune => [String(rune.id), conciseRuneDescription(rune)]));
    catalog.runes.forEach(rune => {
      if (!rune.description) rune.description = descriptions.get(rune.id) || '';
    });
    renderAll();
  }

  function setNotice(message, error = false) {
    const notice = byId('nrftw-builder-notice');
    if (!notice) return;
    notice.textContent = message;
    notice.className = error
      ? 'rounded border border-red-800/50 bg-red-950/20 px-3 py-2 text-[10px] leading-5 text-red-300'
      : 'rounded border border-amber-700/30 bg-amber-900/20 px-3 py-2 text-[10px] leading-5 text-amber-400';
  }

  async function readJsonResponse(response, fallbackMessage) {
    const body = await response.text();
    try {
      return JSON.parse(body);
    } catch (_error) {
      const status = response.status ? `HTTP ${response.status}` : 'server error';
      throw new Error(`${fallbackMessage} (${status}). Please refresh and try again.`);
    }
  }

  function progressionFor(itemId) {
    if (!itemId) return Promise.resolve(null);
    if (!progressionCache.has(itemId)) {
      progressionCache.set(itemId, fetch(`${PROGRESSION_BASE}${encodeURIComponent(itemId)}/`, {credentials:'same-origin'}).then(async response => {
        const payload = await readJsonResponse(response, 'Could not load weapon progression');
        if (!response.ok) throw new Error(payload.error || 'Progression unavailable');
        return payload;
      }));
    }
    return progressionCache.get(itemId);
  }

  function slotIcon(kind) {
    const icon = document.createElement('span');
    icon.className = 'flex h-8 w-8 shrink-0 items-center justify-center rounded bg-neutral-800 text-gray-600';
    const glyph = document.createElement('i');
    glyph.className = kind === 'offhand' ? 'fas fa-shield-halved' : kind === 'armor' ? 'fas fa-shirt' : kind === 'ring' ? 'fas fa-ring' : kind === 'echo' ? 'fas fa-wand-magic-sparkles' : ['rune', 'utility', 'gem'].includes(kind) ? 'fas fa-gem' : 'fas fa-khanda';
    glyph.setAttribute('aria-hidden', 'true');
    icon.appendChild(glyph);
    return icon;
  }

  function equipmentIcon(kind, selected = null, defer = false) {
    if (!selected?.image_url) return slotIcon(kind);
    const image = document.createElement('img');
    image.alt = '';
    image.loading = 'lazy';
    image.className = 'h-8 w-8 shrink-0 rounded bg-neutral-900 object-contain p-0.5';
    image.addEventListener('error', () => image.replaceWith(slotIcon(kind)), {once:true});
    if (defer && pickerIconObserver) {
      image.dataset.src = selected.image_url;
      pickerIconObserver.observe(image);
    } else {
      image.src = selected.image_url;
    }
    return image;
  }

  function normalizedRarity(item, requested = '') {
    if (item?.is_unique) return 'unique';
    return ['common', 'rare', 'plagued'].includes(requested) ? requested : 'common';
  }

  function gemSocketCapacity(targetKey) {
    return RARITY_RULES[state.rarities?.[targetKey]]?.gemSlots || 1;
  }

  function loadRarityRules(rows) {
    (Array.isArray(rows) ? rows : []).forEach(row => {
      const key = String(row?.key || '').toLowerCase();
      if (!Object.hasOwn(RARITY_RULES, key)) return;
      RARITY_RULES[key] = {
        ...RARITY_RULES[key],
        ...row,
        gemSlots:Math.max(0, Math.min(4, Number(row.gem_slots) || 0)),
      };
    });
    const filter = byId('nrftw-picker-rarity-filter');
    if (filter) {
      filter.replaceChildren(
        new Option('All rarities', ''),
        ...Object.entries(RARITY_RULES).map(([key, rule]) => new Option(rule.label, key)),
      );
    }
    const host = byId('nrftw-rarity-rules');
    if (!host) return;
    host.replaceChildren();
    const styles = {
      common:'border-neutral-800 bg-neutral-950 text-gray-100',
      rare:'border-blue-900/60 bg-blue-950/10 text-blue-300',
      plagued:'border-violet-900/60 bg-violet-950/10 text-violet-300',
      unique:'border-amber-900/60 bg-amber-950/10 text-amber-300',
    };
    Object.entries(RARITY_RULES).forEach(([key, rule]) => {
      const card = document.createElement('div');
      card.className = `rounded border p-2 ${styles[key]}`;
      const label = document.createElement('strong');
      label.className = 'block';
      label.textContent = rule.label;
      const description = document.createElement('span');
      description.className = 'block text-gray-500';
      description.textContent = rule.description;
      card.append(label, description);
      host.appendChild(card);
    });
  }

  function setEquipmentRarity(targetKey, rarity, item) {
    state.rarities[targetKey] = normalizedRarity(item, rarity);
    const capacity = gemSocketCapacity(targetKey);
    state.gems[targetKey] = (state.gems[targetKey] || ['', '', '', ''])
      .map((gemId, index) => index < capacity ? gemId : '');
  }

  function equipmentSlot({kind, index, runeIndex = null, label, selected, detail = '', level = null, rarityTarget = null}) {
    const slot = document.createElement('div');
    slot.className = `sl-equip-slot ${selected ? 'filled' : ''}`;
    const isActive = pickerSlot.kind === kind && pickerSlot.index === index && pickerSlot.runeIndex === runeIndex;
    slot.classList.toggle('active', isActive);
    slot.tabIndex = 0;
    slot.setAttribute('role', 'button');
    slot.setAttribute('aria-label', `${label}: ${selected?.name || 'Empty'}`);
    slot.appendChild(equipmentIcon(kind, selected));

    const body = document.createElement('div');
    body.className = 'min-w-0 flex-1';
    const heading = document.createElement('div');
    heading.className = 'sl-slot-name';
    heading.textContent = label;
    const value = document.createElement('div');
    value.className = selected ? 'sl-slot-item truncate' : 'sl-slot-empty truncate';
    value.textContent = selected?.name || 'Empty';
    body.append(heading, value);
    if (detail) {
      const meta = document.createElement('div');
      meta.className = 'mt-0.5 whitespace-normal text-[9px] leading-4 text-gray-600';
      meta.textContent = detail;
      meta.title = detail;
      body.appendChild(meta);
    }
    slot.appendChild(body);
    const controls = document.createElement('div');
    controls.className = 'nrftw-slot-controls';

    if (level !== null && selected) {
      const levelSelect = document.createElement('select');
      levelSelect.setAttribute('data-native-select', '');
      levelSelect.className = 'rounded border border-neutral-700 bg-neutral-900 px-1.5 py-1 text-[10px] font-bold text-amber-400';
      levelSelect.setAttribute('aria-label', `${label} item level`);
      for (let value = 1; value <= 30; value += 1) {
        const option = document.createElement('option');
        option.value = String(value);
        option.textContent = `+${value}`;
        levelSelect.appendChild(option);
      }
      levelSelect.value = String(level);
      levelSelect.addEventListener('click', event => event.stopPropagation());
      levelSelect.addEventListener('change', event => {
        if (kind === 'armor') {
          state.armorLevels[index] = Math.max(1, Math.min(30, Number(event.target.value) || 1));
        } else {
          state.sets[index].level = Math.max(1, Math.min(30, Number(event.target.value) || 1));
        }
        renderAll();
      });
      controls.appendChild(levelSelect);
    }

    if (rarityTarget && selected) {
      const selectedRarity = normalizedRarity(selected, state.rarities[rarityTarget]);
      const rarityRule = RARITY_RULES[selectedRarity];
      const rarityMeta = document.createElement('div');
      rarityMeta.className = 'mt-0.5 whitespace-normal text-[9px] leading-4 text-cyan-500';
      rarityMeta.textContent = rarityRule?.description || '';
      body.appendChild(rarityMeta);
      const raritySelect = document.createElement('select');
      raritySelect.setAttribute('data-native-select', '');
      raritySelect.className = 'rounded border border-neutral-700 bg-neutral-900 px-1.5 py-1 text-[10px] font-bold text-cyan-300';
      raritySelect.setAttribute('aria-label', `${label} rarity`);
      (selected.rarity_options || ['common', 'rare', 'plagued']).forEach(rarity => {
        raritySelect.appendChild(new Option(RARITY_RULES[rarity]?.label || playerLabel(rarity), rarity));
      });
      raritySelect.value = selectedRarity;
      raritySelect.title = RARITY_RULES[raritySelect.value]?.description || '';
      raritySelect.disabled = Boolean(selected.is_unique);
      raritySelect.addEventListener('click', event => event.stopPropagation());
      raritySelect.addEventListener('change', event => {
        setEquipmentRarity(rarityTarget, event.target.value, selected);
        renderAll();
      });
      controls.appendChild(raritySelect);
    }

    if (selected) {
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'sl-unequip-button';
      remove.innerHTML = '<i class="fas fa-times" aria-hidden="true"></i><span class="sr-only">Remove</span>';
      remove.addEventListener('click', event => {
        event.stopPropagation();
        clearSlot(kind, index, runeIndex);
      });
      controls.appendChild(remove);
    }

    if (controls.childElementCount) {
      slot.classList.add('nrftw-controlled-slot');
      slot.appendChild(controls);
    }

    const choose = () => selectSlot(kind, index, runeIndex);
    slot.addEventListener('click', choose);
    slot.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        choose();
      }
    });
    return slot;
  }

  function compatibleRuneDetail(rune, weapon) {
    if (!rune || !weapon) return '';
    const compatible = rune.compatible_weapon_classes || [];
    const compatibility = !compatible.length ? 'Compatibility unlisted' : compatible.includes(weapon.weapon_class_id) ? 'Compatible' : 'Weapon class warning';
    return [runeActionSummary(rune), compatibility].filter(Boolean).join(' · ');
  }

  function inlineGemSockets(targetKey) {
    const capacity = gemSocketCapacity(targetKey);
    const selectedCount = (state.gems[targetKey] || []).slice(0, capacity).filter(Boolean).length;
    const panel = document.createElement('div');
    panel.className = 'ml-3 border-l border-cyan-900/50 py-1.5 pl-3';
    const heading = document.createElement('div');
    heading.className = 'mb-1.5 flex items-center justify-between text-[9px] uppercase tracking-[.16em] text-cyan-500';
    const label = document.createElement('span');
    label.textContent = 'Gem infusions';
    const count = document.createElement('span');
    count.className = 'normal-case tracking-normal text-gray-600';
    count.textContent = `${selectedCount} / ${capacity}`;
    heading.append(label, count);
    panel.appendChild(heading);

    const slots = document.createElement('div');
    slots.className = capacity > 1 ? 'grid grid-cols-2 gap-1.5' : 'grid grid-cols-1 gap-1.5';
    for (let slotIndex = 0; slotIndex < capacity; slotIndex += 1) {
      const gemId = state.gems[targetKey]?.[slotIndex] || '';
      const gem = itemById(catalog.gems, gemId);
      const row = document.createElement('div');
      const active = pickerType === 'gems' && pickerSlot.kind === 'gem'
        && pickerSlot.index === targetKey && pickerSlot.runeIndex === slotIndex;
      row.className = `flex min-w-0 items-center rounded border ${active ? 'border-cyan-500 bg-cyan-950/20' : 'border-neutral-800 bg-neutral-950/60'}`;
      const choose = document.createElement('button');
      choose.type = 'button';
      choose.className = 'flex min-w-0 flex-1 items-center gap-2 p-1.5 text-left';
      choose.setAttribute('aria-label', `${GEM_TARGETS[targetKey]?.label || 'Equipment'} gem slot ${slotIndex + 1}: ${gem?.name || 'Empty'}`);
      choose.appendChild(equipmentIcon('gem', gem));
      const copy = document.createElement('span');
      copy.className = 'min-w-0';
      const name = document.createElement('span');
      name.className = gem ? 'block truncate text-[10px] font-bold text-cyan-100' : 'block truncate text-[10px] italic text-gray-600';
      name.textContent = gem?.name || `Empty gem slot ${slotIndex + 1}`;
      copy.appendChild(name);
      const effectText = gemEffect(gem, targetKey)?.description || '';
      if (effectText) {
        const effect = document.createElement('span');
        effect.className = 'block truncate text-[9px] text-gray-500';
        effect.textContent = effectText;
        effect.title = effectText;
        copy.appendChild(effect);
      }
      choose.appendChild(copy);
      choose.addEventListener('click', () => {
        selectSlot('gem', targetKey, slotIndex);
      });
      row.appendChild(choose);
      if (gem) {
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'mr-1 rounded p-1.5 text-gray-600 hover:text-red-400';
        remove.innerHTML = '<i class="fas fa-times" aria-hidden="true"></i><span class="sr-only">Remove gem</span>';
        remove.addEventListener('click', () => {
          state.gems[targetKey][slotIndex] = '';
          renderAll();
        });
        row.appendChild(remove);
      }
      slots.appendChild(row);
    }
    panel.appendChild(slots);
    return panel;
  }

  function renderArmaments() {
    const weaponHost = byId('nrftw-weapon-slots');
    const offhandHost = byId('nrftw-offhand-slots');
    weaponHost.replaceChildren();
    offhandHost.replaceChildren();
    state.sets.forEach((set, index) => {
      const weapon = itemById(catalog.weapons, set.weapon);
      const offhand = offhandById(set.offhand);
      const weaponGroup = document.createElement('div');
      weaponGroup.appendChild(equipmentSlot({
        kind:'weapon', index, label:`Main Hand ${index + 1}`,
        selected:weapon, detail:weapon ? `${playerLabel(weapon.weapon_class || 'Weapon')} · ${playerLabel(weapon.hand_type || 'Unknown hand type')}` : '',
        level:set.level,
        rarityTarget:`weapon_${index}`,
      }));
      if (weapon) weaponGroup.appendChild(inlineGemSockets(`weapon_${index}`));
      weaponHost.appendChild(weaponGroup);
      const offhandGroup = document.createElement('div');
      offhandGroup.appendChild(equipmentSlot({
        kind:'offhand', index, label:`Off Hand ${index + 1}`,
        selected:offhand, detail:offhand ? (offhand.shield_class || 'Quiver') : '',
        rarityTarget:itemById(catalog.shields, set.offhand) ? `shield_${index}` : null,
      }));
      if (itemById(catalog.shields, set.offhand)) {
        offhandGroup.appendChild(inlineGemSockets(`shield_${index}`));
      }
      offhandHost.appendChild(offhandGroup);
    });
  }

  function renderCombatRunes() {
    const host = byId('nrftw-combat-rune-slots');
    host.replaceChildren();
    const set = state.sets[activeSet];
    byId('nrftw-active-set-label').textContent = `Set ${activeSet + 1} · ${set.runes.filter(Boolean).length} / 4`;
    const weapon = itemById(catalog.weapons, set.weapon);
    set.runes.forEach((runeId, runeIndex) => {
      const rune = itemById(catalog.runes, runeId);
      host.appendChild(equipmentSlot({
        kind:'rune', index:activeSet, runeIndex, label:`Rune ${runeIndex + 1}`,
        selected:rune, detail:compatibleRuneDetail(rune, weapon),
      }));
    });
  }

  function renderArmorAndRings() {
    const armorHost = byId('nrftw-armor-slots');
    armorHost.replaceChildren();
    const labels = {helm:'Helm', body:'Body Armor', gloves:'Gloves', legs:'Leg Armor'};
    Object.entries(labels).forEach(([slotKey, label]) => {
      const selected = itemById(catalog.armor, state.armor[slotKey]);
      const armorGroup = document.createElement('div');
      armorGroup.appendChild(equipmentSlot({
        kind:'armor', index:slotKey, label,
        selected,
        detail:selected ? [playerLabel(selected.armor_class), craftingText(selected)].filter(Boolean).join(' · ') : '',
        level:state.armorLevels[slotKey],
        rarityTarget:`armor_${slotKey}`,
      }));
      if (selected) armorGroup.appendChild(inlineGemSockets(`armor_${slotKey}`));
      armorHost.appendChild(armorGroup);
    });
    byId('nrftw-armor-empty')?.classList.toggle('hidden', catalog.armor.length > 0);

    const ringHost = byId('nrftw-ring-slots');
    ringHost.replaceChildren();
    state.rings.forEach((ringId, index) => {
      const selected = itemById(catalog.rings, ringId);
      ringHost.appendChild(equipmentSlot({
        kind:'ring', index, label:`Ring ${index + 1}`,
        selected,
        detail:selected ? craftingText(selected) : '',
      }));
    });
    byId('nrftw-rings-empty')?.classList.toggle('hidden', catalog.rings.length > 0);
  }

  function gemTargetItem(targetKey) {
    if (targetKey.startsWith('weapon_')) {
      const index = Number(targetKey.split('_')[1]);
      return itemById(catalog.weapons, state.sets[index]?.weapon);
    }
    if (targetKey.startsWith('shield_')) {
      const index = Number(targetKey.split('_')[1]);
      return itemById(catalog.shields, state.sets[index]?.offhand);
    }
    const slot = targetKey.replace('armor_', '');
    return itemById(catalog.armor, state.armor[slot]);
  }

  function gemEffect(gem, targetKey) {
    const context = GEM_TARGETS[targetKey]?.context;
    return (gem?.effects || []).find(effect => effect.context_id === context);
  }

  function renderGems() {
    const host = byId('nrftw-gem-targets');
    if (!host) return;
    host.replaceChildren();
    const availableTargets = Object.entries(GEM_TARGETS).filter(([key]) => gemTargetItem(key));
    byId('nrftw-gems-empty')?.classList.toggle('hidden', availableTargets.length > 0);
    availableTargets.forEach(([targetKey, target]) => {
      const equipment = gemTargetItem(targetKey);
      const group = document.createElement('section');
      group.className = 'rounded border border-neutral-800 bg-neutral-950/60 p-2';
      const heading = document.createElement('div');
      heading.className = 'mb-2 flex items-center gap-2';
      heading.appendChild(equipmentIcon(
        targetKey.startsWith('weapon_') ? 'weapon' : targetKey.startsWith('shield_') ? 'offhand' : 'armor',
        equipment,
      ));
      const copy = document.createElement('div');
      copy.className = 'min-w-0';
      const name = document.createElement('div');
      name.className = 'truncate text-xs font-bold text-white';
      name.textContent = equipment.name;
      const placement = document.createElement('div');
      placement.className = 'text-[9px] text-cyan-400';
      const rarity = state.rarities[targetKey] || 'common';
      const capacity = gemSocketCapacity(targetKey);
      placement.textContent = `${target.label} · ${RARITY_RULES[rarity]?.label || playerLabel(rarity)} · ${capacity} gem slot${capacity === 1 ? '' : 's'}`;
      copy.append(name, placement);
      heading.appendChild(copy);
      group.appendChild(heading);
      const slots = document.createElement('div');
      slots.className = 'grid grid-cols-1 gap-1.5 sm:grid-cols-2';
      (state.gems[targetKey] || []).slice(0, capacity).forEach((gemId, slotIndex) => {
        const gem = itemById(catalog.gems, gemId);
        slots.appendChild(equipmentSlot({
          kind:'gem', index:targetKey, runeIndex:slotIndex,
          label:`Gem ${slotIndex + 1}`, selected:gem,
          detail:gemEffect(gem, targetKey)?.description || '',
        }));
      });
      group.appendChild(slots);
      host.appendChild(group);
    });
  }

  function renderSection() {
    document.querySelectorAll('[data-nrftw-section]').forEach(button => button.classList.toggle('active', button.dataset.nrftwSection === sectionMode));
    byId('nrftw-armament-panel')?.classList.toggle('hidden', sectionMode !== 'armament');
    byId('nrftw-armor-panel')?.classList.toggle('hidden', sectionMode !== 'armor');
    byId('nrftw-rings-panel')?.classList.toggle('hidden', sectionMode !== 'rings');
    byId('nrftw-combat-panel')?.classList.toggle('hidden', sectionMode !== 'combat');
    byId('nrftw-utility-panel')?.classList.toggle('hidden', sectionMode !== 'utility');
    byId('nrftw-gems-panel')?.classList.toggle('hidden', sectionMode !== 'gems');
  }

  function renderCharacterStats() {
    const rules = catalog.character || {};
    const levelCap = Number(rules.release_level_cap) || 30;
    const pointsPerLevel = Number(rules.attribute_points_per_level) || 3;
    const baseAttribute = Number(rules.base_attribute) || 10;
    const level = Math.max(1, Math.min(levelCap, Number(state.character?.level) || 1));
    state.character.level = level;
    state.character.attributes = state.character.attributes || {};
    CHARACTER_ATTRIBUTES.forEach(([key]) => {
      state.character.attributes[key] = Math.max(baseAttribute, Math.min(100, Number(state.character.attributes[key]) || baseAttribute));
    });
    const available = (level - 1) * pointsPerLevel;
    const used = CHARACTER_ATTRIBUTES.reduce((sum, [key]) => sum + state.character.attributes[key] - baseAttribute, 0);
    byId('nrftw-character-level-cap').textContent = levelCap;
    byId('nrftw-character-points').textContent = pointsPerLevel;
    byId('nrftw-character-points-used').textContent = used;
    byId('nrftw-character-points-available').textContent = available;
    const levelInput = byId('nrftw-character-level');
    levelInput.max = String(levelCap);
    levelInput.value = String(level);
    levelInput.onchange = () => {
      state.character.level = Math.max(1, Math.min(levelCap, Number(levelInput.value) || 1));
      renderAll();
    };
    const warning = byId('nrftw-character-points-warning');
    warning.classList.toggle('hidden', used <= available);
    warning.textContent = used > available ? `Remove ${used - available} attribute points or raise the character level.` : '';
    const attributeHost = byId('nrftw-attribute-inputs');
    attributeHost.replaceChildren();
    CHARACTER_ATTRIBUTES.forEach(([key, label]) => {
      const field = document.createElement('label');
      field.className = 'text-[9px] uppercase tracking-wider text-gray-500';
      field.textContent = label;
      const input = document.createElement('input');
      input.type = 'number';
      input.min = String(baseAttribute);
      input.max = '100';
      input.inputMode = 'numeric';
      input.value = String(state.character.attributes[key]);
      input.className = 'mt-1 block w-full rounded border border-neutral-700 bg-neutral-900 px-2 py-1.5 text-sm font-bold normal-case tracking-normal text-white outline-none focus:border-amber-600';
      input.addEventListener('change', () => {
        const oldValue = state.character.attributes[key];
        const requested = Math.max(baseAttribute, Math.min(100, Number(input.value) || baseAttribute));
        const usedWithoutCurrent = used - (oldValue - baseAttribute);
        state.character.attributes[key] = Math.min(requested, baseAttribute + Math.max(0, available - usedWithoutCurrent));
        renderAll();
      });
      field.appendChild(input);
      attributeHost.appendChild(field);
    });
    const host = byId('nrftw-load-classes');
    host?.replaceChildren();
    (rules.load_classes || []).forEach(loadClass => {
      const card = document.createElement('div');
      card.className = 'rounded border border-neutral-800 bg-neutral-950 p-2';
      const threshold = loadClass.name === 'Overloaded' ? `Over ${rules.load_classes?.[2]?.threshold_percent ?? 100}%` : `Up to ${loadClass.threshold_percent}%`;
      card.innerHTML = `<strong class="text-[10px] text-white"></strong><span class="mt-0.5 block text-[9px] text-gray-600"></span>`;
      card.querySelector('strong').textContent = `${loadClass.name} load`;
      card.querySelector('span').textContent = `${threshold} · ${loadClass.stamina_percent}% stamina recovery`;
      host.appendChild(card);
    });
  }

  function renderUtilityRunes() {
    const host = byId('nrftw-utility-rune-slots');
    host.replaceChildren();
    state.utility.forEach((runeId, index) => {
      host.appendChild(equipmentSlot({
        kind:'utility', index, label:`Utility Rune ${index + 1}`,
        selected:itemById(catalog.runes, runeId),
        detail:itemById(catalog.runes, runeId)?.description || '',
      }));
    });
    const label = host.closest('.sl-panel')?.querySelector('.sl-panel-title span:last-child');
    if (label) label.textContent = `${state.utility.filter(Boolean).length} / 4`;
  }

  function renderCrucible() {
    const crucible = state.runMode === 'crucible';
    document.querySelectorAll('[data-nrftw-mode]').forEach(button => button.classList.toggle('active', button.dataset.nrftwMode === state.runMode));
    byId('nrftw-crucible-panel')?.classList.toggle('hidden', !crucible);
    document.querySelector('[data-nrftw-picker="echoes"]')?.classList.toggle('hidden', !crucible);
    const host = byId('nrftw-echo-list');
    if (!host) return;
    host.replaceChildren();
    if (!state.echoes.length) {
      const empty = document.createElement('div');
      empty.className = 'py-5 text-center text-xs text-gray-600';
      empty.textContent = 'No Crucible Echoes selected';
      host.appendChild(empty);
      return;
    }
    state.echoes.forEach(id => {
      const echo = itemById(catalog.echoes, id);
      if (!echo) return;
      const row = document.createElement('div');
      row.className = 'flex items-start gap-2 rounded-lg border border-violet-900/50 bg-violet-950/20 p-2';
      row.appendChild(equipmentIcon('echo', echo));
      const body = document.createElement('div');
      body.className = 'min-w-0 flex-1';
      const name = document.createElement('div');
      name.className = 'text-xs font-bold text-violet-100';
      name.textContent = echo.name;
      const description = document.createElement('div');
      description.className = 'mt-0.5 line-clamp-2 text-[9px] leading-4 text-gray-500';
      description.textContent = echo.description || `Rarity ${echo.rarity ?? 'unknown'}`;
      body.append(name, description);
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'p-1 text-gray-600 hover:text-red-400';
      remove.setAttribute('aria-label', `Remove ${echo.name}`);
      remove.innerHTML = '<i class="fas fa-times" aria-hidden="true"></i>';
      remove.addEventListener('click', () => { state.echoes = state.echoes.filter(value => value !== id); renderAll(); });
      row.append(body, remove);
      host.appendChild(row);
    });
  }

  function selectSlot(kind, index, runeIndex = null) {
    pickerSlot = {kind, index, runeIndex};
    if (kind === 'weapon') setPickerType('weapons');
    if (kind === 'offhand') setPickerType(itemById(catalog.quivers, state.sets[index].offhand) ? 'quivers' : 'shields');
    if (kind === 'rune') setPickerType('runes');
    if (kind === 'utility') setPickerType('utility');
    if (kind === 'armor') setPickerType('armor');
    if (kind === 'ring') setPickerType('rings');
    if (kind === 'gem') setPickerType('gems');
    if (kind === 'weapon' || kind === 'offhand' || kind === 'rune') activeSet = index;
    if (kind === 'gem' && (String(index).startsWith('weapon_') || String(index).startsWith('shield_'))) activeSet = Number(String(index).split('_')[1]);
    if (kind === 'rune') sectionMode = 'combat';
    if (kind === 'utility') sectionMode = 'utility';
    if (kind === 'gem') sectionMode = 'gems';
    renderAll();
    openEquipmentPicker();
  }

  function clearSlot(kind, index, runeIndex) {
    if (kind === 'weapon') {
      state.sets[index].weapon = '';
      state.rarities[`weapon_${index}`] = 'common';
      state.gems[`weapon_${index}`] = ['', '', '', ''];
    }
    if (kind === 'offhand') {
      state.sets[index].offhand = '';
      state.rarities[`shield_${index}`] = 'common';
      state.gems[`shield_${index}`] = ['', '', '', ''];
    }
    if (kind === 'rune') state.sets[index].runes[runeIndex] = '';
    if (kind === 'utility') state.utility[index] = '';
    if (kind === 'armor') {
      state.armor[index] = '';
      state.rarities[`armor_${index}`] = 'common';
      state.gems[`armor_${index}`] = ['', '', '', ''];
    }
    if (kind === 'ring') {
      state.rings[index] = '';
      state.ringRolls[index] = [];
    }
    if (kind === 'gem' && state.gems[index]) state.gems[index][runeIndex] = '';
    renderAll();
  }

  function pickerRows() {
    if (pickerType === 'weapons') return catalog.weapons;
    if (pickerType === 'shields') return catalog.shields;
    if (pickerType === 'quivers') return catalog.quivers;
    if (pickerType === 'armor') {
      return pickerSlot.kind === 'armor' ? catalog.armor.filter(row => row.slot === pickerSlot.index) : catalog.armor;
    }
    if (pickerType === 'rings') return catalog.rings;
    if (pickerType === 'utility') return catalog.runes.filter(row => row.utility);
    if (pickerType === 'gems') {
      if (pickerSlot.kind !== 'gem' || !GEM_TARGETS[pickerSlot.index]) return [];
      return catalog.gems.filter(row => gemEffect(row, pickerSlot.index));
    }
    if (pickerType === 'echoes') return catalog.echoes;
    return catalog.runes.filter(row => !row.utility);
  }

  function pickerMeta(row) {
    if (pickerType === 'weapons') {
      return [playerLabel(row.weapon_class), playerLabel(row.hand_type), playerLabel(row.damage_school), requirementSummary(row)].filter(Boolean).join(' · ');
    }
    if (pickerType === 'shields') return row.shield_class || 'Shield';
    if (pickerType === 'quivers') return row.description || 'Quiver';
    if (pickerType === 'armor') return [playerLabel(row.slot), playerLabel(row.armor_class)].filter(Boolean).join(' · ');
    if (pickerType === 'rings') return 'Ring';
    if (pickerType === 'echoes') return `Crucible Echo · rarity ${row.rarity ?? 'unknown'}`;
    if (pickerType === 'gems') return gemEffect(row, pickerSlot.index)?.description || 'No effect for this equipment slot';
    const classes = row.compatible_weapon_class_names || [];
    if (pickerType === 'utility') return row.description || 'Utility rune';
    return row.description || runeActionSummary(row) || 'No effect description is available for this rune.';
  }

  function runePlacement(row) {
    if (pickerType === 'gems') {
      const target = GEM_TARGETS[pickerSlot.index];
      return target
        ? `Infuses ${target.label} and applies the effect shown above.`
        : 'Select a gem slot on equipped gear first.';
    }
    if (pickerType === 'utility') return 'Inserts into one of the four Utility Rune slots.';
    if (pickerType !== 'runes') return '';
    const classes = row.compatible_weapon_class_names || [];
    const compatibility = classes.length
      ? `Fits ${classes.length} weapon ${classes.length === 1 ? 'type' : 'types'}`
      : 'Weapon compatibility not specified';
    const selectedSlot = pickerSlot.kind === 'rune' && pickerSlot.index === activeSet
      ? `rune slot ${pickerSlot.runeIndex + 1}`
      : 'the first open rune slot';
    return `Inserts into ${selectedSlot} on weapon set ${activeSet + 1}. ${compatibility}.`;
  }

  function craftingText(row) {
    const ingredients = row.crafting?.ingredients || [];
    if (!ingredients.length) return 'No crafting recipe in this build';
    const recipe = ingredients.map(ingredient => `${ingredient.name} x${ingredient.quantity}`).join(', ');
    const stations = (row.crafting?.stations || []).map(playerLabel).filter(Boolean).join(', ');
    return `Craft: ${recipe}${stations ? ` at ${stations}` : ''}`;
  }

  function craftingSummary(row) {
    return ['weapons', 'shields', 'quivers', 'armor', 'rings'].includes(pickerType) ? craftingText(row) : '';
  }

  function selectedPickerId() {
    if (pickerType === 'echoes') return '';
    if (pickerType === 'weapons') return state.sets[activeSet].weapon;
    if (pickerType === 'shields') return state.sets[activeSet].offhand;
    if (pickerType === 'quivers') return state.sets[activeSet].offhand;
    if (pickerType === 'armor') return pickerSlot.kind === 'armor' ? state.armor[pickerSlot.index] : '';
    if (pickerType === 'rings') return pickerSlot.kind === 'ring' ? state.rings[pickerSlot.index] : '';
    if (pickerType === 'utility') return pickerSlot.kind === 'utility' ? state.utility[pickerSlot.index] : '';
    if (pickerType === 'gems') return pickerSlot.kind === 'gem' ? state.gems[pickerSlot.index]?.[pickerSlot.runeIndex] || '' : '';
    return pickerSlot.kind === 'rune' ? state.sets[activeSet].runes[pickerSlot.runeIndex] : '';
  }

  function renderPicker() {
    document.querySelectorAll('[data-nrftw-picker]').forEach(button => button.classList.toggle('active', button.dataset.nrftwPicker === pickerType));
    const context = byId('nrftw-picker-context');
    const labels = {weapons:'main-hand weapon', shields:'off-hand shield', quivers:'off-hand quiver', armor:'armor piece', rings:'ring', runes:'equipment rune', utility:'utility rune', gems:'gem to review', echoes:'Crucible Echo'};
    if (pickerType === 'runes') {
      const filled = state.sets[activeSet].runes.filter(Boolean).length;
      context.textContent = `Weapon set ${activeSet + 1} · Choose a combat rune · ${filled}/4 slots filled`;
    } else if (pickerType === 'utility') {
      context.textContent = `Choose a utility rune · ${state.utility.filter(Boolean).length}/4 slots filled`;
    } else if (pickerType === 'gems') {
      context.textContent = pickerSlot.kind === 'gem'
        ? `${GEM_TARGETS[pickerSlot.index]?.label || 'Equipment'} · Select an infusion for gem slot ${pickerSlot.runeIndex + 1}`
        : 'Select a gem slot on equipped gear first';
    } else {
      context.textContent = ['weapons', 'shields', 'quivers'].includes(pickerType)
        ? `Set ${activeSet + 1} · Select a ${labels[pickerType]}`
        : `Select a ${labels[pickerType] || 'build item'}`;
    }
    const filter = byId('nrftw-picker-type-filter');
    const typesFor = row => {
      if (pickerType === 'weapons') return [row.weapon_class || 'Unknown'];
      if (pickerType === 'shields') return [row.shield_class || 'Shield'];
      if (pickerType === 'armor') return [row.weight_class || row.armor_class || 'Unknown'];
      if (pickerType === 'runes') return row.compatible_weapon_class_names?.length ? row.compatible_weapon_class_names : ['General'];
      if (pickerType === 'utility') return ['Utility Rune'];
      if (pickerType === 'quivers') return ['Quiver'];
      if (pickerType === 'echoes') return [`Rarity ${row.rarity ?? 'Unknown'}`];
      if (pickerType === 'gems') return row.families?.length ? row.families : ['Infusion Gem'];
      return ['Ring'];
    };
    const rarityFilter = byId('nrftw-picker-rarity-filter');
    const raritySupported = ['weapons', 'shields', 'armor'].includes(pickerType);
    rarityFilter?.classList.toggle('hidden', !raritySupported);
    if (!raritySupported) pickerRarity = '';
    if (rarityFilter) rarityFilter.value = pickerRarity;
    const rarityMatches = row => {
      if (!raritySupported || !pickerRarity) return true;
      return (row.rarity_options || []).includes(pickerRarity);
    };
    const availableRows = pickerRows().filter(rarityMatches);
    const options = [...new Set(availableRows.flatMap(typesFor).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    if (filter) {
      filter.replaceChildren(new Option('All types', ''), ...options.map(value => new Option(playerLabel(value), value)));
      if (!options.includes(pickerFilter)) pickerFilter = '';
      filter.value = pickerFilter;
      filter.classList.toggle('hidden', options.length <= 1);
    }
    const query = byId('nrftw-picker-search').value.trim().toLowerCase();
    const rows = availableRows.filter(row => (!pickerFilter || typesFor(row).includes(pickerFilter)) && (!query || row.name.toLowerCase().includes(query))).slice(0, 300);
    const selectedId = selectedPickerId();
    const host = byId('nrftw-picker-list');
    host.replaceChildren();
    pickerIconObserver?.disconnect();
    pickerIconObserver = 'IntersectionObserver' in window
      ? new IntersectionObserver(entries => {
          entries.forEach(entry => {
            if (!entry.isIntersecting) return;
            const image = entry.target;
            if (image.dataset.src) image.src = image.dataset.src;
            delete image.dataset.src;
            pickerIconObserver?.unobserve(image);
          });
        }, {root:host, rootMargin:'160px 0px'})
      : null;
    if (!rows.length) {
      const empty = document.createElement('div');
      empty.className = 'px-4 py-6 text-center text-xs leading-5 text-gray-600';
      if (pickerType === 'armor' && !catalog.armor.length) {
        empty.textContent = `Armor was not included in the data export for build ${catalog.snapshot.steam_build_id}.`;
      } else if (pickerType === 'rings' && !catalog.rings.length) {
        empty.textContent = `Rings were not included in the data export for build ${catalog.snapshot.steam_build_id}.`;
      } else {
        empty.textContent = 'No matching items';
      }
      host.appendChild(empty);
      return;
    }
    rows.forEach(row => {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = `sl-item-row w-full text-left ${row.id === selectedId ? 'selected' : ''}`;
      const iconKind = ['shields', 'quivers'].includes(pickerType) ? 'offhand' : pickerType === 'weapons' ? 'weapon' : pickerType === 'armor' ? 'armor' : pickerType === 'rings' ? 'ring' : pickerType === 'echoes' ? 'echo' : 'rune';
      const icon = equipmentIcon(iconKind, row, true);
      const copy = document.createElement('span');
      copy.className = 'nrftw-picker-copy';
      const name = document.createElement('span');
      name.className = 'nrftw-picker-name';
      name.textContent = row.name;
      const meta = document.createElement('span');
      meta.className = 'nrftw-picker-meta';
      meta.textContent = pickerMeta(row);
      meta.title = meta.textContent;
      copy.append(name, meta);
      const placementText = runePlacement(row);
      if (placementText) {
        const placement = document.createElement('span');
        placement.className = 'nrftw-picker-placement';
        placement.textContent = placementText;
        copy.appendChild(placement);
      }
      const crafting = craftingSummary(row);
      if (crafting) {
        const recipe = document.createElement('span');
        recipe.className = row.crafting?.craftable
          ? 'mt-0.5 block whitespace-normal text-[9px] leading-4 text-amber-300'
          : 'mt-0.5 block whitespace-normal text-[9px] leading-4 text-gray-600';
        recipe.textContent = crafting;
        recipe.title = crafting;
        copy.appendChild(recipe);
      }
      item.append(icon, copy);
      item.addEventListener('click', () => equipFromPicker(row.id));
      host.appendChild(item);
    });
  }

  function equipFromPicker(itemId) {
    if (pickerType === 'echoes') {
      state.echoes = state.echoes.includes(itemId) ? state.echoes.filter(value => value !== itemId) : [...state.echoes, itemId].slice(0, 20);
    } else if (pickerType === 'weapons') {
      state.sets[activeSet].weapon = itemId;
      const weapon = itemById(catalog.weapons, itemId);
      state.gems[`weapon_${activeSet}`] = ['', '', '', ''];
      setEquipmentRarity(`weapon_${activeSet}`, pickerRarity || weapon?.default_rarity, weapon);
      if (state.sets[activeSet].runes.every(id => !id)) {
        (weapon?.default_runes || []).slice(0, 4).forEach((rune, index) => {
          state.sets[activeSet].runes[index] = rune.id;
        });
      }
      pickerSlot = {kind:'weapon', index:activeSet, runeIndex:null};
    } else if (pickerType === 'shields') {
      state.sets[activeSet].offhand = itemId;
      const shield = itemById(catalog.shields, itemId);
      state.gems[`shield_${activeSet}`] = ['', '', '', ''];
      setEquipmentRarity(`shield_${activeSet}`, pickerRarity || shield?.default_rarity, shield);
      pickerSlot = {kind:'offhand', index:activeSet, runeIndex:null};
    } else if (pickerType === 'quivers') {
      state.sets[activeSet].offhand = itemId;
      state.rarities[`shield_${activeSet}`] = 'common';
      state.gems[`shield_${activeSet}`] = ['', '', '', ''];
      pickerSlot = {kind:'offhand', index:activeSet, runeIndex:null};
    } else if (pickerType === 'armor') {
      const slotKey = pickerSlot.kind === 'armor' ? pickerSlot.index : catalog.armor.find(row => row.id === itemId)?.slot;
      if (slotKey) {
        const armor = itemById(catalog.armor, itemId);
        state.armor[slotKey] = itemId;
        state.gems[`armor_${slotKey}`] = ['', '', '', ''];
        setEquipmentRarity(`armor_${slotKey}`, pickerRarity || armor?.default_rarity, armor);
      }
      pickerSlot = {kind:'armor', index:slotKey, runeIndex:null};
    } else if (pickerType === 'rings') {
      const preferred = pickerSlot.kind === 'ring' ? pickerSlot.index : state.rings.findIndex(value => !value);
      const index = preferred >= 0 ? preferred : 0;
      state.rings[index] = itemId;
      state.ringRolls[index] = [];
      pickerSlot = {kind:'ring', index, runeIndex:null};
    } else if (pickerType === 'runes') {
      const preferred = pickerSlot.kind === 'rune' && pickerSlot.index === activeSet ? pickerSlot.runeIndex : state.sets[activeSet].runes.findIndex(value => !value);
      const runeIndex = preferred >= 0 ? preferred : 0;
      state.sets[activeSet].runes[runeIndex] = itemId;
      pickerSlot = {kind:'rune', index:activeSet, runeIndex};
    } else if (pickerType === 'gems') {
      if (pickerSlot.kind === 'gem' && state.gems[pickerSlot.index]) {
        state.gems[pickerSlot.index][pickerSlot.runeIndex] = itemId;
      }
    } else {
      const preferred = pickerSlot.kind === 'utility' ? pickerSlot.index : state.utility.findIndex(value => !value);
      const index = preferred >= 0 ? preferred : 0;
      state.utility[index] = itemId;
      pickerSlot = {kind:'utility', index, runeIndex:null};
    }
    renderAll();
    if (!['runes', 'utility', 'echoes'].includes(pickerType)) closeEquipmentPicker();
  }

  function warningMessages() {
    const messages = [];
    state.sets.forEach((set, index) => {
      const weapon = itemById(catalog.weapons, set.weapon);
      const runes = set.runes.map(id => itemById(catalog.runes, id)).filter(Boolean);
      if (!weapon && runes.length) {
        messages.push(`Set ${index + 1}: equip a weapon before adding combat runes.`);
      }
      const offhand = offhandById(set.offhand);
      (offhand?.requirements || []).forEach(requirement => {
        const current = Number(state.character?.attributes?.[requirement.attribute]) || 0;
        if (current < requirement.value) {
          messages.push(`Set ${index + 1}: ${offhand.name} needs ${playerLabel(requirement.attribute)} ${requirement.value}; current value is ${current}.`);
        }
      });
      if (!weapon) return;
      (weapon.requirements || []).forEach(requirement => {
        const current = Number(state.character?.attributes?.[requirement.attribute]) || 0;
        if (current < requirement.value) {
          messages.push(`Set ${index + 1}: ${weapon.name} needs ${playerLabel(requirement.attribute)} ${requirement.value}; current value is ${current}.`);
        }
      });
      runes.forEach(rune => {
        const compatible = rune.compatible_weapon_classes || [];
        if (compatible.length && !compatible.includes(weapon.weapon_class_id)) {
          messages.push(`Set ${index + 1}: ${rune.name} is not compatible with ${weapon.name}.`);
        }
      });
      const infusionSchools = new Set(
        (state.gems[`weapon_${index}`] || [])
          .map(id => itemById(catalog.gems, id))
          .map(gem => gemEffect(gem, `weapon_${index}`)?.calculation)
          .filter(effect => effect?.application === 'damage_school')
          .map(effect => effect.damage_school)
          .filter(Boolean),
      );
      if (infusionSchools.size > 1) {
        messages.push(`Set ${index + 1}: choose only one elemental weapon infusion before calculating damage.`);
      }
    });
    return messages;
  }

  function appendCraftingDetails(card, item) {
    const crafting = document.createElement('div');
    crafting.className = 'mt-2 border-t border-neutral-800 pt-2';
    const heading = document.createElement('div');
    heading.className = 'flex items-center justify-between gap-2 text-[9px] uppercase tracking-wider text-gray-500';
    const title = document.createElement('span');
    title.textContent = 'Crafting';
    const station = document.createElement('span');
    station.className = 'normal-case tracking-normal text-amber-300';
    const ingredients = item?.crafting?.ingredients || [];
    station.textContent = ingredients.length
      ? `At ${(item.crafting.stations || []).map(playerLabel).join(', ') || 'crafting station'}`
      : 'No crafting recipe in this build';
    heading.append(title, station);
    crafting.appendChild(heading);
    if (ingredients.length) {
      const ingredientList = document.createElement('div');
      ingredientList.className = 'mt-1.5 flex flex-wrap gap-1.5';
      ingredients.forEach(ingredient => {
        const chip = document.createElement('div');
        chip.className = 'flex items-center gap-1.5 rounded border border-neutral-800 bg-neutral-900 px-2 py-1 text-[10px] text-gray-300';
        if (ingredient.image_url) {
          const image = document.createElement('img');
          image.src = ingredient.image_url;
          image.alt = '';
          image.loading = 'lazy';
          image.className = 'h-5 w-5 object-contain';
          image.addEventListener('error', () => image.remove(), {once:true});
          chip.appendChild(image);
        }
        const copy = document.createElement('span');
        copy.textContent = `${ingredient.name} x${ingredient.quantity}`;
        chip.appendChild(copy);
        ingredientList.appendChild(chip);
      });
      crafting.appendChild(ingredientList);
    }
    card.appendChild(crafting);
  }

  function renderArmorSummary() {
    byId('nrftw-calculation-title').textContent = 'Armor Details';
    const host = byId('nrftw-intrinsic-summary');
    host.replaceChildren();
    const labels = {helm:'Helm', body:'Body Armor', gloves:'Gloves', legs:'Leg Armor'};
    const equipped = Object.entries(state.armor)
      .map(([slot, id]) => ({slot, item:itemById(catalog.armor, id)}))
      .filter(row => row.item);
    if (!equipped.length) {
      host.innerHTML = '<div class="col-span-2 bg-neutral-950 py-6 text-center text-xs text-gray-600">No armor equipped</div>';
      return;
    }
    const currentKey = JSON.stringify(calculationPayload());
    const calculation = latestCalculationKey === currentKey ? latestCalculation : null;
    const armorRows = new Map((calculation?.armor || []).map(row => [row.slot, row]));
    if (!calculation) {
      const loading = document.createElement('div');
      loading.className = 'col-span-2 bg-neutral-950 px-3 py-2 text-[9px] leading-4 text-amber-300';
      loading.textContent = 'Calculating armor at the selected item levels...';
      host.appendChild(loading);
    } else {
      const totals = document.createElement('div');
      totals.className = 'col-span-2 grid grid-cols-2 gap-px overflow-hidden rounded border border-neutral-800 bg-neutral-800';
      Object.entries(ARMOR_STAT_LABELS).forEach(([key, label]) => {
        const value = calculation.armor_totals?.[key];
        if (value == null || (!value && !['armor','weight','durability'].includes(key))) return;
        const fact = document.createElement('div');
        fact.className = 'flex items-center justify-between gap-2 bg-neutral-950 px-2 py-1.5';
        const factLabel = document.createElement('span');
        factLabel.className = 'text-[9px] text-gray-600';
        factLabel.textContent = `Total ${label.toLowerCase()}`;
        const factValue = document.createElement('strong');
        factValue.className = 'text-[10px] text-white';
        factValue.textContent = ['focus_gain','stamina_regeneration'].includes(key) ? `${numberText(value * 100, 1)}%` : numberText(value);
        fact.append(factLabel, factValue);
        totals.appendChild(fact);
      });
      host.appendChild(totals);
    }
    equipped.forEach(({slot, item}) => {
      const calculated = armorRows.get(slot);
      const intrinsic = calculated?.calculated || calculated?.intrinsic || {};
      const card = document.createElement('div');
      card.className = 'col-span-2 bg-neutral-950 p-3';
      const heading = document.createElement('div');
      heading.className = 'flex items-center gap-2';
      heading.appendChild(equipmentIcon('armor', item));
      const copy = document.createElement('div');
      copy.className = 'min-w-0 flex-1';
      const name = document.createElement('div');
      name.className = 'truncate text-xs font-bold text-amber-200';
      name.textContent = `${item.name} +${state.armorLevels[slot]}`;
      const detail = document.createElement('div');
      detail.className = 'mt-0.5 text-[9px] text-gray-500';
      detail.textContent = `${labels[slot] || playerLabel(slot)} · ${playerLabel(item.armor_class)}`;
      copy.append(name, detail);
      heading.appendChild(copy);
      const facts = document.createElement('div');
      facts.className = 'mt-2 grid grid-cols-2 gap-px overflow-hidden rounded border border-neutral-800 bg-neutral-800';
      const rows = [
        ['Armor class', playerLabel(item.armor_class)],
        ['Minimum drop level', item.drop_level == null ? 'Unknown' : String(item.drop_level)],
        ['Armor', calculated ? numberText(intrinsic.armor) : 'Calculating...'],
        ['Poise defense', calculated ? numberText(intrinsic.poise_defense) : 'Calculating...'],
        ['Weight', calculated ? numberText(intrinsic.weight) : 'Calculating...'],
        ['Durability', calculated ? numberText(intrinsic.durability) : 'Calculating...'],
      ];
      Object.entries(ARMOR_STAT_LABELS).forEach(([key, label]) => {
        if (!['fire_defense','cold_defense','lightning_defense','plague_defense','focus_gain','stamina_regeneration'].includes(key)) return;
        if (!intrinsic[key]) return;
        rows.push([label, ['focus_gain','stamina_regeneration'].includes(key) ? `${numberText(intrinsic[key] * 100, 1)}%` : numberText(intrinsic[key])]);
      });
      rows.forEach(([label, value]) => {
        const fact = document.createElement('div');
        fact.className = 'flex items-center justify-between gap-2 bg-neutral-950 px-2 py-1.5';
        const factLabel = document.createElement('span');
        factLabel.className = 'text-[9px] text-gray-600';
        factLabel.textContent = label;
        const factValue = document.createElement('strong');
        factValue.className = 'text-[10px] text-gray-200';
        factValue.textContent = value;
        fact.append(factLabel, factValue);
        facts.appendChild(fact);
      });
      card.append(heading, facts);
      appendCraftingDetails(card, item);
      host.appendChild(card);
    });
  }

  function renderRingSummary() {
    const host = byId('nrftw-intrinsic-summary');
    byId('nrftw-calculation-title').textContent = 'Ring Details';
    const equipped = state.rings.map((id, index) => ({index, item:itemById(catalog.rings, id)})).filter(row => row.item);
    if (!equipped.length) {
      host.innerHTML = '<div class="col-span-2 bg-neutral-950 py-6 text-center text-xs text-gray-600">No rings equipped</div>';
      return;
    }
    host.replaceChildren();
    const currentKey = JSON.stringify(calculationPayload());
    const calculation = latestCalculationKey === currentKey ? latestCalculation : null;
    const calculated = new Map((calculation?.rings || []).map(row => [row.slot - 1, row]));
    const totalRows = Object.entries(calculation?.ring_totals || {});
    if (totalRows.length) {
      const totals = document.createElement('div');
      totals.className = 'col-span-2 grid grid-cols-2 gap-px overflow-hidden rounded border border-neutral-800 bg-neutral-800';
      totalRows.forEach(([key, rawValue]) => {
        const fact = document.createElement('div');
        fact.className = 'flex items-center justify-between gap-2 bg-neutral-950 px-2 py-1.5';
        const label = document.createElement('span');
        label.className = 'text-[9px] text-gray-600';
        label.textContent = `Total ${(RING_STAT_LABELS[key] || playerLabel(key)).toLowerCase()}`;
        const value = document.createElement('strong');
        value.className = 'text-[10px] text-white';
        value.textContent = key === 'durability'
          ? numberText(rawValue, 1)
          : `${numberText(rawValue * 100, 1)}%`;
        fact.append(label, value);
        totals.appendChild(fact);
      });
      host.appendChild(totals);
    }
    equipped.forEach(({index, item}) => {
      const model = calculated.get(index);
      const card = document.createElement('div');
      card.className = 'col-span-2 bg-neutral-950 p-3';
      const heading = document.createElement('div');
      heading.className = 'flex items-center gap-2';
      heading.appendChild(equipmentIcon('ring', item));
      const copy = document.createElement('div');
      copy.className = 'min-w-0 flex-1';
      const name = document.createElement('div');
      name.className = 'truncate text-xs font-bold text-amber-200';
      name.textContent = item.name;
      const description = document.createElement('div');
      description.className = 'mt-0.5 text-[9px] leading-4 text-gray-500';
      description.textContent = item.description || `Ring slot ${index + 1}`;
      copy.append(name, description);
      heading.appendChild(copy);
      card.appendChild(heading);
      const rolls = Object.entries(model?.possible_rolls || {});
      if (rolls.length) {
        const note = document.createElement('div');
        note.className = 'mt-2 text-[9px] leading-4 text-gray-500';
        const rollCount = Number(model.random_stat_count) || 2;
        note.textContent = `Choose the ${rollCount} effects and their in-game roll values for this ring. Selected values are included in build totals.`;
        card.appendChild(note);
        const controls = document.createElement('div');
        controls.className = 'mt-2 space-y-2';
        state.ringRolls[index] = Array.isArray(state.ringRolls[index]) ? state.ringRolls[index] : [];
        for (let rollIndex = 0; rollIndex < rollCount; rollIndex += 1) {
          const selected = state.ringRolls[index][rollIndex] || null;
          const row = document.createElement('div');
          row.className = 'rounded border border-neutral-800 bg-neutral-900 p-2';
          const select = document.createElement('select');
          select.className = 'w-full rounded border border-neutral-700 bg-neutral-950 px-2 py-1.5 text-[10px] text-gray-200';
          select.appendChild(new Option(`Effect ${rollIndex + 1}`, ''));
          const used = new Set(state.ringRolls[index].map(value => value?.stat).filter(Boolean));
          rolls.forEach(([key]) => {
            if (!used.has(key) || selected?.stat === key) {
              select.appendChild(new Option(RING_STAT_LABELS[key] || playerLabel(key), key));
            }
          });
          select.value = selected?.stat || '';
          select.addEventListener('change', () => {
            if (!select.value) {
              state.ringRolls[index].splice(rollIndex, 1);
            } else {
              state.ringRolls[index][rollIndex] = {
                stat:select.value,
                interval:Number(selected?.interval ?? 0.5),
              };
            }
            renderAll();
          });
          row.appendChild(select);
          const range = selected ? model.possible_rolls[selected.stat] : null;
          if (selected && range) {
            const interval = Math.max(0, Math.min(1, Number(selected.interval) || 0));
            const rolledValue = Number(range.minimum) + ((Number(range.maximum) - Number(range.minimum)) * interval);
            const sliderRow = document.createElement('div');
            sliderRow.className = 'mt-2 flex items-center gap-2';
            const slider = document.createElement('input');
            slider.type = 'range';
            slider.min = '0';
            slider.max = '100';
            slider.step = '1';
            slider.value = String(Math.round(interval * 100));
            slider.className = 'min-w-0 flex-1';
            const value = document.createElement('strong');
            value.className = 'w-14 text-right text-[10px] text-amber-200';
            value.textContent = selected.stat === 'durability'
              ? numberText(rolledValue, 1)
              : `${numberText(rolledValue * 100, 1)}%`;
            slider.addEventListener('change', () => {
              state.ringRolls[index][rollIndex].interval = Number(slider.value) / 100;
              renderAll();
            });
            sliderRow.append(slider, value);
            row.appendChild(sliderRow);
          }
          controls.appendChild(row);
        }
        card.appendChild(controls);
      }
      appendCraftingDetails(card, item);
      host.appendChild(card);
    });
  }

  function renderRuneSectionSummary() {
    const utility = sectionMode === 'utility';
    byId('nrftw-calculation-title').textContent = utility ? 'Utility Rune Details' : 'Combat Rune Details';
    const host = byId('nrftw-intrinsic-summary');
    const weapon = itemById(catalog.weapons, state.sets[activeSet].weapon);
    const runeIds = utility ? state.utility : state.sets[activeSet].runes;
    const equipped = runeIds.map(id => itemById(catalog.runes, id)).filter(Boolean);
    if (!equipped.length) {
      host.innerHTML = `<div class="col-span-2 bg-neutral-950 py-6 text-center text-xs text-gray-600">No ${utility ? 'utility' : 'combat'} runes equipped</div>`;
      return;
    }
    host.replaceChildren();
    equipped.forEach(rune => {
      const card = document.createElement('div');
      card.className = 'col-span-2 flex items-start gap-2 bg-neutral-950 p-3';
      card.appendChild(equipmentIcon('rune', rune));
      const copy = document.createElement('div');
      copy.className = 'min-w-0 flex-1';
      const name = document.createElement('div');
      name.className = 'text-xs font-bold text-amber-200';
      name.textContent = rune.name;
      const description = document.createElement('div');
      description.className = 'mt-1 text-[9px] leading-4 text-gray-400';
      description.textContent = [rune.description, utility ? '' : compatibleRuneDetail(rune, weapon)].filter(Boolean).join(' · ') || 'No decoded effect description in this build.';
      copy.append(name, description);
      card.appendChild(copy);
      host.appendChild(card);
    });
  }

  function renderGemSummary() {
    byId('nrftw-calculation-title').textContent = 'Gem Infusion Effects';
    const host = byId('nrftw-intrinsic-summary');
    const selected = Object.entries(state.gems || {}).flatMap(([targetKey, gemIds]) =>
      (gemIds || []).map((gemId, slotIndex) => ({
        targetKey,
        slotIndex,
        gem:itemById(catalog.gems, gemId),
      })).filter(row => row.gem),
    );
    if (!selected.length) {
      host.innerHTML = '<div class="col-span-2 bg-neutral-950 px-4 py-6 text-center text-xs leading-5 text-gray-600">No gem infusions selected. Equip compatible gear, then choose one of its gem slots.</div>';
      return;
    }
    host.replaceChildren();
    const calculationKey = JSON.stringify(calculationPayload());
    const calculation = latestCalculationKey === calculationKey ? latestCalculation : null;
    const calculatedEffects = new Map((calculation?.gem_effects || []).map(row => [
      `${row.target}:${row.slot}:${row.gem_id}`, row,
    ]));
    const passiveTotals = Object.values(calculation?.gem_passive_totals || {});
    if (passiveTotals.length) {
      const summary = document.createElement('div');
      summary.className = 'col-span-2 grid grid-cols-2 gap-px bg-neutral-800';
      passiveTotals.forEach(row => {
        const fact = document.createElement('div');
        fact.className = 'flex items-center justify-between gap-2 bg-neutral-950 px-2 py-1.5';
        const label = document.createElement('span');
        label.className = 'text-[9px] text-gray-600';
        label.textContent = row.label;
        const value = document.createElement('strong');
        value.className = 'text-[10px] text-cyan-300';
        value.textContent = row.value_kind === 'percent'
          ? `${row.value >= 0 ? '+' : ''}${numberText(row.value * 100, 1)}%`
          : `${row.value >= 0 ? '+' : ''}${numberText(row.value, 2)}`;
        fact.append(label, value);
        summary.appendChild(fact);
      });
      host.appendChild(summary);
    }
    selected.forEach(({targetKey, slotIndex, gem}) => {
      const effect = gemEffect(gem, targetKey);
      const calculated = calculatedEffects.get(`${targetKey}:${slotIndex + 1}:${gem.id}`);
      const effectCalculation = calculated?.calculation || effect?.calculation || {};
      const card = document.createElement('div');
      card.className = 'col-span-2 flex items-start gap-2 bg-neutral-950 p-3';
      card.appendChild(equipmentIcon('gem', gem));
      const copy = document.createElement('div');
      copy.className = 'min-w-0 flex-1';
      const name = document.createElement('div');
      name.className = 'text-xs font-bold text-cyan-200';
      name.textContent = gem.name;
      const placement = document.createElement('div');
      placement.className = 'mt-0.5 text-[9px] text-gray-600';
      placement.textContent = `${GEM_TARGETS[targetKey]?.label || playerLabel(targetKey)} · Gem ${slotIndex + 1}`;
      const description = document.createElement('div');
      description.className = 'mt-1 text-[10px] leading-4 text-gray-300';
      description.textContent = effect?.description || 'No effect is exported for this equipment slot.';
      const status = document.createElement('div');
      status.className = 'mt-1 text-[9px] font-bold';
      if (effectCalculation.classification === 'conditional') {
        status.className += ' text-violet-300';
        status.textContent = 'Conditional · shown separately, not included in baseline totals';
      } else if (calculated?.applied_to_totals) {
        status.className += ' text-emerald-300';
        status.textContent = 'Unconditional · included in calculated totals';
      } else if (effectCalculation.classification === 'deterministic_passive') {
        status.className += ' text-cyan-300';
        status.textContent = 'Unconditional passive stat';
      } else if (effectCalculation.classification === 'deterministic') {
        status.className += ' text-amber-300';
        status.textContent = 'Unconditional · no matching equipped total to modify';
      } else {
        status.className += ' text-gray-500';
        status.textContent = 'Effect shown, calculation unavailable';
      }
      copy.append(name, placement, description, status);
      card.appendChild(copy);
      host.appendChild(card);
    });
  }

  async function renderIntrinsicSummary() {
    const requestedSection = sectionMode;
    if (requestedSection === 'armor') {
      renderArmorSummary();
      return;
    }
    if (requestedSection === 'rings') {
      renderRingSummary();
      return;
    }
    if (requestedSection === 'combat' || requestedSection === 'utility') {
      renderRuneSectionSummary();
      return;
    }
    if (requestedSection === 'gems') {
      renderGemSummary();
      return;
    }
    byId('nrftw-calculation-title').textContent = 'Armament Calculations';
    const host = byId('nrftw-intrinsic-summary');
    const requested = state.sets.map(set => `${set.weapon}:${set.level}`).join('|');
    const equipped = state.sets.map((set, index) => ({set, index})).filter(row => row.set.weapon);
    if (!equipped.length) {
      host.innerHTML = '<div class="col-span-2 bg-neutral-950 py-6 text-center text-xs text-gray-600">No weapons equipped</div>';
      return;
    }
    host.innerHTML = '<div class="col-span-2 bg-neutral-950 py-4 text-center text-xs text-gray-600">Calculating weapon values...</div>';
    const rows = await Promise.all(equipped.map(async row => {
      try {
        const progression = await progressionFor(row.set.weapon);
        return {...row, progression};
      } catch (error) {
        return {...row, progression:null};
      }
    }));
    if (requestedSection !== sectionMode || requested !== state.sets.map(set => `${set.weapon}:${set.level}`).join('|')) return;
    host.replaceChildren();
    const currentKey = JSON.stringify(calculationPayload());
    const calculation = latestCalculationKey === currentKey ? latestCalculation : null;
    const weaponModels = new Map((calculation?.weapons || []).map(row => [row.set - 1, row]));
    rows.forEach(({set, index, progression}) => {
      const weapon = itemById(catalog.weapons, set.weapon);
      const level = progression?.levels?.find(row => row.upgrade_level === set.level);
      const model = weaponModels.get(index);
      const displayedStats = model?.calculated || level?.stats || {};
      const card = document.createElement('div');
      card.className = 'col-span-2 bg-neutral-950 p-3';
      const heading = document.createElement('div');
      heading.className = 'flex items-center justify-between gap-2';
      const name = document.createElement('span');
      name.className = 'truncate text-xs font-bold text-amber-200';
      name.textContent = `${weapon?.name || 'Unknown'} +${set.level}`;
      const damage = document.createElement('span');
      damage.className = 'shrink-0 text-sm font-black text-white';
      const baseDamage = level?.stats?.['0'];
      const calculatedDamage = displayedStats['0'];
      damage.textContent = calculatedDamage == null
        ? 'Unknown'
        : `${numberText(calculatedDamage)}${calculatedDamage !== baseDamage ? ` damage · ${numberText(baseDamage)} base` : ' base damage'}`;
      heading.append(name, damage);
      const detail = document.createElement('div');
      detail.className = 'mt-1 text-[9px] text-gray-500';
      detail.textContent = `Set ${index + 1} · ${playerLabel(weapon?.weapon_class)} · ${playerLabel(weapon?.hand_type)} · ${playerLabel(model?.damage_school || weapon?.damage_school)}`;
      const stats = document.createElement('div');
      stats.className = 'mt-2 grid grid-cols-2 gap-px overflow-hidden rounded border border-neutral-800 bg-neutral-800';
      Object.entries(STAT_LABELS).forEach(([statType, label]) => {
        if (displayedStats[statType] == null) return;
        const fact = document.createElement('div');
        fact.className = 'flex items-center justify-between gap-2 bg-neutral-950 px-2 py-1.5';
        const factLabel = document.createElement('span');
        factLabel.className = 'text-[9px] text-gray-600';
        factLabel.textContent = label;
        const factValue = document.createElement('strong');
        const changed = level?.stats?.[statType] != null && displayedStats[statType] !== level.stats[statType];
        factValue.className = changed ? 'text-[10px] text-cyan-300' : 'text-[10px] text-gray-200';
        factValue.textContent = changed
          ? `${statValueText(statType, displayedStats[statType])} (${statValueText(statType, level.stats[statType])} base)`
          : statValueText(statType, displayedStats[statType]);
        fact.append(factLabel, factValue);
        stats.appendChild(fact);
      });
      card.append(heading, detail, stats);
      if (weapon?.requirements?.length) {
        const requirements = document.createElement('div');
        requirements.className = 'mt-2 flex flex-wrap gap-1.5';
        weapon.requirements.forEach(requirement => {
          const current = Number(state.character?.attributes?.[requirement.attribute]) || 0;
          const met = current >= requirement.value;
          const badge = document.createElement('span');
          badge.className = met
            ? 'rounded border border-emerald-900/60 bg-emerald-950/20 px-2 py-1 text-[9px] text-emerald-300'
            : 'rounded border border-red-900/60 bg-red-950/20 px-2 py-1 text-[9px] text-red-300';
          badge.textContent = `${playerLabel(requirement.attribute)} ${current} / ${requirement.value}`;
          requirements.appendChild(badge);
        });
        card.appendChild(requirements);
      }
      if (weapon?.default_runes?.length) {
        const defaults = document.createElement('div');
        defaults.className = 'mt-2 rounded border border-amber-900/40 bg-amber-950/10 px-2 py-1.5 text-[10px] text-amber-200';
        defaults.textContent = `Default rune: ${weapon.default_runes.map(rune => rune.name).join(', ')}`;
        card.appendChild(defaults);
      }
      if (weapon?.crafting?.ingredients?.length) appendCraftingDetails(card, weapon);
      host.appendChild(card);
    });
    const offhandRows = new Map((calculation?.offhands || []).map(row => [row.set - 1, row]));
    state.sets.forEach((set, index) => {
      const item = offhandById(set.offhand);
      if (!item) return;
      const model = offhandRows.get(index);
      const card = document.createElement('div');
      card.className = 'col-span-2 bg-neutral-950 p-3';
      const heading = document.createElement('div');
      heading.className = 'flex items-center gap-2';
      heading.appendChild(equipmentIcon('offhand', item));
      const copy = document.createElement('div');
      copy.className = 'min-w-0 flex-1';
      const name = document.createElement('div');
      name.className = 'truncate text-xs font-bold text-amber-200';
      name.textContent = `${item.name} +${set.level}`;
      const detail = document.createElement('div');
      detail.className = 'mt-0.5 text-[9px] text-gray-500';
      detail.textContent = `Set ${index + 1} · ${item.shield_class || 'Quiver'}`;
      copy.append(name, detail);
      heading.appendChild(copy);
      card.appendChild(heading);
      const stats = Object.entries(model?.calculated || model?.intrinsic || {});
      if (stats.length) {
        const facts = document.createElement('div');
        facts.className = 'mt-2 grid grid-cols-2 gap-px overflow-hidden rounded border border-neutral-800 bg-neutral-800';
        stats.forEach(([key, rawValue]) => {
          const fact = document.createElement('div');
          fact.className = 'flex items-center justify-between gap-2 bg-neutral-950 px-2 py-1.5';
          const label = document.createElement('span');
          label.className = 'text-[9px] text-gray-600';
          label.textContent = OFFHAND_STAT_LABELS[key] || playerLabel(key);
          const value = document.createElement('strong');
          value.className = 'text-[10px] text-gray-200';
          value.textContent = numberText(rawValue);
          fact.append(label, value);
          facts.appendChild(fact);
        });
        card.appendChild(facts);
      } else {
        const loading = document.createElement('div');
        loading.className = 'mt-2 text-[9px] text-amber-300';
        loading.textContent = 'Calculating off-hand stats...';
        card.appendChild(loading);
      }
      if (item.requirements?.length) {
        const requirements = document.createElement('div');
        requirements.className = 'mt-2 flex flex-wrap gap-1.5';
        item.requirements.forEach(requirement => {
          const current = Number(state.character?.attributes?.[requirement.attribute]) || 0;
          const met = current >= requirement.value;
          const badge = document.createElement('span');
          badge.className = met
            ? 'rounded border border-emerald-900/60 bg-emerald-950/20 px-2 py-1 text-[9px] text-emerald-300'
            : 'rounded border border-red-900/60 bg-red-950/20 px-2 py-1 text-[9px] text-red-300';
          badge.textContent = `${playerLabel(requirement.attribute)} ${current} / ${requirement.value}`;
          requirements.appendChild(badge);
        });
        card.appendChild(requirements);
      }
      appendCraftingDetails(card, item);
      host.appendChild(card);
    });
  }

  function renderCounts() {
    const gearCount = state.sets.reduce((sum, set) => sum + Number(Boolean(set.weapon)) + Number(Boolean(set.offhand)), 0) + Object.values(state.armor).filter(Boolean).length + state.rings.filter(Boolean).length;
    const runeCount = state.sets.flatMap(set => set.runes).filter(Boolean).length + state.utility.filter(Boolean).length;
    const gemCount = Object.values(state.gems || {}).flat().filter(Boolean).length;
    const gemCapacity = Object.keys(GEM_TARGETS)
      .filter(key => gemTargetItem(key))
      .reduce((sum, key) => sum + gemSocketCapacity(key), 0);
    const warnings = warningMessages();
    byId('nrftw-summary-set-count').textContent = `${gearCount} / 13`;
    byId('nrftw-summary-rune-count').textContent = `${runeCount} / 16`;
    byId('nrftw-summary-gem-count').textContent = `${gemCount} / ${gemCapacity}`;
    byId('nrftw-warning-count').textContent = String(warnings.length);
    const warningHost = byId('nrftw-warning-list');
    if (warningHost) {
      warningHost.replaceChildren();
      if (!warnings.length) {
        warningHost.textContent = 'No build warnings.';
      } else {
        const list = document.createElement('ul');
        list.className = 'space-y-1 text-red-300';
        warnings.forEach(message => {
          const item = document.createElement('li');
          item.className = 'flex gap-1.5';
          item.textContent = message;
          list.appendChild(item);
        });
        warningHost.appendChild(list);
      }
    }
    const knownWeight = state.sets.reduce((sum, set) => {
      const weapon = itemById(catalog.weapons, set.weapon);
      return sum + (Number(weapon?.weight) || 0);
    }, 0);
    byId('nrftw-known-weight').textContent = knownWeight.toLocaleString(undefined, {maximumFractionDigits:2});
  }

  function calculationPayload() {
    return {
      sets:state.sets,
      utility:state.utility,
      armor:state.armor,
      armor_levels:state.armorLevels,
      rings:state.rings,
      ring_rolls:state.ringRolls,
      rarities:state.rarities,
      gems:state.gems,
      character:state.character,
      run_mode:state.runMode,
      echoes:state.echoes,
    };
  }

  function scheduleCalculation() {
    window.clearTimeout(calculationTimer);
    const sequence = ++calculationSequence;
    const payload = calculationPayload();
    const payloadKey = JSON.stringify(payload);
    calculationTimer = window.setTimeout(async () => {
      try {
        const response = await csrfFetch(CALCULATE_URL, {
          method:'POST',
          headers:{'Content-Type':'application/json'},
          body:payloadKey,
        });
        const result = await readJsonResponse(response, 'Could not calculate this build');
        if (!response.ok) throw new Error(result.error || 'Calculation unavailable');
        if (sequence !== calculationSequence) return;
        latestCalculation = result;
        latestCalculationKey = payloadKey;
        const character = result.character || {};
        byId('nrftw-derived-health').textContent = numberText(character.health);
        byId('nrftw-derived-stamina').textContent = numberText(character.stamina);
        byId('nrftw-derived-focus').textContent = numberText(character.focus);
        byId('nrftw-derived-equip-load').textContent = numberText(character.equip_load);
        const load = result.load || {};
        byId('nrftw-known-weight').textContent = numberText(load.known_weight);
        byId('nrftw-current-load').textContent = `${load.name || 'Unknown'} · ${numberText((load.ratio || 0) * 100, 1)}%`;
        byId('nrftw-weight-coverage').textContent = `Current load includes ${load.coverage || 'decoded equipped-item weight'}. Conditional effects are not included.`;
        if (['armament','armor','rings','gems'].includes(sectionMode)) renderIntrinsicSummary();
      } catch (error) {
        if (sequence !== calculationSequence) return;
        latestCalculation = null;
        latestCalculationKey = '';
        ['health','stamina','focus','equip-load'].forEach(key => {
          const node = byId(`nrftw-derived-${key}`);
          if (node) node.textContent = 'Unavailable';
        });
        byId('nrftw-current-load').textContent = 'Unavailable';
      }
    }, 120);
  }

  function renderTags() {
    document.querySelectorAll('[data-nrftw-tag]').forEach(button => button.classList.toggle('active', button.dataset.nrftwTag === state.tag));
  }

  function renderVersionStatus() {
    if (!catalog) return;
    const current = catalog.snapshot.release_id;
    const loaded = state.sourceSnapshot || current;
    const status = state.sourceStatus || (loaded === current ? 'current' : 'archived');
    byId('nrftw-version-loaded').textContent = playerLabel(status);
    byId('nrftw-version-loaded').className = status === 'current'
      ? 'text-right text-green-400'
      : status === 'outdated'
        ? 'text-right text-amber-400'
        : 'text-right text-gray-500';
  }

  function renderAll() {
    if (!catalog) return;
    renderArmaments();
    renderCombatRunes();
    renderArmorAndRings();
    renderGems();
    renderUtilityRunes();
    renderCrucible();
    renderCharacterStats();
    renderSection();
    renderPicker();
    renderCounts();
    renderTags();
    renderVersionStatus();
    renderIntrinsicSummary();
    scheduleCalculation();
  }

  function cleanPayload(raw) {
    const weaponIds = new Set(catalog.weapons.map(row => row.id));
    const offhandIds = new Set([...catalog.shields, ...catalog.quivers].map(row => row.id));
    const combatIds = new Set(catalog.runes.filter(row => !row.utility).map(row => row.id));
    const utilityIds = new Set(catalog.runes.filter(row => row.utility).map(row => row.id));
    const armorBySlot = Object.fromEntries(['helm', 'body', 'gloves', 'legs'].map(slot => [slot, new Set(catalog.armor.filter(row => row.slot === slot).map(row => row.id))]));
    const ringIds = new Set(catalog.rings.map(row => row.id));
    const echoIds = new Set(catalog.echoes.map(row => row.id));
    const gemIds = new Set(catalog.gems.map(row => row.id));
    const runMode = raw?.run_mode === 'crucible' ? 'crucible' : 'leveling';
    const levelCap = Number(catalog.character?.release_level_cap) || 30;
    const pointsPerLevel = Number(catalog.character?.attribute_points_per_level) || 3;
    const baseAttribute = Number(catalog.character?.base_attribute) || 10;
    const characterLevel = Math.max(1, Math.min(levelCap, Number(raw?.character?.level) || levelCap));
    let remainingPoints = (characterLevel - 1) * pointsPerLevel;
    const attributes = {};
    CHARACTER_ATTRIBUTES.forEach(([key]) => {
      const requested = Math.max(baseAttribute, Math.min(100, Number(raw?.character?.attributes?.[key]) || baseAttribute));
      const allocated = Math.min(requested - baseAttribute, remainingPoints);
      attributes[key] = baseAttribute + allocated;
      remainingPoints -= allocated;
    });
    const rawTargetItem = targetKey => {
      if (targetKey.startsWith('weapon_')) {
        const index = Number(targetKey.split('_')[1]);
        return itemById(catalog.weapons, String(raw?.sets?.[index]?.weapon || ''));
      }
      if (targetKey.startsWith('shield_')) {
        const index = Number(targetKey.split('_')[1]);
        return itemById(catalog.shields, String(raw?.sets?.[index]?.offhand || ''));
      }
      const slot = targetKey.replace('armor_', '');
      return itemById(catalog.armor, String(raw?.armor?.[slot] || ''));
    };
    const normalizedRarities = Object.fromEntries(Object.keys(GEM_TARGETS).map(targetKey => {
      const item = rawTargetItem(targetKey);
      return [targetKey, item ? normalizedRarity(item, raw?.rarities?.[targetKey]) : 'common'];
    }));
    return {
      sets:Array.from({length:3}, (_, index) => {
        const source = Array.isArray(raw?.sets) && raw.sets[index] ? raw.sets[index] : {};
        return {
          weapon:weaponIds.has(String(source.weapon || '')) ? String(source.weapon) : '',
          level:Math.max(1, Math.min(30, Number(source.level) || 1)),
          offhand:offhandIds.has(String(source.offhand || '')) ? String(source.offhand) : '',
          runes:Array.from({length:4}, (_, runeIndex) => {
            const value = Array.isArray(source.runes) ? String(source.runes[runeIndex] || '') : '';
            return combatIds.has(value) ? value : '';
          }),
        };
      }),
      utility:Array.from({length:4}, (_, index) => {
        const value = Array.isArray(raw?.utility) ? String(raw.utility[index] || '') : '';
        return utilityIds.has(value) ? value : '';
      }),
      armor:Object.fromEntries(['helm', 'body', 'gloves', 'legs'].map(slot => {
        const value = String(raw?.armor?.[slot] || '');
        return [slot, armorBySlot[slot].has(value) ? value : ''];
      })),
      armorLevels:Object.fromEntries(['helm', 'body', 'gloves', 'legs'].map(slot => [
        slot, Math.max(1, Math.min(30, Number(raw?.armor_levels?.[slot]) || 1)),
      ])),
      rings:Array.from({length:3}, (_, index) => {
        const value = Array.isArray(raw?.rings) ? String(raw.rings[index] || '') : '';
        return ringIds.has(value) ? value : '';
      }),
      ringRolls:Array.from({length:3}, (_, index) => {
        const source = Array.isArray(raw?.ring_rolls?.[index]) ? raw.ring_rolls[index] : [];
        if (!Array.isArray(raw?.rings) || !ringIds.has(String(raw.rings[index] || ''))) return [];
        const selected = [];
        source.forEach(value => {
          const stat = String(value?.stat || '');
          if (!Object.hasOwn(RING_STAT_LABELS, stat) || selected.some(row => row.stat === stat) || selected.length >= 2) return;
          selected.push({stat, interval:Math.max(0, Math.min(1, Number(value?.interval) || 0))});
        });
        return selected;
      }),
      rarities:normalizedRarities,
      gems:Object.fromEntries(Object.entries(GEM_TARGETS).map(([targetKey, target]) => [
        targetKey,
        Array.from({length:4}, (_, index) => {
          const value = String(raw?.gems?.[targetKey]?.[index] || '');
          const gem = itemById(catalog.gems, value);
          const capacity = RARITY_RULES[normalizedRarities[targetKey]]?.gemSlots || 1;
          return index < capacity && gemIds.has(value) && (gem?.effects || []).some(effect => effect.context_id === target.context) ? value : '';
        }),
      ])),
      character:{level:characterLevel, attributes},
      runMode,
      echoes:runMode === 'crucible' && Array.isArray(raw?.echoes) ? [...new Set(raw.echoes.map(String).filter(id => echoIds.has(id)))].slice(0, 20) : [],
    };
  }

  function bindEvents() {
    byId('nrftw-picker-search')?.addEventListener('input', renderPicker);
    byId('nrftw-picker-type-filter')?.addEventListener('change', event => { pickerFilter = event.target.value; renderPicker(); });
    byId('nrftw-picker-rarity-filter')?.addEventListener('change', event => { pickerRarity = event.target.value; renderPicker(); });
    byId('nrftw-refresh-builds')?.addEventListener('click', loadMyBuilds);
    byId('nrftw-picker-close')?.addEventListener('click', closeEquipmentPicker);
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && document.body.classList.contains('nrftw-picker-open')) {
        event.preventDefault();
        closeEquipmentPicker();
      }
    });
    document.querySelectorAll('[data-nrftw-picker]').forEach(button => {
      button.addEventListener('click', () => {
        const requestedPicker = button.dataset.nrftwPicker;
        setPickerType({
          combat:'runes',
          'combat-runes':'runes',
          equipment:'runes',
          'equipment-runes':'runes',
          'utility-runes':'utility',
        }[requestedPicker] || requestedPicker);
        if (pickerType === 'runes') sectionMode = 'combat';
        if (pickerType === 'utility') sectionMode = 'utility';
        if (pickerType === 'gems') sectionMode = 'gems';
        renderAll();
        openEquipmentPicker();
      });
    });
    document.querySelectorAll('[data-nrftw-tag]').forEach(button => {
      button.addEventListener('click', () => {
        state.tag = button.dataset.nrftwTag;
        renderTags();
      });
    });
    document.querySelectorAll('[data-nrftw-section]').forEach(button => {
      button.addEventListener('click', () => {
        sectionMode = button.dataset.nrftwSection;
        pickerFilter = '';
        const pickerBySection = {
          armament:'weapons',
          armor:'armor',
          rings:'rings',
          combat:'runes',
          utility:'utility',
          gems:'gems',
        };
        setPickerType(pickerBySection[sectionMode] || 'weapons');
        renderAll();
      });
    });
    document.querySelectorAll('[data-nrftw-mode]').forEach(button => {
      button.addEventListener('click', () => {
        state.runMode = button.dataset.nrftwMode;
        if (state.runMode === 'crucible') state.tag = 'crucible';
        if (state.runMode === 'leveling' && state.tag === 'crucible') state.tag = 'pve';
        if (state.runMode !== 'crucible' && pickerType === 'echoes') setPickerType('weapons');
        renderAll();
      });
    });
  }

  async function initialize() {
    bindEvents();
    const response = await fetch(CATALOG_URL, {credentials:'same-origin'});
    const payload = await readJsonResponse(response, 'Could not load the builder catalog');
    if (!response.ok) throw new Error(payload.error || 'Could not load NRFTW builder data');
    catalog = payload;
    loadRarityRules(catalog.equipment_rarities);
    catalog.armor = Array.isArray(catalog.armor) ? catalog.armor : [];
    catalog.rings = Array.isArray(catalog.rings) ? catalog.rings : [];
    catalog.quivers = Array.isArray(catalog.quivers) ? catalog.quivers : [];
    catalog.echoes = Array.isArray(catalog.echoes) ? catalog.echoes : [];
    catalog.gems = Array.isArray(catalog.gems) ? catalog.gems : [];
    catalog.runes = Array.isArray(catalog.runes)
      ? catalog.runes.filter(row => !NON_PLAYER_RUNE_IDS.has(row.id))
      : [];
    catalog.character = catalog.character || {};
    byId('nrftw-snapshot-label').textContent = 'Early Access';
    byId('nrftw-snapshot-build').textContent = payload.snapshot.steam_build_id;
    byId('nrftw-snapshot-weapons').textContent = String(payload.weapons.length);
    byId('nrftw-snapshot-runes').textContent = String(catalog.runes.length);
    byId('nrftw-snapshot-gems').textContent = String(catalog.gems.length);
    byId('nrftw-snapshot-armor').textContent = catalog.armor.length ? String(catalog.armor.length) : 'Not exported';
    byId('nrftw-snapshot-rings').textContent = catalog.rings.length ? String(catalog.rings.length) : 'Not exported';
    byId('nrftw-snapshot-armor').classList.toggle('ok', catalog.armor.length > 0);
    byId('nrftw-snapshot-rings').classList.toggle('ok', catalog.rings.length > 0);
    byId('nrftw-armor-progress').classList.toggle('w-full', catalog.armor.length > 0);
    byId('nrftw-ring-progress').classList.toggle('w-full', catalog.rings.length > 0);
    byId('nrftw-character-build').textContent = `Steam build ${payload.snapshot.steam_build_id}`;
    byId('nrftw-version-build').textContent = payload.snapshot.steam_build_id;
    byId('nrftw-version-release').textContent = payload.snapshot.release_id;
    document.querySelectorAll('.nrftw-inline-build').forEach(node => { node.textContent = payload.snapshot.steam_build_id; });
    state.sourceSnapshot = state.sourceSnapshot || payload.snapshot.release_id;
    setNotice(`Early Access build ${payload.snapshot.steam_build_id} · Build calculations pinned to this version.`);
    renderAll();
    enrichRuneDescriptions().catch(() => {});
    await loadMyBuilds();
  }

  async function ensureInitialized() {
    if (!initialization) initialization = initialize().catch(error => {
      initialization = null;
      setNotice(error.message, true);
      throw error;
    });
    return initialization;
  }

  function setVisible(visible) {
    builderVisible = Boolean(visible);
    byId('nrftw-builder-shell')?.classList.toggle('hidden', !visible);
    byId('er-builder-shell')?.classList.toggle('hidden', visible);
    byId('builder-mobile-tabs')?.classList.toggle('hidden', visible);
    byId('build-community')?.classList.add('hidden');
    if (visible) byId('view-only-banner')?.classList.add('hidden');
    byId('builder-attribution')?.classList.toggle('hidden', visible);
    byId('header-start-run')?.classList.remove('hidden');
    byId('builder-level-badge')?.classList.toggle('hidden', visible);
    if (!visible) closeEquipmentPicker();
    if (visible) {
      syncNrftwHistoryButton();
      ensureInitialized().catch(() => {});
    } else {
      window.syncBuildHistoryButton?.();
    }
  }

  function reset() {
    closeEquipmentPicker();
    state = {id:null, shareToken:'', historyPublic:false, sourceSnapshot:catalog?.snapshot?.release_id || '', sourceStatus:'current', tag:'pve', runMode:'leveling', echoes:[], character:defaultCharacter(), sets:[defaultSet(), defaultSet(), defaultSet()], armor:defaultArmor(), armorLevels:defaultArmorLevels(), rings:['','',''], ringRolls:defaultRingRolls(), utility:['','','',''], rarities:defaultRarities(), gems:defaultGems()};
    latestCalculation = null;
    latestCalculationKey = '';
    activeSet = 0;
    pickerType = 'weapons';
    pickerFilter = '';
    pickerRarity = '';
    sectionMode = 'armament';
    pickerSlot = {kind:'weapon', index:0, runeIndex:null};
    if (byId('build-name')) byId('build-name').value = '';
    if (byId('nrftw-build-description')) byId('nrftw-build-description').value = '';
    if (byId('nrftw-build-public')) byId('nrftw-build-public').checked = false;
    if (byId('nrftw-picker-search')) byId('nrftw-picker-search').value = '';
    renderAll();
    syncNrftwHistoryButton();
    window.history.replaceState({}, '', '/soulslike/builder/?game=nrftw');
  }

  async function save(publicVisibility) {
    await ensureInitialized();
    if (typeof publicVisibility === 'boolean' && byId('nrftw-build-public')) {
      byId('nrftw-build-public').checked = publicVisibility;
    }
    const response = await csrfFetch(BUILDS_URL, {
      method:'POST',
      body:JSON.stringify({
        build_id:state.id,
        name:byId('build-name')?.value.trim() || 'Untitled Build',
        description:byId('nrftw-build-description')?.value.trim() || '',
        playstyle_tag:state.tag,
        is_public:Boolean(byId('nrftw-build-public')?.checked),
        payload:{sets:state.sets, armor:state.armor, armor_levels:state.armorLevels, rings:state.rings, ring_rolls:state.ringRolls, utility:state.utility, rarities:state.rarities, gems:state.gems, character:state.character, run_mode:state.runMode, echoes:state.echoes},
      }),
    });
    const result = await readJsonResponse(response, 'Could not save this build');
    if (!response.ok || !result.ok) throw new Error(result.error || 'Could not save build');
    state.id = Number(result.build_id);
    state.shareToken = result.share_token;
    state.historyPublic = false;
    state.sourceSnapshot = catalog.snapshot.release_id;
    state.sourceStatus = result.status?.key || 'current';
    await window.QuestLogBuilderJourney?.connectSavedBuild(state.id);
    const url = new URL('/soulslike/builder/', window.location.origin);
    url.searchParams.set('game', 'nrftw');
    url.searchParams.set('load', state.shareToken);
    window.history.replaceState({}, '', url.pathname + url.search);
    syncNrftwHistoryButton();
    const banner = byId('save-banner');
    const visibilityLabel = byId('nrftw-build-public')?.checked ? 'Published to QuestLog' : 'Saved privately';
    banner.innerHTML = `<i class="fas fa-check mr-2"></i>${result.updated ? 'Build updated' : 'Build saved'} · ${visibilityLabel} · Revision ${result.revision || 1} · ${result.status?.label || 'Current'}`;
    banner.classList.remove('hidden');
    setTimeout(() => banner.classList.add('hidden'), 4000);
    await loadMyBuilds();
  }

  async function loadMyBuilds() {
    const host = byId('nrftw-my-builds');
    if (!host) return;
    host.replaceChildren();
    const loading = document.createElement('div');
    loading.className = 'py-3 text-center text-xs text-gray-600';
    loading.textContent = 'Loading...';
    host.appendChild(loading);
    try {
      const response = await fetch(BUILDS_URL, {credentials:'same-origin'});
      const result = await readJsonResponse(response, 'Could not load saved builds');
      if (!response.ok) throw new Error(result.error || 'Could not load builds');
      host.replaceChildren();
      if (!result.builds.length) {
        loading.textContent = 'No saved builds yet';
        host.appendChild(loading);
        return;
      }
      result.builds.forEach(build => {
        const wrapper = document.createElement('div');
        wrapper.className = 'rounded hover:bg-white/5';
        const row = document.createElement('div');
        row.className = 'flex items-center gap-2 px-1 py-1.5';
        const load = document.createElement('button');
        load.type = 'button';
        load.className = 'min-w-0 flex-1 text-left';
        const title = document.createElement('div');
        title.className = 'truncate text-xs font-medium text-gray-200';
        title.textContent = build.name;
        const detail = document.createElement('div');
        detail.className = 'text-[10px] text-gray-600';
        detail.textContent = `${build.status?.label || 'Current'} · ${build.revision_count || 1} revision${build.revision_count === 1 ? '' : 's'} · ${build.playstyle_tag || 'pve'} · ${build.is_public ? 'Public' : 'Private'}`;
        load.append(title, detail);
        load.addEventListener('click', () => loadBuild(build.share_token));
        const history = document.createElement('button');
        history.type = 'button';
        history.className = 'px-1 text-xs text-gray-600 hover:text-amber-300';
        history.setAttribute('aria-label', `Show version history for ${build.name}`);
        history.innerHTML = '<i class="fas fa-clock-rotate-left" aria-hidden="true"></i>';
        const historyPanel = document.createElement('div');
        historyPanel.className = 'hidden border-t border-neutral-800 px-2 py-2';
        history.addEventListener('click', () => toggleBuildHistory(build, historyPanel));
        const archive = document.createElement('button');
        archive.type = 'button';
        archive.className = 'px-1 text-xs text-gray-600 hover:text-amber-300';
        const manuallyArchived = Boolean(build.manually_archived);
        const automaticallyArchived = build.status?.key === 'archived' && !manuallyArchived;
        archive.classList.toggle('hidden', automaticallyArchived);
        archive.setAttribute('aria-label', `${manuallyArchived ? 'Restore' : 'Archive'} ${build.name}`);
        archive.innerHTML = `<i class="fas ${manuallyArchived ? 'fa-box-open' : 'fa-box-archive'}" aria-hidden="true"></i>`;
        archive.addEventListener('click', () => archiveBuild(build.id, !manuallyArchived).catch(error => window.alert(error.message)));
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'px-1 text-xs text-gray-700 hover:text-red-400';
        remove.setAttribute('aria-label', `Delete ${build.name}`);
        remove.innerHTML = '<i class="fas fa-trash" aria-hidden="true"></i>';
        remove.addEventListener('click', () => deleteBuild(build.id, build.name));
        row.append(load, history, archive, remove);
        wrapper.append(row, historyPanel);
        host.appendChild(wrapper);
      });
    } catch (error) {
      loading.textContent = error.message;
    }
  }

  async function toggleBuildHistory(build, panel) {
    if (!panel.classList.contains('hidden')) {
      panel.classList.add('hidden');
      return;
    }
    panel.classList.remove('hidden');
    panel.textContent = 'Loading version history...';
    try {
      const response = await fetch(`${BUILDS_URL}${encodeURIComponent(build.share_token)}/revisions/`, {credentials:'same-origin'});
      const result = await readJsonResponse(response, 'Could not load build history');
      if (!response.ok) throw new Error(result.error || 'Could not load version history');
      panel.replaceChildren();
      const list = document.createElement('div');
      list.className = 'space-y-1';
      const comparisonHost = document.createElement('div');
      comparisonHost.className = 'mt-2';
      [...result.revisions].reverse().forEach(revision => {
        const row = document.createElement('div');
        row.className = 'flex items-center justify-between gap-2 text-[10px]';
        const label = document.createElement('div');
        label.className = 'min-w-0';
        const title = document.createElement('div');
        title.className = 'text-gray-300';
        title.textContent = `Revision ${revision.revision} · ${revision.status?.label || 'Current'}`;
        const profile = document.createElement('div');
        profile.className = 'truncate text-[9px] text-gray-600';
        profile.textContent = `${revision.patch_label || 'Pinned game build'} · Calculator pinned`;
        label.append(title, profile);
        row.appendChild(label);
        if (revision.revision > 1) {
          const compare = document.createElement('button');
          compare.type = 'button';
          compare.className = 'shrink-0 rounded border border-neutral-700 px-2 py-1 text-[9px] text-amber-300 hover:border-amber-600';
          compare.textContent = 'Compare previous';
          compare.addEventListener('click', () => loadRevisionComparison(
            build.share_token, revision.revision - 1, revision.revision,
            comparisonHost,
          ).catch(error => { comparisonHost.textContent = error.message; }));
          row.appendChild(compare);
        }
        list.appendChild(row);
      });
      panel.append(list, comparisonHost);
      if (result.revisions.length > 1) {
        const before = result.revisions[result.revisions.length - 2].revision;
        const after = result.revisions[result.revisions.length - 1].revision;
        await loadRevisionComparison(
          build.share_token, before, after, comparisonHost,
        );
      }
    } catch (error) {
      panel.textContent = error.message;
    }
  }

  async function loadRevisionComparison(token, before, after, host) {
    host.textContent = `Comparing revision ${before} with ${after}...`;
    const response = await fetch(`${BUILDS_URL}${encodeURIComponent(token)}/revisions/?from=${before}&to=${after}`, {credentials:'same-origin'});
    const result = await readJsonResponse(response, 'Could not compare build revisions');
    if (!response.ok) {
      host.textContent = result.error || 'Could not compare revisions';
      return;
    }
    const changes = result.comparison?.changes || [];
    host.replaceChildren();
    const heading = document.createElement('div');
    heading.className = 'border-t border-neutral-800 pt-2 text-[10px] font-bold text-gray-300';
    heading.textContent = `Revision ${before} → ${after} · ${changes.length} change${changes.length === 1 ? '' : 's'}`;
    host.appendChild(heading);
    if (!changes.length) {
      const empty = document.createElement('div');
      empty.className = 'mt-1 text-[10px] text-gray-600';
      empty.textContent = 'No player-facing build or calculator changes.';
      host.appendChild(empty);
      return;
    }
    const list = document.createElement('div');
    list.className = 'mt-1 max-h-56 space-y-1 overflow-y-auto pr-1';
    changes.forEach(change => {
      const row = document.createElement('div');
      row.className = 'rounded border border-neutral-800 bg-neutral-950 p-2 text-[10px]';
      const label = document.createElement('div');
      label.className = 'font-medium text-gray-300';
      label.textContent = `${change.section} · ${change.label}`;
      const values = document.createElement('div');
      values.className = 'mt-0.5 break-words text-gray-600';
      values.textContent = `${change.before} → ${change.after}`;
      row.append(label, values);
      list.appendChild(row);
    });
    host.appendChild(list);
  }

  function historyReasonLabel(reason) {
    if (reason === 'patch_update') return 'Updated for a new patch';
    if (reason === 'imported') return 'Imported build';
    if (reason === 'legacy') return 'Original build';
    return 'Saved build';
  }

  function historyStatusClass(status) {
    if (status === 'current') return 'border-emerald-700/40 bg-emerald-950/15 text-emerald-300';
    if (status === 'outdated') return 'border-amber-700/40 bg-amber-950/15 text-amber-300';
    return 'border-neutral-800 bg-neutral-900/65 text-gray-400';
  }

  function historyTimestamp(timestamp) {
    const date = new Date((Number(timestamp) || 0) * 1000);
    return Number.isNaN(date.getTime()) ? 'Unknown date' : date.toLocaleString([], {
      month:'short', day:'numeric', year:'numeric', hour:'numeric', minute:'2-digit',
    });
  }

  function renderHistoryDrawer(result) {
    const host = byId('build-history-list');
    if (!host) return;
    host.replaceChildren();
    const revisions = Array.isArray(result.revisions) ? [...result.revisions].reverse() : [];
    if (!revisions.length) {
      const empty = document.createElement('div');
      empty.className = 'py-12 text-center text-xs text-gray-600';
      empty.textContent = 'Save this build to create its first revision.';
      host.appendChild(empty);
      return;
    }
    revisions.forEach(revision => {
      const status = revision.status?.key || 'archived';
      const card = document.createElement('article');
      card.className = `rounded-xl border p-4 ${historyStatusClass(status)}`;
      const top = document.createElement('div');
      top.className = 'flex items-start justify-between gap-3';
      const details = document.createElement('div');
      details.className = 'min-w-0';
      const badges = document.createElement('div');
      badges.className = 'flex flex-wrap items-center gap-2';
      const statusBadge = document.createElement('span');
      statusBadge.className = 'rounded-full bg-black/20 px-2 py-1 text-[9px] font-black uppercase tracking-wider';
      statusBadge.textContent = revision.status?.label || 'Archived';
      const revisionLabel = document.createElement('strong');
      revisionLabel.className = 'text-xs text-white';
      revisionLabel.textContent = `Revision ${revision.revision}`;
      badges.append(statusBadge, revisionLabel);
      details.appendChild(badges);
      top.appendChild(details);
      const summary = revision.summary || {};
      const snapshot = document.createElement('div');
      snapshot.className = 'mt-3 rounded-lg border border-white/5 bg-black/20 p-3';
      const name = document.createElement('h3');
      name.className = 'truncate text-sm font-black text-white';
      name.textContent = revision.name || 'Untitled Build';
      const description = document.createElement('p');
      description.className = 'mt-1 line-clamp-2 text-[10px] leading-relaxed text-gray-500';
      description.textContent = revision.description || 'No description saved';
      const summaryGrid = document.createElement('div');
      summaryGrid.className = 'mt-3 grid grid-cols-2 gap-2';
      [
        ['Level', summary.level || 1],
        ['Class', summary.class_name || 'Coming with 1.0'],
        ['Weapon Set 1', summary.weapon_set_1 || 'Empty'],
        ['Weapon Set 2', summary.weapon_set_2 || 'Empty'],
      ].forEach(([labelText, valueText]) => {
        const field = document.createElement('div');
        field.className = 'min-w-0 rounded-md bg-black/20 px-2.5 py-2';
        const label = document.createElement('p');
        label.className = 'text-[8px] font-black uppercase tracking-wider text-gray-600';
        label.textContent = labelText;
        const value = document.createElement('p');
        value.className = 'mt-0.5 truncate text-[11px] font-bold text-gray-200';
        value.textContent = String(valueText);
        value.title = String(valueText);
        field.append(label, value);
        summaryGrid.appendChild(field);
      });
      snapshot.append(name, description, summaryGrid);
      const pinned = document.createElement('p');
      pinned.className = 'mt-3 text-[10px] font-bold text-gray-300';
      pinned.textContent = `${revision.patch_label || 'Pinned game build'} · Calculator pinned`;
      const meta = document.createElement('p');
      meta.className = 'mt-1 text-[9px] text-gray-600';
      meta.textContent = `${historyReasonLabel(revision.reason)} · ${historyTimestamp(revision.created_at)}`;
      const comparisonHost = document.createElement('div');
      comparisonHost.className = 'hidden mt-3 rounded-lg border border-neutral-800 bg-neutral-950/70 p-3';
      comparisonHost.dataset.nrftwRevisionComparison = String(revision.revision);
      if (Number(revision.revision) > 1) {
        const compare = document.createElement('button');
        compare.type = 'button';
        compare.className = 'shrink-0 rounded-lg border border-amber-700/50 px-2.5 py-1.5 text-[9px] font-bold text-amber-300 hover:bg-amber-900/20';
        compare.textContent = `Compare to Rev. ${Number(revision.revision) - 1}`;
        compare.title = `Show everything that changed between Revision ${Number(revision.revision) - 1} and Revision ${revision.revision}`;
        compare.dataset.defaultLabel = compare.textContent;
        compare.dataset.builderAction = 'compare-nrftw-revision';
        compare.dataset.beforeRevision = String(Number(revision.revision) - 1);
        compare.dataset.afterRevision = String(revision.revision);
        compare.dataset.nrftwCompareButton = 'true';
        top.appendChild(compare);
      }
      card.append(top, snapshot, pinned, meta, comparisonHost);
      host.appendChild(card);
    });
  }

  async function toggleRevisionComparison(control) {
    const card = control?.closest('article');
    const comparisonHost = card?.querySelector('[data-nrftw-revision-comparison]');
    const drawer = byId('build-history-list');
    if (!comparisonHost || !drawer || !state.shareToken) return;
    if (!comparisonHost.classList.contains('hidden')) {
      comparisonHost.classList.add('hidden');
      control.textContent = control.dataset.defaultLabel || 'Compare previous';
      return;
    }
    drawer.querySelectorAll('[data-nrftw-revision-comparison]').forEach(panel => panel.classList.add('hidden'));
    drawer.querySelectorAll('[data-nrftw-compare-button]').forEach(button => {
      button.textContent = button.dataset.defaultLabel || 'Compare previous';
    });
    const before = Number(control.dataset.beforeRevision);
    const after = Number(control.dataset.afterRevision);
    if (!Number.isInteger(before) || !Number.isInteger(after) || before < 1 || after <= before) return;
    control.disabled = true;
    control.textContent = 'Comparing...';
    comparisonHost.classList.remove('hidden');
    try {
      await loadRevisionComparison(state.shareToken, before, after, comparisonHost);
      control.textContent = 'Hide comparison';
    } catch (error) {
      comparisonHost.textContent = error.message;
      control.textContent = 'Try comparison again';
    } finally {
      control.disabled = false;
    }
  }

  async function openHistory() {
    if (!state.shareToken) return;
    const publicView = Boolean(state.historyPublic);
    window.configureBuildHistoryPanel?.({
      eyebrow:'NRFTW pinned build versions',
      intro:publicView
        ? 'See how this public build changed across saved revisions and game patches.'
        : 'Review saved revisions and compare their pinned game-patch calculations.',
      middleStatus:'Outdated',
      lifecycleNote:'Each revision stays pinned to its original Steam build and calculator. Compare shows what changed from the revision immediately before it.',
      publicView:false,
    });
    byId('build-history-overlay')?.classList.remove('hidden');
    byId('build-history-panel')?.classList.remove('hidden');
    document.body.classList.add('overflow-hidden');
    const host = byId('build-history-list');
    if (host) host.innerHTML = '<div class="py-12 text-center text-xs text-gray-600"><i class="fas fa-circle-notch fa-spin mr-2"></i>Loading history...</div>';
    try {
      const response = await fetch(`${BUILDS_URL}${encodeURIComponent(state.shareToken)}/revisions/`, {credentials:'same-origin'});
      const result = await readJsonResponse(response, 'Could not load build history');
      if (!response.ok) throw new Error(result.error || 'Could not load build history');
      renderHistoryDrawer(result);
    } catch (error) {
      if (host) host.textContent = error.message;
    }
  }

  async function archiveBuild(buildId, archived) {
    const response = await csrfFetch(`${BUILDS_URL}${Number(buildId)}/archive/`, {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({archived}),
    });
    const result = await readJsonResponse(response, 'Could not update this build');
    if (!response.ok || !result.ok) throw new Error(result.error || 'Could not update archive status');
    await loadMyBuilds();
  }

  async function loadBuild(token, viewOnly = false) {
    await ensureInitialized();
    const response = await fetch(`${BUILDS_URL}${encodeURIComponent(token)}/`, {credentials:'same-origin'});
    const result = await readJsonResponse(response, 'Could not load this build');
    if (!response.ok) throw new Error(result.error || 'Could not load build');
    const clean = cleanPayload(result.payload);
    state = {
      id:result.owned && !viewOnly ? Number(result.id) : null,
      shareToken:result.share_token,
      historyPublic:viewOnly || !result.owned,
      sourceSnapshot:result.snapshot || '',
      sourceStatus:result.status?.key || 'current',
      tag:result.tag || 'pve',
      character:clean.character,
      sets:clean.sets,
      armor:clean.armor,
      armorLevels:clean.armorLevels,
      rings:clean.rings,
      ringRolls:clean.ringRolls,
      utility:clean.utility,
      rarities:clean.rarities,
      gems:clean.gems,
      runMode:clean.runMode,
      echoes:clean.echoes,
    };
    byId('build-name').value = result.name || '';
    byId('nrftw-build-description').value = result.description || '';
    byId('nrftw-build-public').checked = Boolean(result.is_public);
    renderAll();
    if (result.snapshot && result.snapshot !== catalog.snapshot.release_id) {
      setNotice(`This is an ${result.status?.label || 'older'} patch build. Review the version comparison before saving it against Early Access build ${catalog.snapshot.steam_build_id}.`, true);
    } else {
      setNotice(`Early Access build ${catalog.snapshot.steam_build_id} · Build version matched.`);
    }
    const url = new URL('/soulslike/builder/', window.location.origin);
    url.searchParams.set('game', 'nrftw');
    url.searchParams.set(viewOnly ? 'view' : 'load', result.share_token);
    window.history.replaceState({}, '', url.pathname + url.search);
    syncNrftwHistoryButton();
  }

  function deviceSnapshot() {
    return {
      payload: {
        sets:state.sets, armor:state.armor, armor_levels:state.armorLevels,
        rings:state.rings, ring_rolls:state.ringRolls, utility:state.utility,
        rarities:state.rarities, gems:state.gems, character:state.character,
        run_mode:state.runMode, echoes:state.echoes,
      },
      name:byId('build-name')?.value.trim() || 'Untitled Build',
      description:byId('nrftw-build-description')?.value.trim() || '',
      playstyle_tag:state.tag,
      is_public:false,
    };
  }

  async function loadDeviceSnapshot(snapshot) {
    await ensureInitialized();
    const clean = cleanPayload(snapshot?.payload || {});
    state = {
      id:null, shareToken:'', historyPublic:false,
      sourceSnapshot:catalog.snapshot.release_id, sourceStatus:'current',
      tag:snapshot?.playstyle_tag || 'pve', character:clean.character,
      sets:clean.sets, armor:clean.armor, armorLevels:clean.armorLevels,
      rings:clean.rings, ringRolls:clean.ringRolls, utility:clean.utility,
      rarities:clean.rarities, gems:clean.gems, runMode:clean.runMode,
      echoes:clean.echoes,
    };
    byId('build-name').value = snapshot?.name || '';
    byId('nrftw-build-description').value = snapshot?.description || '';
    if (byId('nrftw-build-public')) byId('nrftw-build-public').checked = false;
    renderAll();
    syncNrftwHistoryButton();
  }

  async function deleteBuild(buildId, name = 'this build') {
    if (!window.confirm(`Delete ${name}?`)) return;
    const response = await csrfFetch(`${BUILDS_URL}${Number(buildId)}/delete/`, {method:'DELETE'});
    const result = await readJsonResponse(response, 'Could not remove this build');
    if (!response.ok || !result.ok) throw new Error(result.error || 'Could not delete build');
    if (state.id === Number(buildId)) reset();
    await loadMyBuilds();
  }

  window.nrftwBuilderInitialize = ensureInitialized;
  window.nrftwBuilderSetVisible = setVisible;
  window.nrftwBuilderReset = reset;
  window.nrftwBuilderSave = publicVisibility => save(publicVisibility).catch(error => window.alert(error.message));
  window.nrftwBuilderLoadMyBuilds = loadMyBuilds;
  window.nrftwBuilderLoad = token => loadBuild(token).catch(error => window.alert(error.message));
  window.nrftwBuilderLoadViewOnly = token => loadBuild(token, true).catch(error => window.alert(error.message));
  window.nrftwBuilderDeviceSnapshot = deviceSnapshot;
  window.nrftwBuilderLoadDeviceSnapshot = snapshot => loadDeviceSnapshot(snapshot);
  window.nrftwBuilderDelete = (id, name) => deleteBuild(id, name).catch(error => window.alert(error.message));
  window.nrftwBuilderBuildId = () => state.id;
  window.nrftwBuilderHistoryAvailable = () => Boolean(state.shareToken);
  window.nrftwBuilderOpenHistory = () => openHistory().catch(error => window.alert(error.message));
  window.nrftwBuilderCompareRevision = control => toggleRevisionComparison(control);
  window.nrftwBuilderCollectionItems = () => {
    if (!catalog) return [];
    const rows = [];
    const add = (type, item, label) => {
      if (!item) return;
      rows.push({item_type:type, item_id:null, item_name:item.name, location_hint:''});
    };
    state.sets.forEach((set, index) => {
      add('weapon', itemById(catalog.weapons, set.weapon), `Weapon set ${index + 1}`);
      const offhand = offhandById(set.offhand);
      add(offhand?.quiver_type ? 'quiver' : 'shield', offhand, `Off hand ${index + 1}`);
      set.runes.forEach((id, runeIndex) => add('rune', itemById(catalog.runes, id), `Set ${index + 1} rune ${runeIndex + 1}`));
    });
    Object.entries(state.armor).forEach(([slot, id]) => add('armor', itemById(catalog.armor, id), slot));
    state.rings.forEach((id, index) => add('ring', itemById(catalog.rings, id), `Ring ${index + 1}`));
    state.utility.forEach((id, index) => add('rune', itemById(catalog.runes, id), `Utility rune ${index + 1}`));
    return rows;
  };
})();
