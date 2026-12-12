"""Revocable owner consent for one Journey's signed duty death stream."""
from hashlib import sha256
from hmac import compare_digest
import json

from sqlalchemy import update

from app.alfador_tracker import service as auth
from app.alfador_tracker.protocol import PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE, TrackerError

from . import duty_producer as duty, schema, service

FIELD = 'duty_death_consent'


def _fingerprint(binding) -> str:
    fields = (binding.owner, binding.journey, binding.grant, binding.character_commitment,
              binding.producer, binding.game_build, binding.key_id)
    return sha256(service.encode(fields).encode()).hexdigest()


def _configured(row):
    try:
        binding = duty.signing._binding(duty.SETTING, duty.UNAVAILABLE)
    except TrackerError:
        return None
    # Only the configured duty identity may display a new approval.
    return binding if duty._matches(row, binding) else None


def _policy_allows_deaths(db, row) -> bool:
    policy = auth.policy(db, owner=row['owner_id'], current=True)
    return PLAY_DEATH_SCOPE in policy['scopes'].split()


def _allowed_grant(db, row, now: int, *, death: bool) -> bool:
    if row['grant_id'] is None:
        return False
    try:
        service.policy(db, row['owner_id'])
        if not _policy_allows_deaths(db, row):
            return False
        required = (PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE) if death else (PLAY_CONTROL_SCOPE,)
        service.grant(db, row['owner_id'], row['grant_id'], PLAY_PROGRESS_SCOPE, now,
                      also_required=required, setup_journey=row['id'])
    except TrackerError:
        return False
    return True


def _selection(row, binding):
    saved = json.loads(row['state']).get(FIELD)
    fingerprint = _fingerprint(binding) if binding is not None else None
    return saved, fingerprint


def _version(saved, fingerprint) -> str:
    return sha256(service.encode((saved, fingerprint)).encode()).hexdigest()


def preference(db, row, now: int) -> dict | None:
    if row is None:
        return None
    binding = _configured(row)
    saved, fingerprint = _selection(row, binding)
    if binding is None and not (saved and saved['granted']):
        return None
    can_enable = binding is not None and _allowed_grant(db, row, now, death=False)
    if saved is not None:
        enabled = bool(can_enable and saved['binding'] == fingerprint and saved['granted'])
    else:
        enabled = bool(can_enable and _allowed_grant(db, row, now, death=True))
    return {'enabled': enabled, 'can_enable': can_enable,
            'can_revoke': enabled or bool(saved and saved['granted']),
            'version': _version(saved, fingerprint)}


def save(db, canonical, source, decision: str, version: str, now: int) -> None:
    if source is None:
        raise ValueError('This Journey has no Tracker connection.')
    if decision not in ('enable', 'disable') or not isinstance(version, str) or len(version) != 64 or not version.isascii():
        raise ValueError('Choose whether to record personal deaths during verified duties.')
    row = service.owned(db, canonical['user_id'], source['id'], lock=True)
    if row['source_id'] != canonical['id']:
        raise ValueError('This Journey connection changed. Reload before saving.')
    binding = _configured(row)
    saved, fingerprint = _selection(row, binding)
    if not compare_digest(version, _version(saved, fingerprint)):
        raise ValueError('This Journey connection or setting changed. Reload before saving.')
    enabled = decision == 'enable'
    if enabled and (canonical['ended_at'] is not None or binding is None
                    or not _allowed_grant(db, row, now, death=False)):
        raise ValueError('The approved duty producer must be connected to this Journey.')
    if fingerprint is None:
        if saved is None:
            return
        fingerprint = saved['binding']
    if saved and saved['binding'] == fingerprint and saved['granted'] == enabled:
        return
    current = json.loads(row['state'])
    if enabled:
        # Life edges while consent was off cannot complete the prior sequence.
        # A new consent period advertises an empty cursor for the same duty.
        current.pop('duty_deaths', None)
    current[FIELD] = {'binding': fingerprint, 'granted': enabled, 'changed_at': now}
    journeys = schema.journeys
    db.execute(update(journeys).where(journeys.c.id == row['id'], journeys.c.owner_id == row['owner_id'])
               .values(state=service.encode(current)))
    auth.audit(db, 'ffxiv_duty_death_consent', 'allow', 'enabled' if enabled else 'revoked',
               owner=row['owner_id'], grant=row['grant_id'], now=now)


def require_signed(db, row, binding, now: int) -> int | None:
    """Check only this producer; never add authority to the general Tracker grant."""
    service.require(_policy_allows_deaths(db, row), 'death_upload_unavailable', 403)
    saved, fingerprint = _selection(row, binding)
    if saved is None:
        # Preserve the already-consented Tracker death scope on the original path.
        service.require(_allowed_grant(db, row, now, death=True), 'death_upload_unavailable', 403)
        return None
    service.require(saved['binding'] == fingerprint and saved['granted'], 'death_upload_unavailable', 403)
    return saved['changed_at']
