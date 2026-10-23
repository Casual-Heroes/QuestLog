"""Player-facing ERR 2.3.5.3 difficulty and challenge contract."""

import hashlib
import json
from functools import lru_cache

from django.http import JsonResponse
from django.views.decorators.http import require_GET

from .data_paths import data_file


CONTRACT_PATH = data_file('err_difficulty_challenges_v2_3_5_0.json')
CONTRACT_SHA256 = (
    '6dbacacd7bb8089688dc6925a6ff4464a33fd34405d57d6782451a1c2240dddc'
)
DIFFICULTY_MODES_PATH = data_file('err_difficulty_modes_v2_3_5_x.json')
DIFFICULTY_MODES_SHA256 = (
    'a6f60b263ab2258f6d9d5455d8fa4a2833226fed9e0bb4e1e3bf68e5db1044c0'
)
DIFFICULTY_HANDOFF_SHA256 = (
    'fde78412889e2201c58957110a992ab912f443305a91770955fa6dd53f9f30c9'
)

# The 2.3.5.3 Shadow area rows all chain to a second regulation effect. Those
# linked rows increase enemy HP and attack by 2.5% per displayed tier, from
# 1.00 at tier 0 through 1.50 at tier 20. Keep this separate from the shared
# parent area profile so the public contract does not mistake identical parent
# rows for an empty blessing ladder.
_SHADOW_BLESSING_RATES = tuple(
    round(1 + (level * 0.025), 3) for level in range(21)
)


def _multiplier(value):
    """Round binary regulation floats without changing their meaning."""
    number = round(float(value), 3)
    return int(number) if number.is_integer() else number


def _scaling_rows(rows):
    public_rows = []
    for row in rows or []:
        values = row.get('multipliers') or {}
        public_rows.append({
            'level': int(row.get('display_level') or 0),
            'hp': _multiplier(values.get('maxHpRate', 1)),
            'physical_attack': _multiplier(
                values.get('physicsAttackPowerRate', 1)
            ),
            'magic_attack': _multiplier(values.get('magicAttackPowerRate', 1)),
            'fire_attack': _multiplier(values.get('fireAttackPowerRate', 1)),
            'lightning_attack': _multiplier(
                values.get('thunderAttackPowerRate', 1)
            ),
            'holy_attack': _multiplier(values.get('darkAttackPowerRate', 1)),
            'physical_defense': _multiplier(
                values.get('physicsDiffenceRate', 1)
            ),
            'magic_defense': _multiplier(values.get('magicDiffenceRate', 1)),
            'fire_defense': _multiplier(values.get('fireDiffenceRate', 1)),
            'lightning_defense': _multiplier(
                values.get('thunderDiffenceRate', 1)
            ),
            'holy_defense': _multiplier(values.get('darkDiffenceRate', 1)),
            'stamina': _multiplier(values.get('maxStaminaRate', 1)),
            'stamina_damage': _multiplier(values.get('staminaAttackRate', 1)),
            'blood_resistance': _multiplier(
                values.get('registBloodChangeRate', 1)
            ),
            'blight_resistance': _multiplier(
                values.get('registCurseChangeRate', 1)
            ),
            'rot_resistance': _multiplier(
                values.get('registDiseaseChangeRate', 1)
            ),
            'frost_resistance': _multiplier(
                values.get('registFreezeChangeRate', 1)
            ),
            'madness_resistance': _multiplier(
                values.get('registMadnessChangeRate', 1)
            ),
            'poison_resistance': _multiplier(
                values.get('registPoizonChangeRate', 1)
            ),
            'sleep_resistance': _multiplier(
                values.get('registSleepChangeRate', 1)
            ),
            'rune_reward': _multiplier(values.get('haveSoulRate', 1)),
            'stance_damage_received': _multiplier(
                values.get('saReceiveDamageRate', 1)
            ),
        })
    return tuple(public_rows)


def _difficulty_modes_source():
    raw_bytes = DIFFICULTY_MODES_PATH.read_bytes()
    if hashlib.sha256(raw_bytes).hexdigest() != DIFFICULTY_MODES_SHA256:
        raise ValueError('ERR 2.3.5.x difficulty handoff checksum mismatch')
    source = json.loads(raw_bytes)
    if (
        source.get('schema_version') != '2.0.1'
        or source.get('game') != 'ERR'
        or source.get('version') != '2.3.5.x'
        or source.get('baseline') != 'reforged'
    ):
        raise ValueError('Unsupported ERR difficulty-mode handoff')
    return source


@lru_cache(maxsize=1)
def err_difficulty_challenge_contract():
    """Project the audit handoff into a safe, player-facing contract.

    Engine flags, event IDs, source paths, and raw SpEffect rows remain server
    evidence. Every verified gameplay number is retained here.
    """
    raw_bytes = CONTRACT_PATH.read_bytes()
    if hashlib.sha256(raw_bytes).hexdigest() != CONTRACT_SHA256:
        raise ValueError('ERR difficulty/challenge handoff checksum mismatch')
    source = json.loads(raw_bytes)
    if (
        source.get('schema_version') != 2
        or source.get('game') != 'elden_ring_reforged'
        or source.get('game_version') != '2.3.5.3'
    ):
        raise ValueError('Unsupported ERR difficulty/challenge handoff')

    mode_source = _difficulty_modes_source()
    damage_labels = {
        'physical': 'Physical', 'magic': 'Magic', 'fire': 'Fire',
        'lightning': 'Lightning', 'holy': 'Holy',
    }
    route_labels = {
        'reduced': 'Reduced enemy behavior',
        'standard': 'Standard enemy behavior',
        'hard': 'Hard enemy behavior',
    }
    modes = []
    for row in mode_source.get('modes') or []:
        key = str(row.get('id') or '')
        enemy = row.get('enemy') or {}
        player = row.get('player') or {}
        damage = enemy.get('effective_damage_dealt_to_player') or {}
        damage_rows = tuple({
            'key': lane,
            'label': damage_labels[lane],
            'multiplier': _multiplier(damage.get(lane, 1)),
        } for lane in damage_labels)
        damage_values = {entry['multiplier'] for entry in damage_rows}
        buildup_values = {
            _multiplier(value)
            for value in (player.get('status_buildup_received') or {}).values()
        }
        buildup = next(iter(buildup_values), 1)
        route = str(row.get('encounter_behavior_route') or 'standard')
        modes.append({
            'key': key,
            'label': row.get('name'),
            'is_baseline': key == mode_source.get('baseline'),
            'enemy_hp': _multiplier(enemy.get('max_hp', 1)),
            'enemy_stamina': _multiplier(enemy.get('max_stamina', 1)),
            'enemy_damage': damage_rows,
            'enemy_damage_uniform': len(damage_values) == 1,
            'enemy_damage_multiplier': (
                next(iter(damage_values)) if len(damage_values) == 1 else None
            ),
            'enemy_stamina_damage': _multiplier(
                enemy.get('stamina_damage', 1)
            ),
            'enemy_poise_damage_received': _multiplier(
                enemy.get('poise_damage_received', 1)
            ),
            'enemy_stance_regeneration': _multiplier(
                enemy.get('stance_regeneration_rate', 1)
            ),
            'status_buildup_received': buildup,
            'status_percent_change': int(round((buildup - 1) * 100)),
            'behavior_route': route,
            'behavior_label': route_labels.get(route, route.title()),
            'behavior_note': (
                f"Uses the {route_labels.get(route, route).casefold()} route."
            ),
        })

    challenge_by_key = {
        str(row.get('key') or ''): row
        for row in source.get('challenges') or []
    }
    challenges = []
    for key in (
        'aggressive_scaling', 'enemy_crystal_tears',
        'forced_combat', 'turbo_mode',
    ):
        row = challenge_by_key[key]
        if key == 'aggressive_scaling':
            details = (
                'Every eligible enemy receives the current highest computed Enemy Scaling tier.',
                'It changes tier assignment; it does not add a second multiplier table.',
            )
            calculation = 'Uses the current top Enemy Scaling row.'
        elif key == 'enemy_crystal_tears':
            details = (
                'Eligible enemies may receive random Crystal Tear-style bolstering effects.',
                'The supplied marker has no numeric buff, so no universal bonus is calculated.',
            )
            calculation = 'Encounter effect varies; no deterministic global modifier.'
        elif key == 'forced_combat':
            details = (
                'Enemy health and damage are unchanged.',
            )
            calculation = 'No stat changes.'
        else:
            action_speed = _multiplier(row['action_speed_multiplier'])
            stamina = int(row['stamina_recovery_speed_add'])
            details = (
                f'All action speed is multiplied by {action_speed:.2f}.',
                f'Stamina recovery speed gains {stamina} points.',
            )
            calculation = (
                f'{action_speed:.2f}× action speed; +{stamina} stamina '
                'recovery speed.'
            )
        challenges.append({
            'key': key,
            'label': row.get('label'),
            'summary': (
                'You cannot use most world interactions until combat ends.'
                if key == 'forced_combat' else row.get('summary')
            ),
            'details': details,
            'calculation_effect': calculation,
        })

    enemy_scaling = source.get('enemy_scaling') or {}
    base_rows = _scaling_rows(enemy_scaling.get('base_game_levels'))
    shadow_rows = _scaling_rows(
        enemy_scaling.get('shadow_realm_blessing_levels')
    )
    shadow_profiles = {
        json.dumps(
            {key: value for key, value in row.items() if key != 'level'},
            sort_keys=True,
        )
        for row in shadow_rows
    }
    shadow_rows = tuple({
        **row,
        'blessing_hp': _SHADOW_BLESSING_RATES[row['level']],
        'blessing_attack': _SHADOW_BLESSING_RATES[row['level']],
        'combined_hp': _multiplier(
            row['hp'] * _SHADOW_BLESSING_RATES[row['level']]
        ),
        'combined_attack': _multiplier(
            row['physical_attack'] * _SHADOW_BLESSING_RATES[row['level']]
        ),
    } for row in shadow_rows)
    return {
        'schema_version': 2,
        'game': 'err',
        'game_version': '2.3.5.3',
        'difficulty_version': mode_source['version'],
        'difficulty_modes': tuple(modes),
        'challenges': tuple(challenges),
        'enemy_scaling': {
            'summary': enemy_scaling.get('summary'),
            'selectable_toggle': False,
            'base_game': base_rows,
            'shadow_realm': shadow_rows,
            'shadow_direct_profiles_identical': len(shadow_profiles) == 1,
            'shadow_linked_profiles_complete': True,
            'selection_note': (
                'Character level alone does not select an enemy tier. '
                'Base-game routing uses progression and area state; Shadow '
                'routing uses the player blessing and enemy area.'
            ),
        },
        'site_rules': (
            'Every non-baseline difficulty changes enemy combat statistics.',
            'Relaxed damage is damage-type specific; Lightning uses a different multiplier.',
            'Hard and Master additionally use the hard-enemy behavior route.',
            'Mode multipliers also affect status buildup received by the player.',
            'Enemy Crystal Tears has no deterministic global numeric modifier.',
            'Forced Combat is an interaction restriction.',
            'Turbo is 1.20× action speed and +30 stamina recovery speed.',
        ),
        'provenance': {
            'contract_sha256': CONTRACT_SHA256,
            'difficulty_modes_sha256': DIFFICULTY_MODES_SHA256,
            'difficulty_handoff_sha256': DIFFICULTY_HANDOFF_SHA256,
            'source_sha256': tuple(
                str(value.get('sha256') or '')
                for value in (source.get('source_files') or {}).values()
                if value.get('sha256')
            ),
        },
    }


@require_GET
def api_sl_err_difficulty_challenges(request):
    """Public ERR difficulty/challenge data for the site and desktop apps."""
    return JsonResponse(err_difficulty_challenge_contract())
