"""Versioned setup over the existing private Tracker enrollment services."""
import json
import re
import time
from uuid import uuid4

from sqlalchemy import BigInteger, Boolean, Column, Index, MetaData, String, Table, Text, insert, inspect, select, text, update

from . import enrollment, enrollment_schema, gameplay, reads, schema, service
from .protocol import (ENROLLMENT_SCOPE, PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE,
                       TrackerError, exact_fields, identifier, opaque, purpose_hash)
from questlog_ffxiv_journeys import collections_pilot, schema as ffxiv_schema, service as ffxiv

ROOT = '/api/v1/alfador-tracker/setup/'
BROWSER = '/alfador-tracker/setup/'
TTL = 300
CATEGORIES = {
    'ffxiv': ('quests', 'duties', 'collections', 'session_time'),
    'elden_ring': ('deaths', 'boss_progress', 'session_time'),
    'err': ('deaths', 'boss_progress', 'session_time'),
}
SOULS_PROOF_FIELDS = ('save_identity', 'character_identity', 'save_slot', 'existing_lock_commitment')
REQUIRED = {game: {PLAY_CONTROL_SCOPE, PLAY_PROGRESS_SCOPE} |
            ({PLAY_DEATH_SCOPE} if game != 'ffxiv' else set()) for game in CATEGORIES}
metadata = MetaData()
options = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_bin'}
proofs = Table(
    'web_at_tracking_setup_proofs', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('grant_id', String(64), nullable=False), Column('game', String(24), nullable=False),
    Column('journey_id', String(64)), Column('claim', Text, nullable=False),
    Column('expires_at', BigInteger, nullable=False), Index('ix_at_setup_proof_expiry', 'expires_at'),
    **options,
)
operations = Table(
    'web_at_tracking_setup_ops', metadata,
    Column('grant_id', String(64), primary_key=True), Column('operation_id', String(36), primary_key=True),
    Column('owner_id', BigInteger, nullable=False), Column('game', String(24), nullable=False),
    Column('journey_id', String(64)), Column('proof_id', String(64), nullable=False),
    Column('proof_key', String(64), nullable=False), Column('request_digest', String(64), nullable=False),
    Column('binding_key', String(64)), Column('enrollment_id', String(64)),
    Column('state', String(24), nullable=False), Column('collection_disclosed', Boolean, nullable=False),
    Column('review_id', String(36), nullable=False, unique=True),
    Column('expires_at', BigInteger, nullable=False),
    Index('ix_at_setup_scope', 'grant_id', 'game', 'journey_id', 'state'),
    **options,
)


def require(condition, code='invalid_request', status=400):
    if not condition:
        raise TrackerError(code, status=status)


def tag(kind):
    return f'questlog.tracking-setup.{kind}.v1'


def ready(db):
    current = inspect(db.connection())
    return all(current.has_table(item.name) for item in metadata.sorted_tables)


def check_ready(db):
    require(ready(db), 'not_found', 404)


def manifest(db):
    check_ready(db)
    return {'schema': tag('manifest'), 'begin': ROOT, 'status': ROOT + '{operation_id}/',
            'games': {game: list(categories) for game, categories in CATEGORIES.items()}}


def game_value(value):
    require(type(value) is str and value in CATEGORIES)
    return value


def opaque_reference(value):
    require(type(value) is str)
    return identifier(value)


def request_values(data):
    fields = {'schema', 'game', 'journey_id', 'operation_id', 'proof_reference'}
    exact_fields(data, fields, fields)
    require(data['schema'] == tag('request'))
    game_value(data['game'])
    operation_id(data['operation_id'])
    opaque_reference(data['proof_reference'])
    if data['journey_id'] is not None:
        opaque_reference(data['journey_id'])


def operation_id(value):
    require(type(value) is str and re.fullmatch(
        r'[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}', value))
    return value


def grant(db, owner, grant_id, game, now):
    current = enrollment._grant(db, owner, grant_id, now)
    policy = service.policy(db, owner=owner, current=True)
    require(REQUIRED[game] <= set(policy['scopes'].split()), 'tracking_bundle_unavailable', 403)
    if game == 'ffxiv':
        ffxiv.policy(db, owner)
    else:
        require(gameplay.enabled(db), 'gameplay_disabled', 403)
    return current


def _canonical_ffxiv(db, row):
    if row['source_id'] is None or db.execute(text(
        "SELECT 1 FROM sl_collection_sessions WHERE id=:id AND user_id=:owner AND game='ffxiv' "
        "AND ended_at IS NULL AND COALESCE(is_archived,0)!=2"
    ), {'id': row['source_id'], 'owner': row['owner_id']}).first() is None:
        raise TrackerError('journey_ineligible', status=409)


def _saved_build(db, owner, game, build_id):
    mapping = reads._resource(db, owner, 'build', build_id)
    require(mapping['game'] == game, 'not_found', 404)
    table = reads.TABLES[game]
    row = db.execute(text(f'SELECT id, name FROM {table} WHERE id=:id AND user_id=:owner'),
                     {'id': mapping['source_id'], 'owner': owner}).mappings().first()
    require(row is not None, 'not_found', 404)
    return row


def _create_souls_journey(db, owner, game, claim, now):
    from app.questlog_web.views_soulslike import (
        _insert_desktop_journey, _locked_build_journey, _merge_linked_err_fortunes, sanitize_text,
    )

    build = _saved_build(db, owner, game, claim['build_id'])
    mode = 'err' if game == 'err' else 'vanilla'
    old = _locked_build_journey(db, user_id=owner, game='elden_ring', game_mode=mode, build_id=build['id'])
    require(old is None, 'build_already_connected', 409)
    items = _merge_linked_err_fortunes(db, [], build['id'], owner, mode)
    source, _ = _insert_desktop_journey(
        db, user_id=owner, game='elden_ring', game_mode=mode, build_id=build['id'],
        build_name=sanitize_text(str(build['name'] or '')[:200]) or 'Saved build',
        spoiler_mode='region', session_type='run', timing_mode='listener',
        is_hardcore=0, is_public=0, items=items, now=now, token=opaque())
    return reads.resource_id(db, owner, 'journey', game, source)


def _ffxiv_handover_key(db, row, current_grant, claim):
    require(current_grant is not None and row['character_commitment'] == claim['character_commitment'],
            'tracking_recovery_required', 409)
    require(REQUIRED['ffxiv'] <= set(current_grant['scopes'].split()), 'insufficient_scope', 403)
    grants = schema.grants
    same_installation = db.execute(select(grants.c.id).where(
        grants.c.id == row['grant_id'], grants.c.owner_id == row['owner_id'],
        grants.c.client_id == current_grant['client_id'], grants.c.audience == current_grant['audience'],
        grants.c.installation_id == current_grant['installation_id'],
        grants.c.created_at < current_grant['created_at'],
    )).scalar_one_or_none()
    require(same_installation is not None, 'tracking_recovery_required', 409)
    identity = [row['id'], row['source_id'], row['character_commitment'], row['grant_id']]
    previous = claim.get('previous_binding')
    if previous and not previous.startswith('v2:'):
        # Existing pending proofs retain their original revision check until expiry.
        return purpose_hash('tracker-ffxiv-handover',
                            ffxiv.encode([*identity, row['revision'], current_grant['id']]))
    return 'v2:' + purpose_hash('tracker-ffxiv-handover',
                                ffxiv.encode([row['owner_id'], *identity, current_grant['id']]))


def _binding(db, owner, grant_id, game, journey, claim, *, current_grant=None):
    if game == 'ffxiv':
        match = db.execute(select(ffxiv_schema.journeys.c.id).where(
            ffxiv_schema.journeys.c.owner_id == owner,
            ffxiv_schema.journeys.c.character_commitment == claim['character_commitment']
        ).limit(2)).scalars().all()
        if journey is None:
            require(not match, 'existing_character_journey', 409)
            return None, claim['name'], None
        row = ffxiv.owned(db, owner, journey, lock=True)
        _canonical_ffxiv(db, row)
        require(not any(identity != journey for identity in match), 'existing_character_journey', 409)
        require(row['character_commitment'] in (None, claim['character_commitment']), 'not_found', 404)
        if row['grant_id'] not in (None, grant_id):
            return None, row['name'], _ffxiv_handover_key(db, row, current_grant, claim)
        require(row['grant_id'] is None or row['character_commitment'] == claim['character_commitment'],
                'tracking_recovery_required', 409)
        key = [row['id'], row['source_id'], row['character_commitment']] if row['grant_id'] else None
        name = row['name']
    else:
        if journey is None:
            build = _saved_build(db, owner, game, claim['build_id'])
            match = db.execute(select(enrollment_schema.bindings.c.id).where(
                enrollment_schema.bindings.c.owner_id == owner, enrollment_schema.bindings.c.game == game,
                enrollment_schema.bindings.c.save_digest == claim['save_identity'],
                enrollment_schema.bindings.c.save_slot == claim['save_slot']).limit(1)).first()
            require(not match, 'existing_save_journey', 409)
            return None, str(build['name'] or ''), None
        row = enrollment._owned(db, owner, journey)
        require(reads._journey_game(row) == game, 'not_found', 404)
        binding = db.execute(select(enrollment_schema.bindings).where(
            enrollment_schema.bindings.c.owner_id == owner,
            enrollment_schema.bindings.c.source_id == row['id']
        ).with_for_update()).mappings().first()
        name = row['build_name']
        key = None
        if binding:
            from .release_transition import binding_release_mode
            from .unlink import is_unlinked
            old = json.loads(binding['claim_json'])
            require(binding['game'] == game and binding['journey_id'] == journey
                    and all(old.get(field) == claim[field] for field in SOULS_PROOF_FIELDS), 'not_found', 404)
            if not is_unlinked(db, binding):
                require(binding['grant_id'] == grant_id, 'tracking_recovery_required', 409)
                require(binding_release_mode(db, binding) is not None, 'release_changed', 409)
                key = [binding['id'], binding['source_id'], binding['save_digest'],
                       binding['character_digest'], binding['save_slot']]
    return (binding_fingerprint(key) if key else None), str(name or ''), None


def issue_proof(db, principal, data, now=None):
    now = int(time.time()) if now is None else now
    check_ready(db)
    fields = {'schema', 'game', 'journey_id', 'evidence'}
    exact_fields(data, fields, fields)
    require(data['schema'] == tag('proof-request') and isinstance(data['evidence'], dict))
    game, journey = game_value(data['game']), data['journey_id']
    if journey is not None:
        opaque_reference(journey)
    current_grant = grant(db, principal.owner, principal.grant, game, now)
    evidence = data['evidence']
    if game == 'ffxiv':
        fields = {'name', 'character_label', 'character_commitment'}
        exact_fields(evidence, fields, fields)
        evidence = {'name': ffxiv.text(evidence['name'], 100), 'character_label': ffxiv.text(evidence['character_label'], 80),
                    'character_commitment': ffxiv.token(evidence['character_commitment'], r'[a-f0-9]{64}')}
    else:
        require('game' not in evidence and 'journey_id' not in evidence)
        evidence = {**evidence, 'game': game, 'journey_id': journey}
        build_id = evidence.pop('build_id', None)
        require((build_id is not None) == (journey is None), 'saved_build_journey_required', 409)
        enrollment._payload(evidence, allow_new=True)
        if build_id is not None:
            evidence['build_id'] = opaque_reference(build_id)
    _, _, handover = _binding(db, principal.owner, principal.grant, game, journey, evidence,
                              current_grant=current_grant)
    if handover:
        evidence['previous_binding'] = handover
    proof = opaque()
    db.execute(insert(proofs).values(id=proof, owner_id=principal.owner, grant_id=principal.grant,
                                   game=game, journey_id=journey, claim=ffxiv.encode(evidence),
                                   expires_at=now+TTL))
    return {'schema': tag('proof-receipt'), 'proof_reference': proof, 'expires_at': now+TTL}


def _proof(db, row, *, pending_at=None):
    proof = db.execute(select(proofs).where(proofs.c.id == row['proof_id'],
        proofs.c.owner_id == row['owner_id'], proofs.c.grant_id == row['grant_id'],
        proofs.c.game == row['game'])).mappings().first()
    require(proof is not None, 'not_found', 404)
    if pending_at is not None:
        require(pending_at < proof['expires_at'], 'tracking_proof_expired', 409)
    return json.loads(proof['claim'])


def _has_collections(db, owner, journey):
    return bool(journey and collections_pilot.tables_available(db) and db.execute(
        select(collections_pilot.pilot.c.journey_id).where(collections_pilot.pilot.c.owner_id == owner)
    ).scalar_one_or_none() == journey)


def _categories(db, row):
    result = dict.fromkeys(CATEGORIES[row['game']], 'supported')
    journey = row['journey_id']
    if row['game'] == 'ffxiv':
        if not row['collection_disclosed'] or not _has_collections(db, row['owner_id'], journey):
            result['collections'] = 'unavailable'
    elif journey:
        current = db.execute(select(enrollment_schema.bindings).where(
            enrollment_schema.bindings.c.owner_id == row['owner_id'],
            enrollment_schema.bindings.c.journey_id == journey)).mappings().first()
        if current:
            from .release_transition import binding_release_mode
            if binding_release_mode(db, current) == 'timing_only':
                result['boss_progress'] = 'unavailable'
    return result


def _receipt(db, row):
    active = row['state'] == 'active'
    return {'schema': tag('receipt'), 'game': row['game'], 'journey_id': row['journey_id'],
            'operation_id': row['operation_id'], 'categories': _categories(db, row),
            'state': 'active' if active else 'pending_review',
            'review_path': None if active else BROWSER + row['review_id'] + '/'}


def _operation(db, principal, operation, *, lock=False):
    query = select(operations).where(operations.c.grant_id == principal.grant,
        operations.c.owner_id == principal.owner, operations.c.operation_id == operation_id(operation))
    return db.execute(query.with_for_update() if lock else query).mappings().first()


def _current(db, row, now):
    current_grant = grant(db, row['owner_id'], row['grant_id'], row['game'], now)
    require(row['state'] != 'denied', 'tracking_setup_denied', 409)
    if row['state'] != 'active':
        require(now < row['expires_at'], 'tracking_proof_expired', 409)
    claim = _proof(db, row, pending_at=now if row['state'] != 'active' else None)
    key, name, handover = _binding(db, row['owner_id'], row['grant_id'], row['game'], row['journey_id'], claim,
                                   current_grant=current_grant)
    if row['state'] == 'active':
        require(key and key == row['binding_key'], 'tracking_binding_changed', 409)
    else:
        require(handover == claim.get('previous_binding'), 'tracking_binding_changed', 409)
    return claim, key, name


def begin(db, principal, data, now=None):
    now = int(time.time()) if now is None else now
    check_ready(db)
    request_values(data)
    game, journey = data['game'], data['journey_id']
    service.account(db, principal.owner, lock=True)
    current_grant = grant(db, principal.owner, principal.grant, game, now)
    previous = _operation(db, principal, data['operation_id'])
    digest = reads.revision(data)
    if previous:
        require(previous['request_digest'] == digest, 'idempotency_conflict', 409)
        _current(db, previous, now)
        return _receipt(db, previous)
    proof = db.execute(select(proofs).where(proofs.c.id == data['proof_reference'],
        proofs.c.owner_id == principal.owner, proofs.c.grant_id == principal.grant,
        proofs.c.game == game)).mappings().first()
    require(proof is not None and proof['journey_id'] == journey, 'not_found', 404)
    require(now < proof['expires_at'], 'tracking_proof_expired', 409)
    claim = json.loads(proof['claim'])
    binding, _, handover = _binding(db, principal.owner, principal.grant, game, journey, claim,
                                    current_grant=current_grant)
    require(handover == claim.get('previous_binding'), 'tracking_binding_changed', 409)
    proof_key = purpose_hash('tracker-setup-proof', ffxiv.encode({
        'game': game, 'journey': journey, 'build': claim.get('build_id'),
        'identity': [claim['character_commitment']] if game == 'ffxiv' else [claim[k] for k in SOULS_PROOF_FIELDS],
    }))
    matching = (operations.c.grant_id == current_grant['id'], operations.c.game == game,
                operations.c.journey_id == journey)
    collections = game == 'ffxiv' and _has_collections(db, principal.owner, journey)
    approved = select(operations.c.operation_id).where(
        *matching, operations.c.state == 'active', operations.c.binding_key == binding)
    if collections:
        approved = approved.where(operations.c.collection_disclosed.is_(True))
    existing_approval = binding and db.execute(approved.limit(1)).first()
    disclosure_covered = not collections and REQUIRED[game] <= set(current_grant['scopes'].split())
    active = bool(binding and (disclosure_covered or existing_approval))
    if not active:
        require(db.execute(select(operations.c.operation_id).where(*matching,
            operations.c.proof_key == proof_key, operations.c.state.in_(('pending_review', 'native_confirmation')),
            operations.c.expires_at > now).limit(1)).first() is None, 'tracking_review_already_pending', 409)
    row = dict(grant_id=principal.grant, owner_id=principal.owner, game=game, journey_id=journey,
               proof_id=proof['id'], proof_key=proof_key, request_digest=digest, binding_key=binding,
               operation_id=data['operation_id'], review_id=str(uuid4()), enrollment_id=None,
               state='active' if active else 'pending_review', collection_disclosed=collections,
               expires_at=proof['expires_at'])
    db.execute(insert(operations).values(**row))
    return _receipt(db, row)


def status(db, principal, operation, now=None):
    now = int(time.time()) if now is None else now
    check_ready(db)
    row = _operation(db, principal, operation)
    require(row is not None, 'not_found', 404)
    _current(db, row, now)
    return _receipt(db, row)


def ffxiv_binding(db, principal, operation, now=None):
    """Read the canonical link for this exact setup, never issue a new one."""
    now = int(time.time()) if now is None else now
    check_ready(db)
    row = _operation(db, principal, operation)
    require(row is not None and row['game'] == 'ffxiv', 'not_found', 404)
    require(row['state'] == 'active', 'tracking_binding_not_ready', 409)
    claim, _, _ = _current(db, row, now)
    links = ffxiv_schema.links
    candidates = db.execute(select(links.c.id, links.c.created_at, links.c.claim).where(
        links.c.owner_id == principal.owner, links.c.grant_id == principal.grant,
        links.c.journey_id == row['journey_id'], links.c.status == 'approved',
    ).order_by(links.c.created_at.desc()).limit(2)).mappings().all()
    require(candidates, 'tracking_binding_unavailable', 409)
    link = candidates[0]
    if row['enrollment_id'] is None:
        # Recovery for older setup receipts is safe only with one exact match.
        require(len(candidates) == 1, 'tracking_binding_unavailable', 409)
    else:
        require(link['id'] == row['enrollment_id'] and
                (len(candidates) == 1 or link['created_at'] > candidates[1]['created_at']),
                'tracking_binding_changed', 409)
    require(json.loads(link['claim'])['character_commitment'] == claim['character_commitment'],
            'tracking_binding_changed', 409)
    return {'schema': tag('ffxiv-binding'), 'game': 'ffxiv', 'operation_id': row['operation_id'],
            'journey_id': row['journey_id'], 'link_id': link['id'],
            'character_commitment': claim['character_commitment'], 'device_grant_id': principal.grant}


def _update(db, row, **changes):
    db.execute(update(operations).where(operations.c.grant_id == row['grant_id'],
        operations.c.operation_id == row['operation_id']).values(**changes))
    return {**row, **changes}


def _approve_ffxiv_handover(db, row, current_grant, claim, now):
    journey = ffxiv.owned(db, row['owner_id'], row['journey_id'], lock=True)
    require(_ffxiv_handover_key(db, journey, current_grant, claim) == claim['previous_binding'],
            'tracking_binding_changed', 409)
    journeys = ffxiv_schema.journeys
    changed = db.execute(update(journeys).where(
        journeys.c.id == journey['id'], journeys.c.owner_id == journey['owner_id'],
        journeys.c.grant_id == journey['grant_id'], journeys.c.revision == journey['revision'],
    ).values(grant_id=row['grant_id'], revision=journey['revision'] + 1))
    require(changed.rowcount == 1, 'tracking_binding_changed', 409)
    link_id = opaque()
    db.execute(insert(ffxiv_schema.links).values(
        id=link_id, owner_id=row['owner_id'], grant_id=row['grant_id'], journey_id=journey['id'],
        claim=ffxiv.encode({key: journey[key] for key in ('name', 'character_label', 'character_commitment')}
                           | {'journey_id': journey['id']}),
        status='approved', created_at=now, expires_at=now + TTL,
    ))
    service.audit(db, 'ffxiv_link_review', 'allow', 'same_installation_handover',
                  owner=row['owner_id'], grant=row['grant_id'], now=now)
    return link_id


def review(db, owner, review_id, decision=None, now=None):
    now = int(time.time()) if now is None else now
    check_ready(db)
    selector = (operations.c.owner_id == owner, operations.c.review_id == operation_id(review_id))
    row = db.execute(select(operations).where(*selector)).mappings().first()
    require(row is not None, 'not_found', 404)
    service.account(db, owner, lock=True)
    current_grant = grant(db, owner, row['grant_id'], row['game'], now)
    row = db.execute(select(operations).where(*selector).with_for_update()).mappings().one()
    claim, binding, name = _current(db, row, now)
    if decision == 'deny':
        require(row['state'] == 'pending_review', 'tracking_setup_not_pending', 409)
        row = _update(db, row, state='denied')
    elif decision == 'approve':
        require(row['state'] == 'pending_review', 'tracking_setup_not_pending', 409)
        if row['game'] == 'ffxiv' and not binding:
            if claim.get('previous_binding'):
                row = {**row, 'enrollment_id': _approve_ffxiv_handover(db, row, current_grant, claim, now)}
            else:
                principal = service.Principal(owner, row['grant_id'], frozenset(current_grant['scopes'].split()), '', '')
                link = ffxiv.begin_link(db, principal, {**claim, 'journey_id': row['journey_id']}, now)
                approved = ffxiv.review(db, owner, link['id'], 'approve', now)
                row = {**row, 'journey_id': approved['journey_id'], 'enrollment_id': approved['id']}
            binding, _, _ = _binding(db, owner, row['grant_id'], row['game'], row['journey_id'], claim)
        if binding:
            row = _update(db, row, state='active', journey_id=row['journey_id'],
                          binding_key=binding, enrollment_id=row['enrollment_id'])
        else:
            enrollment_id = None
            if row['journey_id'] is not None:
                principal = service.Principal(owner, row['grant_id'], frozenset(current_grant['scopes'].split()), '', '')
                request = enrollment.begin(db, principal, claim, row['review_id'], now=now)
                enrollment.review(db, owner, request['id'], 'approve', now=now)
                enrollment_id = request['id']
            row = _update(db, row, state='native_confirmation', enrollment_id=enrollment_id)
        service.audit(db, 'tracking_setup_review', 'allow', decision, owner=owner, grant=row['grant_id'], now=now)
    elif decision is not None:
        raise TrackerError('invalid_request')
    return {'state': row['state'], 'game': row['game'], 'journey_name': name,
            'handover': bool(claim.get('previous_binding')),
            'character_label': claim['character_label'], 'device_name': current_grant['device_name'],
            'categories': _categories(db, row)}


def complete(db, principal, operation, data, now=None):
    now = int(time.time()) if now is None else now
    check_ready(db)
    fields = {'schema', 'existing_lock_commitment', 'preserved_existing_locks'}
    exact_fields(data, fields, fields)
    require(data['schema'] == tag('complete-request') and data['preserved_existing_locks'] is True)
    row = _operation(db, principal, operation)
    require(row is not None, 'not_found', 404)
    service.account(db, row['owner_id'], lock=True)
    grant(db, row['owner_id'], row['grant_id'], row['game'], now)
    row = _operation(db, principal, operation, lock=True)
    claim, _, _ = _current(db, row, now)
    require(row['game'] != 'ffxiv', 'not_found', 404)
    require(data['existing_lock_commitment'] == claim['existing_lock_commitment'], 'lock_commitment_mismatch', 409)
    if row['state'] == 'active':
        return _receipt(db, row)
    require(row['state'] == 'native_confirmation', 'tracking_setup_not_pending', 409)
    if row['journey_id'] is None:
        journey = _create_souls_journey(db, principal.owner, row['game'], claim, now)
        enrollment_claim = {key: value for key, value in claim.items() if key != 'build_id'}
        request = enrollment.begin(db, principal, {**enrollment_claim, 'journey_id': journey},
                                   row['review_id'], now=now)
        enrollment.review(db, principal.owner, request['id'], 'approve', now=now)
        row = {**row, 'journey_id': journey, 'enrollment_id': request['id']}
    native = enrollment.get(db, principal, row['enrollment_id'], now=now)
    enrollment.consume(db, principal, row['enrollment_id'], {
        'approval_permit': native['approval_permit'], 'existing_lock_commitment': data['existing_lock_commitment'],
        'preserved_existing_locks': True,
    }, row['review_id'], now=now)
    binding, _, _ = _binding(db, row['owner_id'], row['grant_id'], row['game'], row['journey_id'], claim)
    require(binding, 'tracking_binding_changed', 409)
    return _receipt(db, _update(db, row, state='active', binding_key=binding,
                                journey_id=row['journey_id'], enrollment_id=row['enrollment_id']))


def scoped_play(db, owner, grant_id, game, journey, now, *, binding_key, collection=False):
    """Use a reviewed setup only for its exact surviving native binding."""
    if game not in CATEGORIES or not binding_key or not ready(db):
        return frozenset()
    approval = select(operations.c.operation_id).where(
        operations.c.owner_id == owner, operations.c.grant_id == grant_id,
        operations.c.game == game, operations.c.journey_id == journey,
        operations.c.binding_key == binding_key, operations.c.state == 'active')
    if collection:
        approval = approval.where(operations.c.collection_disclosed.is_(True))
    if not db.execute(approval.limit(1)).first():
        return frozenset()
    grant(db, owner, grant_id, game, now)
    return frozenset(REQUIRED[game])


def binding_fingerprint(parts):
    return purpose_hash('tracker-setup-binding', ffxiv.encode(parts))


def reconnect(db, principal, operation, data, now=None):
    from questlog_ffxiv_journeys import state as ffxiv_state

    now = int(time.time()) if now is None else now
    check_ready(db)
    fields = {'schema', 'operation_id', 'proof_reference', 'generation'}
    exact_fields(data, fields, fields)
    require(data['schema'] == tag('reconnect-request'))
    operation_id(data['operation_id'])
    opaque_reference(data['proof_reference'])
    row = _operation(db, principal, operation)
    require(row is not None and row['state'] == 'active', 'not_found', 404)
    grant(db, principal.owner, principal.grant, row['game'], now)
    claim = _proof(db, {**row, 'proof_id': data['proof_reference']}, pending_at=now)
    proof = db.execute(select(proofs.c.journey_id).where(
        proofs.c.id == data['proof_reference'])).scalar_one()
    require(proof == row['journey_id'], 'not_found', 404)
    binding, _, _ = _binding(db, row['owner_id'], row['grant_id'], row['game'], row['journey_id'], claim)
    require(binding and binding == row['binding_key'], 'tracking_binding_changed', 409)
    journey = row['journey_id']
    if row['game'] == 'ffxiv':
        generation = ffxiv.token(data['generation'], r'[a-f0-9]{32}')
        source = ffxiv.owned(db, row['owner_id'], journey, lock=True)
        value = json.loads(source['state'])
        if value['status'] == 'tracking' and now < ffxiv_state.source_deadline(value):
            return ffxiv.output(source, now)
        require(value['status'] == 'tracking' or value.get('tracking_auto_wait') is True
                or value['accounted_at'] == 0, 'explicit_resume_required', 409)
        return ffxiv.control(db, principal, journey, {
            'expected_revision': source['revision'], 'operation_id': data['operation_id'],
            'action': 'resume', 'generation': generation,
        }, now)

    require(data['generation'] is None)
    millis = now * 1000
    bound, parent, state = gameplay._authorize(db, principal, journey, PLAY_CONTROL_SCOPE)
    if state is not None:
        require(state['mode'] == 'running', 'explicit_resume_required', 409)
        if millis - state['last_seen_ms'] <= gameplay.GRACE_MS:
            return gameplay.projection(bound, parent, state, millis)
    return gameplay.control(db, principal, journey, {
        'game': bound['game'], 'release': json.loads(bound['release_json']),
        'binding_id': bound['id'], 'binding_revision': bound['revision'],
        'expected_revision': gameplay._revision(state, bound, parent),
        'action': 'start' if state is None else 'resume',
    }, data['operation_id'], now=millis, auto_reconnect=True)
