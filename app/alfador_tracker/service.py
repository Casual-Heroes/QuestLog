"""Explicit Tracker authority, transactional code/refresh use and revocation."""
from dataclasses import dataclass
import hmac
import json
import re
import secrets
import time

from sqlalchemy import select, insert, update, text, and_
from . import schema as s
from .protocol import (CLIENT, AUDIENCE, SCOPES, ACCESS_SECONDS, IDLE_SECONDS,
    ABSOLUTE_SECONDS, TrackerError, opaque, digest, purpose_hash, cipher,
    decrypt_state, challenge, scopes, redirect_uri, version, identifier, BUILD_WRITE_SCOPE, JOURNEY_LIFECYCLE_SCOPE, ENROLLMENT_SCOPE, GAMEPLAY_SCOPES, RECOVERY_SCOPE)

MAX_ACTIVE_TRACKER_CONNECTIONS = 50


def account(db, owner, *, lock=False):
    suffix = ' FOR UPDATE' if lock and db.bind.dialect.name != 'sqlite' else ''
    row = db.execute(text('SELECT id,username FROM web_users WHERE id=:id '
                          'AND is_banned=0 AND is_disabled=0' + suffix), {'id': owner}).mappings().first()
    if not row:
        raise TrackerError('invalid_token', 'The account authorization is unavailable.', 401)
    return row


def policy(db, *, owner=None, active=True, current=False):
    query = select(s.clients).where(s.clients.c.client_id == CLIENT)
    if current:
        query = query.with_for_update(read=True)
    value = db.execute(query).mappings().first()
    if not value:
        raise TrackerError('service_unavailable', 'Tracker account integration is not configured.', 503)
    try:
        owners = json.loads(value['allowed_owners'])
        allowed = scopes(value['scopes'])
        if not isinstance(owners, list) or len(owners) > 100 or any(type(x) is not int or x <= 0 for x in owners):
            raise ValueError()
    except (ValueError, TypeError, TrackerError):
        raise TrackerError('service_unavailable', status=503) from None
    if active and (not value['enabled'] or (owner is not None and owner not in owners)):
        raise TrackerError('integration_disabled', 'Tracker account integration is not enabled for this account.', 403)
    return {**value, 'owners': owners, 'scopes': allowed}


def rate(db, key, limit, *, seconds=60, now=None):
    now = int(time.time()) if now is None else now
    window = now // seconds
    hashed = purpose_hash('rate', key)
    values = {'key': hashed, 'window': window, 'count': 1, 'expires_at': now + seconds + 120}
    if db.bind.dialect.name == 'mysql':
        from sqlalchemy.dialects.mysql import insert as dialect_insert
        statement = dialect_insert(s.rates).values(**values)
        statement = statement.on_duplicate_key_update(count=s.rates.c.count + 1)
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
        statement = dialect_insert(s.rates).values(**values)
        statement = statement.on_conflict_do_update(index_elements=['key','window'], set_={'count': s.rates.c.count + 1})
    db.execute(statement)
    count = db.execute(select(s.rates.c.count).where(s.rates.c.key == hashed, s.rates.c.window == window)).scalar_one()
    if count > limit:
        raise TrackerError('rate_limited', 'Wait before retrying this request.', 429, persist=True)
    return count


def audit(db, event, decision, reason, *, owner=None, grant=None, request_id=None,
          app_version=None, duration_ms=0, response_bytes=0, now=None):
    db.execute(insert(s.audits).values(id=opaque(), owner_id=owner, grant_id=grant,
        event=event, decision=decision, reason=reason, request_id=request_id or opaque(),
        created_at=int(time.time()) if now is None else now, policy_version=1,
        app_version=app_version, protocol_version=1, duration_ms=max(0, int(duration_ms)),
        response_bytes=max(0, int(response_bytes))))


def begin_authorization(db, data, browser_binding, *, owner=0, now=None):
    now = int(time.time()) if now is None else now
    p = policy(db, owner=owner or None)
    if data['client_id'] != CLIENT or data['response_type'] != 'code' or data['code_challenge_method'] != 'S256':
        raise TrackerError('invalid_request')
    version(data['app_version'], data['protocol_version'], p['minimum_version'])
    selected = scopes(data['scope'])
    purpose=data.get('authorization_purpose','connect')
    if purpose not in ('connect','recover_tracking'):
        raise TrackerError('invalid_request')
    if purpose=='recover_tracking' and (not {SCOPES[2],RECOVERY_SCOPE,GAMEPLAY_SCOPES[0]}<=set(selected.split())
            or ENROLLMENT_SCOPE in selected.split()):
        raise TrackerError('invalid_scope')
    if not set(selected.split()) <= set(p['scopes'].split()):
        raise TrackerError('invalid_scope')
    from .protocol import STATE_RE
    if not STATE_RE.fullmatch(data['state']) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', data['code_challenge']):
        raise TrackerError('invalid_request')
    uri = redirect_uri(data['redirect_uri'])
    identifier_value = opaque()
    # Authenticated encryption binds purpose to this exact request and scope
    # set. No new DB column and no browser-controlled POST context are needed.
    envelope={'schema':'tracker-authorization-context.v1','state':data['state'],
        'purpose':purpose,'request_id':identifier_value,'client_id':CLIENT,'scope_digest':digest(selected)}
    db.execute(insert(s.authorizations).values(id=identifier_value, owner_id=owner,
        client_id=CLIENT, browser_hash=digest(browser_binding), state_hash=digest(data['state']),
        state_encrypted=cipher().encrypt(json.dumps(envelope,separators=(',',':')).encode()).decode(),
        pkce_challenge=data['code_challenge'], redirect_uri=uri, scopes=selected,
        status='pending', app_version=data['app_version'], created_at=now, expires_at=now+300))
    return identifier_value


def authorization_context(row):
    """Read immutable intent from the original pending authorization only."""
    value=decrypt_state(row['state_encrypted'])
    from .protocol import STATE_RE
    if STATE_RE.fullmatch(value):
        return {'state':value,'purpose':'connect'}  # Pending pre-upgrade request.
    try:
        envelope=json.loads(value)
        if (not isinstance(envelope,dict) or set(envelope)!={'schema','state','purpose','request_id','client_id','scope_digest'}
                or envelope['schema']!='tracker-authorization-context.v1'
                or envelope['purpose'] not in ('connect','recover_tracking')
                or envelope['request_id']!=row['id'] or envelope['client_id']!=row['client_id']
                or envelope['scope_digest']!=digest(row['scopes'])
                or not isinstance(envelope['state'],str) or not STATE_RE.fullmatch(envelope['state'])
                or digest(envelope['state'])!=row['state_hash']):
            raise ValueError()
    except (ValueError,TypeError):
        raise TrackerError('invalid_grant') from None
    return envelope


def authorization(db, transaction_id, browser_binding, *, owner, now=None, lock=False):
    now = int(time.time()) if now is None else now
    identifier(transaction_id)
    query = select(s.authorizations).where(s.authorizations.c.id == transaction_id)
    if lock:
        query = query.with_for_update()
    row = db.execute(query).mappings().first()
    if (not row or not hmac.compare_digest(row['browser_hash'], digest(browser_binding))
            or row['status'] != 'pending' or row['expires_at'] <= now
            or row['owner_id'] not in (0, owner)):
        raise TrackerError('not_found', status=404)
    policy(db, owner=owner)
    account(db, owner)
    return row


def consent(db, transaction_id, browser_binding, owner, decision, selected, *, now=None):
    now = int(time.time()) if now is None else now
    row = authorization(db, transaction_id, browser_binding, owner=owner, now=now, lock=True)
    context=authorization_context(row)
    state=context['state']
    if decision == 'deny':
        db.execute(update(s.authorizations).where(s.authorizations.c.id == row['id']).values(
            status='denied', owner_id=owner, state_encrypted=''))
        audit(db, 'authorization', 'deny', 'human_denied', owner=owner, now=now)
        return row['redirect_uri'], {'error': 'access_denied', 'state': state}
    if decision != 'approve':
        raise TrackerError('invalid_request')
    selected = scopes(selected)
    if not set(selected.split()) <= set(row['scopes'].split()):
        raise TrackerError('invalid_scope')
    if context['purpose']=='recover_tracking' and RECOVERY_SCOPE in selected.split() and GAMEPLAY_SCOPES[0] not in selected.split():
        raise TrackerError('recovery_tracking_requires_timing',status=400)
    code = 'qatc_' + secrets.token_urlsafe(32)
    db.execute(update(s.authorizations).where(s.authorizations.c.id == row['id']).values(
        owner_id=owner, status='approved', scopes=selected, code_hash=digest(code),
        code_expires_at=now+60, state_encrypted=''))
    audit(db, 'authorization', 'allow', 'human_approved', owner=owner, now=now)
    audit(db,'authorization_context','allow',context['purpose'],owner=owner,request_id=row['id'],now=now)
    return row['redirect_uri'], {'code': code, 'state': state}


def _subject(db, owner):
    value = db.execute(select(s.subjects.c.id).where(s.subjects.c.owner_id == owner)).scalar_one_or_none()
    if not value:
        value = opaque()
        db.execute(insert(s.subjects).values(id=value, owner_id=owner))
    return value


def _issue(db, grant, *, now):
    access = 'qata_' + secrets.token_urlsafe(32)
    refresh = 'qatr_' + secrets.token_urlsafe(32)
    idle = min(now + IDLE_SECONDS, grant['absolute_expires_at'])
    for raw, kind, expiry in ((access,'access',min(now+ACCESS_SECONDS,grant['absolute_expires_at'])),
                              (refresh,'refresh',idle)):
        db.execute(insert(s.credentials).values(digest=digest(raw), grant_id=grant['id'],
            kind=kind, created_at=now, expires_at=expiry, consumed_at=None))
    db.execute(update(s.grants).where(s.grants.c.id == grant['id']).values(idle_expires_at=idle))
    return {'token_type':'Bearer', 'access_token':access, 'expires_in':min(ACCESS_SECONDS,grant['absolute_expires_at']-now),
        'refresh_token':refresh, 'refresh_idle_expires_at':idle, 'refresh_absolute_expires_at':grant['absolute_expires_at'],
        'scope':grant['scopes'], 'subject_id':_subject(db, grant['owner_id']),
        'device_grant_id':grant['id'], 'audience':AUDIENCE, 'protocol_version':1}


def exchange(db, data, *, app_version, protocol_version, now=None):
    now = int(time.time()) if now is None else now
    if data['client_id'] != CLIENT:
        raise TrackerError('invalid_client')
    supplied = challenge(data['code_verifier'])
    row = db.execute(select(s.authorizations).where(s.authorizations.c.code_hash == digest(data['code'])).with_for_update()).mappings().first()
    if (not row or row['status'] != 'approved' or row['consumed_at'] is not None
            or row['code_expires_at'] <= now or row['client_id'] != CLIENT
            or not hmac.compare_digest(row['state_hash'], digest(data['state']))
            or not hmac.compare_digest(row['pkce_challenge'], supplied)
            or row['redirect_uri'] != data['redirect_uri']):
        raise TrackerError('invalid_grant')
    p = policy(db, owner=row['owner_id'])
    version(app_version, protocol_version, p['minimum_version'])
    account(db, row['owner_id'], lock=True)
    identifier(data['installation_id'])
    name = data['device_name']
    if not re.fullmatch(r'[^\x00-\x1f\x7f]{1,80}', name):
        raise TrackerError('invalid_request')
    if not set(row['scopes'].split()) <= set(p['scopes'].split()):
        raise TrackerError('invalid_scope')
    current = list(db.execute(select(s.grants).where(s.grants.c.owner_id == row['owner_id'],
        s.grants.c.client_id == CLIENT, s.grants.c.revoked_at.is_(None),
        s.grants.c.absolute_expires_at > now, s.grants.c.idle_expires_at > now).with_for_update()).mappings())
    if len(current) >= MAX_ACTIVE_TRACKER_CONNECTIONS:
        raise TrackerError('device_limit', 'Revoke an existing Tracker device before adding another.', 409)
    # Installation IDs are labels, not authority to take over another grant.
    # Each browser approval creates a new independent family. Rotation uses
    # possession of the old refresh token; recovery uses owner browser revoke.
    grant = dict(id=opaque(), owner_id=row['owner_id'], client_id=CLIENT, audience=AUDIENCE,
        installation_id=data['installation_id'],device_name=name,scopes=row['scopes'],created_at=now,
        idle_expires_at=now+IDLE_SECONDS,absolute_expires_at=now+ABSOLUTE_SECONDS,revoked_at=None)
    db.execute(insert(s.grants).values(**grant))
    db.execute(update(s.authorizations).where(s.authorizations.c.id == row['id'],
        s.authorizations.c.consumed_at.is_(None)).values(consumed_at=now))
    result = _issue(db, grant, now=now)
    audit(db,'code_exchange','allow','code_consumed',owner=grant['owner_id'],grant=grant['id'],app_version=app_version,now=now)
    return result


def _valid_grant(db, grant, *, now, current=False):
    if (not grant or grant['client_id'] != CLIENT or grant['audience'] != AUDIENCE
            or grant['revoked_at'] is not None or grant['absolute_expires_at'] <= now
            or grant['idle_expires_at'] <= now):
        raise TrackerError('invalid_token', status=401)
    p = policy(db, owner=grant['owner_id'], current=current)
    if not set(grant['scopes'].split()) <= set(p['scopes'].split()):
        raise TrackerError('invalid_token', status=401)
    account(db, grant['owner_id'])
    return p


def refresh(db, data, *, app_version, protocol_version, now=None):
    now = int(time.time()) if now is None else now
    if data['client_id'] != CLIENT or not data['refresh_token'].startswith('qatr_'):
        raise TrackerError('invalid_grant')
    credential = db.execute(select(s.credentials).where(s.credentials.c.digest == digest(data['refresh_token']),
        s.credentials.c.kind == 'refresh').with_for_update()).mappings().first()
    if not credential:
        raise TrackerError('invalid_grant')
    grant = db.execute(select(s.grants).where(s.grants.c.id == credential['grant_id']).with_for_update()).mappings().first()
    p = _valid_grant(db, grant, now=now)
    version(app_version, protocol_version, p['minimum_version'])
    if credential['consumed_at'] is not None:
        db.execute(update(s.grants).where(s.grants.c.id == grant['id']).values(revoked_at=now,revocation_reason='refresh_reuse'))
        audit(db,'refresh','deny','refresh_reuse',owner=grant['owner_id'],grant=grant['id'],now=now)
        raise TrackerError('invalid_grant', persist=True)
    if credential['expires_at'] <= now:
        raise TrackerError('invalid_grant')
    rate(db,'refresh-grant:'+grant['id'],30,now=now)
    db.execute(update(s.credentials).where(s.credentials.c.digest == credential['digest']).values(consumed_at=now))
    result = _issue(db,grant,now=now)
    audit(db,'refresh','allow','rotated',owner=grant['owner_id'],grant=grant['id'],app_version=app_version,now=now)
    return result


def revoke(db, data, *, now=None):
    now = int(time.time()) if now is None else now
    if data['client_id'] != CLIENT:
        return
    credential = db.execute(select(s.credentials).where(s.credentials.c.digest == digest(data['token']),
        s.credentials.c.kind == 'refresh')).mappings().first()
    if not credential or credential['expires_at'] <= now:
        return
    grant = db.execute(select(s.grants).where(s.grants.c.id == credential['grant_id'],
        s.grants.c.client_id == CLIENT, s.grants.c.audience == AUDIENCE).with_for_update()).mappings().first()
    if grant and grant['revoked_at'] is None:
        db.execute(update(s.grants).where(s.grants.c.id == grant['id']).values(revoked_at=now,revocation_reason='logout'))
        audit(db,'revoke','allow','logout',owner=grant['owner_id'],grant=grant['id'],now=now)


@dataclass(frozen=True)
class Principal:
    owner: int
    grant: str
    scopes: frozenset
    username: str
    app_version: str


def authenticate(db, raw, required, app_version, protocol_version, *, now=None, final=False):
    now = int(time.time()) if now is None else now
    if not raw.startswith('qata_') or not 43 <= len(raw) <= 128:
        raise TrackerError('invalid_token', status=401)
    credential = db.execute(select(s.credentials).where(s.credentials.c.digest == digest(raw),
        s.credentials.c.kind == 'access')).mappings().first()
    if not credential or credential['expires_at'] <= now:
        raise TrackerError('invalid_token', status=401)
    query = select(s.grants).where(s.grants.c.id == credential['grant_id'])
    if final:
        query = query.with_for_update(read=True)
    grant = db.execute(query).mappings().first()
    p = _valid_grant(db,grant,now=now,current=final)
    version(app_version,protocol_version,p['minimum_version'])
    if required not in grant['scopes'].split():
        raise TrackerError('insufficient_scope',status=403)
    owner = account(db,grant['owner_id'])
    if required in (BUILD_WRITE_SCOPE, JOURNEY_LIFECYCLE_SCOPE, ENROLLMENT_SCOPE,*GAMEPLAY_SCOPES,RECOVERY_SCOPE) and not db.execute(text('SELECT email_verified FROM web_users WHERE id=:owner'),{'owner':owner['id']}).scalar_one():
        raise TrackerError('verify_email','Verify your QuestLog email before changing builds or Journeys.',403)
    return Principal(owner['id'],grant['id'],frozenset(grant['scopes'].split()),str(owner['username']),app_version)
