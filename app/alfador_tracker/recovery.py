"""Owner-confirmed transfer of an EXISTING independent enrollment, not migration.

Source-only integration: main must install metadata deliberately, integrate the
fixed routes, register explicit recovery consent and maintain the parent-lock
then fresh binding authorization rule in gameplay ingress. No implicit tracking.
All helpers importing gameplay/enrollment are lazy to avoid import cycles.

Integration interface: ready/descriptor, info/begin/get/review/consume. All core
``now`` arguments use Unix SECONDS; gameplay advance/_persist receive milliseconds.
Install recovery_schema.metadata separately, never from an HTTP request. Views
and document() live in recovery_views; outer native endpoint final authorization
and its transaction rollback must remain intact. This module does not register
routes, alter consent/policy, or certify concurrent ingress/production readiness.
"""
import hmac
import json
import re
import time

from sqlalchemy import inspect, insert, select, update, UniqueConstraint
from sqlalchemy.exc import IntegrityError

from . import recovery_schema as s, reads, service
from .protocol import (AUDIENCE, CLIENT, RECOVERY_SCOPE, SCOPES, TrackerError,
                       exact_fields, identifier, opaque, purpose_hash)

ROOT = '/api/v1/alfador-tracker/gameplay/'
TTL = 300


def authorization_descriptor(db):
    from .protocol import PLAY_CONTROL_SCOPE
    from .consent_ui import VERSION
    policy=service.policy(db,active=False)
    base=descriptor(db)
    return {'schema':'questlog.tracker-recovery-authorization-manifest.v1','contract_version':'1.0.0',
        'implemented':True,'enabled':bool(base['enabled'] and PLAY_CONTROL_SCOPE in policy['scopes'].split()),
        'authorization_endpoint':'/alfador-tracker/authorize/',
        'purpose_parameter':'authorization_purpose','purpose_value':'recover_tracking',
        'required_requested_scopes':[SCOPES[2],RECOVERY_SCOPE,PLAY_CONTROL_SCOPE],
        'forbidden_requested_scopes':['tracker:enroll:write'],
        'consent_version':VERSION,'same_grant_recovery_and_tracking':True,
        'normal_sign_in_grants_recovery':False,'tracking_activated_by_recovery':False,
        'scope_elevation':False,'second_sign_in_required':False,
        'required_browser_choices':['approve_recovery','approve_journey_tracking'],
        'partial_consent':'without_timing_no_recovery_permission_for_this_purpose',
        'post_recovery_action':'read_gameplay_state_then_explicit_resume_and_heartbeat',
        'openapi_url':'/api/v1/alfador-tracker/enrollment-openapi/'}


def ready(db):
    inspector = inspect(db.connection())
    for table in s.metadata.tables.values():
        if not inspector.has_table(table.name):
            return False
        if {c['name'] for c in inspector.get_columns(table.name)} != set(table.c.keys()):
            return False
        required = {tuple(c.columns.keys()) for c in table.constraints
                    if isinstance(c, UniqueConstraint)}
        actual = {tuple(c['column_names']) for c in inspector.get_unique_constraints(table.name)}
        if not required <= actual:
            return False
        if db.bind.dialect.name in ('mysql', 'mariadb'):
            options = inspector.get_table_options(table.name)
            if str(options.get('mysql_engine', options.get('mariadb_engine', ''))).lower() != 'innodb':
                return False
    return True


def descriptor(db):
    from . import gameplay, enrollment
    policy = service.policy(db, active=False)
    installed = ready(db) and enrollment.ready(db) and gameplay.ready(db)
    registered = {RECOVERY_SCOPE, SCOPES[2]} <= set(policy['scopes'].split())
    return {'schema': 'questlog.tracker-recovery-manifest.v1', 'contract_version': '1.0.0',
            'implemented': True, 'schema_installed': installed,
            'enabled': bool(installed and registered and policy['enabled'] and gameplay.enabled(db)),
            'required_scopes': [SCOPES[2], RECOVERY_SCOPE],
            'kind': 'owner_confirmed_existing_enrollment_recovery',
            'legacy_migration_verified': False, 'implicit_tracking_activation': False,
            'info_url_template': ROOT+'recovery-info/{journey_id}/',
            'request_url': ROOT+'recovery/',
            'state_url_template': ROOT+'recovery/{request_id}/',
            'consume_url_template': ROOT+'recovery/{request_id}/consume/',
            'pending_seconds': TTL, 'approval_seconds': TTL, 'absolute_seconds': 2*TTL,
            'maximum_request_bytes': 8192, 'minimum_state_poll_seconds': 2,
            'maximum_begin_requests_per_minute': 5}


def _grant(db, owner, grant_id, now):
    from . import gameplay, gameplay_schema, enrollment
    from .schema import grants
    if not ready(db) or not enrollment.ready(db) or not gameplay.ready(db):
        raise TrackerError('recovery_not_installed', status=503)
    grant = db.execute(select(grants).where(grants.c.id == grant_id,
        grants.c.owner_id == owner, grants.c.client_id == CLIENT,
        grants.c.audience == AUDIENCE).with_for_update(read=True)).mappings().first()
    policy = service._valid_grant(db, grant, now=now, current=True)
    needed = {RECOVERY_SCOPE, SCOPES[2]}
    if not needed <= set(grant['scopes'].split()) or not needed <= set(policy['scopes'].split()):
        raise TrackerError('insufficient_scope', status=403)
    active = db.execute(select(gameplay_schema.policy.c.enabled).where(
        gameplay_schema.policy.c.id == 'gameplay').with_for_update(read=True)).scalar_one_or_none()
    if not active:
        raise TrackerError('gameplay_disabled', status=403)
    service.account(db, owner)
    from sqlalchemy import text
    if not db.execute(text('SELECT email_verified FROM web_users WHERE id=:owner'), {'owner': owner}).scalar_one():
        raise TrackerError('verify_email', status=403)
    return grant


def _binding(db, owner, journey, binding_id=None, lock=False):
    from .enrollment_schema import bindings
    query = select(bindings).where(bindings.c.owner_id == owner, bindings.c.journey_id == journey)
    if binding_id is not None:
        identifier(binding_id)
        query = query.where(bindings.c.id == binding_id)
    if lock:
        query = query.with_for_update()
    row = db.execute(query).mappings().first()
    if not row:
        raise TrackerError('not_found', status=404)
    from .unlink import is_unlinked
    if is_unlinked(db, row):
        raise TrackerError('tracker_unlinked_use_normal_link', status=409)
    return row


def _request(db, owner, request_id, grant=None, lock=False):
    identifier(request_id)
    query = select(s.requests).where(s.requests.c.id == request_id, s.requests.c.owner_id == owner)
    if grant is not None:
        query = query.where(s.requests.c.grant_id == grant)
    row = db.execute(query.with_for_update() if lock else query).mappings().first()
    if not row:
        raise TrackerError('not_found', status=404)
    return row


def _context(binding, row, journey):
    from . import enrollment
    if (binding['source_id'] != journey['id'] or binding['game'] != reads._journey_game(journey)
            or binding['owner_id'] != journey['user_id']
            or binding['revision'] != row['binding_revision'] or binding['grant_id'] != row['old_grant_id']
            or binding['release_json'] != row['release_json']
            or enrollment._revision(journey) != row['journey_revision']
            or json.loads(binding['release_json']) != enrollment.release(binding['game'])):
        raise TrackerError('recovery_context_changed', status=409)
    claim = json.loads(binding['claim_json'])
    expected = {'journey_id': row['journey_id'], 'binding_id': row['binding_id'],
                'binding_revision': row['binding_revision'], 'game': binding['game'],
                'release': json.loads(binding['release_json'])}
    expected.update({name: claim.get(name) for name in (
        'save_identity', 'character_identity', 'save_slot', 'existing_lock_commitment', 'preserve_existing_locks')})
    if reads.revision(expected) != row['request_digest']:
        raise TrackerError('recovery_context_changed', status=409)


def _permit(row):
    return purpose_hash('tracker-existing-enrollment-recovery', reads.revision({key: row[key] for key in
        ('id', 'owner_id', 'grant_id', 'old_grant_id', 'binding_id', 'binding_revision',
         'request_digest', 'approved_at', 'expires_at')}))


def response(row, now, *, private_get=False):
    state = row['status']
    if state in ('pending', 'approved') and now >= row['expires_at']:
        state = 'expired'
    return {'schema': 'questlog.tracker-recovery-request.v1', 'id': row['id'],
            'journey_id': row['journey_id'], 'binding_id': row['binding_id'],
            'game': json.loads(row['release_json'])['game'], 'release': json.loads(row['release_json']),
            'status': state, 'expires_at': reads.timestamp(row['expires_at']),
            'review_url': '/alfador-tracker/recovery/'+row['id']+'/',
            'approval_permit': _permit(row) if state == 'approved' and private_get else None,
            'legacy_migration_verified': False}


def info(db, principal, journey_id, *, now=None):
    from . import enrollment
    now = int(time.time()) if now is None else now
    identifier(journey_id)
    _grant(db, principal.owner, principal.grant, now)
    journey = enrollment._owned(db, principal.owner, journey_id)
    binding = _binding(db, principal.owner, journey_id)
    if binding['source_id'] != journey['id'] or binding['game'] != reads._journey_game(journey):
        raise TrackerError('not_found', status=404)
    if json.loads(binding['release_json']) != enrollment.release(binding['game']):
        raise TrackerError('release_changed', status=409)
    return {'schema': 'questlog.tracker-recovery-info.v1', 'journey_id': journey_id,
            'binding_id': binding['id'], 'binding_revision': binding['revision'],
            'game': binding['game'], 'release': json.loads(binding['release_json'])}


def _payload(data):
    fields = {'journey_id', 'binding_id', 'binding_revision', 'game', 'release',
              'save_identity', 'character_identity', 'save_slot',
              'existing_lock_commitment', 'preserve_existing_locks'}
    if not isinstance(data, dict):
        raise TrackerError('invalid_request')
    exact_fields(data, fields, fields)
    identifier(data['journey_id']); identifier(data['binding_id'])
    for name, size in (('binding_revision', 64), ('save_identity', 64),
                       ('character_identity', 32), ('existing_lock_commitment', 64)):
        if not isinstance(data[name], str) or not re.fullmatch('[a-f0-9]{'+str(size)+'}', data[name]):
            raise TrackerError('invalid_request')
    if (data['game'] not in ('err', 'elden_ring') or type(data['save_slot']) is not int
            or not 0 <= data['save_slot'] <= 9 or data['preserve_existing_locks'] is not True):
        raise TrackerError('invalid_request')


def begin(db, principal, data, operation_key, *, now=None):
    from . import enrollment
    now = int(time.time()) if now is None else now
    operation_key = enrollment.key(operation_key)
    _grant(db, principal.owner, principal.grant, now)
    _payload(data)
    journey = enrollment._owned(db, principal.owner, data['journey_id'])
    binding = _binding(db, principal.owner, data['journey_id'], data['binding_id'], lock=True)
    if binding['source_id'] != journey['id'] or binding['game'] != reads._journey_game(journey):
        raise TrackerError('not_found', status=404)
    fingerprint = reads.revision(data)
    old = db.execute(select(s.requests).where(s.requests.c.owner_id == principal.owner,
        s.requests.c.grant_id == principal.grant, s.requests.c.operation_key == operation_key)).mappings().first()
    if old:
        if old['request_digest'] != fingerprint:
            raise TrackerError('idempotency_conflict', status=409)
        if json.loads(binding['release_json']) != enrollment.release(binding['game']):
            raise TrackerError('release_changed', status=409)
        if old['status'] != 'consumed':
            _context(binding, old, journey)
        elif binding['grant_id'] != principal.grant or binding['revision'] != json.loads(old['receipt_json'])['binding_revision']:
            raise TrackerError('recovery_context_changed', status=409)
        return response(old, now)
    if binding['grant_id'] == principal.grant:
        raise TrackerError('already_bound_to_this_grant', status=409)
    if (binding['revision'] != data['binding_revision'] or binding['game'] != data['game']
            or json.loads(binding['release_json']) != data['release']
            or data['release'] != enrollment.release(data['game'])):
        raise TrackerError('recovery_context_changed', status=409)
    claim = json.loads(binding['claim_json'])
    if any(data[name] != claim.get(name) for name in
           ('save_identity', 'character_identity', 'save_slot', 'existing_lock_commitment', 'preserve_existing_locks')):
        raise TrackerError('claims_mismatch', status=409)
    values = dict(id=opaque(), owner_id=principal.owner, grant_id=principal.grant,
        old_grant_id=binding['grant_id'], journey_id=binding['journey_id'], binding_id=binding['id'],
        binding_revision=binding['revision'], journey_revision=enrollment._revision(journey),
        release_json=binding['release_json'], request_digest=fingerprint, operation_key=operation_key,
        status='pending', created_at=now, expires_at=now+TTL, approved_at=None)
    try:
        with db.begin_nested():
            db.execute(insert(s.requests).values(**values))
    except IntegrityError:
        raise TrackerError('idempotency_conflict', status=409) from None
    service.audit(db, 'recovery_begin', 'allow', 'pending_owner_review', owner=principal.owner, grant=principal.grant)
    return response(values, now)


def get(db, principal, request_id, *, now=None):
    from . import enrollment
    now = int(time.time()) if now is None else now
    _grant(db, principal.owner, principal.grant, now)
    row = _request(db, principal.owner, request_id, principal.grant)
    journey = enrollment._owned(db, principal.owner, row['journey_id'])
    binding = _binding(db, principal.owner, row['journey_id'], row['binding_id'], lock=True)
    if row['status'] != 'consumed':
        _context(binding, row, journey)
    elif (binding['grant_id'] != principal.grant or binding['revision'] != json.loads(row['receipt_json'])['binding_revision']
          or json.loads(binding['release_json']) != enrollment.release(binding['game'])):
        raise TrackerError('recovery_context_changed', status=409)
    return response(row, now, private_get=True)


def review(db, owner, request_id, decision=None, *, now=None):
    from . import enrollment
    from .schema import grants
    now = int(time.time()) if now is None else now
    initial = _request(db, owner, request_id)
    grant = _grant(db, owner, initial['grant_id'], now)
    journey = enrollment._owned(db, owner, initial['journey_id'])
    binding = _binding(db, owner, initial['journey_id'], initial['binding_id'], lock=True)
    row = _request(db, owner, request_id, lock=True)
    _context(binding, row, journey)
    if row['status'] != 'pending' or row['expires_at'] <= now:
        raise TrackerError('request_not_pending', status=409)
    if decision is not None:
        if decision not in ('approve', 'deny'):
            raise TrackerError('invalid_request')
        db.execute(update(s.requests).where(s.requests.c.id == row['id']).values(
            status='approved' if decision == 'approve' else 'denied',
            approved_at=now if decision == 'approve' else None,
            expires_at=min(row['created_at']+2*TTL, now+TTL)))
        service.audit(db, 'recovery_human_review', 'allow', decision, owner=owner, grant=grant['id'])
    # Label only, never require the old grant to be active or expose its credentials.
    old_name = db.execute(select(grants.c.device_name).where(grants.c.id == row['old_grant_id'],
        grants.c.owner_id == owner)).scalar_one_or_none()
    return {'request_id': row['id'], 'journey_name': journey['build_name'], 'game': binding['game'],
            'release': json.loads(binding['release_json']), 'old_device_name': old_name or 'Previous installation',
            'new_device_name': grant['device_name'], 'claim': json.loads(binding['claim_json'])}


def consume(db, principal, request_id, data, operation_key, *, now=None):
    from . import enrollment, enrollment_schema, gameplay, gameplay_schema
    now = int(time.time()) if now is None else now
    operation_key = enrollment.key(operation_key)
    fields = {'approval_permit', 'existing_lock_commitment', 'preserved_existing_locks'}
    if not isinstance(data, dict):
        raise TrackerError('invalid_request')
    exact_fields(data, fields, fields)
    if data['preserved_existing_locks'] is not True or any(
            not isinstance(data[name], str) or not re.fullmatch('[a-f0-9]{64}', data[name])
            for name in ('approval_permit', 'existing_lock_commitment')):
        raise TrackerError('invalid_request')
    _grant(db, principal.owner, principal.grant, now)
    initial = _request(db, principal.owner, request_id, principal.grant)
    # Global order: new grant, parent Journey, binding, recovery request, gameplay state.
    journey = enrollment._owned(db, principal.owner, initial['journey_id'])
    binding = _binding(db, principal.owner, initial['journey_id'], initial['binding_id'], lock=True)
    row = _request(db, principal.owner, request_id, principal.grant, lock=True)
    fingerprint = reads.revision(data)
    if row['status'] == 'consumed':
        receipt = json.loads(row['receipt_json'])
        if (row['consume_key'] == operation_key and row['consume_digest'] == fingerprint
                and binding['grant_id'] == principal.grant and binding['revision'] == receipt['binding_revision']
                and json.loads(binding['release_json']) == enrollment.release(binding['game'])):
            return receipt
        raise TrackerError('already_consumed', status=409)
    _context(binding, row, journey)
    if row['status'] != 'approved' or row['expires_at'] <= now:
        raise TrackerError('approval_unavailable', status=409)
    if not hmac.compare_digest(_permit(row), data['approval_permit']):
        raise TrackerError('invalid_approval', status=403)
    if data['existing_lock_commitment'] != json.loads(binding['claim_json'])['existing_lock_commitment']:
        raise TrackerError('claims_mismatch', status=409)
    new_revision = reads.revision({'recovery': row['id'], 'previous': binding['revision'], 'grant': principal.grant})
    receipt = {'schema': 'questlog.tracker-recovery-receipt.v1', 'request_id': row['id'],
        'journey_id': row['journey_id'], 'binding_id': binding['id'], 'binding_revision': new_revision,
        'game': binding['game'], 'release': json.loads(binding['release_json']),
        'recovered_at': reads.timestamp(now), 'state': 'disarmed',
        'existing_locks_preserved': True, 'legacy_migration_verified': False,
        'tracking_activated': False}
    # Nested atomic unit also protects direct callers that catch an error; wrapper
    # final authorization must still occur before the OUTER transaction commits.
    try:
        with db.begin_nested():
            changed = db.execute(update(enrollment_schema.bindings).where(
                enrollment_schema.bindings.c.id == binding['id'],
                enrollment_schema.bindings.c.owner_id == principal.owner,
                enrollment_schema.bindings.c.grant_id == row['old_grant_id'],
                enrollment_schema.bindings.c.revision == row['binding_revision']).values(
                    grant_id=principal.grant, revision=new_revision))
            if changed.rowcount != 1:
                raise TrackerError('recovery_context_changed', status=409)
            state = db.execute(select(gameplay_schema.state).where(
                gameplay_schema.state.c.binding_id == binding['id'],
                gameplay_schema.state.c.owner_id == principal.owner).with_for_update()).mappings().first()
            if state:
                if state['source_id'] != binding['source_id'] or state['journey_id'] != binding['journey_id']:
                    raise TrackerError('recovery_context_changed', status=409)
                state = gameplay.advance(dict(state), now*1000)
                state.update(mode='disarmed', game_running=False, epoch=opaque(),
                    last_seen_ms=0, accounted_ms=now*1000, sitting_epoch_ms=now*1000,
                    life_epoch_ms=now*1000, pulse_sequence=0, pulse_digest=None,
                    pulse_reply=None, last_changes='[]', version=state['version']+1)
                gameplay._persist(db, state, dict(journey))
            db.execute(update(s.requests).where(s.requests.c.id == row['id']).values(
                status='consumed', consumed_at=now, consume_key=operation_key,
                consume_digest=fingerprint, receipt_json=json.dumps(receipt, sort_keys=True)))
            _grant(db, principal.owner, principal.grant, now)
            service.audit(db, 'recovery_consume', 'allow', 'transferred_disarmed',
                          owner=principal.owner, grant=principal.grant, request_id=row['id'])
    except IntegrityError:
        raise TrackerError('idempotency_conflict', status=409) from None
    return receipt
