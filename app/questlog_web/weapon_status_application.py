"""Target-free weapon buildup for verified attack rows, not proc predictions."""
from functools import lru_cache
import math


@lru_cache(maxsize=2)
def _release(game):
    from .soulslike_database_release import _soulslike_stance_moves
    return (_soulslike_stance_moves().get('games') or {}).get(game) or {}


@lru_cache(maxsize=2)
def _attack_status_rates(game):
    from .er_err_regulation_release import category_payload
    payload = category_payload('err' if game == 'err' else 'er', 'atk_pc')
    rates = {}
    for row in payload['rows']:
        value = row['fields'].get('statusAilmentAtkPowerCorrectRate_byPoint')
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            rates[row['id']] = value / 100
    return payload['version'], rates


def weapon_status_application(game, name, affinity, buildup):
    if game not in ('elden_ring', 'err'):
        raise ValueError('Unsupported weapon status game')
    release = _release(game) if buildup else {}
    attack_version, rates = _attack_status_rates(game) if buildup else (None, {})
    variants = (release.get('weapons') or {}).get(name) or {}
    variant = variants.get(affinity)
    moves = ((release.get('move_sets') or {}).get(str(variant.get('behavior_variation_id'))) or {}) if variant and buildup else {}
    rows = []
    for family, entries in moves.items():
        for move in entries:
            multiplier = rates.get(move.get('source_id'))
            if type(multiplier) not in (int, float) or not math.isfinite(multiplier) or multiplier < 0:
                continue  # Missing is unknown, never an assumed 100%.
            rows.append({
                'family': family, 'label': move['label'],
                'attack_param_id': move['source_id'],
                'weapon_status_multiplier': multiplier,
                'buildup_per_contact': {key: round(float(value) * multiplier, 6)
                                       for key, value in buildup.items()},
            })
    return {
        'schema': 'questlog.weapon-status-application.v1',
        'status': ('available' if rows else 'insufficient_data') if buildup else 'not_applicable',
        'scope': 'weapon_status_component_per_connected_attack_row',
        'sheet_buildup': dict(buildup),
        'formula': 'sheet_buildup * decoded weapon_status_multiplier',
        'attacks': rows,
        'source_release': attack_version,
        'source_field': 'AtkParam_Pc.statusAilmentAtkPowerCorrectRate_byPoint',
        'move_mapping_source_release': release.get('stance_source_release'),
        'move_mapping_manifest_sha256': release.get('source_manifest_sha256'),
        'limitations': [
            'Representative decoded attack rows, not a complete animation/contact timeline.',
            'Do not sum rows into a combo or assume dual-wield contacts without verified sequencing.',
            'Excludes unselected buffs, attack-specific flat effects, skills and projectile effects.',
            'Uses rounded sheet buildup; target resistance, immunity, decay and proc count are not evaluated.',
        ],
    }
