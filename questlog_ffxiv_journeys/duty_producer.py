"""Direct, owner-bound FFXIV duty observations."""
from hashlib import sha256
import json
import time

from sqlalchemy import column, insert, select, table, update

from app.alfador_tracker import service as auth
from app.alfador_tracker.protocol import PLAY_CONTROL_SCOPE, PLAY_PROGRESS_SCOPE, TrackerError
from app.alfador_tracker.views import endpoint

from . import schema, service, state, watchlist_producer as signing

SETTING = 'QUESTLOG_FFXIV_DUTY_PRODUCER'
ROOT = service.ROOT + 'duty-producer/'
STATE_PATH = ROOT + 'state/'
EVENTS_PATH = ROOT + 'events/'
AUDIENCE = 'questlog.ffxiv-duty-producer.v1'
SCOPE = 'ffxiv:duty:write'
REQUEST_SCHEMA = 'questlog.ffxiv-duty-producer-request.v1'
UNAVAILABLE = 'duty_upload_unavailable'
BODY_MAX = 8192
KINDS = frozenset(('duty_started', 'duty_wiped', 'duty_recommenced', 'duty_completed'))
CANONICAL = table('sl_collection_sessions', column('id'), column('user_id'), column('game'),
                  column('ended_at'), column('is_archived'))


def _matches(row, binding: signing.Binding) -> bool:
    return (row['source_id'] is not None and row['id'] == binding.journey
            and row['owner_id'] == binding.owner and row['grant_id'] == binding.grant
            and row['character_commitment'] == binding.character_commitment)


def exclusive(row) -> bool:
    try:
        binding = signing._binding(SETTING, UNAVAILABLE)
    except TrackerError:
        return False
    return _matches(row, binding)


def _admit(request, db, path: str, *, schema_name: str = REQUEST_SCHEMA,
           audience: str = AUDIENCE, scope: str = SCOPE,
           unavailable: str = UNAVAILABLE) -> tuple[signing.Binding, dict]:
    service.require(request.is_secure(), 'https_required', 403)
    binding = signing._binding(SETTING, unavailable)
    claim = signing._signed_request(request, binding, path, int(time.time()),
                                    schema_name=schema_name, audience=audience,
                                    scope=scope, unavailable=unavailable)
    lane = 'ffxiv-duty-producer:' if audience == AUDIENCE else audience + ':'
    auth.rate(db, lane + binding.key_id, 30)
    db.commit()
    return binding, claim


def _authorized(db, binding: signing.Binding, claim: dict, *, lock: bool,
                unavailable: str = UNAVAILABLE, also_required: tuple[str, ...] = ()):
    row = service.owned(db, binding.owner, binding.journey, lock=lock)
    service.require(_matches(row, binding), unavailable, 403)
    service.policy(db, binding.owner)
    try:
        service.grant(db, binding.owner, binding.grant, PLAY_PROGRESS_SCOPE, int(time.time()),
                      also_required=(PLAY_CONTROL_SCOPE, *also_required), setup_journey=binding.journey)
    except TrackerError as error:
        if error.status in (401, 403):
            raise TrackerError(unavailable, status=403) from None
        raise
    now = int(time.time())
    signing._fresh(claim, now)
    return row, now


def _active(row, now: int) -> tuple[dict, dict, dict]:
    value = json.loads(row['state'])
    service.require(value['status'] != 'paused', 'tracking_paused', 403)
    context = value['context']
    anchor = value.get('duty_context')
    service.require(value['status'] == 'tracking' and now < value['lease_until']
                    and context and context['duty_id'] and context['territory_id'] and anchor,
                    'fresh_duty_context_required', 409)
    return value, context, anchor


def _open_journey(db, row) -> None:
    source = db.execute(select(CANONICAL.c.ended_at).where(
        CANONICAL.c.id == row['source_id'], CANONICAL.c.user_id == row['owner_id'],
        CANONICAL.c.game == 'ffxiv', CANONICAL.c.is_archived.is_distinct_from(2),
    )).first()
    service.require(source is not None, 'not_found', 404)
    service.require(source[0] is None, 'journey_completed', 409)


def _validated(body: dict) -> None:
    service.exact(body, {'operation_id', 'generation', 'context_epoch', 'duty_id', 'territory_id',
                         'instance_id', 'sequence', 'observed_at', 'kind'})
    service.uuid(body['operation_id'])
    service.uuid(body['instance_id'])
    service.token(body['generation'], r'[a-f0-9]{32}')
    for key in ('context_epoch', 'duty_id', 'territory_id', 'sequence'):
        service.number(body[key], 1)
    service.number(body['observed_at'])
    service.require(isinstance(body['kind'], str) and body['kind'] in KINDS)


def _apply(value: dict, body: dict, now: int) -> bool:
    cursor = value.get('duty_producer')
    kind = body['kind']
    instance = body['instance_id']
    if kind == 'duty_started':
        service.require(cursor is None and body['sequence'] == 1,
                        'duty_sequence_conflict', 409)
    else:
        service.require(cursor is not None and cursor['instance_id'] == instance
                        and body['sequence'] == cursor['sequence'] + 1,
                        'duty_sequence_conflict', 409)
        service.require(body['observed_at'] >= cursor['observed_at'],
                        'duty_observation_regression', 409)
        if kind == 'duty_wiped':
            service.require(cursor['kind'] != 'duty_wiped', 'duty_attempt_already_wiped', 409)
        if kind == 'duty_recommenced':
            service.require(cursor['kind'] == 'duty_wiped', 'duty_recommence_without_wipe', 409)
    changed = kind != 'duty_recommenced'
    if changed:
        state.account(value, now)
    state.apply_duty_event(value, kind, body['duty_id'])
    value['duty_producer'] = {key: body[key] for key in ('instance_id', 'sequence', 'observed_at', 'kind')}
    if kind == 'duty_started':
        value['duty_started_at'] = body['observed_at']
        value.pop('duty_deaths', None)
    return changed


@endpoint(['POST'], body_max=BODY_MAX)
def binding_state(request, db, _principal):
    binding, claim = _admit(request, db, STATE_PATH)
    service.exact(claim['body'], set())
    row, now = _authorized(db, binding, claim, lock=False)
    _open_journey(db, row)
    value, context, anchor = _active(row, now)
    return {'schema': 'questlog.ffxiv-duty-producer-state.v1', 'server_now': now,
            'generation': value['generation'], 'context_epoch': anchor['epoch'],
            'context_since': anchor['since'], 'duty_id': context['duty_id'],
            'territory_id': context['territory_id'], 'cursor': value.get('duty_producer')}


@endpoint(['POST'], body_max=BODY_MAX)
def events(request, db, _principal):
    binding, claim = _admit(request, db, EVENTS_PATH)
    body = claim['body']
    _validated(body)
    row, now = _authorized(db, binding, claim, lock=True)
    # Native UUID receipts cannot collide with the distinct duty namespace.
    key = 'duty:' + sha256(service.encode([binding.grant, binding.key_id, body['operation_id']]).encode()).hexdigest()
    digest = sha256(service.encode(body).encode()).hexdigest()
    receipts = schema.receipts
    old = db.execute(select(receipts.c.digest, receipts.c.payload).where(
        receipts.c.journey_id == binding.journey, receipts.c.operation_id == key,
    )).mappings().first()
    if old is not None:
        service.require(old['digest'] == digest, 'idempotency_conflict', 409)
        return json.loads(old['payload'])['ack']

    _open_journey(db, row)
    value, context, anchor = _active(row, now)
    service.require(body['generation'] == value['generation'] and body['context_epoch'] == anchor['epoch']
                    and body['duty_id'] == context['duty_id'] and body['territory_id'] == context['territory_id'],
                    'duty_context_mismatch', 409)
    earliest = anchor['since']
    if body['kind'] == 'duty_started' and anchor.get('initial') and body['observed_at'] < earliest:
        generation = schema.generations
        earliest = db.execute(select(generation.c.created_at).where(
            generation.c.journey_id == binding.journey,
            generation.c.generation == value['generation'],
        )).scalar_one()
    service.require(now - state.LEASE < body['observed_at'] <= now and body['observed_at'] >= earliest,
                    'stale_duty_observation', 409)
    changed = _apply(value, body, now)
    revision = row['revision'] + int(changed)
    journeys = schema.journeys
    db.execute(update(journeys).where(journeys.c.id == binding.journey,
                                     journeys.c.owner_id == binding.owner).values(
        state=service.encode(value), revision=revision))
    result = {'schema': 'questlog.ffxiv-duty-producer-ack.v1', 'operation_id': body['operation_id'],
              'sequence': body['sequence'], 'applied_revision': revision}
    # Journey timelines and grouped clears use the same event shape as native receipts.
    payload = {'event': {'kind': body['kind'], 'duty_id': body['duty_id']}, 'ack': result}
    db.execute(insert(receipts).values(journey_id=binding.journey, operation_id=key, digest=digest,
                                       created_at=now, payload=service.encode(payload)))
    auth.audit(db, 'ffxiv_duty_producer_event', 'allow', body['kind'],
               owner=binding.owner, grant=binding.grant, now=now)
    return result
