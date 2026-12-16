"""Narrow direct writer for one owner-approved FFXIV add-on."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from hashlib import sha256
import json
import os
import re
import time

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from sqlalchemy import select

from app.alfador_tracker import service as auth
from app.alfador_tracker.protocol import PLAY_CONTROL_SCOPE, PLAY_PROGRESS_SCOPE, SCOPES, TrackerError
from app.alfador_tracker.request_limits import FFXIV_WATCHLIST_SNAPSHOT_MAX, FFXIV_WATCHLIST_SNAPSHOT_PATH
from app.alfador_tracker.views import endpoint

from . import schema, service

SETTING = 'QUESTLOG_FFXIV_WATCHLIST_PRODUCER'
PRODUCER_ROOT = service.ROOT + 'watchlist-producer/'
STATE_PATH = PRODUCER_ROOT + 'state/'
SNAPSHOT_PATH = FFXIV_WATCHLIST_SNAPSHOT_PATH
AUDIENCE = 'questlog.ffxiv-watchlist-producer.v1'
SCOPE = 'ffxiv:watchlist:write'
REQUEST_SCHEMA = 'questlog.ffxiv-watchlist-producer-request.v1'
HEX = re.compile('[a-f0-9]{64}')
SEGMENT = re.compile(rb'[A-Za-z0-9_-]+')


@dataclass(frozen=True)
class Binding:
    owner: int
    journey: str
    grant: str
    character_commitment: str
    producer: str
    game_build: str
    key: ec.EllipticCurvePublicKey
    key_id: str


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate key')
    return result


def _invalid_constant(_value: str) -> None:
    raise ValueError('nonfinite number')


def _json(raw: bytes | str) -> dict:
    value = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_constant)
    if not isinstance(value, dict):
        raise ValueError('expected object')
    return value


def _segment(raw: bytes) -> bytes:
    if not SEGMENT.fullmatch(raw):
        raise ValueError('invalid base64url')
    decoded = urlsafe_b64decode(raw + b'=' * (-len(raw) % 4))
    if urlsafe_b64encode(decoded).rstrip(b'=') != raw:
        raise ValueError('noncanonical base64url')
    return decoded


def _binding(setting: str = SETTING, unavailable: str = 'watchlist_upload_unavailable') -> Binding:
    raw = os.environ.get(setting, '')
    try:
        if not 0 < len(raw) <= 2048:
            raise ValueError('missing binding')
        data = _json(raw)
        service.exact(data, {'owner', 'journey', 'grant', 'character_commitment',
                             'producer', 'game_build', 'public_key_spki'})
        owner = service.number(data['owner'], 1)
        journey = service.token(data['journey'])
        grant = service.token(data['grant'], r'[A-Za-z0-9_-]{22,80}')
        approved = {key: data[key] for key in ('character_commitment', 'producer', 'game_build')}
        if any(not isinstance(value, str) or not HEX.fullmatch(value) for value in approved.values()):
            raise ValueError('invalid identity')
        der = _segment(data['public_key_spki'].encode('ascii'))
        key = serialization.load_der_public_key(der)
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError('invalid key')
        if key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) != der:
            raise ValueError('expected canonical SPKI')
        return Binding(owner, journey, grant, **approved, key=key, key_id=sha256(der).hexdigest())
    except (ValueError, TypeError, AttributeError, RecursionError, UnsupportedAlgorithm):
        raise TrackerError(unavailable, status=403) from None


def _fresh(claim: dict, now: int) -> None:
    issued, expires = claim['iat'], claim['exp']
    service.require(type(issued) is int and type(expires) is int
                    and 0 < expires - issued <= 30 and 0 <= issued <= now,
                    'invalid_signature', 401)
    service.require(now < expires, 'signature_expired', 401)


def _signed_request(request, binding: Binding, path: str, now: int, *,
                    schema_name: str = REQUEST_SCHEMA, audience: str = AUDIENCE,
                    scope: str = SCOPE, unavailable: str = 'watchlist_upload_unavailable') -> dict:
    service.require(not request.headers.get('Authorization'), 'invalid_signature', 401)
    service.require(request.content_type == 'application/jose' and not request.content_params,
                    'unsupported_media_type', 415)
    try:
        head, payload, signature = request.body.split(b'.')
        if _json(_segment(head)) != {'alg': 'ES256', 'kid': binding.key_id}:
            raise ValueError('invalid header')
        raw = _segment(signature)
        if len(raw) != 64:
            raise ValueError('invalid signature length')
        encoded = utils.encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
        binding.key.verify(encoded, head + b'.' + payload, ec.ECDSA(hashes.SHA256()))
        claim = _json(_segment(payload))
    except (InvalidSignature, ValueError, RecursionError):
        raise TrackerError('invalid_signature', status=401) from None
    service.exact(claim, {'schema', 'aud', 'scope', 'method', 'path', 'iat', 'exp',
                          'character_commitment', 'producer', 'game_build', 'body'})
    service.require(claim['schema'] == schema_name and claim['aud'] == audience
                    and claim['method'] == 'POST' and claim['path'] == path, 'invalid_signature', 401)
    service.require(claim['scope'] == scope and all(claim[field] == getattr(binding, field)
                    for field in ('character_commitment', 'producer', 'game_build')),
                    unavailable, 403)
    _fresh(claim, now)
    service.require(isinstance(claim['body'], dict))
    service.require(len(service.encode(claim['body']).encode()) <= 16384, 'request_too_large', 413)
    return claim


def _admit(request, db, path: str) -> tuple[Binding, dict]:
    service.require(request.is_secure(), 'https_required', 403)
    binding = _binding()
    claim = _signed_request(request, binding, path, int(time.time()))
    auth.rate(db, 'ffxiv-watchlist-producer:' + binding.key_id, 30)
    db.commit()
    return binding, claim


def _active(db, row, binding: Binding, claim: dict, now: int, *, setup_collection: bool = False) -> dict:
    _fresh(claim, now)
    service.require(row['source_id'] is not None and row['grant_id'] == binding.grant
                    and row['character_commitment'] == binding.character_commitment,
                    'watchlist_upload_unavailable', 403)
    current = json.loads(row['state'])
    service.require(current['status'] != 'paused', 'tracking_paused', 403)
    service.require(current['status'] == 'tracking' and current['context'] is not None
                    and now < current['lease_until'], 'fresh_tracking_context_required', 409)
    service.policy(db, binding.owner)
    try:
        service.grant(db, binding.owner, binding.grant, PLAY_PROGRESS_SCOPE, now,
                      also_required=(PLAY_CONTROL_SCOPE,), setup_journey=binding.journey,
                      setup_collection=setup_collection)
    except TrackerError as error:
        if error.status in (401, 403):
            raise TrackerError('watchlist_upload_unavailable', status=403) from None
        raise
    return current


@endpoint(['POST'], producer_lane='ffxiv-watchlist', body_max=24 * 1024)
def binding_state(request, db, _principal):
    binding, claim = _admit(request, db, STATE_PATH)
    service.exact(claim['body'], set())
    now = int(time.time())
    row = service.owned(db, binding.owner, binding.journey)
    current = _active(db, row, binding, claim, now)
    return {'schema': 'questlog.ffxiv-watchlist-producer-state.v1', 'server_now': now,
            'generation': current['generation'], 'revision': row['revision']}


@endpoint(['POST'], producer_lane='ffxiv-watchlist', body_max=FFXIV_WATCHLIST_SNAPSHOT_MAX)
def snapshots(request, db, _principal):
    binding, claim = _admit(request, db, SNAPSHOT_PATH)
    # The signed credential is scoped to this route. This internal adapter
    # invokes the existing Journey transaction with the server-resolved grant.
    owner = auth.Principal(binding.owner, binding.grant, frozenset({SCOPES[2]}), '', '')

    def verify_locked(row):
        _active(db, row, binding, claim, int(time.time()))

    body = claim['body']
    try:
        result = service.watchlist(db, owner, binding.journey, body,
                                   bind=verify_locked, producer_clock=time.time)
    except TrackerError as error:
        if error.code == 'invalid_token':
            raise TrackerError('watchlist_upload_unavailable', status=403) from None
        raise
    receipt = db.execute(select(schema.receipts.c.payload).where(
        schema.receipts.c.journey_id == binding.journey,
        schema.receipts.c.operation_id == body['operation_id'],
    )).scalar_one()
    return {'schema': 'questlog.ffxiv-watchlist-producer-ack.v1',
            'operation_id': body['operation_id'], 'applied_revision': json.loads(receipt)['expected_revision'] + 1,
            'current_revision': result['revision'], 'active_snapshot_id': result['active_watchlist']}
