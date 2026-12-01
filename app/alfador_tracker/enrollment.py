"""Owner-confirmed NEW enrollment. No legacy proof, activation or telemetry.

All identity commitments are client assertions, not save-content attestations.
No creation of Journeys, changes to gameplay rows, rebinds or lock deletion.
"""
import hmac
import json
import re
import time
import unicodedata
from functools import lru_cache
from threading import RLock
from uuid import UUID

from sqlalchemy import inspect, insert, select, text, update
from sqlalchemy.exc import IntegrityError

from . import enrollment_schema as s, reads, service
from .protocol import (AUDIENCE, CLIENT, ENROLLMENT_SCOPE, SCOPES, TrackerError,
    digest, exact_fields, identifier, opaque, purpose_hash)

ROOT = '/api/v1/alfador-tracker/'
TTL = 300


def ready(db):
    inspector = inspect(db.connection())
    for table in s.metadata.tables.values():
        if not inspector.has_table(table.name) or {c['name'] for c in inspector.get_columns(table.name)}!=set(table.c.keys()):
            return False
        if db.bind.dialect.name in ('mysql', 'mariadb'):
            options = inspector.get_table_options(table.name)
            if str(options.get('mysql_engine', options.get('mariadb_engine', ''))).lower()!='innodb':
                return False
        required = {tuple(c.columns.keys()) for c in table.constraints if c.__class__.__name__=='UniqueConstraint'}
        actual = {tuple(c['column_names']) for c in inspector.get_unique_constraints(table.name)}
        if not required<=actual:
            return False
    from .schema import clients, grants, authorizations
    for table in (clients, grants, authorizations):
        column = next((c for c in inspector.get_columns(table.name) if c['name']=='scopes'), None)
        if not column or (getattr(column['type'], 'length', 0) or 0)<256:
            return False
    return True


_RELEASE_LOCK = RLock()


@lru_cache(maxsize=2)
def _release_fingerprint(game, version):
    # Public calculator construction is expensive and already process-cached
    # by the website. Never reconstruct/serialize it for every SSE tick.
    # Keep exactly the existing canonical artifact digest, not a new identity.
    from app.questlog_web.views_soulslike_data import _dataset_artifact
    artifact = _dataset_artifact('err_calculations' if game=='err' else 'vanilla_calculations')
    if not artifact:
        raise TrackerError('release_unavailable', status=503)
    _, _, sha = artifact
    return sha


def release(game):
    if game not in reads.TABLES:
        raise TrackerError('release_unavailable', status=503)
    version = reads.data_version(game)
    # lru_cache alone permits concurrent cold misses. Serialize them so the
    # four provider slots cannot duplicate regulation decompression in memory.
    with _RELEASE_LOCK:
        sha = _release_fingerprint(game, version)
    # Callers cannot mutate the cached record. Deployment/data-version changes
    # still require the existing reviewed release/reload process.
    return {'game': game, 'version': version, 'sha256': sha}


def descriptor(db):
    p = service.policy(db, active=False)
    installed = ready(db)
    registered = ENROLLMENT_SCOPE in p['scopes'].split()
    return {'schema': 'questlog.tracker-enrollment-manifest.v1', 'contract_version': '1.0.0',
        'implemented': True, 'enabled': bool(p['enabled'] and installed and registered),
        'schema_installed': installed, 'scope_registered': registered,
        'required_scopes': [SCOPES[2], ENROLLMENT_SCOPE], 'new_explicit_consent_required': True,
        'kind': 'owner_confirmed_new_enrollment', 'legacy_migration_enabled': False,
        'telemetry_writes_enabled': False, 'journey_activation_enabled': False,
        'existing_lock_replacement_allowed': False, 'supported_games': list(reads.TABLES),
        'request_url': ROOT+'enrollments/',
        'request_url_template': ROOT+'enrollments/{id}/',
        'consume_url_template': ROOT+'enrollments/{id}/consume/',
        'openapi_url': ROOT+'enrollment-openapi/', 'request_lifetime_seconds': TTL,
        'approval_lifetime_seconds': TTL, 'maximum_request_bytes': 8192,
        'maximum_requests_per_minute': 5, 'request_status_minimum_poll_seconds': 2,
        'receipt_retention': 'durable_until_separately_reviewed_retention_job',
        'releases': {game: release(game) for game in reads.TABLES} if installed and registered else {}}


def key(value):
    try:
        if not isinstance(value, str) or str(UUID(value))!=value:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise TrackerError('invalid_idempotency_key') from None
    return value


def _grant(db, owner, grant_id, now):
    from .schema import grants
    grant = db.execute(select(grants).where(grants.c.id==grant_id, grants.c.owner_id==owner,
        grants.c.client_id==CLIENT, grants.c.audience==AUDIENCE).with_for_update(read=True)).mappings().first()
    p = service._valid_grant(db, grant, now=now, current=True)
    if not {SCOPES[2], ENROLLMENT_SCOPE}<=set(grant['scopes'].split()) or ENROLLMENT_SCOPE not in p['scopes'].split():
        raise TrackerError('insufficient_scope', status=403)
    service.account(db, owner)
    if not db.execute(text('SELECT email_verified FROM web_users WHERE id=:owner'), {'owner': owner}).scalar_one():
        raise TrackerError('verify_email', status=403)
    return grant


def _owned(db, owner, public):
    mapping = reads._resource(db, owner, 'journey', public)
    suffix = ' FOR UPDATE' if db.bind.dialect.name!='sqlite' else ''
    row = db.execute(text('SELECT id,user_id,game,game_mode,build_name,ended_at,is_hardcore,is_archived '
        'FROM sl_collection_sessions WHERE id=:id AND user_id=:owner AND COALESCE(is_archived,0)!=2'+suffix),
        {'id': mapping['source_id'], 'owner': owner}).mappings().first()
    if not row or reads._journey_game(row)!=mapping['game']:
        raise TrackerError('not_found', status=404)
    if row['ended_at'] is not None or row['is_hardcore']:
        raise TrackerError('journey_ineligible', status=409)
    return row


def _revision(row):
    # Deaths, play clocks and planned builds are not binding state.
    return reads.revision({field: row[field] for field in ('id', 'user_id', 'game', 'game_mode', 'ended_at', 'is_hardcore', 'is_archived')})


def _payload(data, *, allow_new=False):
    fields = {'journey_id', 'game', 'release', 'save_identity', 'character_identity',
        'save_slot', 'existing_lock_commitment', 'character_label', 'preserve_existing_locks'}
    exact_fields(data, fields, fields)
    if not (allow_new and data['journey_id'] is None):
        identifier(data['journey_id'])
    if not isinstance(data['game'], str) or data['game'] not in reads.TABLES or data['preserve_existing_locks'] is not True:
        raise TrackerError('invalid_request')
    for field, size in (('save_identity', 64), ('character_identity', 32), ('existing_lock_commitment', 64)):
        if not isinstance(data[field], str) or not re.fullmatch('[a-f0-9]{'+str(size)+'}', data[field]):
            raise TrackerError('invalid_request')
    if type(data['save_slot']) is not int or not 0<=data['save_slot']<=9:
        raise TrackerError('invalid_request')
    label = data['character_label']
    if not isinstance(label, str) or not 1<=len(label)<=80 or any(unicodedata.category(c).startswith('C') for c in label):
        raise TrackerError('invalid_request')
    if data['release']!=release(data['game']):
        raise TrackerError('release_changed', status=409)


def _request(db, owner, request_id, grant=None, lock=False):
    identifier(request_id)
    query = select(s.requests).where(s.requests.c.id==request_id, s.requests.c.owner_id==owner)
    if grant is not None:
        query = query.where(s.requests.c.grant_id==grant)
    if lock:
        query = query.with_for_update()
    row = db.execute(query).mappings().first()
    if not row:
        raise TrackerError('not_found', status=404)
    return row


def _permit(row):
    return purpose_hash('tracker-new-enrollment-consume', reads.revision({
        field: row[field] for field in ('id', 'owner_id', 'grant_id', 'request_digest', 'approved_at', 'expires_at')}))


def response(row, now):
    state = row['status']
    if state in ('pending', 'approved') and row['expires_at']<=now:
        state = 'expired'
    return {'schema': 'questlog.tracker-enrollment-request.v1', 'id': row['id'],
        'journey_id': row['journey_id'], 'game': row['game'], 'status': state,
        'kind': 'owner_confirmed_new_enrollment', 'release': json.loads(row['release_json']),
        'expires_at': reads.timestamp(row['expires_at']),
        'review_url': '/alfador-tracker/enrollments/'+row['id']+'/',
        'approval_permit': _permit(row) if state=='approved' else None,
        'binding_id': row['binding_id'] if state=='consumed' else None,
        'telemetry_authority': False, 'legacy_migration_verified': False}


def begin(db, principal, data, operation_key, *, now=None):
    now = int(time.time()) if now is None else now
    operation_key = key(operation_key)
    _grant(db, principal.owner, principal.grant, now)
    _payload(data)
    fingerprint = reads.revision(data)
    old = db.execute(select(s.requests).where(s.requests.c.grant_id==principal.grant,
        s.requests.c.owner_id==principal.owner, s.requests.c.operation_key==operation_key)).mappings().first()
    if old:
        if old['request_digest']!=fingerprint:
            raise TrackerError('idempotency_conflict', status=409)
        _owned(db, principal.owner, old['journey_id'])
        return response(old, now)
    row = _owned(db, principal.owner, data['journey_id'])
    if reads._journey_game(row)!=data['game']:
        raise TrackerError('game_mismatch', status=409)
    from .unlink import is_unlinked, context_revision
    existing = db.execute(select(s.bindings).where(s.bindings.c.owner_id==principal.owner,
        ((s.bindings.c.source_id==row['id']) | ((s.bindings.c.game==data['game']) &
         (s.bindings.c.save_digest==data['save_identity']) &
         (s.bindings.c.save_slot==data['save_slot']))))).mappings().first()
    if existing and not (existing['source_id']==row['id'] and is_unlinked(db, existing)):
        raise TrackerError('already_enrolled_no_automatic_rebind', status=409)
    claim = {field: data[field] for field in ('save_identity', 'character_identity', 'save_slot',
        'existing_lock_commitment', 'character_label', 'preserve_existing_locks')}
    values = dict(id=opaque(), owner_id=principal.owner, grant_id=principal.grant,
        journey_id=data['journey_id'], source_id=row['id'], game=data['game'],
        release_json=json.dumps(data['release'], sort_keys=True), claim_json=json.dumps(claim, sort_keys=True),
        journey_revision=context_revision(db, principal.owner, row), request_digest=fingerprint, operation_key=operation_key,
        status='pending', created_at=now, expires_at=now+TTL, approved_at=None, binding_id=None)
    try:
        with db.begin_nested():
            db.execute(insert(s.requests).values(**values))
    except IntegrityError:
        raise TrackerError('idempotency_conflict', status=409) from None
    return response(values, now)


def get(db, principal, request_id, *, now=None):
    now = int(time.time()) if now is None else now
    _grant(db, principal.owner, principal.grant, now)
    row = _request(db, principal.owner, request_id, principal.grant)
    _owned(db, principal.owner, row['journey_id'])
    if json.loads(row['release_json'])!=release(row['game']):
        raise TrackerError('release_changed', status=409)
    return response(row, now)


def review(db, owner, request_id, decision=None, *, now=None):
    now = int(time.time()) if now is None else now
    # Same lock order as consumption: grant, parent Journey, then request.
    initial = _request(db, owner, request_id)
    grant = _grant(db, owner, initial['grant_id'], now)
    journey = _owned(db, owner, initial['journey_id'])
    row = _request(db, owner, request_id, lock=True)
    if row['status']!='pending' or row['expires_at']<=now:
        raise TrackerError('request_not_pending', status=409)
    from .unlink import context_revision
    if context_revision(db, owner, journey)!=row['journey_revision'] or json.loads(row['release_json'])!=release(row['game']):
        raise TrackerError('enrollment_context_changed', status=409)
    if decision is not None:
        if decision not in ('approve', 'deny'):
            raise TrackerError('invalid_request')
        db.execute(update(s.requests).where(s.requests.c.id==request_id).values(
            status='approved' if decision=='approve' else 'denied',
            approved_at=now if decision=='approve' else None,
            expires_at=min(row['created_at']+2*TTL, now+TTL)))
        service.audit(db, 'enrollment_human_review', 'allow', decision, owner=owner, grant=grant['id'])
    return {'request_id': row['id'], 'device_name': grant['device_name'],
        'journey_name': journey['build_name'], 'game': row['game'],
        'claim': json.loads(row['claim_json']), 'release': json.loads(row['release_json'])}


def consume(db, principal, request_id, data, operation_key, *, now=None):
    now = int(time.time()) if now is None else now
    operation_key = key(operation_key)
    exact_fields(data, {'approval_permit', 'existing_lock_commitment', 'preserved_existing_locks'},
        {'approval_permit', 'existing_lock_commitment', 'preserved_existing_locks'})
    if data['preserved_existing_locks'] is not True or not isinstance(data['approval_permit'], str) or not re.fullmatch('[a-f0-9]{64}', data['approval_permit']):
        raise TrackerError('invalid_request')
    _grant(db, principal.owner, principal.grant, now)
    initial = _request(db, principal.owner, request_id, principal.grant)
    journey = _owned(db, principal.owner, initial['journey_id'])
    row = _request(db, principal.owner, request_id, principal.grant, lock=True)
    fingerprint = reads.revision(data)
    if row['status']=='consumed':
        if row['consume_key']==operation_key and row['consume_digest']==fingerprint:
            return receipt(db, principal, row['binding_id'])
        raise TrackerError('already_consumed', status=409)
    if row['status']!='approved' or row['expires_at']<=now:
        raise TrackerError('approval_unavailable', status=409)
    if not hmac.compare_digest(_permit(row), data['approval_permit']):
        raise TrackerError('invalid_approval', status=403)
    claim = json.loads(row['claim_json'])
    if data['existing_lock_commitment']!=claim['existing_lock_commitment']:
        raise TrackerError('lock_commitment_mismatch', status=409)
    from .unlink import context_revision, is_unlinked
    if context_revision(db, principal.owner, journey)!=row['journey_revision'] or json.loads(row['release_json'])!=release(row['game']):
        raise TrackerError('enrollment_context_changed', status=409)
    previous = db.execute(select(s.bindings).where(s.bindings.c.owner_id==principal.owner,
        s.bindings.c.source_id==row['source_id']).with_for_update()).mappings().first()
    if previous and not is_unlinked(db, previous):
        raise TrackerError('already_enrolled_no_automatic_rebind', status=409)
    public = opaque()
    revision = reads.revision({'request': row['request_digest'], 'binding': public, 'grant': principal.grant})
    try:
        with db.begin_nested():
            values = dict(id=public, owner_id=principal.owner, grant_id=principal.grant,
                journey_id=row['journey_id'], source_id=row['source_id'], game=row['game'],
                release_json=row['release_json'], claim_json=row['claim_json'], request_id=row['id'],
                created_at=now, revision=revision, save_digest=claim['save_identity'],
                character_digest=claim['character_identity'], save_slot=claim['save_slot'])
            if previous:
                # A new owner-approved enrollment after explicit unlink, not
                # recovery or reuse of an old approval/character receipt.
                changed = db.execute(update(s.bindings).where(s.bindings.c.id==previous['id'],
                    s.bindings.c.owner_id==principal.owner, s.bindings.c.revision==previous['revision']).values(**values))
                if changed.rowcount != 1:
                    raise TrackerError('enrollment_conflict', status=409)
                from . import gameplay_schema
                db.execute(update(gameplay_schema.state).where(gameplay_schema.state.c.binding_id==previous['id'],
                    gameplay_schema.state.c.owner_id==principal.owner).values(binding_id=public,
                    version=gameplay_schema.state.c.version+1, mode='disarmed', game_running=False,
                    epoch=opaque(), last_seen_ms=0, pulse_sequence=0, pulse_digest=None, pulse_reply=None, last_changes='[]'))
            else:
                db.execute(insert(s.bindings).values(**values))
            db.execute(update(s.requests).where(s.requests.c.id==row['id']).values(status='consumed',
                consumed_at=now, consume_key=operation_key, consume_digest=fingerprint, binding_id=public))
    except IntegrityError:
        raise TrackerError('enrollment_conflict', status=409) from None
    return receipt(db, principal, public)


def receipt(db, principal, binding_id):
    row = db.execute(select(s.bindings).where(s.bindings.c.id==binding_id,
        s.bindings.c.owner_id==principal.owner, s.bindings.c.grant_id==principal.grant)).mappings().first()
    if not row:
        raise TrackerError('not_found', status=404)
    return {'schema': 'questlog.tracker-enrollment.v1', 'id': row['id'], 'journey_id': row['journey_id'],
        'game': row['game'], 'revision': row['revision'], 'release': json.loads(row['release_json']),
        'kind': 'owner_confirmed_new_enrollment', 'state': 'enrolled_no_tracking_authority',
        'created_at': reads.timestamp(row['created_at']), 'legacy_migration_verified': False,
        'telemetry_authority': False, 'existing_locks_must_be_preserved': True}
