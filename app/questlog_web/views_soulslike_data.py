"""Public, versioned data bundles for QuestLog desktop clients.

These endpoints contain no account or run state.  They let the desktop app use
the same regulation-derived calculation data and boss registry as the website,
while retaining an atomically cached copy for offline use.
"""

import gzip
import hashlib
import json
from functools import lru_cache
from pathlib import Path

from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_GET

from django_ratelimit.decorators import ratelimit
from sqlalchemy import text

from app.db import get_db_session
from .soulslike_boss_catalog import supplemental_bosses
from app.no_rest_for_the_wicked.releases import (
    DATASET_FILES as NRFTW_DATASET_FILES,
    active_artifact as nrftw_active_artifact,
    active_release as nrftw_active_release,
    entity_media_assets as nrftw_entity_media_assets,
    entity_media_path as nrftw_entity_media_path,
    media_index as nrftw_media_index,
    media_path as nrftw_media_path,
    world_media_index as nrftw_world_media_index,
    world_media_path as nrftw_world_media_path,
)
from .views_pages import (
    _err_builder_regulation,
    _soulslike_aow_regulation,
    _vanilla_builder_regulation,
)


CATALOG_API_VERSION = 1
CATALOG_SCHEMA_VERSION = 1
CALCULATION_CONTRACT_VERSION = 1
CATALOG_POLL_SECONDS = 6 * 60 * 60
_APP_ROOT = Path(__file__).resolve().parents[1]
_CLIENT_HANDOFF_PATH = _APP_ROOT / 'docs' / 'eldentracker_data_sync_handoff.md'
_REFERENCE_CLIENT_PATH = (
    _APP_ROOT / 'docs' / 'examples' / 'eldentracker_catalog_sync.py'
)


def _canonical_json(payload):
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(',', ':'),
    ).encode('utf-8')


def _boss_dataset(mode):
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT boss_key, boss_name, location, region, tier "
            "FROM sl_boss_registry "
            "WHERE game='elden_ring' AND game_mode=:mode "
            "ORDER BY sort_order, boss_key"
        ), {'mode': mode}).fetchall()

    bosses = [
        {
            'key': row[0],
            'name': row[1],
            'location': row[2] or '',
            'region': row[3] or '',
            'tier': row[4] or 'enemy',
        }
        for row in rows
    ]
    existing = {boss['key'] for boss in bosses}
    bosses.extend(
        boss for boss in supplemental_bosses('elden_ring', mode)
        if boss['key'] not in existing
    )
    return {
        'schema_version': CATALOG_SCHEMA_VERSION,
        'dataset': f'bosses_{mode}',
        'game': 'elden_ring',
        'mode': mode,
        'bosses': bosses,
    }


def _dataset_payload(dataset):
    if dataset == 'err_maps':
        return _err_maps_payload()
    if dataset == 'vanilla_calculations':
        regulation = _vanilla_builder_regulation()
        return {
            'schema_version': CATALOG_SCHEMA_VERSION,
            'dataset': dataset,
            'game': 'elden_ring',
            'regulation_version': regulation['regulation_version'],
            'regulation_sha256': regulation['regulation_sha256'],
            'source_archive_sha256': regulation.get('source_archive_sha256', ''),
            'calculation_contract_version': CALCULATION_CONTRACT_VERSION,
            'payload': regulation,
        }
    if dataset == 'err_calculations':
        regulation = _err_builder_regulation()
        return {
            'schema_version': CATALOG_SCHEMA_VERSION,
            'dataset': dataset,
            'game': 'err',
            'regulation_version': regulation['regulation_version'],
            'source_archive_sha256': regulation.get('source_archive_sha256', ''),
            'calculation_contract_version': CALCULATION_CONTRACT_VERSION,
            'payload': regulation,
        }
    if dataset == 'aow_regulation':
        regulation = _soulslike_aow_regulation()
        return {
            'schema_version': CATALOG_SCHEMA_VERSION,
            'dataset': dataset,
            'games': regulation['games'],
            'notes': regulation.get('notes', {}),
        }
    if dataset == 'boss_combat':
        from .soulslike_database_release import (
            _SOULSLIKE_BOSS_REGULATION_VERSIONS, _soulslike_boss_combat,
        )
        combat = _soulslike_boss_combat()
        games = combat.get('games', {})
        if any(games.get(game, {}).get('regulation_version') != version
               for game, version in _SOULSLIKE_BOSS_REGULATION_VERSIONS.items()):
            return None
        return {**combat, 'dataset': dataset, 'game': 'elden_ring_and_err'}
    if dataset == 'bosses_err':
        return _boss_dataset('err')
    if dataset == 'bosses_vanilla':
        return _boss_dataset('vanilla')
    if dataset == 'ms2_reference':
        from app.mortal_shell_2.mortal_shell_2_releases import (
            active_release as ms2_active_release,
            mortal_shell_2_boss_registry,
        )
        from app.mortal_shell_2.mortal_shell_2_reference import (
            build_reference_data,
            character_progression_reference,
            item_reference_rows,
            permanent_pickup_reference,
            shell_reference_rows,
            tarstone_reference_rows,
        )
        release = ms2_active_release()
        if not release:
            return None
        items = item_reference_rows(release)
        references = build_reference_data(release)
        weapons = []
        weapon_tarstones = {}
        for weapon in references.get('weapons') or []:
            row = {
                key: value for key, value in weapon.items()
                if key != 'compatible_upgrades'
            }
            compatible = []
            system_class_by_color = {
                'blue': 'combat',
                'purple': 'ability',
                'red': 'infusion',
            }
            for source_stone in weapon.get('compatible_upgrades') or []:
                stone = dict(source_stone)
                stone['system_class'] = system_class_by_color.get(
                    str(stone.get('color') or '').casefold(),
                    str(stone.get('system_class') or '').casefold(),
                )
                compatible.append(stone)
            for stone in compatible:
                source_id = str(stone.get('source_id') or '')
                if source_id:
                    weapon_tarstones.setdefault(source_id, stone)
            row['compatible_upgrade_ids'] = [
                str(stone.get('source_id') or '')
                for stone in compatible if stone.get('source_id')
            ]
            row['compatible_upgrade_count'] = len(
                row['compatible_upgrade_ids']
            )
            # Keep the verified records on the weapon as a defensive client
            # fallback. The normalized top-level lookup remains available for
            # clients that want the smaller ID-based relationship.
            row['compatible_upgrades'] = compatible
            weapons.append(row)
        return {
            'schema_version': CATALOG_SCHEMA_VERSION,
            'dataset': dataset,
            'game': 'mortal_shell_2',
            'steam_build_id': str(release.get('steam_build_id') or ''),
            'release_id': str(release.get('release_id') or ''),
            'source_manifest_sha256': str(release.get('manifest_sha256') or ''),
            # Expose both normalized records and weapon-local fallbacks so a
            # partial/stale client cache cannot turn valid IDs into an empty
            # compatible-Tarstone list.
            'weapons': weapons,
            'weapon_tarstones': sorted(
                weapon_tarstones.values(),
                key=lambda stone: (
                    str(stone.get('name') or '').casefold(),
                    str(stone.get('source_id') or ''),
                ),
            ),
            'shells': shell_reference_rows(release),
            'tarstones': tarstone_reference_rows(release),
            'items': items,
            'permanent_pickups': permanent_pickup_reference(),
            'character_progression': character_progression_reference(),
            'bosses': mortal_shell_2_boss_registry(),
            'coverage': {
                'items': (
                    'withheld: item localization IDs are unresolved'
                    if not items else 'verified'
                ),
                'scope': 'Only source-identified and adapter-validated records are published.',
            },
        }
    return None


def _err_maps_payload():
    from .err_23101 import atlas
    try:
        return atlas()
    except (OSError, RuntimeError, ValueError):
        return None


_ERR_MAP_ENTITIES_ROOT = _APP_ROOT.parent / 'app/runtime_data/err_map_site/releases/err-2.3.10.1-entities-v1'
_ERR_MAP_ENTITIES_RECEIPT_SHA256 = '32bc0dbce1195db06c5c848b67fc5a0d1fb0ad2080687440ba60fb35ce9ec995'


@lru_cache(maxsize=1)
def _err_map_entities_receipt():
    raw = (_ERR_MAP_ENTITIES_ROOT / 'receipt.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != _ERR_MAP_ENTITIES_RECEIPT_SHA256:
        raise RuntimeError('ERR map entity receipt checksum mismatch')
    return json.loads(raw)


def _dataset_artifact(dataset):
    nrftw_artifact = nrftw_active_artifact(dataset)
    if nrftw_artifact is not None:
        metadata, content = nrftw_artifact
        try:
            payload = json.loads(content.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        digest = metadata.get('sha256', '')
        if hashlib.sha256(content).hexdigest() != digest:
            return None
        return payload, content, digest
    payload = _dataset_payload(dataset)
    if payload is None:
        return None
    content = _canonical_json(payload)
    digest = hashlib.sha256(content).hexdigest()
    return payload, content, digest


def _etag_matches(request, digest):
    requested = request.headers.get('If-None-Match', '')
    return any(
        value.strip().removeprefix('W/').strip('"') == digest
        for value in requested.split(',')
        if value.strip()
    )


def _set_public_headers(response, digest, cache_control):
    response['ETag'] = f'"{digest}"'
    response['Cache-Control'] = cache_control
    response['Access-Control-Allow-Origin'] = '*'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def _public_error(payload, status):
    response = JsonResponse(payload, status=status)
    response['Cache-Control'] = 'no-store'
    response['Access-Control-Allow-Origin'] = '*'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def _developer_asset_response(request, path, content_type, filename):
    """Serve a curated developer handoff file with conditional caching."""
    try:
        content = path.read_bytes()
    except OSError:
        return _public_error({'error': 'Developer asset unavailable'}, status=404)
    digest = hashlib.sha256(content).hexdigest()
    if _etag_matches(request, digest):
        return _set_public_headers(
            HttpResponse(status=304), digest,
            'public, max-age=300, must-revalidate',
        )
    response = HttpResponse(content, content_type=content_type)
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return _set_public_headers(
        response, digest, 'public, max-age=300, must-revalidate'
    )


@ratelimit(key='ip', rate='30/m', block=True)
@require_GET
def api_sl_data_handoff(request):
    """Return the human/developer integration guide as plain Markdown."""
    return _developer_asset_response(
        request,
        _CLIENT_HANDOFF_PATH,
        'text/markdown; charset=utf-8',
        'eldentracker_data_sync_handoff.md',
    )


@ratelimit(key='ip', rate='30/m', block=True)
@require_GET
def api_sl_data_reference_client(request):
    """Return reference source for developers; the app never auto-executes it."""
    return _developer_asset_response(
        request,
        _REFERENCE_CLIENT_PATH,
        'text/x-python; charset=utf-8',
        'eldentracker_catalog_sync.py',
    )


@ratelimit(key='ip', rate='60/m', block=True)
@require_GET
def api_sl_data_manifest(request):
    """Return current public dataset revisions and immutable download URLs."""
    from .er_err_regulation_release import VERSIONS
    expected = VERSIONS['err']
    err_datasets = {'err_calculations', 'err_maps', 'boss_combat', 'aow_regulation'}

    datasets = {}
    for dataset in (
        'vanilla_calculations',
        'err_calculations',
        'aow_regulation',
        'bosses_err',
        'bosses_vanilla',
        'boss_combat',
        'ms2_reference',
        'err_maps',
        *NRFTW_DATASET_FILES,
    ):
        artifact = _dataset_artifact(dataset)
        if dataset in err_datasets:
            payload = artifact[0] if artifact is not None else {}
            err_payload = payload.get('games', {}).get('err', {}) if dataset in {
                'boss_combat', 'aow_regulation',
            } else payload
            if err_payload.get('regulation_version') != expected:
                return _public_error({'error': 'err_release_incomplete'}, status=503)
        if artifact is None:
            continue
        payload, content, digest = artifact
        path = f'/api/soulslike/data/{dataset}/{digest}/'
        datasets[dataset] = {
            'schema_version': payload['schema_version'],
            'revision': digest,
            'sha256': digest,
            'bytes': len(content),
            'url': request.build_absolute_uri(path),
        }
        if payload.get('regulation_version'):
            datasets[dataset]['regulation_version'] = payload['regulation_version']
        if payload.get('regulation_sha256'):
            datasets[dataset]['regulation_sha256'] = payload[
                'regulation_sha256'
            ]
        if payload.get('source_archive_sha256'):
            datasets[dataset]['source_archive_sha256'] = payload[
                'source_archive_sha256'
            ]

    entities = _err_map_entities_receipt()['dataset']
    if entities['regulation_version'] != expected:
        return _public_error({'error': 'err_release_incomplete'}, status=503)
    revision = entities['sha256']
    datasets['err_map_entities'] = {
        'schema_version': entities['schema_version'], 'revision': revision,
        'sha256': revision, 'bytes': entities['bytes'],
        'regulation_version': entities['regulation_version'],
        'url': request.build_absolute_uri(f'/api/soulslike/data/err_map_entities/{revision}/'),
    }

    manifest = {
        'api_version': CATALOG_API_VERSION,
        'schema_version': CATALOG_SCHEMA_VERSION,
        'calculation_contract_version': CALCULATION_CONTRACT_VERSION,
        'account_required': False,
        'poll_after_seconds': CATALOG_POLL_SECONDS,
        'developer_handoff': {
            'documentation_url': request.build_absolute_uri(
                '/api/soulslike/data/handoff/'
            ),
            'reference_client_url': request.build_absolute_uri(
                '/api/soulslike/data/reference-client/'
            ),
            'note': (
                'Developer reference only. Applications must download JSON '
                'datasets and must never auto-execute downloaded code.'
            ),
        },
        'datasets': datasets,
        # These existing public resources are database-backed rather than
        # content-addressed. Clients may refresh only the resources they use,
        # compare their canonical JSON hash locally, and retain the old cache
        # on any network/validation failure.
        'live_resource_poll_seconds': CATALOG_POLL_SECONDS,
        'live_resources': {
            'classes_vanilla': request.build_absolute_uri(
                '/api/soulslike/classes/?game=elden_ring'
            ),
            'weapons_vanilla': request.build_absolute_uri(
                '/api/soulslike/weapons/?game=elden_ring&limit=1000'
            ),
            'armor_vanilla': request.build_absolute_uri(
                '/api/soulslike/armor/?game=elden_ring&limit=1000'
            ),
            'talismans_vanilla': request.build_absolute_uri(
                '/api/soulslike/talismans/?game=elden_ring&limit=1000'
            ),
            'spells_vanilla': request.build_absolute_uri(
                '/api/soulslike/spells/?game=elden_ring&limit=1000'
            ),
            'spirit_ashes_vanilla': request.build_absolute_uri(
                '/api/soulslike/spirit-ashes/?game=elden_ring'
            ),
            'crystal_tears_vanilla': request.build_absolute_uri(
                '/api/soulslike/crystal-tears/?game=elden_ring'
            ),
            'classes_err': request.build_absolute_uri(
                '/api/soulslike/classes/?game=err'
            ),
            'weapons_err': request.build_absolute_uri(
                '/api/soulslike/weapons/?game=err&limit=1000'
            ),
            'armor_err': request.build_absolute_uri(
                '/api/soulslike/armor/?game=err&limit=1000'
            ),
            'talismans_err': request.build_absolute_uri(
                '/api/soulslike/talismans/?game=err&limit=1000'
            ),
            'spells_err': request.build_absolute_uri(
                '/api/soulslike/spells/?game=err&limit=1000'
            ),
            'spirit_ashes_err': request.build_absolute_uri(
                '/api/soulslike/spirit-ashes/?game=err'
            ),
            'crystal_tears_err': request.build_absolute_uri(
                '/api/soulslike/crystal-tears/?game=err'
            ),
            'affinities_err': request.build_absolute_uri(
                '/api/soulslike/err/affinities/'
            ),
            'fortunes_err': request.build_absolute_uri(
                '/api/soulslike/err/fortunes/'
            ),
            'curios_err': request.build_absolute_uri(
                '/api/soulslike/err/curios/'
            ),
            'runeforging_err': request.build_absolute_uri(
                '/api/soulslike/err/runeforging/'
            ),
            'dd2_search': request.build_absolute_uri(
                '/api/soulslike/wiki/dragons_dogma_2/search/'
            ),
            'dd2_builder_catalog': request.build_absolute_uri(
                '/api/soulslike/dragons-dogma-2/builder/catalog/'
            ),
            'dd2_release': {
                'game_id': 'dragons_dogma_2',
                'steam_build_id': 25290080,
                'release_id': 'dd2-25290080-site-v7-master-join-corrected',
                'manifest_sha256': '207029fdf52fe34f9478708660826cdc3311e098059a22e959437219e6f0c984',
            },
            'aow_skills_err': request.build_absolute_uri(
                '/api/soulslike/err/aow-skills/'
            ),
            'enkindling_err': request.build_absolute_uri(
                '/api/soulslike/err/enkindling/'
            ),
        },
    }
    content = _canonical_json(manifest)
    digest = hashlib.sha256(content).hexdigest()
    if _etag_matches(request, digest):
        return _set_public_headers(
            HttpResponse(status=304), digest, 'public, max-age=300, must-revalidate'
        )
    response = HttpResponse(content, content_type='application/json; charset=utf-8')
    return _set_public_headers(
        response, digest, 'public, max-age=300, must-revalidate'
    )


@ratelimit(key='ip', rate='20/m', block=True)
@require_GET
def api_sl_data_download(request, dataset, revision):
    """Serve a content-addressed dataset; stale/unknown revisions return 404."""
    if dataset == 'err_map_entities':
        receipt = _err_map_entities_receipt()['dataset']
        if revision != receipt['sha256']:
            return _public_error({'error': 'Dataset revision is no longer current'}, status=404)
        if _etag_matches(request, revision):
            return _set_public_headers(HttpResponse(status=304), revision,
                                       'public, max-age=31536000, immutable')
        content = (_ERR_MAP_ENTITIES_ROOT / 'entities.json.gz').read_bytes()
        if (len(content) != receipt['gzip_bytes']
                or hashlib.sha256(content).hexdigest() != receipt['gzip_sha256']):
            return _public_error({'error': 'Dataset verification failed'}, status=503)
        payload = gzip.decompress(content)
        if len(payload) != receipt['bytes'] or hashlib.sha256(payload).hexdigest() != revision:
            return _public_error({'error': 'Dataset verification failed'}, status=503)
        response = HttpResponse(payload, content_type='application/json; charset=utf-8')
        return _set_public_headers(response, revision, 'public, max-age=31536000, immutable')
    artifact = _dataset_artifact(dataset)
    if artifact is None:
        return _public_error({'error': 'Unknown dataset'}, status=404)
    _, content, digest = artifact
    if revision != digest:
        return _public_error({
            'error': 'Dataset revision is no longer current',
            'manifest_url': request.build_absolute_uri(
                '/api/soulslike/data/manifest/'
            ),
        }, status=404)
    if _etag_matches(request, digest):
        return _set_public_headers(
            HttpResponse(status=304), digest,
            'public, max-age=31536000, immutable'
        )
    response = HttpResponse(content, content_type='application/json; charset=utf-8')
    return _set_public_headers(
        response, digest, 'public, max-age=31536000, immutable'
    )


@ratelimit(key='ip', rate='1200/m', block=True)
@require_GET
def api_nrftw_item_media(request, revision, item_id):
    """Serve one image from the current validated NRFTW media release."""
    release = nrftw_active_release()
    media_artifact = nrftw_active_artifact('nrftw_media')
    if not release or not media_artifact:
        return _public_error({'error': 'NRFTW media unavailable'}, status=404)
    if revision != media_artifact[0].get('revision'):
        return _public_error({'error': 'NRFTW media revision is not current'}, status=404)
    record = nrftw_media_index().get(item_id)
    path = nrftw_media_path(item_id)
    if not record or not path:
        return _public_error({'error': 'NRFTW item image not found'}, status=404)
    try:
        content = path.read_bytes()
    except OSError:
        return _public_error({'error': 'NRFTW item image not found'}, status=404)
    digest = hashlib.sha256(content).hexdigest()
    if digest != record.get('sha256') or len(content) != record.get('bytes'):
        return _public_error({'error': 'NRFTW item image failed validation'}, status=404)
    if _etag_matches(request, digest):
        return _set_public_headers(
            HttpResponse(status=304), digest,
            'public, max-age=31536000, immutable',
        )
    return _set_public_headers(
        HttpResponse(content, content_type='image/png'), digest,
        'public, max-age=31536000, immutable',
    )


def _verified_nrftw_png(request, revision, dataset, record, path):
    artifact = nrftw_active_artifact(dataset)
    if not artifact or revision != artifact[0].get('revision'):
        return _public_error({'error': 'NRFTW media revision is not current'}, status=404)
    if not record or not path:
        return _public_error({'error': 'NRFTW image not found'}, status=404)
    try:
        content = path.read_bytes()
    except OSError:
        return _public_error({'error': 'NRFTW image not found'}, status=404)
    digest = hashlib.sha256(content).hexdigest()
    if digest != record.get('sha256') or len(content) != record.get('bytes'):
        return _public_error({'error': 'NRFTW image failed validation'}, status=404)
    if _etag_matches(request, digest):
        return _set_public_headers(
            HttpResponse(status=304), digest,
            'public, max-age=31536000, immutable',
        )
    return _set_public_headers(
        HttpResponse(content, content_type='image/png'), digest,
        'public, max-age=31536000, immutable',
    )


@ratelimit(key='ip', rate='120/m', block=True)
@require_GET
def api_nrftw_entity_media(request, revision, asset_slug):
    asset_key = {
        'boss-map-icon': 'boss_map_icon',
        'caretaker-portrait': 'caretaker_portrait',
    }.get(asset_slug)
    record = nrftw_entity_media_assets().get(asset_key) if asset_key else None
    path = nrftw_entity_media_path(asset_key) if asset_key else None
    return _verified_nrftw_png(
        request, revision, 'nrftw_entity_media', record, path,
    )


@ratelimit(key='ip', rate='120/m', block=True)
@require_GET
def api_nrftw_world_media(request, revision, category, record_id):
    record = nrftw_world_media_index().get((category, record_id))
    path = nrftw_world_media_path(category, record_id)
    return _verified_nrftw_png(
        request, revision, 'nrftw_world_media', record, path,
    )
