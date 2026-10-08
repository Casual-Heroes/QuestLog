"""Read-only ERR player-style boss provenance audit helpers."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path


STAT_FIELDS = {
    'vigor': 'baseVit',
    'mind': 'baseWil',
    'endurance': 'baseEnd',
    'strength': 'baseStr',
    'dexterity': 'baseDex',
    'intelligence': 'baseMag',
    'faith': 'baseFai',
    'arcane': 'baseLuc',
}
EQUIPMENT_FIELDS = (
    'equip_Wep_Right', 'equip_Subwep_Right',
    'equip_Wep_Left', 'equip_Subwep_Left',
    'equip_Helm', 'equip_Armer', 'equip_Gaunt', 'equip_Leg',
    'equip_Accessory01', 'equip_Accessory02',
    'equip_Accessory03', 'equip_Accessory04',
)


def load_chara_init_rows(path):
    """Return CharaInitParam rows indexed by their integer ID."""
    return {
        int(row.attrib['id']): dict(row.attrib)
        for row in ET.parse(Path(path)).getroot().iter('row')
    }


def player_ids_by_npc(map_export):
    """Join map character IDs (NpcParam) to player IDs (CharaInitParam)."""
    payload = json.loads(Path(map_export).read_text(encoding='utf-8'))
    result = {}
    for map_data in (payload.get('maps') or {}).values():
        for entries in (map_data.get('entries') or {}).values():
            if not isinstance(entries, list):
                continue
            for entity in entries:
                try:
                    npc_id = int(entity.get('character_id', -1))
                    player_id = int(entity.get('player_id', -1))
                except (TypeError, ValueError):
                    continue
                if npc_id >= 0 and player_id >= 0:
                    result.setdefault(npc_id, set()).add(player_id)
    return result


def player_style_profiles(bosses):
    """Select unresolved and partially resolved player-style profiles."""
    result = []
    for boss_key, profile in bosses.items():
        negations = profile.get('damage_negation') or {}
        statuses = profile.get('status_resistance') or {}
        thresholds = [
            value.get('base_threshold') if isinstance(value, dict) else value
            for value in statuses.values()
        ]
        unresolved_sentinel = (
            float(profile.get('stance') or 0) >= 999
            and negations
            and all(float(value or 0) == 0 for value in negations.values())
            and thresholds
            and all(float(value or 0) == 0 for value in thresholds)
        )
        if (
            unresolved_sentinel
            or profile.get('scope') == 'player_style_source_profile'
        ):
            result.append((boss_key, profile))
    return result


def _name_words(value):
    return {
        word for word in re.findall(r'[a-z0-9]+', str(value).casefold())
        if len(word) > 2 and word not in {'boss', 'the', 'allies'}
    }


def _candidate_review_flags(boss_name, row):
    flags = []
    chara_name = row.get('paramdexName') or ''
    if not chara_name:
        flags.append('unnamed_chara_init_row')
    elif not (_name_words(boss_name) & _name_words(chara_name)):
        flags.append('public_and_chara_names_differ')
    if 'mimic tear' in str(boss_name).casefold():
        flags.append('runtime_player_copy_encounter')
    if (
        'champions' in str(boss_name).casefold()
        or 'allies' in str(boss_name).casefold()
    ):
        flags.append('multi_actor_encounter')
    if any(int(row.get(field) or 0) <= 1 for field in STAT_FIELDS.values()):
        flags.append('extreme_or_scripted_attribute')
    return flags


def build_player_style_audit(bosses, map_export, chara_init_path):
    """Build deterministic provenance rows; never calculate guessed defenses."""
    player_ids = player_ids_by_npc(map_export)
    chara_rows = load_chara_init_rows(chara_init_path)
    encounters = []
    for boss_key, profile in player_style_profiles(bosses):
        npc_id = int(profile['npc_param_id'])
        candidates = []
        for player_id in sorted(player_ids.get(npc_id, ())):
            row = chara_rows.get(player_id)
            candidate = {'chara_init_id': player_id, 'row_found': row is not None}
            if row is not None:
                review_flags = _candidate_review_flags(
                    profile.get('name') or boss_key, row,
                )
                candidate.update({
                    'chara_init_name': row.get('paramdexName') or '',
                    'level': int(row.get('soulLv') or 0),
                    'stats': {
                        key: int(row.get(field) or 0)
                        for key, field in STAT_FIELDS.items()
                    },
                    'raw_equipment_ids': {
                        field: int(row.get(field) or -1)
                        for field in EQUIPMENT_FIELDS
                    },
                    'review_flags': review_flags,
                })
            candidates.append(candidate)
        encounters.append({
            'boss_key': boss_key,
            'boss_name': profile.get('name') or boss_key,
            'npc_param_id': npc_id,
            'profile_resolution': (
                profile.get('player_style_source', {}).get('resolution')
                or 'character_and_scaling_unresolved'
            ),
            'candidates': candidates,
        })
        found = [row for row in candidates if row['row_found']]
        if not found:
            encounters[-1]['status'] = 'chara_init_unresolved'
        elif any(row.get('review_flags') for row in found):
            encounters[-1]['status'] = 'chara_init_resolved_review_required'
        else:
            encounters[-1]['status'] = 'chara_init_resolved'
    resolved = sum(
        row['status'].startswith('chara_init_resolved') for row in encounters
    )
    review_required = sum(
        row['status'] == 'chara_init_resolved_review_required'
        for row in encounters
    )
    return {
        'schema': 'questlog.err.player_style_boss_audit.v1',
        'encounter_count': len(encounters),
        'chara_init_resolved': resolved,
        'chara_init_unresolved': len(encounters) - resolved,
        'review_required': review_required,
        'encounters': encounters,
    }
