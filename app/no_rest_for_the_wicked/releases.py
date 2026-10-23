"""Read the currently active No Rest for the Wicked data snapshot.

Snapshot files are runtime artifacts and are intentionally not application
source. The management importer validates a complete snapshot before replacing
the small ``active.json`` pointer consumed by this module.

"Validated" means the archive passed QuestLog's integrity and relationship
checks. It does not mean Moon Studios certified the extracted facts, and it
must never be presented as proof that a pre-release Steam build is game 1.0.
"""

import json
import hashlib
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from django.conf import settings


GAME_ID = 'no-rest-for-the-wicked'
KNOWN_STEAM_BUILDS = {
    '22928553': {
        'release_channel': 'early_access',
        'release_label': 'Early Access snapshot',
        'steam_public_updated_at': '2026-04-24T20:22:09Z',
        'integrity_status': 'validated',
        'content_status': 'independently_extracted',
        'provenance_status': 'incomplete',
    },
}
DATASET_FILES = {
    'nrftw_items': 'nrftw-catalog.json',
    'nrftw_entities': 'nrftw-entities.json',
    'nrftw_modifiers': 'nrftw-modifiers.json',
    'nrftw_balance': 'nrftw-balance.json',
    'nrftw_calculations': 'nrftw-calculations.json',
    'nrftw_media': 'nrftw-media.json',
    'nrftw_world': 'nrftw-world.json',
    'nrftw_entity_media': 'nrftw-entity-media.json',
    'nrftw_world_media': 'nrftw-world-media.json',
    'nrftw_systems': 'nrftw-systems.json',
    'nrftw_gathering': 'nrftw-gathering.json',
    'nrftw_quest_chains': 'nrftw-quest-chains.json',
    'nrftw_calculator_config': 'nrftw-calculator-config.json',
    'nrftw_elements': 'nrftw-elements.json',
}
# Combat timelines are a server-side calculator input.  At roughly 190 MiB
# they intentionally stay out of the public/offline-client manifest, whose
# verified downloader contract caps individual datasets at 32 MiB.
INTERNAL_DATASET_FILES = {
    'nrftw_actions': 'nrftw-actions.json',
}
ALL_DATASET_FILES = {**DATASET_FILES, **INTERNAL_DATASET_FILES}
MAX_DATASET_BYTES = 32 * 1024 * 1024
MAX_INTERNAL_DATASET_BYTES = 256 * 1024 * 1024
_DECIMAL_ID = re.compile(r'^[0-9]{1,20}$')


def release_root():
    configured = getattr(settings, 'NRFTW_RELEASE_ROOT', None)
    return Path(
        configured
        or (Path(settings.BASE_DIR) / 'app' / 'runtime_data' / 'nrftw')
    )


def active_release():
    """Return validated snapshot metadata, or ``None`` when none is active."""
    pointer = release_root() / 'active.json'
    try:
        active = json.loads(pointer.read_text(encoding='utf-8'))
        release_id = active['release_id']
        release_dir = (release_root() / 'releases' / release_id).resolve()
        releases_dir = (release_root() / 'releases').resolve()
        release_dir.relative_to(releases_dir)
        metadata = json.loads(
            (release_dir / 'release.json').read_text(encoding='utf-8')
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    if metadata.get('release_id') != release_id:
        return None
    known_build = KNOWN_STEAM_BUILDS.get(str(metadata.get('steam_build_id')), {})
    metadata = {**known_build, **metadata}
    metadata['_directory'] = release_dir
    return metadata


def installed_releases():
    """Return immutable imported releases ordered newest first.

    Patch lifecycle is based on distinct Steam build IDs, not extractor reruns.
    Multiple corrected imports for one Steam patch therefore share one status.
    """
    releases_dir = (release_root() / 'releases').resolve()
    releases = []
    try:
        candidates = list(releases_dir.iterdir())
    except OSError:
        return []
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        try:
            candidate.resolve().relative_to(releases_dir)
            metadata = json.loads(
                (candidate / 'release.json').read_text(encoding='utf-8')
            )
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            continue
        if metadata.get('release_id') != candidate.name:
            continue
        steam_build_id = str(metadata.get('steam_build_id') or '')
        if not steam_build_id.isdigit():
            continue
        releases.append({**metadata, '_directory': candidate.resolve()})
    releases.sort(
        key=lambda row: (
            str(row.get('activated_at') or ''),
            str(row.get('release_id') or ''),
        ),
        reverse=True,
    )
    return releases


def release_lifecycle(release_id, manually_archived=False):
    """Classify a saved build as Current, Outdated, or Archived.

    The active Steam patch is Current, the immediately preceding distinct
    Steam patch is Outdated, and every older patch is Archived. A user archive
    request can move a build to Archived early but never changes its payload.
    """
    if manually_archived:
        return 'archived'
    release_id = str(release_id or '')
    releases = installed_releases()
    active = active_release() or {}
    release_builds = {
        str(row.get('release_id')): str(row.get('steam_build_id'))
        for row in releases
    }
    steam_build_id = release_builds.get(release_id)
    if not steam_build_id:
        prefix = release_id.split('-', 1)[0]
        steam_build_id = prefix if prefix.isdigit() else ''
    ordered_builds = []
    active_build = str(active.get('steam_build_id') or '')
    if active_build:
        ordered_builds.append(active_build)
    for row in releases:
        build_id = str(row.get('steam_build_id') or '')
        if build_id and build_id not in ordered_builds:
            ordered_builds.append(build_id)
    if steam_build_id and ordered_builds:
        if steam_build_id == ordered_builds[0]:
            return 'current'
        if len(ordered_builds) > 1 and steam_build_id == ordered_builds[1]:
            return 'outdated'
    return 'archived'


def load_release_dataset(release_id, dataset):
    """Load one immutable historical dataset by validated release ID."""
    if dataset not in ALL_DATASET_FILES:
        return None
    release = next(
        (row for row in installed_releases()
         if row.get('release_id') == str(release_id or '')),
        None,
    )
    if not release:
        return None
    artifact = (release.get('datasets') or {}).get(dataset)
    filename = ALL_DATASET_FILES[dataset]
    if not artifact or artifact.get('filename') != filename:
        return None
    dataset_dir = (release['_directory'] / 'datasets').resolve()
    path = (dataset_dir / filename).resolve()
    try:
        path.relative_to(dataset_dir)
        stat = path.stat()
        return _load_dataset_cached(
            str(path), stat.st_mtime_ns, artifact.get('sha256', '')
        )
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError):
        return None


def active_artifact(dataset):
    """Return ``(metadata, exact_bytes)`` for an active NRFTW dataset."""
    release = active_release()
    if not release or dataset not in DATASET_FILES:
        return None
    artifact = (release.get('datasets') or {}).get(dataset)
    expected_filename = DATASET_FILES[dataset]
    if not artifact or artifact.get('filename') != expected_filename:
        return None
    dataset_dir = (release['_directory'] / 'datasets').resolve()
    path = (dataset_dir / expected_filename).resolve()
    try:
        path.relative_to(dataset_dir)
        content = path.read_bytes()
    except (OSError, ValueError):
        return None
    if len(content) != artifact.get('bytes') or len(content) > MAX_DATASET_BYTES:
        return None
    return artifact, content


def load_dataset(dataset):
    release = active_release()
    if not release or dataset not in ALL_DATASET_FILES:
        return None
    artifact = (release.get('datasets') or {}).get(dataset)
    expected_filename = ALL_DATASET_FILES[dataset]
    if not artifact or artifact.get('filename') != expected_filename:
        return None
    dataset_dir = (release['_directory'] / 'datasets').resolve()
    path = (dataset_dir / expected_filename).resolve()
    try:
        path.relative_to(dataset_dir)
        stat = path.stat()
        return _load_dataset_cached(
            str(path), stat.st_mtime_ns, artifact.get('sha256', '')
        )
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError):
        return None


def load_action_index():
    """Load the compact server-side action index derived during import."""
    release = active_release()
    artifact = ((release or {}).get('derived') or {}).get('action_index')
    if not release or not artifact:
        return None
    derived_dir = (release['_directory'] / 'derived').resolve()
    path = (derived_dir / str(artifact.get('filename') or '')).resolve()
    try:
        path.relative_to(derived_dir)
        stat = path.stat()
        return _load_dataset_cached(
            str(path), stat.st_mtime_ns, artifact.get('sha256', '')
        )
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError):
        return None


@lru_cache(maxsize=16)
def _load_dataset_cached(path, mtime_ns, expected_sha256):
    """Cache immutable verified JSON while allowing atomic release changes."""
    del mtime_ns
    content = Path(path).read_bytes()
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ValueError('NRFTW dataset hash does not match its release manifest')
    return json.loads(content.decode('utf-8'))


def localized_text(value, locale='en', fallback=''):
    """Resolve exported localization without rendering rich text as HTML."""
    if isinstance(value, str):
        return value.strip() or fallback
    if not isinstance(value, dict):
        return fallback
    locales = value.get('locales')
    if isinstance(locales, dict):
        candidates = (
            locale,
            locale.split('-', 1)[0],
            'en',
        )
        for candidate in candidates:
            text = locales.get(candidate)
            if isinstance(text, str) and text.strip():
                return text.strip()
    for key in ('text', 'value', 'internal_name', 'name'):
        text = value.get(key)
        if isinstance(text, str) and text.strip():
            return text.strip()
    return fallback


def item_name(item, locale='en'):
    presentation = item.get('presentation') or {}
    name = localized_text(presentation.get('name'), locale=locale)
    if name:
        return name
    internal = presentation.get('internal_name') or item.get('internal_name')
    return str(internal or item.get('id') or 'Unknown item')


def nrftw_boss_registry():
    """Return canonical encounters in the shared run-tracker registry shape."""
    payload = load_dataset('nrftw_entities') or {}
    grouped = {}
    for entity in payload.get('entities', []):
        if entity.get('kind') != 'boss' or not valid_item_id(entity.get('id')):
            continue
        presentation = entity.get('presentation') or {}
        name = (
            localized_text(presentation.get('name'))
            or str(presentation.get('internal_name') or entity['id'])
        )
        grouped.setdefault(name.casefold(), []).append((entity, name))
    bosses = []
    for variants in grouped.values():
        def variant_priority(row):
            internal = str((row[0].get('presentation') or {}).get('internal_name') or '').casefold()
            if 'bounty' in internal:
                return 7
            if 'duobossa' in internal:
                return 5
            if 'duobossb' in internal:
                return 6
            if 'mounted' in internal:
                return 4
            if 'outskirts' in internal:
                return 3
            if 'mutant' in internal:
                return 2
            if 'plaguesystem' in internal:
                return 1
            return 0

        entity, name = min(
            variants, key=lambda row: (variant_priority(row), int(row[0]['id']))
        )
        gameplay = entity.get('gameplay') or {}
        regions = gameplay.get('NativeRegions')
        if not isinstance(regions, list):
            regions = []
        region = f'Region {regions[0]}' if regions else 'Unmapped region'
        bosses.append({
            'key': entity['id'],
            'name': name,
            'location': region,
            'region': region,
            'tier': 'great_enemy',
            'variant_count': len(variants),
        })
    bosses.sort(key=lambda row: (row['name'].casefold(), row['key']))
    return bosses


def valid_item_id(value):
    return isinstance(value, str) and bool(_DECIMAL_ID.fullmatch(value))


def media_index():
    payload = load_dataset('nrftw_media') or {}
    return {
        record.get('item_id'): record
        for record in payload.get('media', [])
        if valid_item_id(record.get('item_id'))
    }


def media_path(item_id):
    """Resolve a validated active image path without accepting user paths."""
    if not valid_item_id(item_id):
        return None
    release = active_release()
    record = media_index().get(item_id)
    if not release or not record:
        return None
    expected = f'media/items/{item_id}.png'
    if record.get('path', '').replace('\\', '/') != expected:
        return None
    candidate = (release['_directory'] / expected).resolve()
    try:
        candidate.relative_to(release['_directory'].resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def entity_media_assets():
    payload = load_dataset('nrftw_entity_media') or {}
    return payload.get('assets') or {}


def entity_media_assignments():
    payload = load_dataset('nrftw_entity_media') or {}
    return {
        record.get('entity_id'): record
        for record in payload.get('assignments', [])
        if valid_item_id(record.get('entity_id'))
    }


def entity_media_path(asset_key):
    record = entity_media_assets().get(asset_key)
    release = active_release()
    if not release or not isinstance(record, dict):
        return None
    expected_paths = {
        'boss_map_icon': 'media/entities/boss-map-icon.png',
        'caretaker_portrait': 'media/entities/caretaker-portrait.png',
    }
    expected = expected_paths.get(asset_key)
    if not expected or record.get('path', '').replace('\\', '/') != expected:
        return None
    candidate = (release['_directory'] / expected).resolve()
    try:
        candidate.relative_to(release['_directory'].resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def world_media_index():
    payload = load_dataset('nrftw_world_media') or {}
    return {
        (record.get('category'), record.get('record_id')): record
        for record in payload.get('media', [])
        if record.get('category') in {
            'activities', 'boons', 'challenges', 'cooking', 'fire_pits',
            'gestures', 'housing', 'interactive_objects',
            'readables_and_lore', 'whispers',
        }
        and valid_item_id(record.get('record_id'))
    }


def world_media_path(category, record_id):
    if category not in {
        'activities', 'boons', 'challenges', 'cooking', 'fire_pits',
        'gestures', 'housing', 'interactive_objects',
        'readables_and_lore', 'whispers',
    }:
        return None
    if not valid_item_id(record_id):
        return None
    record = world_media_index().get((category, record_id))
    release = active_release()
    if not release or not record:
        return None
    expected = f'media/world/{category}/{record_id}.png'
    if record.get('path', '').replace('\\', '/') != expected:
        return None
    candidate = (release['_directory'] / expected).resolve()
    try:
        candidate.relative_to(release['_directory'].resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def release_summary():
    release = active_release()
    if not release:
        return None
    catalog = load_dataset('nrftw_items') or {}
    entities = load_dataset('nrftw_entities') or {}
    modifiers = load_dataset('nrftw_modifiers') or {}
    calculations = load_dataset('nrftw_calculations') or {}
    media = load_dataset('nrftw_media') or {}
    systems = load_dataset('nrftw_systems') or {}
    gathering = load_dataset('nrftw_gathering') or {}
    systems_summary = systems.get('summary') or {}
    category_counts = Counter(
        str(item.get('category') or 'unknown').lower()
        for item in catalog.get('items', [])
    )
    return {
        'release_id': release['release_id'],
        'steam_build_id': release.get('steam_build_id', ''),
        'schema_version': release.get('schema_version', 1),
        'activated_at': release.get('activated_at', ''),
        'release_channel': release.get('release_channel', 'unknown'),
        'release_label': release.get('release_label', 'Versioned snapshot'),
        'steam_public_updated_at': release.get('steam_public_updated_at', ''),
        'integrity_status': release.get('integrity_status', 'validated'),
        'content_status': release.get('content_status', 'unverified'),
        'provenance_status': release.get('provenance_status', 'incomplete'),
        'items': len(catalog.get('items', [])),
        'armor': category_counts.get('armor', 0) + category_counts.get('armour', 0),
        'rings': category_counts.get('ring', 0) + category_counts.get('trinket', 0),
        'quivers': category_counts.get('quiver', 0),
        'weapons': len(calculations.get('weapons', [])),
        'entities': len(entities.get('entities', [])),
        'combat_profiles': (entities.get('summary') or {}).get(
            'combat_profile_count', 0
        ),
        'loot_tables': (entities.get('summary') or {}).get(
            'loot_table_count', 0
        ),
        'loot_rows': (entities.get('summary') or {}).get(
            'loot_row_count', 0
        ),
        'world_records': ((load_dataset('nrftw_world') or {}).get('summary') or {}).get(
            'total_records', 0
        ),
        'world_icons': ((load_dataset('nrftw_world_media') or {}).get('summary') or {}).get(
            'exported', 0
        ),
        'gathering_nodes': (gathering.get('summary') or {}).get('nodes', 0),
        'gathering_materials': len({
            str(item.get('item_id'))
            for node in gathering.get('nodes') or []
            for loot in node.get('loot') or []
            for item in loot.get('items') or []
            if item.get('item_id')
        }),
        'system_records': systems_summary.get('total_category_rows', 0),
        'map_regions': systems_summary.get('map_regions', 0),
        'map_points': systems_summary.get('map_points', 0),
        'quests': systems_summary.get('quests', 0),
        'status_effects': systems_summary.get('status_effects', 0),
        'bosses': len({
            (
                localized_text((entity.get('presentation') or {}).get('name'))
                or str((entity.get('presentation') or {}).get('internal_name') or entity.get('id'))
            ).casefold()
            for entity in entities.get('entities', [])
            if entity.get('kind') == 'boss'
        }),
        'boss_variants': sum(
            entity.get('kind') == 'boss' for entity in entities.get('entities', [])
        ),
        'runes': len(modifiers.get('runes', [])),
        'gems': len(modifiers.get('gems', [])),
        'enchantments': len(modifiers.get('enchantments', [])),
        'images': len(media.get('media', [])),
    }
