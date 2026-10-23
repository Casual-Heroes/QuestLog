"""Validate and atomically activate a No Rest for the Wicked site release."""

import hashlib
import json
import math
import os
import shutil
import stat
import struct
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from django.core.management.base import BaseCommand, CommandError

from app.no_rest_for_the_wicked.releases import (
    ALL_DATASET_FILES,
    GAME_ID,
    KNOWN_STEAM_BUILDS,
    MAX_DATASET_BYTES,
    MAX_INTERNAL_DATASET_BYTES,
    release_root,
    valid_item_id,
)


PINNED_EARLY_ACCESS_RELEASES = ({
    'steam_build_id': '22928553',
    'counts': {
        'nrftw_items': 1017, 'nrftw_entities': 604,
        'nrftw_calculations': 170, 'nrftw_media': 1012,
    },
    'sha256': {
        'nrftw_items': '662cd52b3f0fd690cea9fceb6f5e017835db890b9c08fdb6995ba3ed88d3910b',
        'nrftw_entities': '8e6f6a3ef21c8fc5cfada79b8f24957821871b3fe550fe58ef17e43508e48dbd',
        'nrftw_modifiers': '18c0b0c2f0eb7815f81ba62aa15e036f60be56885dcd9f467552e2787301a3ff',
        'nrftw_balance': '137519569c381867ccc0defe5777731cd60b57242b3dd9eda22691e0f318edb5',
        'nrftw_calculations': 'cfe57e6985cd74b9b9b8496864cf4b1acbf86f6d8c010b354752b3507d0d81db',
        'nrftw_media': '687a14ce6484610fb97cf78e876a6275828809f7f7e300b64c9236aca743552a',
    },
}, {
    'steam_build_id': '22928553',
    'counts': {
        'nrftw_items': 1869, 'nrftw_entities': 604,
        'nrftw_calculations': 170, 'nrftw_media': 1863,
    },
    'categories': {'armor': 443, 'trinket': 29, 'quiver': 4},
    'sha256': {
        'nrftw_items': 'caba2b353351762dcf8d7cea841e675f0604703509a08f4e5ded71646d8a7be8',
        'nrftw_entities': '8e6f6a3ef21c8fc5cfada79b8f24957821871b3fe550fe58ef17e43508e48dbd',
        'nrftw_modifiers': '18c0b0c2f0eb7815f81ba62aa15e036f60be56885dcd9f467552e2787301a3ff',
        'nrftw_balance': '137519569c381867ccc0defe5777731cd60b57242b3dd9eda22691e0f318edb5',
        'nrftw_calculations': 'cfe57e6985cd74b9b9b8496864cf4b1acbf86f6d8c010b354752b3507d0d81db',
        'nrftw_media': '29b1fed8d1eba205790b61752272deeb4c68546b48f9b7425119cd3e5e9b3f35',
    },
}, {
    'steam_build_id': '22928553',
    'counts': {
        'nrftw_items': 1869, 'nrftw_entities': 604,
        'nrftw_calculations': 170, 'nrftw_media': 1863,
    },
    'categories': {'armor': 443, 'trinket': 29, 'quiver': 4},
    'sha256': {
        'nrftw_items': 'caba2b353351762dcf8d7cea841e675f0604703509a08f4e5ded71646d8a7be8',
        'nrftw_entities': '9c5e081a4e84346c554aa80c3323412eb4b75c28681d904d68d5edb26b4d164b',
        'nrftw_modifiers': '18c0b0c2f0eb7815f81ba62aa15e036f60be56885dcd9f467552e2787301a3ff',
        'nrftw_balance': '137519569c381867ccc0defe5777731cd60b57242b3dd9eda22691e0f318edb5',
        'nrftw_calculations': 'cfe57e6985cd74b9b9b8496864cf4b1acbf86f6d8c010b354752b3507d0d81db',
        'nrftw_media': '29b1fed8d1eba205790b61752272deeb4c68546b48f9b7425119cd3e5e9b3f35',
    },
}, {
    'steam_build_id': '22928553',
    'counts': {
        'nrftw_items': 1869, 'nrftw_entities': 604,
        'nrftw_calculations': 170, 'nrftw_media': 1863,
    },
    'categories': {'armor': 443, 'trinket': 29, 'quiver': 4},
    'sha256': {
        'nrftw_items': 'caba2b353351762dcf8d7cea841e675f0604703509a08f4e5ded71646d8a7be8',
        'nrftw_entities': '9c5e081a4e84346c554aa80c3323412eb4b75c28681d904d68d5edb26b4d164b',
        'nrftw_modifiers': '18c0b0c2f0eb7815f81ba62aa15e036f60be56885dcd9f467552e2787301a3ff',
        'nrftw_balance': '137519569c381867ccc0defe5777731cd60b57242b3dd9eda22691e0f318edb5',
        'nrftw_calculations': 'cfe57e6985cd74b9b9b8496864cf4b1acbf86f6d8c010b354752b3507d0d81db',
        'nrftw_media': '29b1fed8d1eba205790b61752272deeb4c68546b48f9b7425119cd3e5e9b3f35',
        'nrftw_world': 'f1975a9d11ae3261431d0e12cbb8e99b4a62edd8e66c896aab04601dd14c4e44',
        'nrftw_entity_media': '723dd88701bfa7fe156b83fef619f0ae44db01c937f93b8fb3353ed89834875c',
        'nrftw_world_media': '136a45726672e180ee1576155d14ca8dd6914d1b182fc0ef974615012faf0b92',
    },
}, {
    'steam_build_id': '22928553',
    'counts': {
        'nrftw_items': 1869, 'nrftw_entities': 604,
        'nrftw_calculations': 170, 'nrftw_media': 1863,
    },
    'categories': {'armor': 443, 'trinket': 29, 'quiver': 4},
    'sha256': {
        'nrftw_items': 'caba2b353351762dcf8d7cea841e675f0604703509a08f4e5ded71646d8a7be8',
        'nrftw_entities': '9c5e081a4e84346c554aa80c3323412eb4b75c28681d904d68d5edb26b4d164b',
        'nrftw_modifiers': '18c0b0c2f0eb7815f81ba62aa15e036f60be56885dcd9f467552e2787301a3ff',
        'nrftw_balance': '137519569c381867ccc0defe5777731cd60b57242b3dd9eda22691e0f318edb5',
        'nrftw_calculations': 'cfe57e6985cd74b9b9b8496864cf4b1acbf86f6d8c010b354752b3507d0d81db',
        'nrftw_media': '29b1fed8d1eba205790b61752272deeb4c68546b48f9b7425119cd3e5e9b3f35',
        'nrftw_world': 'f1975a9d11ae3261431d0e12cbb8e99b4a62edd8e66c896aab04601dd14c4e44',
        'nrftw_entity_media': '723dd88701bfa7fe156b83fef619f0ae44db01c937f93b8fb3353ed89834875c',
        'nrftw_world_media': '80c609f26c0b52c134c9bb884e03091c30e2787816fc983520eeb2857fa839d1',
        'nrftw_systems': '81800741575df338e0d9765fcba59a40dbe27c34bc2994696447ba266312edcb',
    },
}, {
    'steam_build_id': '22928553',
    'counts': {
        'nrftw_items': 1869, 'nrftw_entities': 604,
        'nrftw_calculations': 170, 'nrftw_media': 1863,
    },
    'categories': {'armor': 443, 'trinket': 29, 'quiver': 4},
    'sha256': {
        'nrftw_items': 'caba2b353351762dcf8d7cea841e675f0604703509a08f4e5ded71646d8a7be8',
        'nrftw_entities': '9c5e081a4e84346c554aa80c3323412eb4b75c28681d904d68d5edb26b4d164b',
        'nrftw_modifiers': '18c0b0c2f0eb7815f81ba62aa15e036f60be56885dcd9f467552e2787301a3ff',
        'nrftw_balance': '137519569c381867ccc0defe5777731cd60b57242b3dd9eda22691e0f318edb5',
        'nrftw_calculations': 'cfe57e6985cd74b9b9b8496864cf4b1acbf86f6d8c010b354752b3507d0d81db',
        'nrftw_media': '29b1fed8d1eba205790b61752272deeb4c68546b48f9b7425119cd3e5e9b3f35',
        'nrftw_world': 'f1975a9d11ae3261431d0e12cbb8e99b4a62edd8e66c896aab04601dd14c4e44',
        'nrftw_entity_media': '723dd88701bfa7fe156b83fef619f0ae44db01c937f93b8fb3353ed89834875c',
        'nrftw_world_media': '80c609f26c0b52c134c9bb884e03091c30e2787816fc983520eeb2857fa839d1',
        'nrftw_systems': '81800741575df338e0d9765fcba59a40dbe27c34bc2994696447ba266312edcb',
        'nrftw_gathering': '1d5cadd37bc05478afb5b69c5000ab5ac31c88d0bbade934b053ee4caac5f8ca',
    },
}, {
    'steam_build_id': '22928553',
    'counts': {
        'nrftw_items': 1869, 'nrftw_entities': 604,
        'nrftw_calculations': 170, 'nrftw_media': 1863,
    },
    'categories': {'armor': 443, 'trinket': 29, 'quiver': 4},
    'sha256': {
        'nrftw_actions': '414987ad05056229ba58818c256520c44946d0f8f5389fa39279f5894374adfb',
        'nrftw_balance': '2143f3d5e31ab796c27a36c7f9cbcf91787e28dc6490ef3737ae9af5e277a50b',
        'nrftw_calculations': 'cfe57e6985cd74b9b9b8496864cf4b1acbf86f6d8c010b354752b3507d0d81db',
        'nrftw_calculator_config': '38395b2a360c1cb6fa9e2d2e5462affbab5a49c694e4ba553d00eaab7eaf68ae',
        'nrftw_items': 'caba2b353351762dcf8d7cea841e675f0604703509a08f4e5ded71646d8a7be8',
        'nrftw_elements': 'f689d9609653b6c2c7a5b2a7fec3c8411d0b55b976a66b75a4eed95e80629c7a',
        'nrftw_entities': '9c5e081a4e84346c554aa80c3323412eb4b75c28681d904d68d5edb26b4d164b',
        'nrftw_entity_media': '723dd88701bfa7fe156b83fef619f0ae44db01c937f93b8fb3353ed89834875c',
        'nrftw_gathering': '1d5cadd37bc05478afb5b69c5000ab5ac31c88d0bbade934b053ee4caac5f8ca',
        'nrftw_media': '29b1fed8d1eba205790b61752272deeb4c68546b48f9b7425119cd3e5e9b3f35',
        'nrftw_modifiers': '18c0b0c2f0eb7815f81ba62aa15e036f60be56885dcd9f467552e2787301a3ff',
        'nrftw_quest_chains': 'ecc7da63655c46506325bea46c98656374ab63e01a6ca9088e619c001f8e16f4',
        'nrftw_systems': '81800741575df338e0d9765fcba59a40dbe27c34bc2994696447ba266312edcb',
        'nrftw_world_media': '80c609f26c0b52c134c9bb884e03091c30e2787816fc983520eeb2857fa839d1',
        'nrftw_world': 'f1975a9d11ae3261431d0e12cbb8e99b4a62edd8e66c896aab04601dd14c4e44',
    },
})

MAX_ARCHIVE_UNCOMPRESSED_BYTES = 600 * 1024 * 1024


def _normal_name(name):
    normalized = name.replace('\\', '/')
    path = PurePosixPath(normalized)
    if path.is_absolute() or '..' in path.parts:
        raise CommandError(f'Unsafe archive path: {name}')
    return '/'.join(part for part in path.parts if part not in ('', '.'))


def _archive_root_prefix(names):
    """Accept either root files or exactly one release-directory wrapper."""
    normalized = [name for name in names if name]
    if 'manifest.json' in normalized:
        return ''
    roots = {PurePosixPath(name).parts[0] for name in normalized}
    if len(roots) != 1:
        raise CommandError(
            'Release ZIP must contain manifest.json at its root or inside '
            'one top-level release directory'
        )
    root = roots.pop()
    prefix = f'{root}/'
    if f'{prefix}manifest.json' not in normalized:
        raise CommandError('Release ZIP wrapper does not contain manifest.json')
    return prefix


def _bounded_json(content, name, *, max_bytes=MAX_DATASET_BYTES, max_nodes=2_000_000):
    if len(content) > max_bytes:
        raise CommandError(f'{name} exceeds its dataset size limit')
    try:
        payload = json.loads(content.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CommandError(f'{name} is not valid UTF-8 JSON: {exc}') from exc
    nodes = 0
    stack = [(payload, 0)]
    while stack:
        value, depth = stack.pop()
        nodes += 1
        if nodes > max_nodes or depth > 80:
            raise CommandError(f'{name} exceeds structural safety limits')
        if isinstance(value, dict):
            stack.extend((key, depth + 1) for key in value.keys())
            stack.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, list):
            stack.extend((child, depth + 1) for child in value)
        elif isinstance(value, str) and len(value) > 2_000_000:
            raise CommandError(f'{name} contains an oversized string')
    return payload


def _game(payload, dataset):
    if payload.get('dataset') != dataset:
        raise CommandError(f'{dataset} has the wrong dataset identifier')
    supported_versions = {1, 2} if dataset == 'nrftw_entities' else {1}
    if payload.get('schema_version') not in supported_versions:
        raise CommandError(f'{dataset} has an unsupported schema version')
    game = payload.get('game') or {}
    if game.get('id') != GAME_ID or game.get('steam_app_id') != 1371980:
        raise CommandError(f'{dataset} is not an NRFTW release')
    build_id = str(game.get('steam_build_id') or '')
    if not build_id:
        raise CommandError(f'{dataset} has no Steam build ID')
    return build_id


def _png_dimensions(content, name):
    if len(content) < 24 or content[:8] != b'\x89PNG\r\n\x1a\n':
        raise CommandError(f'{name} is not a PNG')
    if content[12:16] != b'IHDR':
        raise CommandError(f'{name} has no PNG IHDR')
    width, height = struct.unpack('>II', content[16:24])
    if not (1 <= width <= 4096 and 1 <= height <= 4096):
        raise CommandError(f'{name} has unsafe dimensions')
    return width, height


def _validate_claymore(calculations):
    claymore = next(
        (weapon for weapon in calculations.get('weapons', [])
         if weapon.get('item_id') == '3203039669243719294'),
        None,
    )
    if not claymore:
        raise CommandError('Claymore calculation fixture is missing')
    expected = {1: 655360, 4: 1048540, 8: 1572860, 12: 2097120,
                16: 2621380, 30: 4456440}
    actual = {}
    for level in claymore.get('levels', []):
        damage = next(
            (row for row in level.get('stats', []) if row.get('stat_type') == 0),
            None,
        )
        if damage:
            actual[level.get('upgrade_level')] = (damage.get('value') or {}).get('raw_value')
    if any(actual.get(level) != raw for level, raw in expected.items()):
        raise CommandError('Claymore calculation fixture does not match the handoff')


def _stat_sample(entity, stat_name, level):
    evaluated = ((entity.get('combat_profile') or {}).get('evaluated') or {})
    stat = next(
        (row for row in evaluated.get('stats', []) if row.get('stat') == stat_name),
        None,
    )
    if not stat:
        return None
    return next(
        (row for row in stat.get('samples', []) if row.get('level') == level),
        None,
    )


def _validate_entity_v2(payload, item_ids):
    """Validate combat profiles and expanded loot joins in entity schema v2."""
    entities = payload.get('entities') or []
    summary = payload.get('summary') or {}
    expected_summary = {
        'entity_count': 604,
        'combat_profile_count': 604,
        'combat_affix_count': 322,
        'loot_table_count': 34,
        'loot_row_count': 199,
    }
    if any(summary.get(key) != value for key, value in expected_summary.items()):
        raise CommandError('Entity v2 summary does not match the pinned combat handoff')

    loot_tables = payload.get('loot_tables')
    if not isinstance(loot_tables, dict) or len(loot_tables) != 34:
        raise CommandError('Entity v2 must contain 34 resolved loot tables')
    loot_rows = 0
    for table_id, table in loot_tables.items():
        if not valid_item_id(table_id) or (table or {}).get('id') != table_id:
            raise CommandError(f'Invalid resolved loot table ID: {table_id}')
        if table.get('resolved') is not True:
            raise CommandError(f'Loot table {table_id} is not resolved')
        for group in table.get('groups') or []:
            for loot in group.get('loots') or []:
                loot_rows += 1
                item_id = loot.get('specific_item_id')
                if item_id is not None and item_id not in item_ids:
                    raise CommandError(
                        f'Loot table {table_id} references missing item {item_id}'
                    )
    if loot_rows != 199:
        raise CommandError('Entity v2 resolved loot row count is not 199')

    for entity in entities:
        profile = entity.get('combat_profile')
        if not isinstance(profile, dict):
            raise CommandError(f"Entity {entity.get('id')} has no combat profile")
        for stat_name in ('max_health', 'damage'):
            if not _stat_sample(entity, stat_name, 1) or not _stat_sample(entity, stat_name, 100):
                raise CommandError(
                    f"Entity {entity.get('id')} has an incomplete {stat_name} curve"
                )
        for reference in entity.get('loot_tables') or []:
            table_id = reference.get('loot_table_id')
            if table_id not in loot_tables or reference.get('player_count') not in (1, 2, 3, 4):
                raise CommandError(
                    f"Entity {entity.get('id')} has an invalid loot-table route"
                )

    annora = next(
        (entity for entity in entities if entity.get('id') == '1224234026857907349'),
        None,
    )
    if not annora:
        raise CommandError('Annora combat fixture is missing')
    expected_hp = {1: 140, 15: 420, 30: 1900}
    for level, value in expected_hp.items():
        sample = _stat_sample(annora, 'max_health', level) or {}
        if ((sample.get('value') or {}).get('decimal')) != value:
            raise CommandError(f'Annora level {level} HP fixture does not match')
    expected_damage = {1: 20, 30: 60}
    for level, value in expected_damage.items():
        sample = _stat_sample(annora, 'damage', level) or {}
        if ((sample.get('value') or {}).get('decimal')) != value:
            raise CommandError(f'Annora level {level} base-damage fixture does not match')
    annora_table = loot_tables.get('1671226740967705319') or {}
    annora_items = {
        loot.get('specific_item_id')
        for group in annora_table.get('groups') or []
        for loot in group.get('loots') or []
        if loot.get('specific_item_id')
    }
    if not {
        '1978135680961855810', '4591302650626891701',
        '372844418974431906', '948075017379076618',
    }.issubset(annora_items):
        raise CommandError('Annora resolved loot fixture does not match the handoff')


WORLD_DOMAINS = (
    'armor_sets', 'boons', 'loot_sources', 'reward_tables', 'regions',
    'activities', 'world_events', 'town_projects', 'vendors',
    'interactive_objects',
)


def _validate_world_v1(payload, item_ids):
    summary = payload.get('summary') or {}
    expected = {
        'armor_sets': 131,
        'boons': 250,
        'loot_sources': 251,
        'reward_tables': 184,
        'regions': 223,
        'activities': 290,
        'world_events': 220,
        'town_projects': 24,
        'vendors': 19,
        'interactive_objects': 505,
        'total_records': 2097,
    }
    if any(summary.get(key) != value for key, value in expected.items()):
        raise CommandError('World summary does not match the pinned handoff')
    if sum(expected[key] for key in WORLD_DOMAINS) != expected['total_records']:
        raise CommandError('Pinned world-domain counts are internally inconsistent')

    for domain in WORLD_DOMAINS:
        records = payload.get(domain)
        if not isinstance(records, list) or len(records) != expected[domain]:
            raise CommandError(f'World domain {domain} has the wrong record count')
        ids = [record.get('id') for record in records]
        if len(set(ids)) != len(ids) or not all(valid_item_id(value) for value in ids):
            raise CommandError(f'World domain {domain} has invalid stable IDs')

    for armor_set in payload.get('armor_sets') or []:
        pieces = armor_set.get('pieces') or {}
        if set(pieces) != {'helm', 'body', 'gloves', 'pants'}:
            raise CommandError(f"Armor set {armor_set.get('id')} is incomplete")
        if any(
            piece is not None
            and (piece or {}).get('item_id') not in item_ids
            and (piece or {}).get('item_name') is not None
            for piece in pieces.values()
        ):
            raise CommandError(f"Armor set {armor_set.get('id')} has a missing item join")

    for boon in payload.get('boons') or []:
        presentation = boon.get('presentation') or {}
        locales = ((presentation.get('name') or {}).get('locales') or {})
        if not isinstance(locales.get('en'), str) or not locales['en'].strip():
            raise CommandError(f"Boon {boon.get('id')} has no English localization")

    for container in payload.get('town_projects') or []:
        for project in container.get('projects') or []:
            for requirement in project.get('required_items') or []:
                if requirement.get('item_id') not in item_ids:
                    raise CommandError(
                        f"Town project {container.get('id')} has a missing item join"
                    )


SYSTEM_DOMAIN_COUNTS = {
    'upgrade_templates': 23,
    'upgrade_directors': 25,
    'status_effects': 630,
    'status_modifiers': 1185,
    'attribute_distributions': 8,
    'gestures': 19,
    'quests': 17,
    'quest_steps': 152,
    'readables_and_lore': 10,
    'map_regions': 46,
    'map_points': 276,
    'locations': 173,
    'whispers': 48,
    'fire_pits': 61,
    'cooking': 96,
    'player_houses': 9,
    'housing_interiors': 62,
    'house_directors': 14,
    'housing': 125,
    'challenges': 91,
    'achievements': 0,
}


def _validate_systems_v1(payload):
    summary = payload.get('summary') or {}
    expected_summary = {
        'achievements': 0,
        'attribute_distributions': 8,
        'challenges': 91,
        'character_balance_sections': 16,
        'cooking': 96,
        'fire_pits': 61,
        'gestures': 19,
        'house_directors': 14,
        'housing': 125,
        'housing_interiors': 62,
        'locations': 173,
        'map_points': 276,
        'map_regions': 46,
        'player_houses': 9,
        'quest_steps': 152,
        'quests': 17,
        'readables_and_lore': 10,
        'status_effects': 630,
        'status_modifiers': 1185,
        'total_category_rows': 3070,
        'upgrade_directors': 25,
        'upgrade_templates': 23,
        'whispers': 48,
    }
    if summary != expected_summary:
        raise CommandError('Systems summary does not match the pinned handoff')
    for domain, expected_count in SYSTEM_DOMAIN_COUNTS.items():
        records = payload.get(domain)
        if not isinstance(records, list) or len(records) != expected_count:
            raise CommandError(f'Systems domain {domain} has the wrong record count')
        ids = [record.get('id') for record in records]
        if len(set(ids)) != len(ids) or not all(valid_item_id(value) for value in ids):
            raise CommandError(f'Systems domain {domain} has invalid stable IDs')
    character_stats = payload.get('character_stats')
    if not isinstance(character_stats, dict) or len(character_stats) != 16:
        raise CommandError('Character balance sections are incomplete')


def _validate_gathering_v1(payload, item_ids, region_ids):
    nodes = payload.get('nodes')
    summary = payload.get('summary') or {}
    expected_kinds = {
        'digging': 187, 'fishing': 86, 'harvesting': 703,
        'logging': 139, 'mining': 171, 'resource': 296,
    }
    if (
        not isinstance(nodes, list)
        or len(nodes) != 1582
        or summary.get('nodes') != 1582
        or summary.get('scenes') != 49
        or summary.get('by_node_kind') != expected_kinds
        or summary.get('unresolved_loot_sources') != 0
    ):
        raise CommandError('Gathering summary does not match the pinned handoff')

    node_ids = [str(node.get('id') or '') for node in nodes]
    if len(set(node_ids)) != len(nodes) or any(
        not value or len(value) > 128 for value in node_ids
    ):
        raise CommandError('Gathering nodes have invalid stable IDs')

    canonical_joins = 0
    material_ids = set()
    for node in nodes:
        position = node.get('position') or {}
        if any(
            not isinstance(position.get(axis), (int, float))
            or not math.isfinite(position[axis])
            for axis in ('x', 'y', 'z')
        ):
            raise CommandError('Gathering node has invalid world coordinates')
        canonical = ((node.get('region') or {}).get('canonical_region') or {})
        region_id = canonical.get('id')
        if region_id is not None:
            canonical_joins += 1
            if region_id not in region_ids:
                raise CommandError('Gathering node references a missing RPG region')
        for loot in node.get('loot') or []:
            if loot.get('resolved') is not True:
                raise CommandError('Gathering node has an unresolved loot source')
            if not valid_item_id(str(loot.get('loot_source_id') or '')):
                raise CommandError('Gathering node has an invalid loot-source ID')
            for item in loot.get('items') or []:
                item_id = str(item.get('item_id') or '')
                if item_id not in item_ids:
                    raise CommandError('Gathering node references a missing item')
                material_ids.add(item_id)
    if canonical_joins != 1463 or len(material_ids) != 28:
        raise CommandError('Gathering region or material joins are incomplete')


def _validate_calculator_feeds(payloads, item_ids):
    config = payloads['nrftw_calculator_config']
    if config.get('coverage') != {
        'balance_sections': 13,
        'equipment_records': 681,
    }:
        raise CommandError('Calculator config coverage does not match the handoff')
    equipment = config.get('equipment') or []
    if len(equipment) != 681 or any(
        row.get('item_id') not in item_ids for row in equipment
    ):
        raise CommandError('Calculator equipment joins are incomplete')
    expected_enums = {
        'armor_core_stat', 'attribute_type', 'quiver_core_stat',
        'shield_core_stat', 'trinket_core_stat', 'weapon_core_stat',
    }
    if set((config.get('enums') or {})) != expected_enums:
        raise CommandError('Calculator equipment enums are incomplete')

    actions = payloads['nrftw_actions']
    if actions.get('coverage') != {
        'action_type_hashes': 89,
        'actions': 7158,
        'item_linked_actions': 257,
        'resolved_spawned_payloads': 149,
        'spawned_payload_references': 160,
        'unresolved_spawned_payloads': 11,
    }:
        raise CommandError('Combat action coverage does not match the handoff')
    action_rows = actions.get('actions') or []
    action_ids = [row.get('id') for row in action_rows]
    if (
        len(action_rows) != 7158
        or len(set(action_ids)) != 7158
        or not all(valid_item_id(value) for value in action_ids)
    ):
        raise CommandError('Combat actions do not have unique stable IDs')
    payload_rows = actions.get('spawned_payloads') or []
    payload_ids = [row.get('id') for row in payload_rows]
    if (
        len(payload_rows) != 149
        or len(set(payload_ids)) != 149
        or not all(valid_item_id(value) for value in payload_ids)
        or len(actions.get('unresolved_spawned_payload_ids') or []) != 11
    ):
        raise CommandError('Spawned combat payload coverage is incomplete')

    elements = payloads['nrftw_elements']
    if elements.get('coverage') != {
        'buildup_types': 6,
        'elemental_enchantments': 115,
        'gems': 63,
        'referenced_status_modifiers': 9,
        'resolved_status_modifiers': 5,
    }:
        raise CommandError('Element and status coverage does not match the handoff')
    if len(elements.get('damage_schools') or []) != 7:
        raise CommandError('Damage-school enum is incomplete')

    _validate_gem_effect_joins(payloads)

    quests = payloads['nrftw_quest_chains']
    if quests.get('summary') != {
        'activities': 290,
        'activities_with_relationships': 289,
        'quest_steps': 152,
        'quest_steps_assigned': 152,
        'quest_steps_with_primary_chain': 152,
        'quests': 17,
        'relationship_records': 2087,
        'reward_tables': 184,
        'reward_tables_assigned': 184,
    }:
        raise CommandError('Quest-chain coverage does not match the handoff')
    unassigned = quests.get('unassigned') or {}
    if unassigned.get('quest_step_ids') or unassigned.get('reward_table_ids'):
        raise CommandError('Quest-chain assignments are incomplete')


def _validate_gem_effect_joins(payloads):
    """Require every assigned gem effect to resolve through its modifier text."""
    items = payloads['nrftw_items'].get('items') or []
    enchantments = {
        str(row.get('id')): str(row.get('modifier_id') or '')
        for row in payloads['nrftw_modifiers'].get('enchantments') or []
        if valid_item_id(str(row.get('id') or ''))
    }
    modifiers = {
        str(row.get('id')): row
        for row in payloads['nrftw_systems'].get('status_modifiers') or []
        if valid_item_id(str(row.get('id') or ''))
    }
    assigned = 0
    for item in items:
        item_types = item.get('item_types') or {}
        if item_types.get('CustomItemType') != 7:
            continue
        exported = ((item.get('gameplay') or {}).get('Enchants') or [])
        if not (
            isinstance(exported, list) and len(exported) == 2
            and isinstance(exported[0], list) and isinstance(exported[1], list)
            and len(exported[0]) == len(exported[1])
        ):
            raise CommandError('Gem equipment-slot mapping is malformed')
        for reference in exported[1]:
            enchantment_id = str(
                (((reference or {}).get('Id') or {}).get('Value') or '')
                if isinstance(reference, dict) else ''
            )
            if enchantment_id in {'', '0'}:
                continue
            assigned += 1
            modifier_id = enchantments.get(enchantment_id)
            modifier = modifiers.get(modifier_id)
            description = (
                ((modifier or {}).get('presentation') or {})
                .get('description') or {}
            )
            locales = description.get('locales') or {}
            if not modifier_id or modifier is None or not str(locales.get('en') or '').strip():
                raise CommandError(
                    f'Gem {item.get("id")} has an unresolved infusion effect'
                )
    if not assigned:
        raise CommandError('Gem catalog has no assigned infusion effects')


def _decimal(value):
    return value.get('decimal') if isinstance(value, dict) else None


def _compact_cost(value):
    costs = value.get('Costs') if isinstance(value, dict) else None
    if not isinstance(costs, list):
        return []
    rows = []
    for cost in costs:
        for entry in cost.get('Entries') or []:
            amount = _decimal(entry.get('Amount'))
            if isinstance(amount, (int, float)):
                rows.append({
                    'resource': cost.get('Resource'),
                    'amount': amount,
                    'mode': entry.get('Mode'),
                })
    return rows


def _damage_rows(value):
    """Extract compact, source-backed strike records from a decoded payload."""
    rows = []
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            if 'BaseDamage' in current and 'DamageSchool' in current:
                rows.append({
                    'base_damage': _decimal(current.get('BaseDamage')),
                    'damage_school': current.get('DamageSchool'),
                    'base_poise_offset': _decimal(current.get('BasePoiseOffset')),
                    'base_stagger_offset': _decimal(current.get('BaseStaggerOffset')),
                    'damage_percent': _decimal(current.get('DamagePercentageModifier')),
                    'damage_compounding_percent': _decimal(
                        current.get('DamageCompoundingPercentageModifier')
                    ),
                    'focus_gain_percent': _decimal(
                        current.get('FocusGainOnHitPercentageModifier')
                    ),
                })
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    unique = []
    seen = set()
    for row in rows:
        marker = tuple(row.items())
        if marker not in seen:
            seen.add(marker)
            unique.append(row)
    return unique


def _build_action_index(payload):
    payload_summaries = {}
    for row in payload.get('spawned_payloads') or []:
        data = row.get('data') or {}
        payload_summaries[row.get('id')] = {
            'id': row.get('id'),
            'type_hash': row.get('type_hash'),
            'damage': _damage_rows(data),
            'instances': data.get('NumberOfInstances'),
            'instance_duration': _decimal(data.get('InstanceDuration')),
            'repeat_time': _decimal(data.get('ExecutionRepeatTime')),
        }
    actions = []
    for row in payload.get('actions') or []:
        sources = row.get('source_items') or []
        if not sources:
            continue
        timeline = row.get('timeline') or {}
        spawned_ids = row.get('spawned_payload_ids') or []
        actions.append({
            'id': row.get('id'),
            'type_hash': row.get('type_hash'),
            'action_type': row.get('action_type'),
            'action_archetype': row.get('action_archetype'),
            'source_items': sources,
            'costs': _compact_cost(row.get('cost') or {}),
            'additional_costs': _compact_cost(row.get('additional_cost') or {}),
            'duration': timeline.get('Duration'),
            'active_start': _decimal((timeline.get('AttackSections') or {}).get('ActiveStartTime')),
            'recovery_start': _decimal((timeline.get('AttackSections') or {}).get('RecoveryStartTime')),
            'damage': _damage_rows(timeline),
            'spawned_payloads': [
                payload_summaries[payload_id]
                for payload_id in spawned_ids
                if payload_id in payload_summaries
            ],
            'unresolved_spawned_payload_ids': [
                payload_id for payload_id in spawned_ids
                if payload_id not in payload_summaries
            ],
        })
    return {
        'schema_version': 1,
        'source_dataset': 'nrftw_actions',
        'source_revision': payload.get('revision'),
        'actions': actions,
    }


def _validate_declared_png(record, media_files, expected_path):
    content = media_files.get(expected_path)
    if record.get('path', '').replace('\\', '/') != expected_path or content is None:
        raise CommandError(f'Invalid media mapping: {expected_path}')
    digest = hashlib.sha256(content).hexdigest()
    width, height = _png_dimensions(content, expected_path)
    if digest != record.get('sha256') or len(content) != record.get('bytes'):
        raise CommandError(f'Media hash or byte count failed: {expected_path}')
    if width != record.get('width') or height != record.get('height'):
        raise CommandError(f'Media dimensions failed: {expected_path}')


def _validate_extended_media(payloads, media_files, entity_ids):
    entity_media = payloads['nrftw_entity_media']
    entity_summary = entity_media.get('summary') or {}
    if entity_summary != {
        'boss_entity_count': 39,
        'dedicated_portrait_coverage_count': 2,
        'dedicated_portrait_missing_count': 37,
        'map_icon_coverage_count': 39,
    }:
        raise CommandError('Entity media summary does not match the handoff')
    assets = entity_media.get('assets') or {}
    expected_assets = {
        'boss_map_icon': 'media/entities/boss-map-icon.png',
        'caretaker_portrait': 'media/entities/caretaker-portrait.png',
    }
    if set(assets) != set(expected_assets):
        raise CommandError('Entity media assets are incomplete')
    for asset_key, expected_path in expected_assets.items():
        _validate_declared_png(assets[asset_key], media_files, expected_path)
    assignments = entity_media.get('assignments') or []
    if len(assignments) != 39 or len({row.get('entity_id') for row in assignments}) != 39:
        raise CommandError('Entity media assignments must cover 39 unique bosses')
    portrait_count = 0
    for assignment in assignments:
        if assignment.get('entity_id') not in entity_ids:
            raise CommandError('Entity media assignment references a missing entity')
        if assignment.get('map_icon_asset') != 'boss_map_icon':
            raise CommandError('Every boss must use the genuine boss map icon')
        portrait = assignment.get('portrait_asset')
        if portrait is not None:
            if portrait != 'caretaker_portrait':
                raise CommandError('Entity media references an unknown portrait')
            portrait_count += 1
    if portrait_count != 2:
        raise CommandError('Exactly two Caretaker portrait assignments are required')

    world = payloads['nrftw_world']
    world_media = payloads['nrftw_world_media']
    world_summary = world_media.get('summary') or {}
    expected_world_media = {
        'activities': 110, 'boons': 246, 'challenges': 49,
        'cooking': 15, 'fire_pits': 3, 'gestures': 19,
        'housing': 3, 'interactive_objects': 49, 'map_regions': 0,
        'quests': 0, 'readables_and_lore': 10, 'vendors': 0,
        'whispers': 2,
    }
    if (
        world_summary.get('categories') != expected_world_media
        or world_summary.get('exported') != 506
    ):
        raise CommandError('World media coverage does not match the handoff')
    if world_summary.get('unresolved') != 0 or world_media.get('unresolved') != []:
        raise CommandError('World media contains unresolved Sprite references')
    domain_ids = {
        domain: {row.get('id') for row in world.get(domain) or []}
        for domain in ('activities', 'boons', 'interactive_objects', 'vendors')
    }
    systems = payloads['nrftw_systems']
    domain_ids.update({
        domain: {row.get('id') for row in systems.get(domain) or []}
        for domain in (
            'challenges', 'cooking', 'fire_pits', 'gestures', 'housing',
            'map_regions', 'quests', 'readables_and_lore', 'whispers',
        )
    })
    world_records = world_media.get('media') or []
    keys = {(record.get('category'), record.get('record_id')) for record in world_records}
    if len(world_records) != 506 or len(keys) != 506:
        raise CommandError('World media records must be unique')
    for record in world_records:
        category = record.get('category')
        record_id = record.get('record_id')
        if record_id not in domain_ids.get(category, set()):
            raise CommandError('World media record has a missing world join')
        expected_path = f'media/world/{category}/{record_id}.png'
        _validate_declared_png(record, media_files, expected_path)

    declared_paths = {
        record.get('path', '').replace('\\', '/')
        for record in (payloads['nrftw_media'].get('media') or [])
    }
    declared_paths.update(expected_assets.values())
    declared_paths.update(
        record.get('path', '').replace('\\', '/') for record in world_records
    )
    if set(media_files) != declared_paths:
        raise CommandError('Archive media files do not exactly match declared media')


class Command(BaseCommand):
    help = 'Validate and atomically activate a version-pinned NRFTW data snapshot.'

    def add_arguments(self, parser):
        parser.add_argument('zip_path')
        parser.add_argument('--release-root')

    def handle(self, *args, **options):
        archive_path = Path(options['zip_path']).expanduser().resolve()
        if not archive_path.is_file():
            raise CommandError(f'Release ZIP not found: {archive_path}')
        root = Path(options['release_root']).resolve() if options.get('release_root') else release_root().resolve()
        releases = root / 'releases'
        releases.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='.nrftw-', dir=root))
        try:
            metadata = self._stage(archive_path, staging)
            final = releases / metadata['release_id']
            if final.exists():
                shutil.rmtree(staging)
                staging = None
            else:
                os.replace(staging, final)
                staging = None
            # tempfile.mkdtemp creates the staging root as 0700. After the
            # atomic rename, allow the unprivileged web worker to traverse the
            # immutable release directory while keeping files non-writable.
            final.chmod(0o755)
            pointer_temp = root / '.active.json.tmp'
            pointer_temp.write_text(
                json.dumps({'release_id': metadata['release_id']}, separators=(',', ':')),
                encoding='utf-8',
            )
            os.replace(pointer_temp, root / 'active.json')
        finally:
            if staging and staging.exists():
                shutil.rmtree(staging)
        self.stdout.write(self.style.SUCCESS(
            f"Activated NRFTW snapshot {metadata['release_id']} "
            f"for Steam build {metadata['steam_build_id']}"
        ))

    def _stage(self, archive_path, staging):
        dataset_bytes = {}
        payloads = {}
        media_files = {}
        seen = set()
        with zipfile.ZipFile(archive_path) as archive:
            members = archive.infolist()
            total_uncompressed = sum(member.file_size for member in members)
            if total_uncompressed > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise CommandError('Release ZIP exceeds the 600 MiB expanded limit')
            normalized_files = [
                _normal_name(member.filename)
                for member in members
                if not member.is_dir()
            ]
            root_prefix = _archive_root_prefix(normalized_files)
            for member in members:
                archive_name = _normal_name(member.filename)
                if not archive_name or member.is_dir():
                    continue
                if root_prefix:
                    if not archive_name.startswith(root_prefix):
                        raise CommandError(
                            f'Archive entry is outside its release wrapper: '
                            f'{archive_name}'
                        )
                    name = archive_name.removeprefix(root_prefix)
                else:
                    name = archive_name
                if name in seen:
                    raise CommandError(f'Duplicate archive entry: {name}')
                seen.add(name)
                mode = (member.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise CommandError(f'Symlink is not allowed: {name}')
                if name.startswith('datasets/'):
                    filename = name.removeprefix('datasets/')
                    dataset = next(
                        (key for key, value in ALL_DATASET_FILES.items() if value == filename),
                        None,
                    )
                    if dataset:
                        limit = (
                            MAX_INTERNAL_DATASET_BYTES
                            if dataset == 'nrftw_actions'
                            else MAX_DATASET_BYTES
                        )
                        if member.file_size > limit:
                            raise CommandError(f'{filename} exceeds its dataset size limit')
                        content = archive.read(member)
                        dataset_bytes[dataset] = content
                        payloads[dataset] = _bounded_json(
                            content,
                            filename,
                            max_bytes=limit,
                            max_nodes=20_000_000 if dataset == 'nrftw_actions' else 2_000_000,
                        )
                elif name.startswith('media/') and name.endswith('.png'):
                    parts = PurePosixPath(name).parts
                    valid_path = False
                    if len(parts) == 3 and parts[:2] == ('media', 'items'):
                        valid_path = valid_item_id(Path(name).stem)
                    elif name in {
                        'media/entities/boss-map-icon.png',
                        'media/entities/caretaker-portrait.png',
                    }:
                        valid_path = True
                    elif (
                        len(parts) == 4
                        and parts[:2] == ('media', 'world')
                        and parts[2] in {
                            'activities', 'boons', 'challenges', 'cooking',
                            'fire_pits', 'gestures', 'housing',
                            'interactive_objects', 'readables_and_lore',
                            'whispers',
                        }
                    ):
                        valid_path = valid_item_id(Path(name).stem)
                    if not valid_path:
                        raise CommandError(f'Invalid media path: {name}')
                    if member.file_size > 8 * 1024 * 1024:
                        raise CommandError(f'Oversized media file: {name}')
                    media_files[name] = archive.read(member)

        missing = set(ALL_DATASET_FILES) - set(payloads)
        if missing:
            raise CommandError(f'Missing datasets: {", ".join(sorted(missing))}')
        build_ids = {_game(payloads[key], key) for key in ALL_DATASET_FILES}
        if len(build_ids) != 1:
            raise CommandError('Dataset Steam build IDs do not agree')
        build_id = build_ids.pop()

        catalog = payloads['nrftw_items']
        items = catalog.get('items') or []
        item_ids = {item.get('id') for item in items}
        if len(item_ids) != len(items) or not all(valid_item_id(value) for value in item_ids):
            raise CommandError('Item IDs must be unique unsigned decimal strings')
        if (catalog.get('summary') or {}).get('item_count') != len(items):
            raise CommandError('Catalog summary count does not match its items')

        entities = payloads['nrftw_entities'].get('entities') or []
        entity_ids = {entity.get('id') for entity in entities}
        if len(entity_ids) != len(entities) or not all(valid_item_id(value) for value in entity_ids):
            raise CommandError('Entity IDs must be unique unsigned decimal strings')
        if (payloads['nrftw_entities'].get('summary') or {}).get('entity_count') != len(entities):
            raise CommandError('Entity summary count does not match its entities')
        if payloads['nrftw_entities'].get('schema_version') == 2:
            _validate_entity_v2(payloads['nrftw_entities'], item_ids)
        _validate_world_v1(payloads['nrftw_world'], item_ids)
        _validate_systems_v1(payloads['nrftw_systems'])
        _validate_gathering_v1(
            payloads['nrftw_gathering'],
            item_ids,
            {
                row.get('id')
                for row in payloads['nrftw_systems'].get('map_regions') or []
            },
        )
        _validate_calculator_feeds(payloads, item_ids)

        calculations = payloads['nrftw_calculations']
        weapons = calculations.get('weapons') or []
        if len(weapons) != 170 or any(weapon.get('item_id') not in item_ids for weapon in weapons):
            raise CommandError('Weapon calculation joins are incomplete')
        if any(len(weapon.get('levels') or []) != 30 for weapon in weapons):
            raise CommandError('Every calculated weapon must contain levels 1 through 30')
        _validate_claymore(calculations)

        balance = payloads['nrftw_balance']
        if balance.get('calculation_ready') is not True or len(balance.get('sections') or {}) != 43:
            raise CommandError('Balance data is not calculation ready')

        media_records = payloads['nrftw_media'].get('media') or []
        expected_media = (payloads['nrftw_media'].get('summary') or {}).get('exported')
        if expected_media != len(media_records):
            raise CommandError('The release media summary, mappings, and files do not agree')
        for record in media_records:
            item_id = record.get('item_id')
            expected_path = f'media/items/{item_id}.png'
            content = media_files.get(expected_path)
            if item_id not in item_ids or record.get('path', '').replace('\\', '/') != expected_path or content is None:
                raise CommandError(f'Invalid media mapping for item {item_id}')
            digest = hashlib.sha256(content).hexdigest()
            width, height = _png_dimensions(content, expected_path)
            if digest != record.get('sha256') or len(content) != record.get('bytes'):
                raise CommandError(f'Media hash or byte count failed for item {item_id}')
            if width != record.get('width') or height != record.get('height'):
                raise CommandError(f'Media dimensions failed for item {item_id}')
        _validate_extended_media(payloads, media_files, entity_ids)

        pinned = [
            release for release in PINNED_EARLY_ACCESS_RELEASES
            if release['steam_build_id'] == build_id
        ]
        if pinned:
            actual_counts = {
                'nrftw_items': len(items), 'nrftw_entities': len(entities),
                'nrftw_calculations': len(weapons),
                'nrftw_media': len(media_records),
            }
            actual_hashes = {
                dataset: hashlib.sha256(content).hexdigest()
                for dataset, content in dataset_bytes.items()
            }
            categories = (catalog.get('summary') or {}).get('categories') or {}
            matched = any(
                actual_counts == release['counts']
                and set(actual_hashes) == set(release['sha256'])
                and all(actual_hashes.get(key) == value for key, value in release['sha256'].items())
                and all(categories.get(key) == value for key, value in release.get('categories', {}).items())
                for release in pinned
            )
            if not matched:
                raise CommandError('Release does not match a pinned handoff for this Steam build')

        combined = hashlib.sha256(
            b'nrftw-import-contract-2\0'
            + ''.join(
                hashlib.sha256(dataset_bytes[key]).hexdigest()
                for key in sorted(ALL_DATASET_FILES)
            ).encode()
        ).hexdigest()
        release_id = f'{build_id}-{combined[:16]}'
        (staging / 'datasets').mkdir(parents=True)
        (staging / 'media' / 'items').mkdir(parents=True)
        dataset_meta = {}
        for dataset, filename in ALL_DATASET_FILES.items():
            content = dataset_bytes[dataset]
            digest = hashlib.sha256(content).hexdigest()
            (staging / 'datasets' / filename).write_bytes(content)
            dataset_meta[dataset] = {
                'filename': filename,
                'sha256': digest,
                'revision': digest,
                'bytes': len(content),
                'schema_version': payloads[dataset]['schema_version'],
            }
        for relative_path, content in media_files.items():
            destination = staging / relative_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)

        action_index = json.dumps(
            _build_action_index(payloads['nrftw_actions']),
            ensure_ascii=False,
            sort_keys=True,
            separators=(',', ':'),
        ).encode('utf-8')
        (staging / 'derived').mkdir(parents=True)
        (staging / 'derived' / 'nrftw-action-index.json').write_bytes(action_index)

        now = datetime.now(timezone.utc).isoformat()
        build_metadata = KNOWN_STEAM_BUILDS.get(build_id, {
            'release_channel': 'unknown',
            'release_label': 'Unclassified snapshot',
            'integrity_status': 'validated',
            'content_status': 'independently_extracted',
            'provenance_status': 'incomplete',
        })
        metadata = {
            'release_id': release_id,
            'game_id': GAME_ID,
            'steam_app_id': 1371980,
            'steam_build_id': build_id,
            'schema_version': max(
                payload.get('schema_version', 1) for payload in payloads.values()
            ),
            'activated_at': now,
            'datasets': dataset_meta,
            'media_count': len(media_files),
            'item_media_count': len(media_records),
            'entity_media_count': len(
                (payloads['nrftw_entity_media'].get('assets') or {})
            ),
            'world_media_count': len(
                payloads['nrftw_world_media'].get('media') or []
            ),
            'derived': {
                'action_index': {
                    'filename': 'nrftw-action-index.json',
                    'sha256': hashlib.sha256(action_index).hexdigest(),
                    'bytes': len(action_index),
                },
            },
            **build_metadata,
        }
        (staging / 'release.json').write_text(
            json.dumps(metadata, ensure_ascii=False, sort_keys=True, indent=2),
            encoding='utf-8',
        )
        return metadata
