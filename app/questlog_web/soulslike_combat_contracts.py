"""Small, deployable ER/ERR combat contracts derived from decoded sources."""

from functools import lru_cache
from copy import deepcopy
import json
from pathlib import Path


_RUNTIME_PATH = Path(__file__).with_name('data') / 'er_err_combat_contracts_v1.json'


@lru_cache(maxsize=1)
def combat_contracts():
    with _RUNTIME_PATH.open(encoding='utf-8') as handle:
        payload = json.load(handle)
    if payload.get('schema') != 'questlog.soulslike.combat_runtime.v1':
        raise ValueError('Unsupported ER/ERR combat contract schema')
    return payload


def game_combat_contract(game):
    key = 'err' if game == 'err' else 'elden_ring'
    return combat_contracts()['games'][key]


def journey_cycle_contract(game, cycle):
    try:
        wanted = max(0, min(7, int(cycle)))
    except (TypeError, ValueError):
        wanted = 0
    for row in game_combat_contract(game)['cycles']:
        if row['cycle'] == wanted:
            return dict(row)
    raise ValueError(f'Missing journey cycle contract for {game} NG+{wanted}')


def apply_journey_cycle(game, profile, cycle):
    """Apply one game's verified clear-count row to an encounter copy."""
    result = deepcopy(profile)
    contract = journey_cycle_contract(game, cycle)
    hp_rate = contract['hp']
    defense_rate = contract['defense']
    status_rate = contract['status_resistance']
    for key in (
        'hp', 'base_npc_hp', 'encounter_effective_hp',
        'phase_base_hp', 'phase_area_scaled_hp',
        'phase_displayed_max_hp', 'phase_effective_damage',
        'conditional_regeneration_hp_per_tick',
    ):
        if result.get(key) is not None:
            result[key] = int(round(float(result[key]) * hp_rate))
    area = result.get('area_scaling') or {}
    if area.get('area_scaled_hp') is not None:
        area['area_scaled_hp'] = int(round(
            float(area['area_scaled_hp']) * hp_rate
        ))
    for phase in result.get('phase_options') or ():
        if not isinstance(phase, dict):
            continue
        for key in (
            'base_hp', 'area_scaled_hp', 'displayed_max_hp',
            'effective_damage',
        ):
            if phase.get(key) is not None:
                phase[key] = int(round(float(phase[key]) * hp_rate))
    for defense_key in ('base_defense',):
        defenses = result.get(defense_key) or {}
        for damage_type, value in defenses.items():
            defenses[damage_type] = round(float(value) * defense_rate, 3)
    scaled_defenses = area.get('scaled_defense') or {}
    for damage_type, value in scaled_defenses.items():
        scaled_defenses[damage_type] = round(
            float(value) * defense_rate, 3
        )
    for status in (result.get('status_resistance') or {}).values():
        if not isinstance(status, dict) or status.get('immune'):
            continue
        threshold = status.get('base_threshold')
        if threshold is not None:
            status['base_threshold'] = int(round(
                float(threshold) * status_rate
            ))
    result['journey_cycle'] = contract
    return result


def conditional_effect_contract(game, source, name):
    key = f'{source}:{str(name or "").casefold()}'
    return game_combat_contract(game).get('effects', {}).get(key)
