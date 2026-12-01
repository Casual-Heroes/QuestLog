"""Owner/device-bound AI consent, atomic credentials and uncached introspection."""
import hmac
import json
import time

from cryptography.fernet import InvalidToken
from sqlalchemy import select, insert, update, text

from . import schema as s
from .protocol import (CLIENT, AUDIENCE, ISSUER, CONSENT, SCOPES, ACCESS_SECONDS,
    IDLE_SECONDS, ABSOLUTE_SECONDS, TOKEN_RE, DEVICE_RE, Denied, opaque, digest,
    cipher, fields, redirect, scopes, challenge)
from .protocol import CONSENT_V2, CONSENT_V3, ACTIVITY_SCOPE, RESEARCH_SCOPE


def audit(db, event, decision='allow', owner=None, grant=None, request_id=None, now=None):
    db.execute(insert(s.audits).values(id=opaque(), owner_id=owner, grant_id=grant,
        event=event, decision=decision, request_id=request_id or opaque(), created_at=int(time.time()) if now is None else now))


def rate(db, key, limit, now=None):
    now = int(time.time()) if now is None else now
    values = {'key': digest('rate:' + key), 'window': now // 60, 'count': 1}
    if db.bind.dialect.name == 'mysql':
        from sqlalchemy.dialects.mysql import insert as dialect_insert
        statement = dialect_insert(s.rates).values(**values)
        statement = statement.on_duplicate_key_update(count=s.rates.c.count + 1)
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
        statement = dialect_insert(s.rates).values(**values)
        statement = statement.on_conflict_do_update(index_elements=['key', 'window'], set_={'count': s.rates.c.count + 1})
    db.execute(statement)
    count = db.execute(select(s.rates.c.count).where(s.rates.c.key == values['key'], s.rates.c.window == values['window'])).scalar_one()
    if count > limit:
        raise Denied('rate_limited', 429, persist=True)
    return count


def policy(db, owner=None):
    row = db.execute(select(s.clients).where(s.clients.c.id == CLIENT).with_for_update(read=True)).mappings().first()
    if not row or not row['enabled']:
        raise Denied('integration_disabled', 403)
    owners = json.loads(row['owners'])
    if not isinstance(owners, list) or not owners or any(type(x) is not int or x <= 0 for x in owners):
        raise Denied('service_unavailable', 503)
    if owner is not None and owner not in owners:
        raise Denied('integration_disabled', 403)


def account(db, owner):
    suffix = ' FOR UPDATE' if db.bind.dialect.name != 'sqlite' else ''
    row = db.execute(text('SELECT id FROM web_users WHERE id=:id AND is_banned=0 AND is_disabled=0' + suffix), {'id': owner}).first()
    if not row:
        raise Denied('invalid_grant', 401)


def activity_enabled(db):
    # Inspection avoids a failing SELECT poisoning transactions on old schemas.
    from sqlalchemy import inspect
    if not inspect(db.connection()).has_table(s.activity_policy.name):
        return False
    row = db.execute(select(s.activity_policy).where(s.activity_policy.c.id == 'activity').with_for_update(read=True)).mappings().first()
    return bool(row and row['enabled'] and row['core_release'] and row['desktop_version'])


def authorization_context(row):
    try:
        raw = cipher().decrypt(row['state_encrypted'].encode(), ttl=360).decode()
        if TOKEN_RE.fullmatch(raw) and len(raw) <= 128:
            return {'state': raw, 'consent_version': CONSENT}  # Existing pending v1.
        value = json.loads(raw)
        if (set(value) != {'state', 'consent_version'} or value['consent_version'] not in (CONSENT, CONSENT_V2, CONSENT_V3)
                or not TOKEN_RE.fullmatch(value['state']) or len(value['state']) > 128):
            raise ValueError()
        return value
    except (InvalidToken, ValueError, UnicodeError, KeyError, TypeError):
        raise Denied('invalid_grant') from None


def begin(db, data, now=None):
    now = int(time.time()) if now is None else now
    required = {'client_id', 'response_type', 'redirect_uri', 'scope', 'state', 'code_challenge', 'code_challenge_method', 'device_id'}
    fields(data, required | {'consent_version'}, required)
    policy(db)
    version = data.get('consent_version', CONSENT)
    selected = scopes(data['scope'], version)
    if version == CONSENT_V2 and not activity_enabled(db):
        raise Denied('activity_not_enabled', 403)
    if version == CONSENT_V3:
        from .research_policy import enabled
        if not enabled(db):
            raise Denied('research_not_enabled', 403)
        if ACTIVITY_SCOPE in selected.split() and not activity_enabled(db):
            raise Denied('activity_not_enabled', 403)
    if (data['client_id'] != CLIENT or data['response_type'] != 'code'
            or data['code_challenge_method'] != 'S256' or not DEVICE_RE.fullmatch(data['device_id'])
            or not TOKEN_RE.fullmatch(data['state']) or len(data['state']) > 128
            or not TOKEN_RE.fullmatch(data['code_challenge']) or len(data['code_challenge']) != 43):
        raise Denied()
    identity = opaque()
    db.execute(insert(s.authorizations).values(id=identity, owner_id=0, browser_hash=None,
        device_id=data['device_id'], redirect_uri=redirect(data['redirect_uri']),
        state_encrypted=cipher().encrypt(json.dumps({'state': data['state'], 'consent_version': version}).encode()).decode(),
        challenge=data['code_challenge'], scopes=selected, status='pending',
        created_at=now, expires_at=now + 300))
    return {'authorization_url': ISSUER + '/alfador-ai/authorize/?transaction=' + identity, 'expires_in': 300}


def browser_transaction(db, identity, owner, binding, now=None):
    now = int(time.time()) if now is None else now
    policy(db, owner)
    account(db, owner)
    row = db.execute(select(s.authorizations).where(s.authorizations.c.id == identity).with_for_update()).mappings().first()
    if (not row or row['status'] != 'pending' or row['expires_at'] <= now
            or row['owner_id'] not in (0, owner)
            or row['browser_hash'] not in (None, digest(binding))):
        raise Denied('not_found', 404)
    if authorization_context(row)['consent_version'] == CONSENT_V2 and not activity_enabled(db):
        raise Denied('activity_not_enabled', 403)
    if authorization_context(row)['consent_version'] == CONSENT_V3:
        from .research_policy import enabled
        if not enabled(db, owner):
            raise Denied('research_not_enabled', 403)
        if ACTIVITY_SCOPE in row['scopes'].split() and not activity_enabled(db):
            raise Denied('activity_not_enabled', 403)
    if row['browser_hash'] is None:
        db.execute(update(s.authorizations).where(s.authorizations.c.id == identity).values(owner_id=owner, browser_hash=digest(binding)))
    return dict(row)


def consent(db, identity, owner, binding, decision, observation=False, now=None, *, activity=False, research=False, consent_version=None):
    now = int(time.time()) if now is None else now
    row = browser_transaction(db, identity, owner, binding, now)
    context = authorization_context(row)
    state = context['state']
    if consent_version is not None and consent_version != context['consent_version']:
        raise Denied()
    if decision == 'deny':
        db.execute(update(s.authorizations).where(s.authorizations.c.id == identity).values(status='denied'))
        audit(db, 'consent', 'deny', owner=owner, now=now)
        return row['redirect_uri'], {'error': 'access_denied', 'state': state}
    requested = row['scopes'].split()
    if (decision != 'approve' or (observation and SCOPES[1] not in requested)
            or (activity and (context['consent_version'] not in (CONSENT_V2, CONSENT_V3) or ACTIVITY_SCOPE not in requested))
            or (research and (context['consent_version'] != CONSENT_V3 or RESEARCH_SCOPE not in requested))):
        raise Denied()
    selected = ' '.join([SCOPES[0]] + ([SCOPES[1]] if observation else []) + ([ACTIVITY_SCOPE] if activity else [])
        + ([RESEARCH_SCOPE] if research else []))
    code = opaque()
    db.execute(update(s.authorizations).where(s.authorizations.c.id == identity).values(
        status='approved', scopes=selected, code_hash=digest('code:' + code), code_expires_at=now + 60))
    audit(db, 'consent_observations' if observation else 'consent_conversation', owner=owner, now=now)
    if activity:
        audit(db, 'consent_activity', owner=owner, now=now)
    if research:
        audit(db, 'consent_research', owner=owner, now=now)
    return row['redirect_uri'], {'code': code, 'state': state}


def issue(db, grant, now):
    result = {}
    access_expiry = min(now + ACCESS_SECONDS, grant['absolute_expires_at'])
    for kind, expiry in (('access', access_expiry), ('refresh', min(now + IDLE_SECONDS, grant['absolute_expires_at']))):
        value = opaque()
        db.execute(insert(s.credentials).values(digest=digest(kind + ':' + value), grant_id=grant['id'], kind=kind,
            issued_at=now, expires_at=expiry, consumed_at=None))
        result[kind + '_token'] = value
    response = {**result, 'token_type': 'Bearer', 'expires_in': access_expiry - now,
            'issued_at': now, 'expires_at': access_expiry, 'scope': grant['scopes'],
            'refresh_idle_expires_at': min(now + IDLE_SECONDS, grant['absolute_expires_at']),
            'refresh_absolute_expires_at': grant['absolute_expires_at']}
    if grant['consent_version'] in (CONSENT_V2, CONSENT_V3):
        response['consent_version'] = grant['consent_version']
    return response


def exchange(db, data, now=None):
    now = int(time.time()) if now is None else now
    fields(data, {'grant_type', 'client_id', 'code', 'code_verifier', 'state', 'redirect_uri', 'device_id'})
    if data['client_id'] != CLIENT or data['grant_type'] != 'authorization_code' or not TOKEN_RE.fullmatch(data['code']):
        raise Denied('invalid_grant')
    policy(db)
    # Resolve owner, then lock account before transaction to serialize sign-ins.
    query = select(s.authorizations).where(s.authorizations.c.code_hash == digest('code:' + data['code']))
    found = db.execute(query).mappings().first()
    if not found:
        raise Denied('invalid_grant')
    account(db, found['owner_id'])
    policy(db, found['owner_id'])
    row = db.execute(query.with_for_update()).mappings().first()
    if (row['status'] != 'approved' or row['code_expires_at'] <= now or row['expires_at'] <= now
            or data['device_id'] != row['device_id'] or redirect(data['redirect_uri']) != row['redirect_uri']
            or not hmac.compare_digest(challenge(data['code_verifier']), row['challenge'])):
        raise Denied('invalid_grant')
    context = authorization_context(row)
    if context['consent_version'] == CONSENT_V2 and not activity_enabled(db):
        raise Denied('activity_not_enabled', 403)
    if context['consent_version'] == CONSENT_V3:
        from .research_policy import enabled
        if not enabled(db, row['owner_id']):
            raise Denied('research_not_enabled', 403)
        if ACTIVITY_SCOPE in row['scopes'].split() and not activity_enabled(db):
            raise Denied('activity_not_enabled', 403)
    if not hmac.compare_digest(data['state'], context['state']):
        raise Denied('invalid_grant')
    db.execute(update(s.authorizations).where(s.authorizations.c.id == row['id']).values(status='consumed'))
    subject = db.execute(select(s.subjects).where(s.subjects.c.owner_id == row['owner_id'])).first()
    if not subject:
        db.execute(insert(s.subjects).values(id=opaque(), owner_id=row['owner_id']))
    grant = {'id': opaque(), 'owner_id': row['owner_id'], 'device_id': row['device_id'], 'scopes': row['scopes'],
             'consent_version': context['consent_version'], 'created_at': now, 'absolute_expires_at': now + ABSOLUTE_SECONDS,
             'idle_expires_at': now + IDLE_SECONDS, 'revoked_at': None}
    db.execute(insert(s.grants).values(**grant))
    audit(db, 'exchange', owner=grant['owner_id'], grant=grant['id'], now=now)
    return issue(db, grant, now)


def grant_for(db, raw, kind, device, now):
    if not TOKEN_RE.fullmatch(raw) or not DEVICE_RE.fullmatch(device):
        raise Denied('invalid_grant', 401)
    cred_query = select(s.credentials).where(s.credentials.c.digest == digest(kind + ':' + raw), s.credentials.c.kind == kind)
    cred = db.execute(cred_query).mappings().first()
    if not cred:
        raise Denied('invalid_grant', 401)
    grant_query = select(s.grants).where(s.grants.c.id == cred['grant_id'])
    found = db.execute(grant_query).mappings().first()
    if not found:
        raise Denied('invalid_grant', 401)
    policy(db, found['owner_id'])
    account(db, found['owner_id'])
    grant = db.execute(grant_query.with_for_update()).mappings().one()
    cred = db.execute(cred_query.with_for_update()).mappings().one()
    if (grant['revoked_at'] is not None or grant['device_id'] != device or grant['consent_version'] not in (CONSENT, CONSENT_V2, CONSENT_V3)
            or grant['absolute_expires_at'] <= now or grant['idle_expires_at'] <= now
            or cred['expires_at'] <= now or cred['issued_at'] > now + 5
            or scopes(grant['scopes'], grant['consent_version']) != grant['scopes']):
        raise Denied('invalid_grant', 401)
    if grant['consent_version'] == CONSENT_V2 and not activity_enabled(db):
        raise Denied('invalid_grant', 401)
    if grant['consent_version'] == CONSENT_V3:
        from .research_policy import enabled
        if RESEARCH_SCOPE in grant['scopes'].split() and not enabled(db, grant['owner_id']):
            raise Denied('invalid_grant', 401)
        if ACTIVITY_SCOPE in grant['scopes'].split() and not activity_enabled(db):
            raise Denied('invalid_grant', 401)
    return dict(grant), dict(cred)


def refresh(db, data, now=None):
    now = int(time.time()) if now is None else now
    fields(data, {'grant_type', 'client_id', 'refresh_token', 'device_id'})
    if data['client_id'] != CLIENT or data['grant_type'] != 'refresh_token':
        raise Denied('invalid_grant')
    grant, credential = grant_for(db, data['refresh_token'], 'refresh', data['device_id'], now)
    if credential['consumed_at'] is not None:
        db.execute(update(s.grants).where(s.grants.c.id == grant['id']).values(revoked_at=now))
        audit(db, 'refresh_replay', 'deny', owner=grant['owner_id'], grant=grant['id'], now=now)
        raise Denied('invalid_grant', 401, persist=True)
    db.execute(update(s.credentials).where(s.credentials.c.digest == credential['digest']).values(consumed_at=now))
    db.execute(update(s.grants).where(s.grants.c.id == grant['id']).values(idle_expires_at=min(now + IDLE_SECONDS, grant['absolute_expires_at'])))
    audit(db, 'refresh', owner=grant['owner_id'], grant=grant['id'], now=now)
    return issue(db, grant, now)


def revoke(db, data, now=None):
    now = int(time.time()) if now is None else now
    fields(data, {'client_id', 'token', 'token_type_hint', 'device_id'})
    if data['client_id'] != CLIENT or data['token_type_hint'] != 'refresh_token' or not TOKEN_RE.fullmatch(data['token']) or not DEVICE_RE.fullmatch(data['device_id']):
        raise Denied()
    credential = db.execute(select(s.credentials).where(s.credentials.c.digest == digest('refresh:' + data['token']), s.credentials.c.kind == 'refresh')).mappings().first()
    if credential:
        grant = db.execute(select(s.grants).where(s.grants.c.id == credential['grant_id']).with_for_update()).mappings().first()
        if grant and grant['device_id'] == data['device_id']:
            db.execute(update(s.grants).where(s.grants.c.id == grant['id']).values(revoked_at=now))
            audit(db, 'revoke', owner=grant['owner_id'], grant=grant['id'], now=now)
    return {}


def introspect(db, data, now=None):
    now = int(time.time()) if now is None else now
    fields(data, {'token', 'device_id', 'audience'})
    if data['audience'] != AUDIENCE:
        raise Denied('invalid_request')
    try:
        grant, credential = grant_for(db, data['token'], 'access', data['device_id'], now)
        if (credential['consumed_at'] is not None or not 0 < credential['expires_at'] - credential['issued_at'] <= 600
                or now - credential['issued_at'] > 600 or credential['expires_at'] > now + 600):
            raise Denied('invalid_grant', 401)
    except Denied:
        return {'active': False}
    subject = db.execute(select(s.subjects.c.id).where(s.subjects.c.owner_id == grant['owner_id'])).scalar_one()
    schema = {CONSENT: 'questlog.alfador-ai.introspection.v1', CONSENT_V2: 'questlog.alfador-ai.introspection.v2',
        CONSENT_V3: 'questlog.alfador-ai.introspection.v3'}[grant['consent_version']]
    result = {'schema': schema, 'active': True, 'iss': ISSUER,
            'aud': AUDIENCE, 'client_id': CLIENT, 'subject_id': subject, 'grant_id': grant['id'],
            'device_id': grant['device_id'], 'consent_version': grant['consent_version'],
            'issued_at': credential['issued_at'], 'expires_at': credential['expires_at'],
            'scopes': grant['scopes'].split(), 'resources': []}
    if grant['consent_version'] == CONSENT_V3:
        result['capabilities'] = {'conversation': SCOPES[0] in grant['scopes'].split(),
            'local_observations': SCOPES[1] in grant['scopes'].split(),
            'steam_activity_read': ACTIVITY_SCOPE in grant['scopes'].split(),
            'game_research': RESEARCH_SCOPE in grant['scopes'].split(), 'private_context': False}
    return result
