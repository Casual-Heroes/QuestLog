"""Player-facing ERR 2.3.5.3 difficulty and challenge contract."""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from django.http import JsonResponse
from django.views.decorators.http import require_GET


CONTRACT_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_difficulty_challenges_v2_3_5_0.json'
)
CONTRACT_SHA256 = (
    '6dbacacd7bb8089688dc6925a6ff4464a33fd34405d57d6782451a1c2240dddc'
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

    status_labels = {
        'blood_loss': 'Blood Loss',
        'death_blight': 'Death Blight',
        'scarlet_rot': 'Scarlet Rot',
        'frostbite': 'Frostbite',
        'madness': 'Madness',
        'poison': 'Poison',
        'sleep': 'Sleep',
    }
    modes = []
    for row in source.get('difficulty_modes') or []:
        numeric = {
            effect.get('key'): effect
            for effect in row.get('verified_numeric_modifiers') or []
        }
        buildup = numeric.get('player_status_buildup_received') or {}
        flask = numeric.get('cerulean_flask_fp_recovery')
        key = str(row.get('key') or '')
        if key == 'hard':
            behavior = 'Uses Hard-specific encounter behavior.'
        elif key == 'master':
            behavior = 'Uses Master-specific encounter behavior.'
        else:
            behavior = 'Uses the shared encounter behavior route.'
        modes.append({
            'key': key,
            'label': row.get('label'),
            'status_buildup_received': _multiplier(
                buildup.get('multiplier', 1)
            ),
            'status_percent_change': int(buildup.get('percent_change') or 0),
            'affected_statuses': tuple(
                status_labels.get(status, str(status).replace('_', ' ').title())
                for status in buildup.get('statuses') or []
            ),
            'cerulean_flask_fp_recovery': (
                _multiplier(flask['multiplier']) if flask else None
            ),
            'behavior_note': (
                f'{behavior} This is AI routing, not a universal enemy stat '
                'multiplier.'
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
        'schema_version': 1,
        'game': 'err',
        'game_version': '2.3.5.3',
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
            'Difficulty is not a universal enemy HP or damage multiplier.',
            'Mode multipliers affect status buildup received by the player.',
            'Hard and Master behavior differences are not converted into arithmetic.',
            'Enemy Crystal Tears has no deterministic global numeric modifier.',
            'Forced Combat is an interaction restriction.',
            'Turbo is 1.20× action speed and +30 stamina recovery speed.',
        ),
        'provenance': {
            'contract_sha256': CONTRACT_SHA256,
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
