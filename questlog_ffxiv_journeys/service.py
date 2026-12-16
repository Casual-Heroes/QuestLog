"""Owner-bound FFXIV persistence. All mutations run in the caller's transaction.

The independent Tracker grant is necessary but not sufficient for ingestion:
this extension also requires a separate exact-character browser-approved link.
No AI/Core credential, existing ER binding or name matching grants this authority.
"""
import hashlib
import json
import re
import time
from uuid import UUID

from sqlalchemy import select, insert, update, func, text as sqltext
from app.alfador_tracker import service as auth, schema as a
from app.alfador_tracker.protocol import (TrackerError, SCOPES, ENROLLMENT_SCOPE,
    PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE, CLIENT, AUDIENCE, opaque)
from . import labels, schema as s, state, watchlist_progress

ROOT = '/api/v1/alfador-tracker/ffxiv/'
GAMEPLAY_REQUIRED = (PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE)


def require(ok, code='invalid_request', status=400):
    if not ok:
        raise TrackerError(code, status=status)


def exact(value, fields):
    require(isinstance(value, dict) and set(value) == set(fields))


def number(value, low=0, high=2**53-1):
    require(type(value) is int and low <= value <= high)
    return value


def token(value, pattern=r'[A-Za-z0-9_-]{22,64}'):
    require(isinstance(value, str) and re.fullmatch(pattern, value) is not None)
    return value


def uuid(value):
    require(isinstance(value, str))
    try:
        require(str(UUID(value)) == value)
    except ValueError:
        raise TrackerError('invalid_request') from None
    return value


def text(value, size):
    require(isinstance(value, str) and 1 <= len(value.strip()) <= size
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))
    return value.strip()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def policy(db, owner=None):
    require(s.ready(db), 'ffxiv_journeys_not_installed', 503)
    row = db.execute(select(s.policy).where(s.policy.c.id == 'ffxiv')).mappings().first()
    require(row is not None, 'ffxiv_journeys_disabled', 403)
    owners = json.loads(row['owner_ids'])
    require(isinstance(owners, list) and all(type(x) is int and x > 0 for x in owners), 'service_unavailable', 503)
    require(row['enabled'] and (owner is None or owner in owners), 'ffxiv_journeys_disabled', 403)
    return row


def grant(db, owner, grant_id, required, now, *, also_required=(), setup_journey=None, setup_collection=False):
    row = db.execute(select(a.grants).where(a.grants.c.id == grant_id,
        a.grants.c.owner_id == owner, a.grants.c.client_id == CLIENT,
        a.grants.c.audience == AUDIENCE).with_for_update(read=True)).mappings().first()
    current = auth._valid_grant(db, row, now=now, current=True)
    needed = {SCOPES[2], required, *also_required}
    granted = set(row['scopes'].split())
    if setup_journey is not None and not needed <= granted:
        from app.alfador_tracker import tracking_setup
        source = owned(db, owner, setup_journey)
        if source['grant_id'] == grant_id and source['source_id'] is not None and source['character_commitment']:
            key = tracking_setup.binding_fingerprint([source['id'], source['source_id'], source['character_commitment']])
            granted.update(tracking_setup.scoped_play(
                db, owner, grant_id, 'ffxiv', setup_journey, now, binding_key=key, collection=setup_collection))
    require(needed <= granted and needed <= set(current['scopes'].split()), 'insufficient_scope', 403)
    auth.account(db, owner)
    if required != SCOPES[2]:
        require(bool(db.execute(sqltext('SELECT email_verified FROM web_users WHERE id=:owner'),
            {'owner': owner}).scalar_one()), 'verify_email', 403)
    return row


def authorize(db, principal, required, now, *, setup_journey=None, setup_collection=False):
    policy(db, principal.owner)
    grant(db, principal.owner, principal.grant, required, now, setup_journey=setup_journey,
          setup_collection=setup_collection)
    require(SCOPES[2] in principal.scopes and (required in principal.scopes or setup_journey is not None),
            'insufficient_scope', 403)


def owned(db, owner, identity, lock=False):
    token(identity)
    query = select(s.journeys).where(s.journeys.c.id == identity, s.journeys.c.owner_id == owner)
    row = db.execute(query).mappings().first()
    require(row is not None, 'not_found', 404)
    if lock:
        # Match website lock ordering: canonical Journey before its observation source.
        if row['source_id'] is not None:
            suffix = '' if db.bind.dialect.name == 'sqlite' else ' FOR UPDATE'
            parent = db.execute(sqltext("SELECT id FROM sl_collection_sessions WHERE id=:id AND user_id=:owner "
                "AND game='ffxiv' AND COALESCE(is_archived,0)!=2"+suffix),
                {'id':row['source_id'],'owner':owner}).first()
            require(parent is not None,'not_found',404)
        row = db.execute(query.with_for_update()).mappings().first()
        require(row is not None,'not_found',404)
    return row


def output(row, now):
    return {'schema': 'questlog.ffxiv-journey.v1', 'id': row['id'], 'game': 'ffxiv',
            'name': row['name'], 'character_label': row['character_label'], 'revision': row['revision'],
            'linked': row['grant_id'] is not None, 'server_now': now,
            'selected_achievements': json.loads(row['selected']), 'active_watchlist': row['active_snapshot'],
            'state': state.projection(json.loads(row['state']), now),
            'evidence': 'client_reported_not_independent_game_attestation',
            'competitive_or_xp_authority': False}


def source_authorized(db, row, now, *, also_required=()):
    if row['grant_id'] is None:
        return False
    try:
        policy(db,row['owner_id'])
        grant(db, row['owner_id'], row['grant_id'], PLAY_CONTROL_SCOPE, now,
              also_required=also_required, setup_journey=row['id'])
        return True
    except TrackerError:
        return False


def read_output(db, row, now):
    if not source_authorized(db, row, now):
        value = json.loads(row['state'])
        source = db.execute(select(a.grants).where(a.grants.c.id == row['grant_id'],
            a.grants.c.owner_id == row['owner_id'])).mappings().first()
        cutoffs = [now]
        if source:
            cutoffs += [source['absolute_expires_at'], source['idle_expires_at']]
            if source['revoked_at'] is not None:
                cutoffs.append(source['revoked_at'])
        else:
            cutoffs.append(value['accounted_at'])
        state.account(value, min(cutoffs))
        state.clear(value)
        if value['status'] == 'tracking':
            value['status'] = 'paused'
        row = {**row, 'state': encode(value)}
    return output(row, now)


def get(db, principal, identity, now=None):
    now = int(time.time()) if now is None else now
    authorize(db, principal, SCOPES[2], now)
    return read_output(db, owned(db, principal.owner, identity), now)


def begin_link(db, principal, data, now=None):
    now = int(time.time()) if now is None else now
    authorize(db, principal, ENROLLMENT_SCOPE, now)
    exact(data, ('name', 'character_label', 'character_commitment', 'journey_id'))
    claim = {'name': text(data['name'], 100), 'character_label': text(data['character_label'], 80),
             'character_commitment': token(data['character_commitment'], r'[a-f0-9]{64}'),
             'journey_id': data['journey_id']}
    require(claim['journey_id'] is None or isinstance(claim['journey_id'], str))
    if claim['journey_id'] is not None:
        row = owned(db, principal.owner, claim['journey_id'])
        require(row['grant_id'] is None and row['character_commitment'] in (None, claim['character_commitment']),
                'existing_character_link_preserved', 409)
    identity = opaque()
    db.execute(insert(s.links).values(id=identity, owner_id=principal.owner, grant_id=principal.grant,
        claim=encode(claim), status='pending', created_at=now, expires_at=now+300))
    auth.audit(db, 'ffxiv_link_request', 'allow', 'pending_browser_review', owner=principal.owner,
               grant=principal.grant, now=now)
    return {'id': identity, 'status': 'pending', 'expires_at': now+300,
            'review_url': '/alfador-tracker/ffxiv/links/'+identity+'/'}


def review(db, owner, identity, decision=None, now=None):
    now = int(time.time()) if now is None else now
    policy(db, owner)
    # Serialize all enrollment for this owner, including distinct browser requests.
    auth.account(db, owner, lock=True)
    row = db.execute(select(s.links).where(s.links.c.id == token(identity), s.links.c.owner_id == owner)
                     .with_for_update()).mappings().first()
    require(row is not None, 'not_found', 404)
    require(row['status'] == 'pending' and now < row['expires_at'], 'link_review_expired', 409)
    grant(db, owner, row['grant_id'], ENROLLMENT_SCOPE, now)
    claim = json.loads(row['claim'])
    if decision is None:
        return {**claim, 'id': identity, 'expires_at': row['expires_at']}
    require(decision in ('approve', 'deny'))
    journey_id = None
    if decision == 'approve':
        journey_id = claim['journey_id']
        if journey_id is None:
            exists = db.execute(select(s.journeys.c.id).where(s.journeys.c.owner_id == owner,
                s.journeys.c.character_commitment == claim['character_commitment'])).first()
            require(exists is None, 'existing_character_journey', 409)
            from .workspace import create_canonical
            source = create_canonical(db,owner,{'name':claim['name']},now=now)
            journey_id = opaque()
            db.execute(insert(s.journeys).values(id=journey_id, owner_id=owner, name=claim['name'],
                character_commitment=claim['character_commitment'], character_label=claim['character_label'],
                source_id=source['session_id'], grant_id=row['grant_id'], revision=1,
                state=encode(state.initial()), selected='[]', created_at=now))
        else:
            old = owned(db, owner, journey_id, lock=True)
            require(old['grant_id'] is None and old['character_commitment'] in (None,claim['character_commitment']),
                    'existing_character_link_preserved', 409)
            db.execute(update(s.journeys).where(s.journeys.c.id == journey_id).values(
                grant_id=row['grant_id'],character_commitment=claim['character_commitment'],
                character_label=claim['character_label'], revision=old['revision']+1))
        # Bind the optional observation source to the same canonical Journey.
        linked = owned(db,owner,journey_id,lock=True)
        if linked['source_id'] is not None:
            from .workspace import capture_baseline
            baseline = capture_baseline(db,linked)
            db.execute(update(s.journeys).where(s.journeys.c.id == journey_id).values(canonical_baseline=encode(baseline)))
    db.execute(update(s.links).where(s.links.c.id == identity).values(
        status='approved' if decision == 'approve' else 'denied', journey_id=journey_id))
    auth.audit(db, 'ffxiv_link_review', 'allow', decision, owner=owner, grant=row['grant_id'], now=now)
    return {'id': identity, 'status': 'approved' if journey_id else 'denied', 'journey_id': journey_id}


def mutation(db, principal, identity, data, scope, now, apply, *, compare=None,
             bind=None, journal_only=False, setup_tracking=False):
    setup_journey = identity if setup_tracking else None
    authorize(db, principal, scope, now, setup_journey=setup_journey)
    row = owned(db, principal.owner, identity, lock=True)
    require(row['grant_id'] == principal.grant, 'ffxiv_browser_link_required', 409)
    if bind is not None:
        bind(row)
    if row['source_id'] is not None:
        ended = db.execute(sqltext('SELECT ended_at FROM sl_collection_sessions WHERE id=:id AND user_id=:owner'),
            {'id':row['source_id'],'owner':principal.owner}).scalar()
        require(ended is None or data.get('action') in ('pause','end_session'), 'journey_completed',409)
    if compare is None:
        number(data['expected_revision'], 1)
    operation = uuid(data['operation_id'])
    digest = hashlib.sha256(encode(data).encode()).hexdigest()
    old = db.execute(select(s.receipts).where(s.receipts.c.journey_id == identity,
                     s.receipts.c.operation_id == operation)).mappings().first()
    if old:
        require(old['digest'] == digest, 'idempotency_conflict', 409)
        return output(row, now)
    if compare is None:
        require(row['revision'] == data['expected_revision'], 'revision_conflict', 409)
    else:
        compare(row)
    changes = apply(row)
    # Revalidate at the commit boundary; revoke-before-commit wins or serializes.
    grant(db, principal.owner, principal.grant, scope, now,
          also_required=(PLAY_CONTROL_SCOPE,) if journal_only else (), setup_journey=setup_journey)
    applied_revision = row['revision'] + 1
    db.execute(update(s.journeys).where(s.journeys.c.id == identity).values(**changes, revision=applied_revision))
    if not journal_only and row['source_id'] is not None and 'state' in changes:
        from .workspace import sync_canonical
        sync_canonical(db,row,json.loads(changes['state']))
    payload = {'expected_revision': data['expected_revision'], 'kind': 'quest_journal'} if journal_only else data
    if not journal_only and 'expected_revision' in data and row['revision'] != data['expected_revision']:
        payload = {**payload, 'applied_revision': applied_revision}
    db.execute(insert(s.receipts).values(journey_id=identity, operation_id=operation, digest=digest,
        created_at=now, payload=encode(payload)))
    auth.audit(db, 'ffxiv_journey_update', 'allow', 'applied', owner=principal.owner, grant=principal.grant, now=now)
    return output({**row, **changes, 'revision': applied_revision}, now)


def control(db, principal, identity, data, now=None):
    now = int(time.time()) if now is None else now
    exact(data, ('expected_revision', 'operation_id', 'action', 'generation'))
    require(data['action'] in ('start', 'resume', 'pause', 'end_session'))
    if data['action'] in ('start', 'resume'):
        token(data['generation'], r'[a-f0-9]{32}')
    else:
        require(data['generation'] is None)
    def apply(row):
        if data['action'] in ('start', 'resume'):
            used = db.execute(select(s.generations.c.generation).where(s.generations.c.journey_id == identity,
                s.generations.c.generation == data['generation'])).first()
            require(used is None, 'source_generation_already_used', 409)
            db.execute(insert(s.generations).values(journey_id=identity, generation=data['generation'], created_at=now))
        return {'state': encode(state.control(json.loads(row['state']), data['action'], now, data['generation']))}
    return mutation(db, principal, identity, data, PLAY_CONTROL_SCOPE, now, apply,
                    setup_tracking=data['action'] != 'end_session')


def event(db, principal, identity, data, now=None):
    now = int(time.time()) if now is None else now
    exact(data, ('expected_revision', 'operation_id', 'event'))
    value = data['event']
    require(isinstance(value, dict) and value.get('kind') in state.KINDS)
    fields = {'kind', 'generation', 'sequence', 'observed_at'}
    if value['kind'] == 'context':
        fields |= {'context', 'life'}
    elif value['kind'].startswith('duty_'):
        fields.add('duty_id')
    exact(value, fields)
    token(value['generation'], r'[a-f0-9]{32}')
    number(value['sequence'], 1)
    number(value['observed_at'], max(0, now-state.LEASE+1), now)
    if value['kind'] == 'context':
        exact(value['context'], ('job_id', 'level', 'synced_level', 'territory_id', 'duty_id', 'world_id'))
        for key, item in value['context'].items():
            if item is not None:
                number(item, 1)
        require(value['life'] in ('alive', 'dead', 'unknown'))
    if 'duty_id' in value:
        number(value['duty_id'], 1)
    scope = PLAY_CONTROL_SCOPE
    if value['kind'] in ('player_died', 'alive_again'):
        scope = PLAY_DEATH_SCOPE
    elif value['kind'].startswith('duty_'):
        scope = PLAY_PROGRESS_SCOPE
    def apply(row):
        if value['kind'].startswith('duty_'):
            from . import duty_producer
            require(not duty_producer.exclusive(row), 'direct_duty_producer_required', 409)
        elif value['kind'] in ('player_died', 'alive_again'):
            from . import death_producer
            require(not death_producer.exclusive(row, now), 'direct_death_producer_required', 409)
        return {'state': encode(state.observe(json.loads(row['state']), value, now))}

    def compare_context(row):
        expected = number(data['expected_revision'], 1)
        if expected == row['revision']:
            return
        live = json.loads(row['state'])
        require(expected < row['revision'] and live['status'] == 'tracking'
                and live['generation'] == value['generation'] and live['sequence'] > 0
                and value['sequence'] == live['sequence'] + 1
                and now < state.source_deadline(live), 'revision_conflict', 409)

    return mutation(db, principal, identity, data, scope, now, apply,
                    compare=compare_context if value['kind'] == 'context' else None, setup_tracking=True)


def quest_journal_projection(db, row, now, *, browser=False):
    value = json.loads(row['state'])
    sample = value.get('quest_journal')
    empty = {'status': 'unavailable', 'observed_at': None, 'valid_until': None, 'normal': []}
    if (not sample or value['status'] != 'tracking' or value['context'] is None
            or sample['observed_at'] > now
            or now >= min(value['lease_until'], sample['observed_at'] + state.LEASE)
            or not source_authorized(db, row, now, also_required=(PLAY_PROGRESS_SCOPE,))):
        return empty
    if sample['status'] == 'unavailable':
        return {**empty, 'observed_at': sample['observed_at']}
    from .labels import quest_reference_row
    entries = [(quest, *quest_reference_row(quest['work_id'])) for quest in sample['normal']]
    normal = [{**quest, 'title': title} for quest, title, _ in entries]
    if browser:
        from django.urls import reverse
        from app.ffxiv.quest_catalog import existing_quest_ids

        known_ids = existing_quest_ids({row_id for _, _, row_id in entries if type(row_id) is int})
        for entry, (_, _, row_id) in zip(normal, entries):
            if row_id in known_ids:
                entry['url'] = reverse('ffxiv_quest', args=[row_id])
    return {'status': 'partial', 'observed_at': sample['observed_at'],
            'valid_until': min(value['lease_until'], sample['observed_at'] + state.LEASE),
            'normal': normal}


def get_quest_journal(db, principal, identity, now=None):
    now = int(time.time()) if now is None else now
    authorize(db, principal, SCOPES[2], now)
    row = owned(db, principal.owner, identity)
    return {'schema': 'questlog.ffxiv-journey-quest-journal.v1', 'id': identity,
            'revision': row['revision'], 'server_now': now,
            **quest_journal_projection(db, row, now)}


def observe_quest_journal(db, principal, identity, data, now=None):
    now = int(time.time()) if now is None else now
    exact(data, ('schema', 'operation_id', 'expected_revision', 'character_commitment',
                 'generation', 'sequence', 'observed_at', 'status', 'normal'))
    require(data['schema'] == 'questlog.ffxiv-journey-quest-observation.v1')
    token(data['character_commitment'], r'[a-f0-9]{64}')
    token(data['generation'], r'[a-f0-9]{32}')
    number(data['sequence'], 1, 2**31-1)
    number(data['observed_at'])
    normal = data['normal']
    require(isinstance(normal, list) and
            ((data['status'] == 'partial' and 1 <= len(normal) <= 30)
             or (data['status'] == 'unavailable' and not normal)))
    work_ids = set()
    for quest in normal:
        exact(quest, ('work_id', 'step'))
        number(quest['work_id'], 1, 65535)
        number(quest['step'], 0, 255)
        require(quest['work_id'] not in work_ids)
        work_ids.add(quest['work_id'])
    authorize(db, principal, PLAY_CONTROL_SCOPE, now, setup_journey=identity)

    def bind(row):
        require(row['source_id'] is not None and row['character_commitment'] == data['character_commitment'],
                'not_found', 404)

    def apply(row):
        value = json.loads(row['state'])
        require(now-state.LEASE < data['observed_at'] <= now, 'stale_quest_observation', 409)
        require(value['status'] == 'tracking' and value['context'] is not None and now < value['lease_until']
                and value['generation'] == data['generation'], 'fresh_tracking_context_required', 409)
        began = db.execute(select(s.generations.c.created_at).where(
            s.generations.c.journey_id == identity, s.generations.c.generation == data['generation'])).scalar_one()
        require(data['observed_at'] >= began, 'stale_quest_observation', 409)
        previous = value.get('quest_journal')
        if previous:
            require(data['sequence'] > previous['sequence'], 'sequence_regression', 409)
            require(data['observed_at'] >= previous['observed_at'], 'observation_time_regression', 409)
        value['quest_journal'] = {key: data[key] for key in ('sequence', 'observed_at', 'status', 'normal')}
        return {'state': encode(value)}

    mutation(db, principal, identity, data, PLAY_PROGRESS_SCOPE, now, apply, bind=bind, journal_only=True, setup_tracking=True)
    return get_quest_journal(db, principal, identity, now)


def select_goals(db, principal, identity, data, now=None):
    now = int(time.time()) if now is None else now
    def validated_ids(ids):
        require(isinstance(ids, list) and len(ids) <= 3)
        for item in ids:
            number(item, 1)
        require(len(set(ids)) == len(ids))
        return ids
    compare = None
    if isinstance(data, dict) and 'expected_snapshot_id' in data:
        exact(data, ('expected_snapshot_id', 'expected_achievement_ids', 'operation_id', 'achievement_ids'))
        expected_snapshot = token(data['expected_snapshot_id'])
        expected_ids = validated_ids(data['expected_achievement_ids'])
        def compare(row):
            require(row['active_snapshot'] == expected_snapshot, 'watchlist_snapshot_changed', 409)
            require(json.loads(row['selected']) == expected_ids, 'goal_selection_changed', 409)
    else:
        exact(data, ('expected_revision', 'operation_id', 'achievement_ids'))
    ids = validated_ids(data['achievement_ids'])
    def apply(row):
        if ids:
            available = set(db.execute(select(s.watch.c.achievement_id).where(
                s.watch.c.snapshot_id == row['active_snapshot'], s.watch.c.achievement_id.in_(ids))).scalars())
            require(set(ids) <= available, 'achievement_not_in_complete_watchlist', 409)
        return {'selected': encode(ids)}
    return mutation(db, principal, identity, data, PLAY_PROGRESS_SCOPE, now, apply, compare=compare)


def watchlist(db, principal, identity, data, now=None, *, bind=None, producer_clock=None):
    """Bounded chunks, unbounded source-list cardinality; commit only exact complete snapshots."""
    now = int(time.time()) if now is None else now
    require(isinstance(data, dict) and data.get('action') in ('begin', 'chunk', 'commit'))
    fields = {'expected_revision', 'operation_id', 'action', 'snapshot_id'}
    if data['action'] == 'begin':
        fields |= {'generation', 'observed_at', 'complete'}
    elif data['action'] == 'chunk':
        fields |= {'chunk_index', 'rows'}
    else:
        fields |= {'expected_chunks', 'expected_rows'}
    exact(data, fields)
    token(data['snapshot_id'])
    received_at = now
    def apply(row):
        now = int(producer_clock()) if producer_clock is not None else received_at
        current = json.loads(row['state'])
        require(current['status'] == 'tracking' and current['context'] is not None
                and now < current['lease_until'], 'fresh_tracking_context_required', 409)
        snapshot_id = data['snapshot_id']
        snapshot = db.execute(select(s.snapshots).where(s.snapshots.c.id == snapshot_id,
            s.snapshots.c.journey_id == identity).with_for_update()).mappings().first()
        if data['action'] == 'begin':
            require(snapshot is None, 'snapshot_already_exists', 409)
            outstanding = db.execute(select(s.snapshots.c.id, s.snapshots.c.observed_at).where(
                s.snapshots.c.journey_id == identity, s.snapshots.c.generation == current['generation'],
                s.snapshots.c.status == 'staging', s.snapshots.c.expires_at > now,
            ).limit(2)).all()
            # A capture can no longer commit once its observation lease ends.
            # The longer staging timeout must not block the next fresh capture.
            require(len(outstanding) <= 1 and all(now >= item.observed_at + state.LEASE for item in outstanding),
                    'snapshot_already_in_progress', 409)
            token(data['generation'], r'[a-f0-9]{32}')
            require(data['generation'] == current['generation'], 'generation_mismatch', 409)
            number(data['observed_at'], max(0, now-state.LEASE+1), now)
            previous = db.execute(select(s.snapshots.c.observed_at).where(s.snapshots.c.id == row['active_snapshot'])).scalar_one_or_none()
            require(previous is None or data['observed_at'] >= previous, 'snapshot_observation_regression', 409)
            require(type(data['complete']) is bool)
            if outstanding:
                # mutation() holds the Journey lock. Only touch the matching primary key.
                retired = db.execute(update(s.snapshots).where(
                    s.snapshots.c.journey_id == identity, s.snapshots.c.generation == current['generation'],
                    s.snapshots.c.status == 'staging', s.snapshots.c.id == outstanding[0].id,
                ).values(status='expired'))
                require(retired.rowcount == 1, 'snapshot_already_in_progress', 409)
            db.execute(insert(s.snapshots).values(id=snapshot_id, journey_id=identity,
                generation=data['generation'], observed_at=data['observed_at'], expires_at=now+300,
                next_chunk=0, status='staging', complete=data['complete'], row_count=0))
        else:
            require(snapshot is not None and snapshot['status'] == 'staging' and now < snapshot['expires_at']
                    and snapshot['generation'] == current['generation'], 'snapshot_context_expired', 409)
            if data['action'] == 'chunk':
                number(data['chunk_index'])
                require(data['chunk_index'] == snapshot['next_chunk'], 'snapshot_chunk_conflict', 409)
                rows = data['rows']
                require(isinstance(rows, list) and 1 <= len(rows) <= 64)
                ids = []
                for item in rows:
                    exact(item, ('achievement_id', 'current', 'target', 'completed'))
                    ids.append(number(item['achievement_id'], 1))
                    for key in ('current', 'target'):
                        if item[key] is not None:
                            number(item[key])
                    require(item['completed'] is None or type(item['completed']) is bool)
                    require(item['current'] is None or item['target'] is None or item['current'] <= item['target'])
                require(len(set(ids)) == len(ids), 'duplicate_achievement')
                old = db.execute(select(s.watch.c.achievement_id).where(s.watch.c.snapshot_id == snapshot_id,
                                 s.watch.c.achievement_id.in_(ids))).first()
                require(old is None, 'duplicate_achievement', 409)
                db.execute(insert(s.watch), [dict(item, snapshot_id=snapshot_id) for item in rows])
                db.execute(update(s.snapshots).where(s.snapshots.c.id == snapshot_id).values(
                    next_chunk=snapshot['next_chunk']+1, row_count=snapshot['row_count']+len(rows)))
            else:
                commit_now = int(producer_clock()) if producer_clock is not None else now
                require(snapshot_is_current(snapshot, current, commit_now), 'snapshot_capture_expired', 409)
                number(data['expected_chunks'])
                number(data['expected_rows'])
                require(data['expected_chunks'] == snapshot['next_chunk'] and data['expected_rows'] == snapshot['row_count'],
                        'snapshot_incomplete', 409)
                db.execute(update(s.snapshots).where(s.snapshots.c.id == snapshot_id).values(status='committed'))
                if snapshot['complete']:
                    changes = {'active_snapshot': snapshot_id}
                    if current.get('session_baseline_snapshot') is None:
                        current['session_baseline_snapshot'] = snapshot_id
                        changes['state'] = encode(current)
                    return changes
        return {}
    return mutation(db, principal, identity, data, PLAY_PROGRESS_SCOPE, now, apply,
                    bind=bind, setup_tracking=producer_clock is not None)


def snapshot_is_current(snapshot, current_state, now):
    return bool(snapshot and now < snapshot['observed_at'] + state.LEASE
                and current_state['status'] == 'tracking' and now < current_state['lease_until']
                and current_state['generation'] == snapshot['generation'])


def watch_page(db, principal, identity, offset=0, limit=50, now=None, expected_revision=None,
               expected_snapshot_id=None):
    now = int(time.time()) if now is None else now
    authorize(db, principal, SCOPES[2], now)
    row = owned(db, principal.owner, identity)
    if expected_revision is not None:
        require(row['revision'] == number(expected_revision, 1), 'revision_conflict', 409)
    if expected_snapshot_id is not None:
        require(row['active_snapshot'] == token(expected_snapshot_id), 'watchlist_snapshot_changed', 409)
    number(offset)
    number(limit, 1, 100)
    identity = row['active_snapshot']
    snapshot = db.execute(select(s.snapshots).where(s.snapshots.c.id == identity)).mappings().first()
    query = select(s.watch).where(s.watch.c.snapshot_id == identity).order_by(s.watch.c.achievement_id)
    source_rows = db.execute(query.offset(offset).limit(limit)).mappings().all()
    result = watchlist_progress.display_rows(db, row['id'], identity, source_rows)
    names = {item['achievement_id']: item for item in db.execute(select(s.catalog).where(
        s.catalog.c.achievement_id.in_([item['achievement_id'] for item in result]))).mappings()} if result else {}
    for item in result:
        item.pop('snapshot_id')
        item['remaining'] = (item['target'] - item['current'] if item['current'] is not None and item['target'] is not None else None)
        metadata = names.get(item['achievement_id'])
        item['name'] = labels.label('Achievement', item['achievement_id']) or (
            metadata['name'] if metadata else None
        )
        item['reward'] = metadata['reward'] if metadata else None
        item['catalog_release'] = metadata['release'] if metadata else None
    current_state = json.loads(row['state'])
    return {'schema': 'questlog.ffxiv-watchlist.v1', 'snapshot_id': identity, 'results': result, 'revision': row['revision'],
            'count': snapshot['row_count'] if snapshot else None, 'offset': offset, 'limit': limit,
            'completeness': 'complete' if snapshot else 'unavailable',
            'observed_at': snapshot['observed_at'] if snapshot else None,
            'fresh': snapshot_is_current(snapshot, current_state, now) and source_authorized(db, row, now),
            'selected_achievement_ids': json.loads(row['selected'])}


def goals(db, principal, identity, now=None):
    now = int(time.time()) if now is None else now
    authorize(db, principal, SCOPES[2], now)
    row = owned(db, principal.owner, identity)
    return goal_projection(db, row, now)


def goal_projection(db, row, now):
    identity = row['id']
    current_state = json.loads(row['state'])
    results = []
    source_is_authorized = None
    selected = []
    for achievement in json.loads(row['selected']):
        query = select(s.watch, s.snapshots.c.observed_at, s.snapshots.c.generation).join(s.snapshots,
            s.snapshots.c.id == s.watch.c.snapshot_id).where(s.snapshots.c.journey_id == identity,
            s.snapshots.c.status == 'committed', s.snapshots.c.complete.is_(True), s.watch.c.achievement_id == achievement)
        active = db.execute(query.where(s.snapshots.c.id == row['active_snapshot'])).mappings().first()
        last = active or db.execute(query.order_by(s.snapshots.c.observed_at.desc(), s.snapshots.c.id).limit(1)).mappings().first()
        baseline = db.execute(query.where(s.snapshots.c.id == current_state.get('session_baseline_snapshot'))).mappings().first()
        metadata = db.execute(select(s.catalog).where(s.catalog.c.achievement_id == achievement)).mappings().first()
        selected.append((achievement, active, last, baseline, metadata))

    # Resolve all missing counters against one uninterrupted membership history.
    missing = [active for _, active, *_ in selected if active and not watchlist_progress.numeric(active)]
    retained = watchlist_progress.retained_progress(db, identity, row['active_snapshot'], missing) if missing else {}
    for achievement, active, last, baseline, metadata in selected:
        last = retained.get(achievement, last)
        numeric = last and watchlist_progress.numeric(last)
        delta = (last['current'] - baseline['current']
                 if active and numeric and baseline and watchlist_progress.numeric(baseline)
                 and last['generation'] == baseline['generation'] == current_state['generation']
                 and last['target'] == baseline['target'] else None)
        fresh = bool(active and numeric and snapshot_is_current(last, current_state, now))
        if fresh and source_is_authorized is None:
            source_is_authorized = source_authorized(db, row, now)
        results.append({'achievement_id': achievement, 'name': metadata['name'] if metadata else None,
            'reward': metadata['reward'] if metadata else None,
            'watched': bool(active) if row['active_snapshot'] else None,
            'current': last['current'] if last else None, 'target': last['target'] if last else None,
            'completed': last['completed'] if last else None,
            'remaining': last['target']-last['current'] if numeric else None,
            'observed_at': last['observed_at'] if last else None, 'session_progress': delta,
            'fresh': fresh and source_is_authorized,
            'requires_attention': bool(row['active_snapshot'] and not active)})
    return {'schema': 'questlog.ffxiv-goals.v1', 'revision': row['revision'], 'results': results}


def browser_selection(db, owner, identity, expected_revision, achievement_id, add, now):
    require(s.ready(db),'ffxiv_journeys_not_installed',503)
    auth.account(db, owner)
    row = owned(db, owner, identity, lock=True)
    require(row['revision'] == number(expected_revision, 1), 'revision_conflict', 409)
    achievement_id = number(achievement_id, 1)
    ids = json.loads(row['selected'])
    if add:
        require(achievement_id not in ids, 'already_selected', 409)
        require(len(ids) < 3, 'choose_a_goal_to_replace', 409)
        require(db.execute(select(s.watch.c.achievement_id).where(s.watch.c.snapshot_id == row['active_snapshot'],
            s.watch.c.achievement_id == achievement_id)).first() is not None, 'achievement_not_in_complete_watchlist', 409)
        ids.append(achievement_id)
    else:
        require(achievement_id in ids, 'not_selected', 409)
        ids.remove(achievement_id)
    db.execute(update(s.journeys).where(s.journeys.c.id == identity).values(selected=encode(ids), revision=row['revision']+1))
    auth.audit(db, 'ffxiv_goal_selection', 'allow', 'owner_selected', owner=owner, now=now)


def history(db, principal, identity, offset=0, limit=50, expected_revision=None, now=None):
    now = int(time.time()) if now is None else now
    authorize(db, principal, SCOPES[2], now)
    row = owned(db, principal.owner, identity)
    number(offset)
    number(limit, 1, 100)
    if expected_revision is not None:
        require(row['revision'] == number(expected_revision, 1), 'revision_conflict', 409)
    query = select(s.receipts).where(s.receipts.c.journey_id == identity).order_by(
        s.receipts.c.created_at, s.receipts.c.operation_id)
    rows = db.execute(query.offset(offset).limit(limit)).mappings()
    return {'revision': row['revision'], 'offset': offset, 'limit': limit,
            'coverage': 'retained_accepted_commands_not_unobserved_gameplay',
            'results': [{'id': item['operation_id'], 'recorded_at': item['created_at'],
                         'evidence': json.loads(item['payload'])} for item in rows]}


def operation(db, principal, identity, operation_id, now=None):
    now = int(time.time()) if now is None else now
    authorize(db, principal, SCOPES[2], now)
    row = owned(db, principal.owner, identity)
    receipt = db.execute(select(s.receipts).where(s.receipts.c.journey_id == identity,
        s.receipts.c.operation_id == uuid(operation_id))).mappings().first()
    require(receipt is not None, 'not_found', 404)
    payload = json.loads(receipt['payload'])
    if payload.get('kind') == 'manual_plan':
        from .native_plan import receipt_output

        return receipt_output(row, principal, receipt, payload)
    return {'schema': 'questlog.ffxiv-operation.v1', 'operation_id': operation_id,
            'applied_revision': payload.get('applied_revision', payload['expected_revision']+1), 'current_revision': row['revision'],
            'accepted': True, 'recorded_at': receipt['created_at']}


def unlink(db, owner, identity, expected_revision, now=None):
    now = int(time.time()) if now is None else now
    # Revocation must remain available when ingestion has been switched off.
    require(s.ready(db), 'unavailable', 503)
    auth.account(db, owner)
    row = owned(db, owner, identity, lock=True)
    require(row['revision'] == number(expected_revision, 1), 'revision_conflict', 409)
    value = state.control(json.loads(row['state']), 'unlink', now)
    value.pop('duty_death_consent', None)
    db.execute(update(s.journeys).where(s.journeys.c.id == identity).values(
        grant_id=None, state=encode(value), revision=row['revision']+1))
    if row['source_id'] is not None:
        from .workspace import sync_canonical
        sync_canonical(db,row,value)
    auth.audit(db, 'ffxiv_journey_unlink', 'allow', 'owner_disarmed', owner=owner, now=now)
    return output({**row, 'grant_id': None, 'state': encode(value), 'revision': row['revision']+1}, now)
