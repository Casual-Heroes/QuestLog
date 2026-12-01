"""Consent and short-lived Core access for one signed-in QuestLog browser session."""

import time

from sqlalchemy import and_, insert, or_, select

from . import research_policy, schema, service
from .protocol import ACCESS_SECONDS, CONSENT, CONSENT_V3, RESEARCH_SCOPE, Denied, digest, opaque

SCOPE = 'ai:conversation'
RESEARCH_SCOPES = f'{SCOPE} {RESEARCH_SCOPE}'
GRANT_SECONDS = 7 * 86400


def device(owner, browser_session):
    return f'questlog-web-{owner}-{browser_session}'


def create(db, owner, device_id, now=None, *, research=False):
    now = int(time.time()) if now is None else now
    service.account(db, owner)
    service.policy(db, owner)
    if research and not research_policy.enabled(db, owner):
        raise Denied('web_research_unavailable', 403)
    if db.execute(select(schema.subjects.c.id).where(schema.subjects.c.owner_id == owner)).first() is None:
        db.execute(insert(schema.subjects).values(id=opaque(), owner_id=owner))
    grant_id = opaque()
    db.execute(insert(schema.grants).values(
        id=grant_id, owner_id=owner, device_id=device_id,
        scopes=RESEARCH_SCOPES if research else SCOPE,
        consent_version=CONSENT_V3 if research else CONSENT,
        created_at=now, absolute_expires_at=now + GRANT_SECONDS,
        idle_expires_at=now + GRANT_SECONDS, revoked_at=None,
    ))
    service.audit(db, 'web_research_consent' if research else 'web_conversation_consent',
                  owner=owner, grant=grant_id, now=now)
    return grant_id


def access(db, owner, device_id, grant_id, now=None):
    now = int(time.time()) if now is None else now
    service.account(db, owner)
    service.policy(db, owner)
    row = db.execute(select(schema.grants).where(
        schema.grants.c.id == grant_id, schema.grants.c.owner_id == owner,
        schema.grants.c.device_id == device_id, schema.grants.c.revoked_at.is_(None),
        or_(
            and_(schema.grants.c.scopes == SCOPE, schema.grants.c.consent_version == CONSENT),
            and_(schema.grants.c.scopes == RESEARCH_SCOPES, schema.grants.c.consent_version == CONSENT_V3),
        ),
        schema.grants.c.absolute_expires_at > now, schema.grants.c.idle_expires_at > now,
    ).with_for_update()).mappings().first()
    if not row:
        raise Denied('web_consent_required', 403)
    research = row['consent_version'] == CONSENT_V3
    if research and not research_policy.enabled(db, owner):
        raise Denied('web_consent_required', 403)
    token = opaque()
    expiry = min(now + ACCESS_SECONDS, row['absolute_expires_at'], row['idle_expires_at'])
    db.execute(insert(schema.credentials).values(
        digest=digest('access:' + token), grant_id=grant_id, kind='access',
        issued_at=now, expires_at=expiry, consumed_at=None,
    ))
    credential = {'access_token': token, 'device_id': device_id, 'expires_at': expiry}
    if research:
        credential['research'] = True
    return credential
