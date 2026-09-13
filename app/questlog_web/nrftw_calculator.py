"""Source-backed NRFTW builder calculations.

Every result is pinned to the Steam build carried by the calculator dataset.
Early Access build 22928553 is calculation profile 1; a 1.0 import must use a
new profile instead of silently changing saved Early Access builds. Unknown
equipment layers are reported as incomplete rather than filled with community
values or inferred constants.
"""

from __future__ import annotations


ATTRIBUTE_TO_STAT = {
    'health': 0,
    'stamina': 1,
    'focus': 2,
    'equip_load': 6,
}

REQUIREMENT_ATTRIBUTES = ('strength', 'dexterity', 'faith', 'intelligence')

ARMOR_STAT_NAMES = {
    0: 'armor',
    1: 'poise_defense',
    2: 'weight',
    3: 'durability',
    4: 'fire_defense',
    5: 'cold_defense',
    6: 'lightning_defense',
    7: 'plague_defense',
    8: 'focus_gain',
    9: 'stamina_regeneration',
}

SHIELD_STAT_NAMES = {
    0: 'shield_armor',
    1: 'poise_defense',
    2: 'weight',
    3: 'focus_gain_on_block',
    4: 'poise_damage_on_block',
    5: 'durability',
}

QUIVER_STAT_NAMES = {
    0: 'attack_stamina_cost',
    1: 'focus_gain_on_hit',
    2: 'weight',
    3: 'durability',
}

TRINKET_STAT_NAMES = {
    0: 'fire_damage_taken',
    1: 'cold_damage_taken',
    2: 'lightning_damage_taken',
    3: 'plague_damage_taken',
    4: 'durability',
}

CALCULATION_PROFILES = {
    '22928553': {
        'id': 'early_access-22928553-v2',
        'channel': 'early_access',
        'revision': 2,
    },
}


def _decimal(value, default=0.0):
    if isinstance(value, dict):
        if isinstance(value.get('decimal'), (int, float)):
            value = value['decimal']
        elif isinstance(value.get('raw_value'), (int, float)):
            value = value['raw_value'] / 65536
        elif isinstance(value.get('RawValue'), (int, float)):
            value = value['RawValue'] / 65536
    return float(value) if isinstance(value, (int, float)) else default


def _entry_map(value):
    rows = value if isinstance(value, list) else (
        (value or {}).get('entries') if isinstance(value, dict) else []
    )
    return {
        row.get('key'): row.get('value')
        for row in rows or []
        if isinstance(row, dict)
    }


def _modifier_map(keys, values):
    if not isinstance(keys, list) or not isinstance(values, list):
        return {}
    return {
        int(stat): modifier
        for stat, modifier in zip(keys, values)
        if isinstance(stat, int) and isinstance(modifier, dict)
    }


def _armor_type_modifiers(armor_rules):
    """Recover the four slot maps from the exported serializer layout.

    Quantum's nested dictionary is represented as alternating key/value arrays
    plus a serializer tail in this release. The slot identity is verified by
    the exported ArmourType enum used on the catalog records.
    """
    raw = armor_rules.get('ArmorTypeCoreStatModifiers') or {}
    rows = raw.get('entries') or []
    serializer = armor_rules.get('_serializer_entries') or []
    if len(rows) < 5 or not serializer:
        return {}
    tail = serializer[0] if isinstance(serializer[0], dict) else {}
    final = _entry_map(tail.get('value'))
    # ArmourType: 1 helm, 2 body, 3 legs, 4 gloves. The first modifier
    # array is the final (gloves) value emitted ahead of the keyed arrays.
    return {
        1: _modifier_map(rows[2].get('value'), rows[3].get('value')),
        2: _modifier_map(rows[4].get('value'), tail.get('key')),
        3: {int(key): value for key, value in final.items()
            if isinstance(key, int) and isinstance(value, dict)},
        4: _modifier_map(rows[0].get('value'), rows[1].get('value')),
    }


def _shield_type_modifiers(shield_rules):
    """Recover small, medium, and greatshield maps from this release.

    The source serializer emitted the no-shield and three concrete maps across
    the named field, a serializer tail, and one preserved conflict fragment.
    The mapping is pinned to the exported ShieldType values for build 22928553.
    """
    raw = shield_rules.get('ShieldTypeCoreStatModifiers') or {}
    rows = raw.get('entries') or []
    if len(rows) < 4:
        return {}
    small = _modifier_map(rows[2].get('value'), rows[3].get('value'))
    medium = {
        int(key): value for key, value in _entry_map(shield_rules).items()
        if isinstance(key, int) and isinstance(value, dict)
    }
    conflicts = shield_rules.get('_conflicting_fragments') or []
    great = {}
    if conflicts and isinstance(conflicts[0], dict):
        great = {
            int(key): value
            for key, value in _entry_map(conflicts[0].get('value')).items()
            if isinstance(key, int) and isinstance(value, dict)
        }
    return {31: small, 33: medium, 34: great}


def _quiver_type_modifiers(quiver_rules):
    # QuiverType 0 is the empty/no-quiver map. The concrete type-1 modifiers
    # are preserved in the serializer tail at the section root.
    concrete = {
        int(key): value for key, value in _entry_map(quiver_rules).items()
        if isinstance(key, int) and isinstance(value, dict)
    }
    return {1: concrete} if concrete else {}


def _item_core_modifiers(item):
    raw = (item.get('gameplay') or {}).get('ItemCoreStatsModifiers') or []
    return _modifier_map(
        raw[0] if len(raw) > 0 else [],
        raw[1] if len(raw) > 1 else [],
    )


def _apply_core_modifier(model, modifier):
    if not modifier or modifier.get('IgnoreValue'):
        return model
    return {
        **model,
        'value': (
            model['value'] * _decimal(modifier.get('ValueMultiplier'), 1.0)
        ) + _decimal(modifier.get('ValueOffset')),
        'growth': model['growth'] * _decimal(
            modifier.get('GrowthMultiplier'), 1.0
        ),
        'interval': model['interval'] + _decimal(
            modifier.get('IntervalModifier')
        ),
    }


def armor_stats(config, item, upgrade_level=1, interval_roll=0.0):
    """Calculate one armor piece from its decoded core-stat balance rules."""
    rows = (config.get('balance_sections') or {}).get('Armor') or []
    rules = rows[0] if isinstance(rows, list) and rows else rows
    if not isinstance(rules, dict):
        return {}
    scaling = _entry_map(rules.get('CoreStatScaling'))
    armor_type = ((item.get('item_types') or {}).get('ArmourType') or
                  ((item.get('gameplay') or {}).get('ItemType') or {}).get('ArmourType'))
    slot_modifiers = _armor_type_modifiers(rules).get(armor_type, {})
    if not slot_modifiers:
        return {}
    item_modifiers = _item_core_modifiers(item)
    level = max(1, min(30, int(upgrade_level or 1)))
    roll = max(0.0, min(1.0, float(interval_roll or 0.0)))
    result = {}
    for stat_type, stat_name in ARMOR_STAT_NAMES.items():
        source = scaling.get(stat_type)
        if not isinstance(source, dict):
            continue
        model = {
            'value': _decimal(source.get('Value')),
            'growth': _decimal(source.get('Growth')),
            'interval': _decimal(source.get('Interval')),
            'percentage': bool(source.get('PercentageStat')),
        }
        model = _apply_core_modifier(model, slot_modifiers.get(stat_type))
        model = _apply_core_modifier(model, item_modifiers.get(stat_type))
        value = model['value'] + (model['growth'] * (level - 1)) + (
            model['interval'] * roll
        )
        result[stat_name] = round(value, 6)
    return result


def _equipment_stats(
    config, item, section_name, stat_names, type_field=None,
    type_modifier_loader=None, upgrade_level=1, interval_roll=0.0,
):
    """Calculate a decoded shield, quiver, or trinket core-stat model."""
    rows = (config.get('balance_sections') or {}).get(section_name) or []
    rules = rows[0] if isinstance(rows, list) and rows else rows
    if not isinstance(rules, dict):
        return {}
    scaling = _entry_map(rules.get('CoreStatScaling'))
    type_modifiers = {}
    if type_field and type_modifier_loader:
        item_type = ((item.get('item_types') or {}).get(type_field) or
                     ((item.get('gameplay') or {}).get('ItemType') or {}).get(type_field))
        type_modifiers = type_modifier_loader(rules).get(item_type, {})
        if not type_modifiers:
            return {}
    item_modifiers = _item_core_modifiers(item)
    level = max(1, min(30, int(upgrade_level or 1)))
    roll = max(0.0, min(1.0, float(interval_roll or 0.0)))
    result = {}
    for stat_type, stat_name in stat_names.items():
        source = scaling.get(stat_type)
        if not isinstance(source, dict):
            continue
        model = {
            'value': _decimal(source.get('Value')),
            'growth': _decimal(source.get('Growth')),
            'interval': _decimal(source.get('Interval')),
            'percentage': bool(source.get('PercentageStat')),
        }
        model = _apply_core_modifier(model, type_modifiers.get(stat_type))
        model = _apply_core_modifier(model, item_modifiers.get(stat_type))
        value = model['value'] + (model['growth'] * (level - 1)) + (
            model['interval'] * roll
        )
        result[stat_name] = round(value, 6)
    return result


def shield_stats(config, item, upgrade_level=1, interval_roll=0.0):
    return _equipment_stats(
        config, item, 'Shield', SHIELD_STAT_NAMES, 'ShieldType',
        _shield_type_modifiers, upgrade_level, interval_roll,
    )


def quiver_stats(config, item, upgrade_level=1, interval_roll=0.0):
    return _equipment_stats(
        config, item, 'Quiver', QUIVER_STAT_NAMES, 'QuiverType',
        _quiver_type_modifiers, upgrade_level, interval_roll,
    )


def trinket_stat_ranges(config, item):
    """Return possible ring rolls without pretending all random rolls apply."""
    low = _equipment_stats(config, item, 'Trinket', TRINKET_STAT_NAMES, interval_roll=0)
    high = _equipment_stats(config, item, 'Trinket', TRINKET_STAT_NAMES, interval_roll=1)
    return {
        name: {'minimum': low.get(name), 'maximum': high.get(name)}
        for name in TRINKET_STAT_NAMES.values()
        if name in low and name in high and (low[name] or high[name])
    }


def calculation_profile(config):
    steam_build_id = str(((config.get('game') or {}).get('steam_build_id') or ''))
    profile = CALCULATION_PROFILES.get(steam_build_id)
    if profile:
        return {**profile, 'steam_build_id': steam_build_id}
    return {
        'id': f'unverified-{steam_build_id or "unknown"}',
        'channel': 'unverified',
        'revision': 0,
        'steam_build_id': steam_build_id,
    }


def curve_keyframes(curve):
    return (((curve or {}).get('Keys') or {}).get('keyframes') or [])


def evaluate_curve(curve, position):
    """Clamp and linearly interpolate exported fixed-point keyframes."""
    points = [
        (_decimal(row.get('time')), _decimal(row.get('value')))
        for row in curve_keyframes(curve)
    ]
    if not points:
        logic = (curve or {}).get('CurveLogic') or []
        parameters = logic[1] if len(logic) > 1 and isinstance(logic[1], dict) else {}
        return _decimal(parameters.get('BaseValue')) + (
            _decimal(parameters.get('Growth')) * float(position)
        )
    points.sort(key=lambda row: row[0])
    x = float(position)
    if x <= points[0][0]:
        return points[0][1]
    if x >= points[-1][0]:
        return points[-1][1]
    for (left_x, left_y), (right_x, right_y) in zip(points, points[1:]):
        if left_x <= x <= right_x:
            if right_x == left_x:
                return right_y
            ratio = (x - left_x) / (right_x - left_x)
            return left_y + ((right_y - left_y) * ratio)
    return points[-1][1]


def _hero_rules(config):
    rows = (config.get('balance_sections') or {}).get('HeroStats') or []
    return next(
        (row for row in rows if isinstance(row, dict) and 'AttributesPerLevel' in row),
        {},
    )


def character_totals(config, level, attributes):
    """Calculate decoded base + attribute values for known character stats."""
    sections = config.get('balance_sections') or {}
    hero = _hero_rules(config)
    totals = {stat: 0.0 for stat in ATTRIBUTE_TO_STAT.values()}
    for row in (hero.get('BaseStatList') or {}).get('m_list') or []:
        stat_type = row.get('StatType')
        if stat_type in totals:
            totals[stat_type] += _decimal(row.get('BaseValue'))
    for row in (hero.get('StatsList') or {}).get('m_list') or []:
        stat_type = row.get('StatType')
        if stat_type in totals and row.get('ModificationType') == 0:
            totals[stat_type] += evaluate_curve(row.get('Curve'), level)

    scaling = (sections.get('AttributeScaling') or {}).get('Scaling') or {}
    by_attribute_type = {
        row.get('AttributeType'): row
        for row in scaling.get('m_list') or []
        if isinstance(row, dict)
    }
    enum_rows = (config.get('enums') or {}).get('attribute_type') or []
    enum_values = {row.get('name'): row.get('value') for row in enum_rows}
    for name, stat_type in ATTRIBUTE_TO_STAT.items():
        row = by_attribute_type.get(enum_values.get(
            'item_load' if name == 'equip_load' else name
        ))
        if row and row.get('ModificationType') == 0:
            totals[stat_type] += evaluate_curve(
                row.get('Curve'), attributes.get(name, 10)
            )
    return {
        name: round(totals[stat_type], 4)
        for name, stat_type in ATTRIBUTE_TO_STAT.items()
    }


def resistance_reduction(elements, armor):
    curve = (elements.get('resistance_formulas') or {}).get(
        'ArmorResistanceCurve'
    )
    return max(0.0, min(1.0, evaluate_curve(curve, max(0.0, armor))))


def equipment_requirements(config, item):
    """Decode the equipment attribute mask and its level-tier requirement."""
    gameplay = item.get('gameplay') or {}
    mask = gameplay.get('BaseAttributes')
    if not isinstance(mask, int) or mask <= 0:
        return []
    enum_rows = (config.get('enums') or {}).get('attribute_type') or []
    enum_values = {row.get('name'): row.get('value') for row in enum_rows}
    attributes = [
        name for name in REQUIREMENT_ATTRIBUTES
        if isinstance(enum_values.get(name), int)
        and mask & (1 << enum_values[name])
    ]
    if not attributes:
        return []
    sections = config.get('balance_sections') or {}
    tier = evaluate_curve(
        (sections.get('Progression') or {}).get('TierProgressionCurve'),
        gameplay.get('DropLevel') or 1,
    )
    curve_name = {
        1: 'SingleRequirementsScalingCurve',
        2: 'DoubleRequirementsScalingCurve',
        3: 'TripleRequirementsScalingCurve',
    }.get(len(attributes))
    curve = (sections.get('AttributeScaling') or {}).get(curve_name or '')
    if not curve:
        return []
    value = max(0, round(evaluate_curve(curve, tier)))
    return [{'attribute': name, 'value': value} for name in attributes]


def load_class(config, weight, capacity):
    entries = (((config.get('balance_sections') or {}).get('Equipment') or {})
               .get('WeightClassBalance') or {}).get('entries') or []
    names = ('Light', 'Normal', 'Heavy', 'Overloaded')
    ratio = (float(weight) / float(capacity)) if capacity > 0 else 0.0
    for index, entry in enumerate(entries):
        value = entry.get('value') or {}
        if ratio <= _decimal(value.get('LoadRatioThreshold'), 10.0):
            return {
                'name': names[index] if index < len(names) else f'Class {index + 1}',
                'ratio': ratio,
                'stamina_recovery_multiplier': _decimal(
                    value.get('StaminaRecoveryMultiplier'), 1.0
                ),
            }
    return {'name': 'Overloaded', 'ratio': ratio, 'stamina_recovery_multiplier': 0.6}


def _gem_effect_key(effect):
    return (
        str(effect.get('target') or ''),
        int(effect.get('slot') or 0),
        str(effect.get('gem_id') or ''),
    )


def _gem_modifiers(gem_effects, application, stat, target=None):
    rows = []
    for effect in gem_effects or []:
        calculation = effect.get('calculation') or {}
        if calculation.get('classification') != 'deterministic':
            continue
        if calculation.get('application') != application:
            continue
        if calculation.get('stat') != stat:
            continue
        if target is not None and effect.get('target') != target:
            continue
        if isinstance(calculation.get('value'), (int, float)):
            rows.append(effect)
    return rows


def _apply_gem_percent(value, effects, applied_effects, minimum=0.0):
    """Apply exported unconditional `increased/decreased by` modifiers."""
    modifier = sum(
        float((effect.get('calculation') or {}).get('value') or 0)
        for effect in effects
    )
    applied_effects.update(_gem_effect_key(effect) for effect in effects)
    return max(minimum, float(value) * (1 + modifier))


def calculate_build(
    config, calculations, items, build, gem_effects=None,
):
    gem_effects = list(gem_effects or [])
    applied_gem_effects = set()
    character = build.get('character') or {}
    totals = character_totals(
        config,
        character.get('level', 1),
        character.get('attributes') or {},
    )
    for stat in ('health', 'stamina'):
        effects = _gem_modifiers(gem_effects, 'character', stat)
        if effects:
            totals[stat] = round(_apply_gem_percent(
                totals.get(stat, 0), effects, applied_gem_effects,
            ), 4)
    calculation_map = {
        row.get('item_id'): row for row in calculations.get('weapons') or []
    }
    item_map = {row.get('id'): row for row in items}
    weapons = []
    known_weight = 0.0
    offhands = []
    for index, selected in enumerate(build.get('sets') or []):
        item_id = selected.get('weapon')
        calculation = calculation_map.get(item_id)
        if not calculation:
            continue
        upgrade_level = selected.get('level', 1)
        level_row = next(
            (row for row in calculation.get('levels') or []
             if row.get('upgrade_level') == upgrade_level),
            {},
        )
        stats = {
            str(row.get('stat_type')): _decimal(row.get('value'))
            for row in level_row.get('stats') or []
        }
        item = item_map.get(item_id) or {}
        target = f'weapon_{index}'
        calculated_stats = dict(stats)
        weapon_stat_map = {
            'poise_damage': '1',
            'attack_stamina_cost': '2',
            'focus_gain': '3',
        }
        for stat, stat_type in weapon_stat_map.items():
            effects = _gem_modifiers(
                gem_effects, 'weapon', stat, target=target,
            )
            if effects and stat_type in calculated_stats:
                calculated_stats[stat_type] = round(_apply_gem_percent(
                    calculated_stats[stat_type], effects,
                    applied_gem_effects,
                ), 6)
        weight_effects = _gem_modifiers(
            gem_effects, 'equipment', 'weight', target=target,
        )
        if weight_effects and '4' in calculated_stats:
            calculated_stats['4'] = round(_apply_gem_percent(
                calculated_stats['4'], weight_effects,
                applied_gem_effects,
            ), 6)
        damage_school = (item.get('weapon') or {}).get('damage_school')
        infusions = [
            effect for effect in gem_effects
            if effect.get('target') == target
            and (effect.get('calculation') or {}).get('classification') == 'deterministic'
            and (effect.get('calculation') or {}).get('application') == 'damage_school'
            and (effect.get('calculation') or {}).get('damage_school')
        ]
        infusion_schools = {
            (effect.get('calculation') or {}).get('damage_school')
            for effect in infusions
        }
        if len(infusion_schools) == 1:
            damage_school = next(iter(infusion_schools))
            applied_gem_effects.update(
                _gem_effect_key(effect) for effect in infusions
            )
        damage_effects = _gem_modifiers(
            gem_effects, 'damage', damage_school,
        )
        if damage_effects and '0' in calculated_stats:
            calculated_stats['0'] = round(_apply_gem_percent(
                calculated_stats['0'], damage_effects,
                applied_gem_effects,
            ), 6)
        known_weight += calculated_stats.get('4', 0.0)
        requirements = equipment_requirements(config, item)
        weapons.append({
            'set': index + 1,
            'item_id': item_id,
            'upgrade_level': upgrade_level,
            'damage_school': damage_school,
            'intrinsic': stats,
            'calculated': calculated_stats,
            'requirements': [
                {
                    **requirement,
                    'current': (character.get('attributes') or {}).get(
                        requirement['attribute'], 0
                    ),
                    'met': (character.get('attributes') or {}).get(
                        requirement['attribute'], 0
                    ) >= requirement['value'],
                }
                for requirement in requirements
            ],
            'character_scaled_damage': None,
        })
    for index, selected in enumerate(build.get('sets') or []):
        offhand_id = selected.get('offhand')
        offhand = item_map.get(offhand_id) or {}
        category = str(offhand.get('category') or '').lower()
        upgrade_level = selected.get('level', 1)
        if category == 'shield':
            stats = shield_stats(config, offhand, upgrade_level)
        elif category == 'quiver':
            stats = quiver_stats(config, offhand, upgrade_level)
        else:
            stats = {}
        if not offhand_id or not stats:
            continue
        target = f'shield_{index}'
        calculated_stats = dict(stats)
        for application, stat in (
            ('offhand', 'poise_damage_on_block'),
            ('equipment', 'poise_defense'),
            ('equipment', 'focus_gain'),
            ('equipment', 'weight'),
        ):
            effects = _gem_modifiers(
                gem_effects, application, stat, target=target,
            )
            result_stat = {
                'focus_gain': 'focus_gain_on_block',
            }.get(stat, stat)
            if effects and result_stat in calculated_stats:
                calculated_stats[result_stat] = round(_apply_gem_percent(
                    calculated_stats[result_stat], effects,
                    applied_gem_effects,
                ), 6)
        known_weight += calculated_stats.get('weight', 0.0)
        offhands.append({
            'set': index + 1,
            'item_id': offhand_id,
            'category': category,
            'upgrade_level': upgrade_level,
            'intrinsic': stats,
            'calculated': calculated_stats,
            'requirements': equipment_requirements(config, offhand),
        })
    armor = []
    armor_totals = {name: 0.0 for name in ARMOR_STAT_NAMES.values()}
    armor_levels = build.get('armor_levels') or {}
    for slot, item_id in (build.get('armor') or {}).items():
        item = item_map.get(item_id)
        if not item:
            continue
        upgrade_level = armor_levels.get(slot, 1)
        stats = armor_stats(config, item, upgrade_level)
        if not stats:
            continue
        target = f'armor_{slot}'
        calculated_stats = dict(stats)
        for stat in ('poise_defense', 'focus_gain', 'weight'):
            effects = _gem_modifiers(
                gem_effects, 'equipment', stat, target=target,
            )
            if effects and stat in calculated_stats:
                calculated_stats[stat] = round(_apply_gem_percent(
                    calculated_stats[stat], effects,
                    applied_gem_effects,
                ), 6)
        known_weight += calculated_stats.get('weight', 0.0)
        for name, value in calculated_stats.items():
            armor_totals[name] += value
        armor.append({
            'slot': slot,
            'item_id': item_id,
            'upgrade_level': upgrade_level,
            'intrinsic': stats,
            'calculated': calculated_stats,
        })
    rings = []
    ring_totals = {name: 0.0 for name in TRINKET_STAT_NAMES.values()}
    trinket_rules = (config.get('balance_sections') or {}).get('Trinket') or {}
    random_stat_count = trinket_rules.get('RandomCoreStatsCount') if isinstance(trinket_rules, dict) else None
    for index, item_id in enumerate(build.get('rings') or []):
        item = item_map.get(item_id)
        if not item:
            continue
        possible_rolls = trinket_stat_ranges(config, item)
        selected_rolls = []
        raw_selections = build.get('ring_rolls') or []
        selections = (
            raw_selections[index]
            if index < len(raw_selections) and isinstance(raw_selections[index], list)
            else []
        )
        for selection in selections[:int(random_stat_count or 2)]:
            if not isinstance(selection, dict):
                continue
            stat = str(selection.get('stat') or '')
            limits = possible_rolls.get(stat)
            if not limits or any(row['stat'] == stat for row in selected_rolls):
                continue
            interval = max(0.0, min(1.0, float(selection.get('interval') or 0)))
            value = limits['minimum'] + (
                (limits['maximum'] - limits['minimum']) * interval
            )
            value = round(value, 6)
            selected_rolls.append({
                'stat': stat,
                'interval': round(interval, 6),
                'value': value,
            })
            ring_totals[stat] += value
        rings.append({
            'slot': index + 1,
            'item_id': item_id,
            'random_stat_count': random_stat_count,
            'possible_rolls': possible_rolls,
            'selected_rolls': selected_rolls,
        })
    passive_gem_totals = {}
    for effect in gem_effects:
        calculation = effect.get('calculation') or {}
        if calculation.get('classification') != 'deterministic_passive':
            continue
        value = calculation.get('value')
        stat = str(calculation.get('stat') or '')
        if not stat or not isinstance(value, (int, float)):
            continue
        row = passive_gem_totals.setdefault(stat, {
            'stat': stat,
            'label': calculation.get('stat_label') or stat.replace('_', ' ').title(),
            'value': 0.0,
            'value_kind': calculation.get('value_kind') or 'percent',
        })
        row['value'] += float(value)
        applied_gem_effects.add(_gem_effect_key(effect))
    passive_gem_totals = {
        key: {**row, 'value': round(row['value'], 6)}
        for key, row in passive_gem_totals.items()
    }
    capacity = totals.get('equip_load', 0.0)
    presented_gem_effects = []
    for effect in gem_effects:
        calculation = effect.get('calculation') or {}
        classification = calculation.get('classification') or 'descriptive'
        presented_gem_effects.append({
            **effect,
            'applied_to_totals': _gem_effect_key(effect) in applied_gem_effects,
            'baseline_included': classification != 'conditional',
        })
    return {
        'calculation_profile': calculation_profile(config),
        'character': totals,
        'weapons': weapons,
        'offhands': offhands,
        'armor': armor,
        'rings': rings,
        'ring_totals': {
            name: round(value, 6)
            for name, value in ring_totals.items()
            if value
        },
        'armor_totals': {
            name: round(value, 6) for name, value in armor_totals.items()
        },
        'gem_effects': presented_gem_effects,
        'gem_passive_totals': passive_gem_totals,
        'load': {
            'known_weight': round(known_weight, 4),
            'capacity': capacity,
            **load_class(config, known_weight, capacity),
            'coverage': 'equipped weapon, shield, quiver, armor, and unconditional gem weight modifiers',
        },
        'coverage': {
            'character_attributes': True,
            'intrinsic_weapons': True,
            'character_weapon_scaling': False,
            'armor_stats': True,
            'shield_stats': True,
            'quiver_stats': True,
            'ring_roll_ranges': True,
            'equipped_ring_rolls': True,
            'deterministic_gems': True,
            'conditional_gems': False,
            'enchantments': False,
        },
    }
