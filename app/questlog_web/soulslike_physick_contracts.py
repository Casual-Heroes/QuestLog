"""Source-pinned Physick effects shared by builder and boss matchups."""

from copy import deepcopy


# Exact ERR 2.3.5.0 EquipParamGoods -> SpEffectParam values. These overlays
# cover deterministic effects that the generic regulation decoder cannot map
# by itself. Conditional, one-hit, move-specific, and target-debuff Tears stay
# descriptive rather than being applied to every attack.
ERR_DETERMINISTIC_PHYSICK_OVERLAYS = {
    'Arcane-knot Crystal Tear': {
        'regulation_id': 11034, 'source_speffect_id': 3514,
        'duration_seconds': 540.0,
        'modifiers': {'statFlat': {'arcane': 8}},
        'regulation_effects': ['Arcane +8'],
        'calculation_ready': True,
    },
    'Ceruleanspill Crystal Tear': {
        'regulation_id': 11033, 'source_speffect_id': 3502,
        'duration_seconds': 180.0,
        'modifiers': {'fp': 1.14},
        'regulation_effects': ['Maximum FP ×1.14'],
        'calculation_ready': True,
    },
    'Stonebarb Cracked Tear': {
        'regulation_id': 11026, 'source_speffect_id': 511026,
        'duration_seconds': 60.0,
        'modifiers': {'poiseMult': 1.12, 'staminaDamageMult': 1.24},
        'regulation_effects': [
            'Poise damage ×1.12', 'Stamina damage ×1.24',
        ],
        'calculation_ready': True,
    },
    'Greenburst Crystal Tear': {
        'regulation_id': 11010, 'source_speffect_id': 511010,
        'duration_seconds': 180.0,
        'modifiers': {'staminaRecoveryFlat': 50},
        'regulation_effects': ['Stamina recovery +50'],
        'calculation_ready': True,
    },
    'Windy Crystal Tear': {
        'regulation_id': 11015, 'source_speffect_id': 511015,
        'duration_seconds': 180.0,
        'modifiers': {
            'incomingDamagePve': 1.20, 'incomingDamagePvp': 1.20,
        },
        'regulation_effects': ['Damage taken ×1.20'],
        'calculation_ready': True,
    },
    'Opaline Hardtear': {
        'regulation_id': 11011, 'source_speffect_id': 511011,
        'duration_seconds': 180.0,
        'modifiers': {
            'incomingDamagePve': 0.88, 'incomingDamagePvp': 0.88,
        },
        'regulation_effects': ['Damage taken ×0.88'],
        'calculation_ready': True,
    },
    'Cerulean Hidden Tear': {
        'regulation_id': 11025, 'source_speffect_id': 511060,
        'duration_seconds': 10.0,
        'modifiers': {
            'fpConsumptionRates': {
                'sorcery': 0.35, 'incantation': 0.35,
                'skill': 0.35, 'item': 0.35,
            },
        },
        'regulation_effects': [
            'Sorcery, incantation, skill, and item FP costs ×0.35',
        ],
        'calculation_ready': True,
    },
    'Crimsonburst Crystal Tear': {
        'regulation_id': 11009, 'source_speffect_id': 3509,
        'duration_seconds': 179.9,
        'modifiers': {
            'hpRegenPercent': 0.0054,
            'hpRegenFlat': 3,
            'hpRegenInterval': 2,
        },
        'regulation_effects': [
            'Restores 0.54% maximum HP + 3 HP every 2 seconds',
        ],
        'calculation_ready': True,
    },
    'Flame-Shrouding Cracked Tear': {
        'regulation_id': 11028, 'source_speffect_id': 511028,
        'duration_seconds': 180.0,
        'modifiers': {
            'attackPve': {'2': 1.12}, 'attackPvp': {'2': 1.12},
        },
        'regulation_effects': ['Fire damage ×1.12'],
        'calculation_ready': True,
    },
    'Magic-Shrouding Cracked Tear': {
        'regulation_id': 11029, 'source_speffect_id': 511029,
        'duration_seconds': 180.0,
        'modifiers': {
            'attackPve': {'1': 1.12}, 'attackPvp': {'1': 1.12},
        },
        'regulation_effects': ['Magic damage ×1.12'],
        'calculation_ready': True,
    },
    'Lightning-Shrouding Cracked Tear': {
        'regulation_id': 11030, 'source_speffect_id': 511030,
        'duration_seconds': 180.0,
        'modifiers': {
            'attackPve': {'3': 1.12}, 'attackPvp': {'3': 1.12},
        },
        'regulation_effects': ['Lightning damage ×1.12'],
        'calculation_ready': True,
    },
    'Holy-Shrouding Cracked Tear': {
        'regulation_id': 11031, 'source_speffect_id': 511031,
        'duration_seconds': 180.0,
        'modifiers': {
            'attackPve': {'4': 1.12}, 'attackPvp': {'4': 1.12},
        },
        'regulation_effects': ['Holy damage ×1.12'],
        'calculation_ready': True,
    },
}


def apply_err_physick_overlays(regulation):
    """Merge deterministic overlays into one loaded ERR regulation object."""
    tears = regulation.setdefault('crystal_tears', {})
    for name, overlay in ERR_DETERMINISTIC_PHYSICK_OVERLAYS.items():
        tears[name] = {**tears.get(name, {}), **deepcopy(overlay)}
    return regulation
