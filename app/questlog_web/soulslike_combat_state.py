"""Temporary ER/ERR combat states shared by builder and boss matchups.

Only effects with an explicit contract may change calculator output.  The IDs
accepted from the browser are rebuilt from the equipped loadout, so a caller
cannot inject an arbitrary multiplier through the query string.
"""

import json
import re

from .soulslike_combat_contracts import conditional_effect_contract


def _effect_id(source, name, slot=''):
    slug = re.sub(r'[^a-z0-9]+', '-', str(name or '').casefold()).strip('-')[:80]
    prefix = f'{source}-{slot}' if slot else source
    return f'{prefix}-{slug}'


def equipped_combat_effects(game, build, active_ids=()):
    """Return safe toggle definitions and the subset active after stacking rules."""
    requested = {str(value)[:120] for value in (active_ids or ()) if value}
    effects = []

    for spell in build.get('spells') or []:
        name = (
            str((spell or {}).get('name') or '')
            if isinstance(spell, dict) else str(spell or '')
        )
        contract = conditional_effect_contract(game, 'spell', name)
        if contract:
            effects.append(_present_effect(game, 'spell', name, contract))

    for slot in ('rh1', 'lh1', 'rh2', 'lh2', 'rh3', 'lh3'):
        name = str((build.get('weapons') or {}).get(f'{slot}_aow') or '')
        contract = conditional_effect_contract(game, 'aow', name)
        if contract:
            effects.append(_present_effect(game, 'aow', name, contract, slot))

    # Armor passives are rebuilt from the version-pinned regulation catalog,
    # exactly like spell/AoW effects are rebuilt from their contracts. Query
    # strings can therefore request a toggle but cannot invent its math.
    from .soulslike_database_release import (
        _builder_name_key, _err_builder_regulation,
        _vanilla_builder_regulation,
    )
    regulation = (
        _err_builder_regulation() if game == 'err'
        else _vanilla_builder_regulation()
    )
    armor_catalog = regulation.get('armor') or {}
    armor_names = {_builder_name_key(name): name for name in armor_catalog}
    for slot in ('helm', 'chest', 'gauntlet', 'leg'):
        selected = (build.get('armor') or {}).get(slot) or {}
        selected_name = (
            selected.get('name') if isinstance(selected, dict) else selected
        )
        canonical = armor_names.get(_builder_name_key(selected_name))
        passive = (armor_catalog.get(canonical) or {}).get('passive') or {}
        seen = set()
        for effect in passive.get('effects') or []:
            modifiers = effect.get('modifiers') or {}
            if not effect.get('conditional'):
                continue
            # Weapon-role gates are applied automatically by the matchup
            # resolver. Attack-family effects need a selected move/category,
            # so neither belongs in a manual on/off character buff.
            condition_ids = set(effect.get('condition_state_ids') or [])
            if condition_ids and condition_ids.issubset({30080, 30085}):
                continue
            if modifiers.get('magic_subcategories'):
                continue
            contract = _armor_effect_contract(
                game, canonical, slot, effect, passive,
            )
            signature = json.dumps(contract, sort_keys=True) if contract else ''
            if contract and signature not in seen:
                seen.add(signature)
                effects.append(_present_effect(
                    game, 'armor', canonical, contract, slot,
                ))

    # Stacking identities are game/version contracts, not shared labels.
    # Weapon-scoped effects collide only on their selected target weapon.
    active_conflicts = set()
    for effect in effects:
        wants_active = effect['id'] in requested
        conflict = effect['stacking_key']
        if effect['stacking_scope'] == 'weapon':
            conflict = f'{conflict}:{effect.get("target_slot") or "unassigned"}'
        effect['conflict_key'] = conflict
        effect['active'] = bool(
            effect.get('toggleable', True)
            and wants_active and conflict not in active_conflicts
        )
        if effect['active']:
            active_conflicts.add(conflict)
    return effects


def _present_effect(game, source, name, contract, slot=''):
    weapon_scoped = contract.get('stacking_scope') == 'weapon'
    target_slot = slot if slot else ('rh1' if weapon_scoped else '')
    label = (
        f'Spell · {target_slot.upper()}'
        if source == 'spell' and target_slot else
        'Spell' if source == 'spell' else
        f'Armor · {slot.title()}' if source == 'armor' else
        f'Weapon skill · {slot.upper()}'
    )
    modifiers = {
        'attack': dict(contract.get('attack') or {}),
        'attackPve': dict(contract.get('attack_pve') or {}),
        'attackPvp': dict(contract.get('attack_pvp') or {}),
        'incomingDamagePve': contract.get('incoming_damage_pve'),
        'incomingDamagePvp': contract.get('incoming_damage_pvp'),
        'staminaRecoveryFlat': contract.get('stamina_recovery_flat'),
        'weaponCoating': dict(contract.get('weapon_coating') or {}),
        'statusBuildupRate': dict(
            contract.get('status_buildup_dealt_rate') or {}
        ),
        'poiseMult': contract.get('poise_mult'),
    }
    boundary = contract.get('boundary', '')
    summary = contract['summary']
    return {
        'id': _effect_id(source, name, slot), 'name': name, 'source': label,
        'group': contract.get('family', 'temporary'),
        'stacking_key': contract['stacking_key'],
        'stacking_scope': contract.get('stacking_scope', 'character'),
        'source_state_info': contract.get('source_state_info'),
        'target_slot': target_slot,
        'duration': contract.get('duration'),
        'summary': summary, 'boundary': boundary,
        'modifiers': modifiers,
        'supported': any(modifiers.values()),
        'toggleable': True,
    }


def _armor_effect_contract(game, name, slot, effect, passive):
    """Convert one equipped, conditional armor SpEffect into a safe toggle."""
    modifiers = effect.get('modifiers') or {}
    damage_index = {
        'physical': '0', 'magic': '1', 'fire': '2',
        'lightning': '3', 'holy': '4',
    }
    contract = {
        'family': 'Armor passive',
        'stacking_key': (
            f'{game}:armor:{slot}:'
            f'{int(effect.get("source_sp_effect_id") or 0)}'
        ),
        'stacking_scope': 'character',
        'duration': modifiers.get('duration_seconds'),
        'summary': ' · '.join(effect.get('descriptions') or [])
            or f'Trigger {name}\'s conditional passive.',
        'attack': {
            damage_index[key]: value
            for key, value in (modifiers.get('attack_rate') or {}).items()
            if key in damage_index
        },
        'attack_pve': {
            damage_index[key]: value
            for key, value in (modifiers.get('pve_attack_rate') or {}).items()
            if key in damage_index
        },
        'attack_pvp': {
            damage_index[key]: value
            for key, value in (modifiers.get('pvp_attack_rate') or {}).items()
            if key in damage_index
        },
        'status_buildup_dealt_rate': dict(
            modifiers.get('status_buildup_dealt_rate') or {}
        ),
        'poise_mult': modifiers.get('poise_damage_rate'),
    }
    physical = modifiers.get('physical_attack_power_rate')
    if physical is not None:
        contract['attack']['0'] = (
            float(contract['attack'].get('0', 1) or 1)
            * float(physical or 1)
        )
    if not any((
        contract['attack'], contract['attack_pve'], contract['attack_pvp'],
        contract['status_buildup_dealt_rate'], contract['poise_mult'],
    )):
        return None
    return contract
