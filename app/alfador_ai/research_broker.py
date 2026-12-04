"""Owner-approved bounded analysis sessions, never data mutation authority."""
import json
import re
import time
from functools import lru_cache
from uuid import UUID

from sqlalchemy import inspect, insert, select, update, UniqueConstraint
from sqlalchemy.exc import IntegrityError

from . import research_sessions_schema as s, research_adapters as adapters, research_policy, service
from . import schema as auth
from .research_compute import compute
from .protocol import CONSENT_V3, RESEARCH_SCOPE, Denied, opaque, digest as mac
from app.alfador_tracker.database import session

ROOT = '/api/v1/alfador-ai/research/'
CONVERGENCE = 'elden_ring_convergence'
OPERATIONS = ('search', 'record', 'record-data', 'contract', 'calculate', 'selected-record',
    'selected-progress', 'selected-calculate', 'selected-compare',
    'ffxiv-character-search', 'ffxiv-character', 'ffxiv-game-search', 'ffxiv-game-record', 
    'ffxiv-quest-search', 'ffxiv-quest-record',
    'ffxiv-market', 'ffxiv-housing', 'ffxiv-hunts', 'ffxiv-guides',
    'ffxiv-gathering', 'ffxiv-ocean-fishing', 'ffxiv-resets', 'ffxiv-lfg',
    'ffxiv-selected-record')
PRIVATE = frozenset(('selected-record', 'selected-progress', 'selected-calculate',
                     'selected-compare', 'ffxiv-selected-record'))
IDLE = 900
ABSOLUTE = 1800
MAX_CALLS = 50
MAX_BYTES = 8*1024*1024
MAX_RESULT = 512*1024
WORK_SECONDS = 20


def exact(value, fields, required=None):
    if not isinstance(value, dict) or set(value)-set(fields) or set(fields if required is None else required)-set(value):
        raise Denied('invalid_request')


def identity(value):
    if not isinstance(value, str) or not re.fullmatch('[A-Za-z0-9_-]{43}', value):
        raise Denied('not_found', 404)


def key(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError()
    except (ValueError, AttributeError):
        raise Denied('invalid_idempotency_key') from None


def ready(db):
    inspector = inspect(db.connection())
    for table in s.metadata.tables.values():
        if not inspector.has_table(table.name) or {c['name'] for c in inspector.get_columns(table.name)} != set(table.c.keys()):
            return False
        if inspector.get_pk_constraint(table.name).get('constrained_columns') != list(table.primary_key.columns.keys()):
            return False
        required = {tuple(c.columns.keys()) for c in table.constraints if isinstance(c, UniqueConstraint)}
        if not required <= {tuple(c['column_names']) for c in inspector.get_unique_constraints(table.name)}:
            return False
        if db.bind.dialect.name in ('mysql', 'mariadb'):
            options = inspector.get_table_options(table.name)
            if str(options.get('mysql_engine', options.get('mariadb_engine', ''))).lower() != 'innodb':
                return False
    return True


def game_allowed(db, game, mode):
    if game in research_policy.PILOT_GAMES:
        return True
    if game == 'ffxiv':
        if mode != 'public':
            return False
        document = db.execute(select(s.releases.c.document_json).where(s.releases.c.game == game)).scalar_one_or_none()
        try:
            return isinstance(document, str) and json.loads(document).get('version') == research_policy.FFXIV_QUEST_RELEASE
        except (AttributeError, ValueError):
            return False
    # Convergence admission requires an explicit operator-installed registered
    # release. It can only use public data and the non-saving calculators.
    return (game == CONVERGENCE and mode == 'public'
            and db.execute(select(s.releases.c.game).where(s.releases.c.game == game)).scalar_one_or_none()
            == game)


def descriptor(db):
    from app.corvus_gateway.game_services import CALCULATIONS
    enabled_games = set(research_policy.PILOT_GAMES) if research_policy.enabled(db) else set()
    if enabled_games and ready(db) and game_allowed(db, CONVERGENCE, 'public'):
        enabled_games.add(CONVERGENCE)
    if enabled_games and ready(db) and ffxiv_public_available(db):
        enabled_games.add('ffxiv')
    return {'schema': 'questlog.alfador-ai.research-manifest.v1', 'version': '1.0.0',
        'implemented': True, 'schema_installed': ready(db), 'enabled': research_policy.enabled(db) and ready(db),
        'authentication': 'dedicated_mtls_and_independent_v3_ai_grant',
        'required_scope': RESEARCH_SCOPE, 'transport_installed_by_this_candidate': False,
        'session_request_url': ROOT+'session-request/', 'session_status_url': ROOT+'session-status/',
        'execute_url': ROOT+'execute/', 'end_url': ROOT+'end/', 'openapi_url': ROOT+'openapi/',
        'operations': [op for op in OPERATIONS if not op.startswith('ffxiv-')
                       or ('ffxiv' in enabled_games and op in research_policy.FFXIV_QUEST_OPERATIONS)],
        'games': {g: adapters.matrix(g) for g in (*CALCULATIONS, CONVERGENCE)},
        'limits': {'idle_seconds': IDLE, 'absolute_seconds': ABSOLUTE, 'tool_calls': MAX_CALLS,
            'candidates_per_search': 25, 'response_bytes': MAX_RESULT, 'session_response_bytes': MAX_BYTES,
            'concurrent_calls_per_session': 1, 'system_worker_slots': 4, 'work_seconds': WORK_SECONDS,
            'maximum_input_bytes': 131072, 'maximum_selected_resources': 4},
        'audit_retention_days': 180, 'writes': False, 'private_enumeration': False,
        'private_selection_contract_agreed': research_policy.PRIVATE_SELECTION_AGREED,
        'enabled_games': sorted(enabled_games),
        'ffxiv_research_enabled': 'ffxiv' in enabled_games,
        'reserved_control_listener': True,
        'private_context_requires_browser_review': True, 'live_owner_acceptance': False}


def authorize(db, envelope, now):
    if not ready(db):
        raise Denied('research_not_installed', 503)
    return research_policy.authorize(db, envelope, now)


def ffxiv_public_available(db):
    from questlog_public_research import admission

    try:
        if not admission.configuration()['enabled'] or not admission.schema.ready(db) or not game_allowed(db, 'ffxiv', 'public'):
            return False
        adapters.release(db, 'ffxiv')
    except (Denied, OSError, ValueError):
        return False
    return True


def row_for(db, owner, receipt, session_id):
    identity(session_id)
    row = db.execute(select(s.sessions).where(s.sessions.c.id == session_id,
        s.sessions.c.owner_id == owner, s.sessions.c.grant_id == receipt['grant_id'],
        s.sessions.c.device_id == receipt['device_id'], s.sessions.c.subject_id == receipt['subject_id'])
        .with_for_update()).mappings().first()
    if not row:
        raise Denied('not_found', 404)
    return dict(row)


def alive(row, now):
    return (row['status'] in ('pending', 'active') and now < row['absolute_expires_at']
        and now-row['last_activity_at'] < (300 if row['status'] == 'pending' else IDLE))


def check_context(db, row, operation=None, arguments=None):
    if not game_allowed(db, row['game'], row['mode']):
        raise Denied('game_not_enabled_for_research_pilot', 403)
    if row['game'] == 'ffxiv':
        from questlog_public_research import admission

        config = admission.configuration()
        if not config['enabled'] or row['owner_id'] not in config['owner_ids']:
            raise Denied('public_start_not_enabled', 403)
        if operation is not None and not research_policy.allows_ffxiv_quest(operation, arguments):
            raise Denied('unsupported_operation', 403)
    if row['mode'] == 'selected' and not research_policy.PRIVATE_SELECTION_AGREED:
        raise Denied('private_selection_contract_not_agreed', 403)
    adapters.user(db, row['owner_id'], row['game'])
    from .research_pins import public_lookup
    if adapters.release(db, row['game'], lookup=public_lookup(row['game'], row['mode'], operation)) != json.loads(row['release_json']):
        raise Denied('release_changed', 409)
    for resource in json.loads(row['resources_json']):
        current = adapters.owned(db, row['owner_id'], row['game'], resource['kind'], resource['source_id'])
        if current['read_revision'] != resource['read_revision']:
            raise Denied('selected_revision_changed', 409)


def state(row, now):
    return {'schema': 'questlog.ai-research-session.v1', 'session_id': row['id'],
        'grant_id': row['grant_id'], 'subject_id': row['subject_id'], 'device_id': row['device_id'],
        'game': row['game'], 'release': json.loads(row['release_json']),
        'status': row['status'] if alive(row, now) or row['status'] in ('ended', 'denied') else 'expired',
        'mode': row['mode'], 'review_url': '/alfador-ai/research/'+row['id']+'/',
        'absolute_expires_at': row['absolute_expires_at'],
        'idle_expires_at': min(row['absolute_expires_at'], row['last_activity_at']+(300 if row['status'] == 'pending' else IDLE)),
        'resources': [{k: r[k] for k in ('handle', 'kind', 'read_revision')} for r in json.loads(row['resources_json'])]
            if row['approved_at'] is not None else [],
        'calls_remaining': max(0, MAX_CALLS-row['call_count']), 'bytes_remaining': max(0, MAX_BYTES-row['response_bytes'])}


def begin(db, authorization, data, now=None):
    now = int(time.time()) if now is None else now
    owner, receipt = authorize(db, authorization, now)
    exact(data, {'game', 'mode', 'request_key'}); key(data['request_key'])
    if not isinstance(data['game'], str) or data['mode'] not in ('public', 'selected'):
        raise Denied('invalid_request')
    if data['game'] == 'ffxiv' or not game_allowed(db, data['game'], data['mode']):
        raise Denied('game_not_enabled_for_research_pilot', 403)
    if data['mode'] == 'selected' and not research_policy.PRIVATE_SELECTION_AGREED:
        raise Denied('private_selection_contract_not_agreed', 403)
    adapters.matrix(data['game']); adapters.user(db, owner, data['game'])
    from .research_pins import public_lookup
    release = adapters.release(db, data['game'], lookup=public_lookup(data['game'], data['mode']))
    fingerprint = adapters.digest(data)
    previous = db.execute(select(s.sessions).where(s.sessions.c.owner_id == owner,
        s.sessions.c.grant_id == receipt['grant_id'], s.sessions.c.request_key == data['request_key'])).mappings().first()
    if previous:
        if previous['request_digest'] != fingerprint:
            raise Denied('idempotency_conflict', 409)
        return state(previous, now)
    # authorize locks the owner before this slot, serializing concurrent admission.
    slot = db.execute(select(s.slots).where(s.slots.c.owner_id == owner).with_for_update()).mappings().first()
    if slot:
        old = db.execute(select(s.sessions).where(s.sessions.c.id == slot['session_id'], s.sessions.c.owner_id == owner)
            .with_for_update()).mappings().first()
        if old and alive(old, now):
            grant = db.execute(select(auth.grants).where(auth.grants.c.id == old['grant_id'],
                auth.grants.c.owner_id == owner)).mappings().first()
            if grant and grant['revoked_at'] is None and now < min(grant['absolute_expires_at'], grant['idle_expires_at']):
                raise Denied('active_session_exists_end_it_first', 409)
    row = dict(id=opaque(), owner_id=owner, grant_id=receipt['grant_id'], device_id=receipt['device_id'],
        subject_id=receipt['subject_id'], game=data['game'], mode=data['mode'],
        release_json=json.dumps(release, sort_keys=True), resources_json='[]', status='pending',
        request_key=data['request_key'], request_digest=fingerprint, created_at=now, approved_at=None,
        last_activity_at=now, absolute_expires_at=now+300, call_count=0, response_bytes=0,
        inflight_key=None, inflight_until=None)
    db.execute(insert(s.sessions).values(**row))
    if slot:
        db.execute(update(s.slots).where(s.slots.c.owner_id == owner).values(session_id=row['id']))
    else:
        db.execute(insert(s.slots).values(owner_id=owner, session_id=row['id']))
    service.audit(db, 'research_session_request', owner=owner, grant=receipt['grant_id'], now=now)
    return state(row, now)


def status(db, authorization, session_id, now=None):
    now = int(time.time()) if now is None else now
    owner, receipt = authorize(db, authorization, now)
    row = row_for(db, owner, receipt, session_id)
    if alive(row, now):
        check_context(db, row)
    # Reading status never extends idle authority.
    return state(row, now)


def end(db, authorization, session_id, now=None):
    now = int(time.time()) if now is None else now
    owner, receipt = authorize(db, authorization, now)
    row = row_for(db, owner, receipt, session_id)
    db.execute(update(s.sessions).where(s.sessions.c.id == row['id']).values(status='ended'))
    service.audit(db, 'research_session_end', owner=owner, grant=receipt['grant_id'], now=now)
    return state({**row, 'status': 'ended'}, now)


def browser_grant(db, owner, row, now):
    service.policy(db, owner); service.account(db, owner)
    grant = db.execute(select(auth.grants).where(auth.grants.c.id == row['grant_id'],
        auth.grants.c.owner_id == owner).with_for_update()).mappings().first()
    if (not research_policy.enabled(db, owner) or not grant or grant['revoked_at'] is not None
            or grant['device_id'] != row['device_id'] or grant['consent_version'] != CONSENT_V3
            or RESEARCH_SCOPE not in grant['scopes'].split()
            or now >= min(grant['absolute_expires_at'], grant['idle_expires_at'])):
        raise Denied('invalid_token', 401)


def review_row(db, owner, session_id, now):
    identity(session_id)
    initial = db.execute(select(s.sessions).where(s.sessions.c.id == session_id, s.sessions.c.owner_id == owner)).mappings().first()
    if not initial:
        raise Denied('not_found', 404)
    browser_grant(db, owner, initial, now)
    row = db.execute(select(s.sessions).where(s.sessions.c.id == session_id, s.sessions.c.owner_id == owner)
        .with_for_update()).mappings().one()
    if row['status'] != 'pending' or not alive(row, now):
        raise Denied('review_expired_or_used', 409)
    check_context(db, row)
    return dict(row)


def choice(row, kind, record):
    body = f"{kind}:{record['id']}:{record['read_revision']}"
    return body+':'+mac('research-choice:'+row['id']+':'+body)


def review(db, owner, session_id, decision=None, selections=(), now=None):
    now = int(time.time()) if now is None else now
    row = review_row(db, owner, session_id, now)
    resources = json.loads(row['resources_json'])
    if decision is not None:
        if decision not in ('approve', 'deny', 'stage') or len(selections) > 4 or len(set(selections)) != len(selections):
            raise Denied('invalid_request')
        if decision in ('approve', 'stage'):
            if row['mode'] == 'public' and selections or row['mode'] == 'selected' and not (selections or resources):
                raise Denied('explicit_selection_required')
            import hmac
            for value in selections:
                if not isinstance(value, str) or not re.fullmatch(r'[a-z_]+:[1-9][0-9]{0,18}:[a-f0-9]{64}:[a-f0-9]{64}', value):
                    raise Denied('not_found', 404)
                kind, source, revision, signature = value.split(':')
                current = adapters.owned(db, owner, row['game'], kind, int(source))
                if not hmac.compare_digest(value, choice(row, kind, current)):
                    raise Denied('selection_changed', 409)
                if not any(r['kind'] == kind and r['source_id'] == int(source) for r in resources):
                    resources.append({'handle': opaque(), 'kind': kind, 'source_id': int(source), 'read_revision': revision})
            if len(resources) > 4:
                raise Denied('too_many_selected_resources')
        if decision == 'stage':
            db.execute(update(s.sessions).where(s.sessions.c.id == row['id']).values(resources_json=json.dumps(resources)))
            return row
        db.execute(update(s.sessions).where(s.sessions.c.id == row['id']).values(
            status='active' if decision == 'approve' else 'denied', resources_json=json.dumps(resources),
            approved_at=now if decision == 'approve' else None, last_activity_at=now,
            absolute_expires_at=now+ABSOLUTE if decision == 'approve' else now))
        service.audit(db, 'research_context_review', decision='allow' if decision == 'approve' else 'deny',
            owner=owner, grant=row['grant_id'], now=now)
    return row



def reserve_compute_worker(db, game, now):
    """Keep a heavy ER/ERR cold read inside the existing service memory cap.

    Lock the small existing lease pool during reservation, not during work. A
    heavy read runs alone; smaller games retain their normal shared slots. This
    neither raises limits nor creates a second queue/coordinator. Unknown active
    lease identity is conservatively treated as heavy rather than overcommitted.
    """
    pool = db.execute(select(s.workers).order_by(s.workers.c.id)
                      .with_for_update()).mappings().all()
    active = [slot for slot in pool if slot['expires_at'] > now]
    heavy = game in {'elden_ring', 'err'}
    if active:
        identities = [slot['session_id'] for slot in active if slot['session_id']]
        games = dict(db.execute(select(s.sessions.c.id, s.sessions.c.game)
                                .where(s.sessions.c.id.in_(identities))).all()) if identities else {}
        if heavy or any(games.get(slot['session_id']) in {None, 'elden_ring', 'err'} for slot in active):
            raise Denied('research_capacity_exhausted', 429)
    worker = next((slot for slot in pool if slot['expires_at'] <= now), None)
    if worker is None:
        raise Denied('research_capacity_exhausted', 429)
    return worker


def execute(authorization, data):
    """Three short transactions; no authorization row lock across actual work."""
    exact(data, {'session_id', 'call_key', 'operation', 'arguments'}); key(data['call_key'])
    if data['operation'] not in OPERATIONS or not isinstance(data['arguments'], dict):
        raise Denied('unsupported_operation', 403)
    # Pure selector validation precedes worker admission; no record is opened.
    if data['operation'] in {'record-data', 'selected-record', 'selected-progress'}:
        from app.corvus_gateway.game_services import field_parts
        from app.corvus_gateway.build_analysis import BuildAnalysisError
        try:
            field_parts(data['arguments'].get('field', ''))
        except BuildAnalysisError as exc:
            raise Denied(exc.code, exc.status) from None
    if not execute_validator().is_valid(data):
        raise Denied('invalid_operation_arguments')
    fingerprint = adapters.digest(data); started = time.monotonic(); now = int(time.time())
    with session() as db:
        owner, receipt = authorize(db, authorization, now)
        row = row_for(db, owner, receipt, data['session_id'])
        if row['status'] != 'active' or not alive(row, now):
            raise Denied('session_expired_or_unapproved', 403)
        check_context(db, row, data['operation'], data['arguments'])
        if data['operation'] in PRIVATE and row['mode'] != 'selected':
            raise Denied('selected_context_required', 403)
        previous = db.execute(select(s.calls).where(s.calls.c.session_id == row['id'], s.calls.c.key == data['call_key'])).mappings().first()
        if previous:
            if previous['request_digest'] != fingerprint:
                raise Denied('idempotency_conflict', 409)
            if previous['status'] == 'complete':
                return json.loads(previous['reply_json'])
            raise Denied('call_already_admitted_no_blind_retry', 409)
        if data['operation'].startswith('ffxiv-') and row['game'] != 'ffxiv':
            raise Denied('unsupported_operation', 403)
        if data['operation'] == 'ffxiv-market':
            service.rate(db, 'research-ffxiv-market-owner:'+str(owner), 12)
        if row['call_count'] >= MAX_CALLS or row['response_bytes'] >= MAX_BYTES:
            raise Denied('session_budget_exhausted', 429)
        if row['inflight_key'] and row['inflight_until'] > now:
            raise Denied('session_busy', 429)
        worker = reserve_compute_worker(db, row['game'], now)
        db.execute(update(s.workers).where(s.workers.c.id == worker['id']).values(
            session_id=row['id'], call_key=data['call_key'], expires_at=now+WORK_SECONDS+10))
        db.execute(update(s.sessions).where(s.sessions.c.id == row['id']).values(call_count=row['call_count']+1,
            inflight_key=data['call_key'], inflight_until=now+WORK_SECONDS+10))
        db.execute(insert(s.calls).values(session_id=row['id'], key=data['call_key'], request_digest=fingerprint,
            status='running', created_at=now))
    error = None; result = None; termination_unconfirmed = False
    try:
        result = compute(owner, row, data['operation'], data['arguments'], WORK_SECONDS)
        if time.monotonic()-started > WORK_SECONDS:
            raise Denied('calculation_timeout', 503)
        # Full native data stays typed untrusted content, never tool instructions.
        content = json.dumps(result, default=str, allow_nan=False, separators=(',', ':'))
        if len(content.encode()) > MAX_RESULT:
            raise Denied('response_too_large_select_field', 413)
    except Denied as exc:
        error = exc
        termination_unconfirmed = exc.code == 'worker_termination_unconfirmed'
    except Exception as exc:
        from app.corvus_gateway.build_analysis import BuildAnalysisError
        error = Denied(exc.code, exc.status) if isinstance(exc, BuildAnalysisError) else Denied('research_adapter_unavailable', 503)
    with session() as db:
        try:
            final_owner, final = authorize(db, authorization, int(time.time()))
            current = row_for(db, final_owner, final, row['id'])
            if (owner != final_owner or receipt != final or current['status'] != 'active'
                    or not alive(current, int(time.time())) or current['inflight_key'] != data['call_key']):
                raise Denied('authorization_changed', 401)
            check_context(db, current, data['operation'], data['arguments'])
            if error is None:
                response = {'schema': 'questlog.ai-research-result.v1', 'session_id': row['id'],
                    'grant_id': final['grant_id'], 'subject_id': final['subject_id'], 'device_id': final['device_id'],
                    'game': row['game'], 'release': json.loads(row['release_json']), 'call_key': data['call_key'],
                    'operation': data['operation'], 'resources': state(current, int(time.time()))['resources'],
                    'result_digest': adapters.digest(result), 'data': result, 'untrusted_data': True}
                reply = json.dumps(response, default=str, allow_nan=False, separators=(',', ':'))
                count = len(reply.encode())
                if count > MAX_RESULT or current['response_bytes']+count > MAX_BYTES:
                    raise Denied('response_budget_exhausted', 413)
                db.execute(update(s.sessions).where(s.sessions.c.id == row['id']).values(
                    response_bytes=current['response_bytes']+count, last_activity_at=int(time.time())))
            else:
                reply = None; count = 0
        except Denied as exc:
            error = exc; reply = None; count = 0
        db.execute(update(s.calls).where(s.calls.c.session_id == row['id'], s.calls.c.key == data['call_key']).values(
            status='failed' if error else 'complete', completed_at=int(time.time()), reply_json=reply,
            error_code=error.code if error else None, duration_ms=int((time.monotonic()-started)*1000), response_bytes=count))
        db.execute(update(s.sessions).where(s.sessions.c.id == row['id'], s.sessions.c.inflight_key == data['call_key'])
            .values(inflight_key=None, inflight_until=None))
        if not termination_unconfirmed:
            db.execute(update(s.workers).where(s.workers.c.id == worker['id'], s.workers.c.session_id == row['id'],
                s.workers.c.call_key == data['call_key']).values(session_id=None, call_key=None, expires_at=0))
        else:
            # Never reuse a slot whose underlying process is not confirmed dead.
            # Explicit operator investigation is required; no timeout reclaim.
            db.execute(update(s.workers).where(s.workers.c.id == worker['id'], s.workers.c.call_key == data['call_key'])
                .values(expires_at=2**62))
            db.execute(update(s.sessions).where(s.sessions.c.id == row['id']).values(status='ended'))
        service.audit(db, 'research_tool_call', decision='deny' if error else 'allow', owner=owner,
            grant=receipt['grant_id'], now=int(time.time()))
    if error:
        raise error
    return response


@lru_cache(maxsize=1)
def execute_validator():
    from jsonschema import Draft202012Validator
    from .research_broker_wire import document
    return Draft202012Validator(document()['components']['schemas']['ResearchExecute'])
