"""Separate, browser-approved correction of client-reported save/character claims.

Recovery scope permits requesting review, not changing claims. Only this
purpose-bound, single-use human approval authorizes the exact correction.
No save-content attestation, legacy migration, implicit scope elevation or DDL.
"""
import hmac
import json
import re
import time

from sqlalchemy import inspect, insert, select, update, text, UniqueConstraint
from sqlalchemy.exc import IntegrityError

from . import correction_schema as s, enrollment, enrollment_schema as e
from . import recovery, reads, service, gameplay_schema as gs
from .protocol import RECOVERY_SCOPE, SCOPES, TrackerError, exact_fields, opaque, purpose_hash

ROOT = '/api/v1/alfador-tracker/binding-corrections/'
TTL = 300


def ready(db):
    inspector = inspect(db.connection())
    for table in s.metadata.tables.values():
        if not inspector.has_table(table.name):
            return False
        if {c['name'] for c in inspector.get_columns(table.name)} != set(table.c.keys()):
            return False
        required = {tuple(c.columns.keys()) for c in table.constraints if isinstance(c, UniqueConstraint)}
        if not required <= {tuple(c['column_names']) for c in inspector.get_unique_constraints(table.name)}:
            return False
        if db.bind.dialect.name in ('mysql', 'mariadb'):
            options = inspector.get_table_options(table.name)
            if str(options.get('mysql_engine', options.get('mariadb_engine', ''))).lower() != 'innodb':
                return False
    return True


def descriptor(db):
    row = db.execute(select(s.policy).where(s.policy.c.id == 'correction')).mappings().first() if ready(db) else None
    return {'schema': 'questlog.tracker-binding-correction-manifest.v1', 'contract_version': '1.0.0',
        'implemented': True, 'enabled': bool(row and row['enabled'] and recovery.descriptor(db)['enabled']),
        'owner_pilot': True, 'required_scopes': [SCOPES[2], RECOVERY_SCOPE],
        'write_authority': 'exact_browser_approval_and_single_use_permit',
        'request_url': ROOT, 'state_url_template': ROOT+'{id}/',
        'evidence_url_template': ROOT+'{id}/evidence/', 'consume_url_template': ROOT+'{id}/consume/',
        'openapi_url': ROOT+'openapi/', 'proof': 'client_reported_owner_confirmed',
        'save_content_attested': False, 'ordinary_recovery_changes_character': False,
        'tracking_activated': False, 'existing_grants_elevated': False,
        'challenge_seconds': TTL, 'evidence_maximum_age_seconds': 30,
        'approval_seconds': TTL, 'absolute_seconds': 2*TTL, 'maximum_request_bytes': 8192}


def _grant(db, owner, grant, now):
    if not ready(db):
        raise TrackerError('correction_not_installed', status=503)
    current = recovery._grant(db, owner, grant, now)
    policy = db.execute(select(s.policy).where(s.policy.c.id == 'correction').with_for_update(read=True)).mappings().first()
    if not policy or not policy['enabled'] or owner not in json.loads(policy['owner_ids']):
        raise TrackerError('correction_disabled', status=403)
    return current


def _request(db, owner, identity, grant=None, lock=False):
    from .protocol import identifier
    identifier(identity)
    query = select(s.requests).where(s.requests.c.id == identity, s.requests.c.owner_id == owner)
    if grant is not None:
        query = query.where(s.requests.c.grant_id == grant)
    row = db.execute(query.with_for_update() if lock else query).mappings().first()
    if not row:
        raise TrackerError('not_found', status=404)
    return row


def _journey(db, owner, identity):
    row = enrollment._owned(db, owner, identity)
    submitted = db.execute(text('SELECT leaderboard_submitted_at FROM sl_collection_sessions '
        'WHERE id=:source AND user_id=:owner'), {'source': row['id'], 'owner': owner}).scalar_one()
    inspector = inspect(db.connection())
    if submitted is not None or any(inspector.has_table(table) and db.execute(text(
            f'SELECT 1 FROM {table} WHERE session_id=:source LIMIT 1'), {'source': row['id']}).first()
            for table in ('sl_tournament_entries', 'sl_leaderboard_entries')):
        raise TrackerError('competitive_journey_requires_site_review', status=409)
    return row


def _context(db, owner, row):
    journey = _journey(db, owner, row['journey_id'])
    # Parent-before-binding order shared with gameplay and ordinary recovery.
    binding = recovery._binding(db, owner, row['journey_id'], row['binding_id'], lock=True)
    if (dict(binding) != json.loads(row['old_binding_json'])
            or enrollment._revision(journey) != row['journey_revision']
            or binding['source_id'] != journey['id'] or binding['game'] != reads._journey_game(journey)
            or json.loads(binding['release_json']) != enrollment.release(binding['game'])):
        raise TrackerError('correction_context_changed', status=409)
    return journey, binding


def _permit(row):
    return purpose_hash('tracker-exact-binding-correction-v1', reads.revision({key: row[key] for key in (
        'id', 'owner_id', 'grant_id', 'binding_id', 'binding_revision', 'evidence_digest',
        'approved_at', 'expires_at')}))


def response(row, now, private=False):
    status = row['status']
    if status not in ('consumed', 'denied') and now >= row['expires_at']:
        status = 'expired'
    return {'schema': 'questlog.tracker-binding-correction-request.v1', 'id': row['id'],
        'journey_id': row['journey_id'], 'binding_id': row['binding_id'], 'status': status,
        'expires_at': reads.timestamp(row['expires_at']),
        'challenge': row['challenge'] if private and status == 'challenged' else None,
        'review_url': '/alfador-tracker/binding-corrections/'+row['id']+'/',
        'approval_permit': _permit(row) if private and status == 'approved' else None,
        'receipt': json.loads(row['receipt_json']) if status == 'consumed' else None}


def begin(db, principal, data, operation_key, *, now=None):
    now = int(time.time()) if now is None else now
    operation_key = enrollment.key(operation_key)
    _grant(db, principal.owner, principal.grant, now)
    fields = {'journey_id', 'binding_id', 'expected_binding_revision'}
    if not isinstance(data, dict):
        raise TrackerError('invalid_request')
    exact_fields(data, fields, fields)
    if not isinstance(data['expected_binding_revision'], str) or not re.fullmatch('[a-f0-9]{64}', data['expected_binding_revision']):
        raise TrackerError('invalid_request')
    journey = _journey(db, principal.owner, data['journey_id'])
    binding = recovery._binding(db, principal.owner, data['journey_id'], data['binding_id'], lock=True)
    old = db.execute(select(s.requests).where(s.requests.c.grant_id == principal.grant,
        s.requests.c.owner_id == principal.owner, s.requests.c.operation_key == operation_key)).mappings().first()
    fingerprint = reads.revision(data)
    if old:
        if old['request_digest'] != fingerprint:
            raise TrackerError('idempotency_conflict', status=409)
        return get(db, principal, old['id'], now=now)
    if binding['revision'] != data['expected_binding_revision']:
        raise TrackerError('correction_context_changed', status=409)
    if (binding['source_id'] != journey['id'] or binding['game'] != reads._journey_game(journey)
            or json.loads(binding['release_json']) != enrollment.release(binding['game'])):
        raise TrackerError('correction_context_changed', status=409)
    row = dict(id=opaque(), owner_id=principal.owner, grant_id=principal.grant,
        journey_id=data['journey_id'], binding_id=binding['id'], binding_revision=binding['revision'],
        journey_revision=enrollment._revision(journey), old_binding_json=json.dumps(dict(binding), sort_keys=True),
        new_claim_json=None, evidence_digest=None, challenge=opaque(), operation_key=operation_key,
        request_digest=fingerprint, status='challenged', created_at=now, expires_at=now+TTL,
        approved_at=None, consumed_at=None, consume_key=None, consume_digest=None, receipt_json=None)
    try:
        with db.begin_nested():
            db.execute(insert(s.requests).values(**row))
            service.audit(db, 'binding_correction_begin', 'allow', 'fresh_evidence_required',
                owner=principal.owner, grant=principal.grant, request_id=row['id'])
    except IntegrityError:
        raise TrackerError('idempotency_conflict', status=409) from None
    return response(row, now, private=True)


def get(db, principal, identity, *, now=None):
    now = int(time.time()) if now is None else now
    _grant(db, principal.owner, principal.grant, now)
    row = _request(db, principal.owner, identity, principal.grant)
    if row['status'] != 'consumed':
        _context(db, principal.owner, row)
    # A durable receipt describes a past operation, never current authority.
    return response(row, now, private=True)


def evidence(db, principal, identity, data, *, now=None):
    now = int(time.time()) if now is None else now
    _grant(db, principal.owner, principal.grant, now)
    initial = _request(db, principal.owner, identity, principal.grant)
    _, binding = _context(db, principal.owner, initial)
    row = _request(db, principal.owner, identity, principal.grant, lock=True)
    fields = {'challenge', 'observed_at', 'previous_lock_commitment', 'claim'}
    if not isinstance(data, dict):
        raise TrackerError('invalid_request')
    exact_fields(data, fields, fields)
    if (not isinstance(data['challenge'], str) or not hmac.compare_digest(data['challenge'], row['challenge'])
            or type(data['observed_at']) is not int or not row['created_at'] <= data['observed_at'] <= now
            or now-data['observed_at'] > 30 or now >= row['expires_at']):
        raise TrackerError('fresh_evidence_required', status=409)
    if not isinstance(data['claim'], dict):
        raise TrackerError('invalid_request')
    enrollment._payload(data['claim'])
    claim = data['claim']
    old = json.loads(binding['claim_json'])
    if (claim['journey_id'] != row['journey_id'] or claim['game'] != binding['game']
            or claim['release'] != json.loads(binding['release_json'])
            or data['previous_lock_commitment'] != old['existing_lock_commitment']):
        raise TrackerError('claims_mismatch', status=409)
    if all(claim[key] == old[key] for key in ('save_identity', 'save_slot', 'character_identity')):
        raise TrackerError('correction_no_identity_change', status=409)
    fingerprint = reads.revision(data)
    if row['status'] != 'challenged':
        if row['status'] == 'pending' and row['evidence_digest'] == fingerprint:
            return response(row, now)
        raise TrackerError('evidence_already_submitted', status=409)
    db.execute(update(s.requests).where(s.requests.c.id == row['id']).values(
        new_claim_json=json.dumps(claim, sort_keys=True), evidence_digest=fingerprint, status='pending'))
    return get(db, principal, identity, now=now)


def review(db, owner, identity, decision=None, *, now=None):
    now = int(time.time()) if now is None else now
    initial = _request(db, owner, identity)
    grant = _grant(db, owner, initial['grant_id'], now)
    journey, binding = _context(db, owner, initial)
    row = _request(db, owner, identity, lock=True)
    if row['status'] != 'pending' or now >= row['expires_at']:
        raise TrackerError('request_not_pending', status=409)
    if decision is not None:
        if decision not in ('approve', 'deny'):
            raise TrackerError('invalid_request')
        db.execute(update(s.requests).where(s.requests.c.id == row['id']).values(
            status='approved' if decision == 'approve' else 'denied',
            approved_at=now if decision == 'approve' else None,
            expires_at=min(row['created_at']+2*TTL, now+TTL)))
        service.audit(db, 'binding_correction_review', 'allow', decision,
            owner=owner, grant=grant['id'], request_id=row['id'])
    return {'request_id': identity, 'journey_name': journey['build_name'], 'device_name': grant['device_name'],
        'old_claim': json.loads(binding['claim_json']), 'new_claim': json.loads(row['new_claim_json']),
        'game': binding['game'], 'release': json.loads(binding['release_json'])}


def consume(db, principal, identity, data, operation_key, *, now=None):
    now = int(time.time()) if now is None else now
    operation_key = enrollment.key(operation_key)
    _grant(db, principal.owner, principal.grant, now)
    if not isinstance(data, dict):
        raise TrackerError('invalid_request')
    fields = {'approval_permit', 'preserved_existing_locks'}
    exact_fields(data, fields, fields)
    if (data['preserved_existing_locks'] is not True or not isinstance(data['approval_permit'], str)
            or not re.fullmatch('[a-f0-9]{64}', data['approval_permit'])):
        raise TrackerError('invalid_request')
    initial = _request(db, principal.owner, identity, principal.grant)
    journey = _journey(db, principal.owner, initial['journey_id'])
    binding = recovery._binding(db, principal.owner, initial['journey_id'], initial['binding_id'], lock=True)
    row = _request(db, principal.owner, identity, principal.grant, lock=True)
    fingerprint = reads.revision(data)
    if row['status'] == 'consumed':
        if row['consume_key'] == operation_key and row['consume_digest'] == fingerprint:
            return json.loads(row['receipt_json'])
        raise TrackerError('already_consumed', status=409)
    _context(db, principal.owner, row)
    if row['status'] != 'approved' or now >= row['expires_at']:
        raise TrackerError('approval_unavailable', status=409)
    if not hmac.compare_digest(_permit(row), data['approval_permit']):
        raise TrackerError('invalid_approval', status=403)
    claim = json.loads(row['new_claim_json'])
    revision = reads.revision({'correction': row['id'], 'previous': binding['revision'],
        'claim': claim, 'grant': principal.grant})
    receipt = {'schema': 'questlog.tracker-binding-correction-receipt.v1', 'request_id': row['id'],
        'journey_id': row['journey_id'], 'binding_id': binding['id'], 'binding_revision': revision,
        'previous_binding_revision': binding['revision'], 'game': binding['game'], 'release': claim['release'],
        'claim': claim, 'previous_claim_digest': reads.revision(json.loads(binding['claim_json'])),
        'corrected_at': reads.timestamp(now), 'state': 'disarmed', 'tracking_activated': False,
        'proof': 'client_reported_owner_confirmed', 'save_content_attested': False,
        'existing_locks_must_be_preserved': True, 'legacy_migration_verified': False}
    try:
        with db.begin_nested():
            state = db.execute(select(gs.state).where(gs.state.c.binding_id == binding['id'],
                gs.state.c.owner_id == principal.owner).with_for_update()).mappings().first()
            if state and (state['journey_id'] != row['journey_id'] or state['source_id'] != journey['id']):
                raise TrackerError('correction_context_changed', status=409)
            changed = db.execute(update(e.bindings).where(e.bindings.c.id == binding['id'],
                e.bindings.c.owner_id == principal.owner, e.bindings.c.revision == row['binding_revision'],
                e.bindings.c.grant_id == binding['grant_id']).values(grant_id=principal.grant,
                    revision=revision, claim_json=json.dumps(claim, sort_keys=True),
                    save_digest=claim['save_identity'], character_digest=claim['character_identity'],
                    save_slot=claim['save_slot']))
            if changed.rowcount != 1:
                raise TrackerError('correction_context_changed', status=409)
            if state:
                # Freeze persisted totals exactly. Never advance/reset counters,
                # life/sitting epochs, or rewrite Journey history while correcting.
                db.execute(update(gs.state).where(gs.state.c.binding_id == binding['id'],
                    gs.state.c.owner_id == principal.owner).values(mode='disarmed', game_running=False,
                    epoch=opaque(), last_seen_ms=0, accounted_ms=now*1000, pulse_sequence=0,
                    pulse_digest=None, pulse_reply=None, last_changes='[]', version=state['version']+1))
            db.execute(text('UPDATE sl_collection_sessions SET is_paused=1,listener_game_running=0,'
                'listener_last_ping=0 WHERE id=:source AND user_id=:owner'),
                {'source': journey['id'], 'owner': principal.owner})
            db.execute(update(s.requests).where(s.requests.c.id == row['id']).values(status='consumed',
                consumed_at=now, consume_key=operation_key, consume_digest=fingerprint,
                receipt_json=json.dumps(receipt, sort_keys=True)))
            _grant(db, principal.owner, principal.grant, now)
            service.audit(db, 'binding_correction_consume', 'allow', 'corrected_disarmed',
                owner=principal.owner, grant=principal.grant, request_id=row['id'])
    except IntegrityError:
        raise TrackerError('correction_identity_or_idempotency_conflict', status=409) from None
    return receipt
