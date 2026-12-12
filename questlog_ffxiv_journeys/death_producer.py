"""Signed personal life transitions for the owner-bound active duty."""
from hashlib import sha256
import json
import os

from sqlalchemy import insert, select, update

from app.alfador_tracker import service as auth
from app.alfador_tracker.views import endpoint

from . import death_consent, duty_producer as duty, schema, service, state, workspace

SETTING = 'QUESTLOG_FFXIV_DUTY_DEATH_ENABLED'
ROOT = service.ROOT + 'death-producer/'
STATE_PATH = ROOT + 'state/'
EVENTS_PATH = ROOT + 'events/'
AUDIENCE = 'questlog.ffxiv-death-producer.v1'
SCOPE = 'ffxiv:duty:deaths:write'
REQUEST_SCHEMA = 'questlog.ffxiv-death-producer-request.v1'
UNAVAILABLE = 'death_upload_unavailable'
EDGES = {'player_died': ('alive', 'dead'), 'alive_again': ('dead', 'alive')}


def _instance(value: dict) -> dict | None:
    cursor = value.get('duty_producer')
    active = value.get('duty')
    if cursor and type(value.get('duty_started_at')) is int and active and active['live']:
        return cursor
    return None


def exclusive(row, now: int) -> bool:
    if os.environ.get(SETTING) != '1' or not duty.exclusive(row):
        return False
    value = json.loads(row['state'])
    return (value['status'] == 'tracking' and now < value['lease_until']
            and _instance(value) is not None)


def _admit(request, db, path: str):
    service.require(os.environ.get(SETTING) == '1', UNAVAILABLE, 403)
    return duty._admit(request, db, path, schema_name=REQUEST_SCHEMA, audience=AUDIENCE,
                       scope=SCOPE, unavailable=UNAVAILABLE)


def _active(row, now: int) -> tuple[dict, dict, dict, dict]:
    value, context, anchor = duty._active(row, now)
    instance = _instance(value)
    service.require(instance is not None, 'active_duty_instance_required', 409)
    return value, context, anchor, instance


def _validate(body: dict) -> None:
    service.exact(body, {'operation_id', 'generation', 'context_epoch', 'duty_id', 'territory_id',
                         'instance_id', 'sequence', 'observed_at', 'kind', 'life_before', 'life_after'})
    service.uuid(body['operation_id'])
    service.uuid(body['instance_id'])
    service.token(body['generation'], r'[a-f0-9]{32}')
    for field in ('context_epoch', 'duty_id', 'territory_id', 'sequence'):
        service.number(body[field], 1)
    service.number(body['observed_at'])
    kind = body['kind']
    service.require(isinstance(kind, str) and kind in EDGES
                    and (body['life_before'], body['life_after']) == EDGES[kind])


def _apply(value: dict, body: dict, now: int) -> None:
    cursor = value.get('duty_deaths')
    observed = body['observed_at']
    earliest = max(now - state.LEASE + 1, value['duty_started_at'])
    service.require(earliest <= observed <= now, 'stale_death_observation', 409)
    service.require(body['sequence'] == (cursor['sequence'] + 1 if cursor else 1),
                    'death_sequence_conflict', 409)
    if cursor is not None:
        service.require(observed >= cursor['observed_at'], 'death_observation_regression', 409)
        service.require(body['life_before'] == EDGES[cursor['kind']][1], 'death_life_conflict', 409)

    state.account(value, now)
    # An accepted edge supplies the prior live state. Context heartbeats cannot
    # reset this stream's life latch or infer a new death.
    value['life'] = body['life_before']
    state.apply_life_event(value, body['kind'])
    value['duty_deaths'] = {field: body[field] for field in ('sequence', 'observed_at', 'kind')}


@endpoint(['POST'], body_max=duty.BODY_MAX)
def binding_state(request, db, _principal):
    binding, claim = _admit(request, db, STATE_PATH)
    service.exact(claim['body'], set())
    row, now = duty._authorized(db, binding, claim, lock=True, unavailable=UNAVAILABLE)
    not_before = death_consent.require_signed(db, row, binding, now)
    service.require(not_before is None or claim['iat'] >= not_before, UNAVAILABLE, 403)
    duty._open_journey(db, row)
    value, context, anchor, instance = _active(row, now)
    return {'schema': 'questlog.ffxiv-death-producer-state.v1', 'server_now': now,
            'generation': value['generation'], 'context_epoch': anchor['epoch'],
            'context_since': anchor['since'], 'duty_id': context['duty_id'],
            'territory_id': context['territory_id'], 'instance_id': instance['instance_id'],
            'cursor': value.get('duty_deaths')}


@endpoint(['POST'], body_max=duty.BODY_MAX)
def events(request, db, _principal):
    binding, claim = _admit(request, db, EVENTS_PATH)
    body = claim['body']
    _validate(body)
    row, now = duty._authorized(db, binding, claim, lock=True, unavailable=UNAVAILABLE)
    not_before = death_consent.require_signed(db, row, binding, now)
    service.require(not_before is None or claim['iat'] >= not_before, UNAVAILABLE, 403)
    key = 'death:' + sha256(service.encode([binding.grant, binding.key_id, body['operation_id']]).encode()).hexdigest()
    digest = sha256(service.encode(body).encode()).hexdigest()
    receipts = schema.receipts
    old = db.execute(select(receipts.c.digest, receipts.c.payload).where(
        receipts.c.journey_id == binding.journey, receipts.c.operation_id == key,
    )).mappings().first()
    if old is not None:
        service.require(old['digest'] == digest, 'idempotency_conflict', 409)
        return json.loads(old['payload'])['ack']

    duty._open_journey(db, row)
    value, context, anchor, instance = _active(row, now)
    service.require(body['generation'] == value['generation'] and body['context_epoch'] == anchor['epoch']
                    and body['duty_id'] == context['duty_id'] and body['territory_id'] == context['territory_id']
                    and body['instance_id'] == instance['instance_id'], 'death_duty_mismatch', 409)
    service.require(not_before is None or body['observed_at'] >= not_before,
                    'stale_death_observation', 409)
    _apply(value, body, now)
    revision = row['revision'] + 1
    journeys = schema.journeys
    db.execute(update(journeys).where(journeys.c.id == binding.journey,
                                     journeys.c.owner_id == binding.owner).values(
        state=service.encode(value), revision=revision))
    workspace.sync_canonical(db, row, value)
    ack = {'schema': 'questlog.ffxiv-death-producer-ack.v1', 'operation_id': body['operation_id'],
           'sequence': body['sequence'], 'applied_revision': revision}
    receipt = {'event': {'kind': body['kind'], 'duty_id': body['duty_id']}, 'ack': ack}
    db.execute(insert(receipts).values(journey_id=binding.journey, operation_id=key, digest=digest,
                                       created_at=now, payload=service.encode(receipt)))
    auth.audit(db, 'ffxiv_duty_death_producer_event', 'allow', body['kind'],
               owner=binding.owner, grant=binding.grant, now=now)
    return ack
