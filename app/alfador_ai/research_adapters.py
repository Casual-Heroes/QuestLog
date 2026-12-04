"""Credential-independent fixed native adapters. No impersonated API principals."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select, text
from .protocol import Denied
from .research_policy import FFXIV_QUEST_OPERATIONS, allows_ffxiv_quest
from . import research_sessions_schema as s

ROOT = Path('/srv/ch-webserver').resolve()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        default=str, allow_nan=False).encode()).hexdigest()


def output(value):
    """Keep game evidence, strip credential/owner fields and capability URLs."""
    from urllib.parse import urlsplit, parse_qsl
    if isinstance(value, dict):
        return {str(k): output(v) for k, v in value.items() if str(k).lower() not in {
            'user_id', 'owner_id', 'owner_user_id', 'authorization', 'share_url', 'overlay_url'}
            and not any(part in str(k).lower() for part in ('token', 'password', 'secret', 'api_key', 'save_path', 'filesystem'))}
    if isinstance(value, list):
        return [output(v) for v in value]
    if isinstance(value, str) and value.startswith(('http://', 'https://', '//')):
        uri = urlsplit(value)
        if uri.hostname != 'questlog.casual-heroes.com' or uri.username or uri.password or uri.scheme != 'https':
            return None
        if any(any(word in k.lower() for word in ('token', 'auth', 'key', 'signature'))
                for k, _ in parse_qsl(uri.query)):
            return None
    return value


def user(db, owner, game):
    from app.corvus_gateway.game_services import authorize_game
    row = db.execute(text('SELECT id,is_vip,is_mod,is_admin,is_banned,is_disabled FROM web_users '
        'WHERE id=:id AND is_banned=0 AND is_disabled=0'), {'id': owner}).mappings().first()
    if not row:
        raise Denied('invalid_token', 401)
    result = SimpleNamespace(**dict(row))
    if game == 'elden_ring_convergence':
        from app.elden_ring_convergence import research
        research.authorize(result, research.catalog.path_for('overview'))
    else:
        authorize_game(game, result)
    return result


def release(db, game, *, lookup=False):
    """Operator-provisioned immutable release/adapter evidence, never model paths.

    Pins must be independently validated against the native loader before pilot
    registration. An empty/unprovisioned registry intentionally serves no game.
    Every declared small manifest/source file is rehashed, without network I/O.
    """
    row = db.execute(select(s.releases.c.document_json).where(s.releases.c.game == game)).scalar_one_or_none()
    if row is None:
        raise Denied('release_not_approved', 503)
    document = json.loads(row)
    if set(document) != {'game', 'version', 'data_digest', 'calculator_digest', 'files'} or document['game'] != game:
        raise Denied('release_not_approved', 503)
    import re
    if (not isinstance(document['version'], str) or not 1 <= len(document['version']) <= 80
            or any(not isinstance(document[k], str) or not re.fullmatch('[a-f0-9]{64}', document[k])
                for k in ('data_digest', 'calculator_digest'))
            or not isinstance(document['files'], list) or not 1 <= len(document['files']) <= 32):
        raise Denied('release_not_approved', 503)
    total = 0
    manifests = []
    for entry in document['files']:
        if not isinstance(entry, dict) or set(entry) != {'path', 'sha256'} or not isinstance(entry['path'], str):
            raise Denied('release_not_approved', 503)
        path = ROOT / entry['path']
        # Only operator-registered application manifests/source, no credentials,
        # arbitrary filesystem tool, remote URL, symlink or user-selected path.
        if (not entry['path'].startswith('app/') or '..' in Path(entry['path']).parts
                or path.suffix not in ('.json', '.py') or not path.resolve().is_relative_to(ROOT/'app')
                or any(parent.is_symlink() for parent in (path, *path.parents))):
            raise Denied('release_not_approved', 503)
        size = path.stat().st_size; total += size
        if size > 16*1024*1024 or total > 32*1024*1024:
            raise Denied('release_evidence_too_large', 503)
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            raise Denied('release_changed', 409)
        kind = ('full' if path.name.startswith('research-native-dependencies-') else
                'lookup' if path.name.startswith('research-native-lookup-') else None)
        if kind is not None:
            dependency_manifest = json.loads(path.read_bytes())
            if dependency_manifest.get('game') != game or dependency_manifest.get('version') != document['version']:
                raise Denied('release_changed', 409)
            manifests.append((kind, dependency_manifest))
    if manifests:
        from .research_pins import scoped_manifest, verify
        verify(scoped_manifest(game, manifests, lookup))
    elif lookup or game == 'elden_ring_convergence':
        raise Denied('native_dependency_inventory_required' if game == 'elden_ring_convergence'
                     else 'lookup_dependency_inventory_required', 503)
    return {key: document[key] for key in ('game', 'version', 'data_digest', 'calculator_digest')} | {
        'binding_digest': digest(document)}


def owned(db, owner, game, kind, source_id):
    from app.corvus_gateway.owned_games import page
    # Owner/kind/game constrain the backing query itself; identity is not authority.
    try:
        record = page(db, owner, game, kind, identity=source_id, limit=1)['results'][0]
    except Exception as exc:
        from app.corvus_gateway.build_analysis import BuildAnalysisError
        if isinstance(exc, BuildAnalysisError) and exc.status == 404:
            raise Denied('not_found', 404) from None
        raise
    evidence = {'data': record['data']}
    if kind == 'journeys':
        from sqlalchemy import inspect
        from app.corvus_gateway.owned_games import PROGRESS, progress, _clean
        inspector = inspect(db.connection())
        for section, (table, _) in PROGRESS.items():
            if not inspector.has_table(table):
                evidence[section] = 'unavailable'; continue
            columns = {c['name'] for c in inspector.get_columns(table)}
            order = 'c.id' if 'id' in columns else 'c.boss_key'
            rows = db.execute(text(f'SELECT c.* FROM {table} c JOIN sl_collection_sessions j ON j.id=c.session_id '
                f'WHERE j.id=:source AND j.user_id=:owner ORDER BY {order} LIMIT 10001'),
                {'source': source_id, 'owner': owner}).mappings().all()
            if len(rows) > 10000:
                raise Denied('selected_evidence_capacity_exceeded', 413)
            evidence[section] = [_clean(dict(row)) for row in rows]
        objective = progress(db, owner, game, source_id, 'objectives', limit=50)
        if objective['next_offset'] is not None:
            raise Denied('selected_evidence_capacity_exceeded', 413)
        evidence['objectives'] = objective['data']
    if len(json.dumps(evidence, default=str).encode()) > 4*1024*1024:
        raise Denied('selected_evidence_capacity_exceeded', 413)
    # Native R2 adds attachments after calculating its parent hash. Rehash the
    # final projection here; Journey hashes also cover progress/objectives.
    record['read_revision'] = digest(evidence)
    return record


def matrix(game):
    from app.corvus_gateway.game_services import CALCULATIONS
    from app.corvus_gateway.owned_games import SOURCES
    from .random_builds import GAMES
    if game == 'ffxiv':
        return {'public': list(FFXIV_QUEST_OPERATIONS), 'calculations': [], 'selected': [],
                'intelligence': {'supported': False, 'reason': 'public_quest_catalog_only'},
                'prohibited': ['private-list', 'trends', 'save', 'delete', 'publish', 'arbitrary-url', 'arbitrary-tool']}
    addition = ['random-build'] if game in GAMES else []
    if game == 'elden_ring_convergence':
        from app.elden_ring_convergence.research import CALCULATIONS, OPERATIONS
        return {'public': [op for op in OPERATIONS if op != 'calculate'],
                'calculations': [*CALCULATIONS, *addition], 'selected': [],
                'intelligence': {'supported': False, 'reason': 'no_native_convergence_tracker_binding'},
                'prohibited': ['private-list', 'trends', 'save', 'delete', 'publish', 'arbitrary-url', 'arbitrary-tool']}
    if game not in CALCULATIONS:
        raise Denied('unsupported_game', 404)
    private = ['selected-record'] if any(game in sources for sources in SOURCES.values()) else []
    if game in SOURCES['journeys']:
        private.append('selected-progress')
    if game in SOURCES['builds'] and CALCULATIONS[game]:
        private.append('selected-calculate')
        if 'compare' in CALCULATIONS[game]:
            private.append('selected-compare')
    public = ['search', 'record', 'record-data', 'contract']
    return {'public': public,
        'calculations': [*CALCULATIONS[game], *addition],
        'selected': private,
        'intelligence': {'supported': False,
            'reason': 'native_intelligence_reads_unselected_build_history_requires_narrow_adapter'},
        'prohibited': ['private-list', 'trends', 'save', 'delete', 'publish', 'arbitrary-url', 'arbitrary-tool']}


def execute(db, owner, row, operation, arguments):
    from app.corvus_gateway import game_services as native
    game = row['game']
    if game == 'ffxiv' and row['mode'] == 'public' and not allows_ffxiv_quest(operation, arguments):
        raise Denied('unsupported_operation', 403)
    principal = user(db, owner, game)
    if operation in {'contract', 'calculate'} and arguments.get('calculation') == 'random-build':
        from .random_builds import GAMES, contract, roll
        if row.get('mode') != 'public' or game not in GAMES:
            raise Denied('unsupported_calculation', 403)
        keys = {'calculation'} if operation == 'contract' else {'calculation', 'payload'}
        native.exact(arguments, keys, keys)
        return contract(game) if operation == 'contract' else roll(game, principal, owner, arguments['payload'])
    if game == 'elden_ring_convergence':
        from app.elden_ring_convergence.research import execute as convergence_execute
        return convergence_execute(principal, operation, arguments)
    operations = matrix(game)
    supported = operations['public'] + operations['selected']
    if operations['calculations']:
        supported.append('calculate')
    # Preserve the internal owner-bound resolver without advertising it.
    if game == "ffxiv":
        if row["mode"] == "public" and allows_ffxiv_quest(operation, arguments):
            supported.append(operation)
        if row["mode"] == "selected":
            supported.append("selected-record")
    if operation not in supported:
        raise Denied('unsupported_operation', 403)
    native.bounded(arguments)
    if game == 'ffxiv' and operation.startswith('ffxiv-'):
        from .ffxiv_research import execute as ffxiv_execute
        return ffxiv_execute(db, owner, row, operation, arguments)
    if operation == 'search':
        native.exact(arguments, {'query', 'category', 'limit', 'offset'}, {'query'})
        query = arguments['query']
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 100:
            raise Denied('invalid_query')
        results = native.records(game, query=query, category=arguments.get('category', ''),
            limit=native.integer(arguments.get('limit', 25), 1, 25),
            offset=native.integer(arguments.get('offset', 0), 0, 1000000))
        if game == 'err':
            # Search establishes identity; record and record-data supply the evidence.
            results['results'] = [
                {key: record[key] for key in ('record_id', 'game', 'category', 'name', 'canonical_url')}
                for record in results['results']
            ]
        return results
    if operation in ('record', 'record-data'):
        native.exact(arguments, {'record_id'} | ({'field', 'limit', 'offset'} if operation == 'record-data' else set()), {'record_id'})
        if not isinstance(arguments['record_id'], str) or len(arguments['record_id']) > 191:
            raise Denied('invalid_request')
        if operation == 'record':
            return native.records(game, record_id=arguments['record_id'])
        return native.record_data(game, arguments['record_id'], field=arguments.get('field', ''),
            limit=native.integer(arguments.get('limit', 25), 1, 25), offset=native.integer(arguments.get('offset', 0), 0, 1000000))
    if operation == 'contract':
        from app.corvus_gateway.game_contracts import contract
        native.exact(arguments, {'calculation'}, {'calculation'})
        return contract(game, arguments['calculation'])
    if operation == 'calculate':
        native.exact(arguments, {'calculation', 'payload'}, {'calculation', 'payload'})
        options = arguments['payload'].get('options', {}) if isinstance(arguments['payload'], dict) else {}
        if isinstance(options, dict) and 'limit' in options:
            native.integer(options['limit'], 1, 25)
        return native.calculate(game, arguments['calculation'], arguments['payload'], owner)
    resources = json.loads(row['resources_json'])
    def selected(handle, kind=None):
        found = next((r for r in resources if r['handle'] == handle and (kind is None or r['kind'] == kind)), None)
        if found is None:
            raise Denied('not_found', 404)
        record = owned(db, owner, game, found['kind'], found['source_id'])
        if record['read_revision'] != found['read_revision']:
            raise Denied('selected_revision_changed', 409)
        return found, record
    if operation == 'selected-record':
        native.exact(arguments, {'handle', 'field', 'limit', 'offset'}, {'handle'})
        found, record = selected(arguments['handle'])
        return {'schema': 'questlog.ai-selected-record.v1', 'handle': found['handle'],
            'kind': found['kind'], 'read_revision': found['read_revision'],
            **native.slice_data(record['data'], field=arguments.get('field', ''),
                limit=native.integer(arguments.get('limit', 25), 1, 25), offset=native.integer(arguments.get('offset', 0), 0, 1000000))}
    if operation == 'selected-progress':
        from app.corvus_gateway.owned_games import progress
        native.exact(arguments, {'handle', 'section', 'field', 'limit', 'offset'}, {'handle', 'section'})
        found, _ = selected(arguments['handle'], 'journeys')
        return progress(db, owner, game, found['source_id'], arguments['section'],
            field=arguments.get('field', ''), limit=native.integer(arguments.get('limit', 25), 1, 25),
            offset=native.integer(arguments.get('offset', 0), 0, 1000000))
    if operation == 'selected-calculate':
        from app.corvus_gateway.owned_games import calculation_snapshot
        native.exact(arguments, {'handle', 'calculation', 'options', 'projection'}, {'handle', 'calculation'})
        found, _ = selected(arguments['handle'], 'builds')
        snapshot, _ = calculation_snapshot(db, owner, game, found['source_id'])
        return native.calculate(game, arguments['calculation'], {'snapshot': snapshot,
            **{k: arguments[k] for k in ('options', 'projection') if k in arguments}}, owner)
    if operation == 'selected-compare':
        from app.corvus_gateway.owned_games import calculation_snapshot
        native.exact(arguments, {'handles', 'calculation', 'options', 'projection'}, {'handles', 'calculation'})
        handles = arguments['handles']
        if (not isinstance(handles, list) or not 2 <= len(handles) <= 4
                or any(not isinstance(h, str) for h in handles) or len(set(handles)) != len(handles)
                or arguments['calculation'] not in ('compare', 'boss-compare', 'audit-compare')):
            raise Denied('invalid_comparison')
        snapshots = []
        for handle in handles:
            found, _ = selected(handle, 'builds')
            snapshot, _ = calculation_snapshot(db, owner, game, found['source_id'])
            snapshots.append(snapshot)
        return native.calculate(game, arguments['calculation'], {'snapshots': snapshots,
            **{k: arguments[k] for k in ('options', 'projection') if k in arguments}}, owner)
    raise Denied('unsupported_operation', 403)
