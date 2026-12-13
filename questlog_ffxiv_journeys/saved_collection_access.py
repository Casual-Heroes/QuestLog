"""Explicit owner consent for Core to read one Journey's saved collections."""
from datetime import datetime, timezone
from hashlib import sha256
from hmac import compare_digest
import json
import os
import unicodedata
import time

from sqlalchemy import JSON, select, type_coerce, update

from app.alfador_ai import schema as ai_schema, service as ai
from app.alfador_ai.protocol import AUDIENCE, Denied, fields, opaque
from . import collections_views, companion_tracking, milestones, presentation, schema, service

FIELD = 'saved_collection_ai_v1'
PATH = '/api/v1/alfador-ai/ffxiv/collections/saved-read/'
FLAG = 'QUESTLOG_FFXIV_SAVED_COLLECTION_AI'
REQUEST = 'alfador.ffxiv-saved-collections-read.v1'
REPLY = 'questlog.ffxiv-saved-collections-page.v1'
VIEWS = ('cards', 'orchestrion', 'relics')


def _digest(value):
    return sha256(service.encode(value).encode()).hexdigest()


def _saved(row):
    return json.loads(row['state']).get(FIELD)


def enabled() -> bool:
    return os.environ.get(FLAG) == '1'


def _matches(row, choice, grant):
    return (type(choice) is list and len(choice) == 4
            and choice[:3] == [grant, row['grant_id'], row['character_commitment']])


def _revision(row):
    return _digest([row['id'], row['grant_id'], row['character_commitment'], _saved(row)])


def _eligible(grant, now):
    return (grant['revoked_at'] is None and min(grant['idle_expires_at'], grant['absolute_expires_at']) > now
            and collections_views.AI_SCOPES <= set(grant['scopes'].split()))


def _grants(db, owner):
    grants = ai_schema.grants
    return select(grants).where(grants.c.owner_id == owner, grants.c.revoked_at.is_(None))


def _bound_journeys(owner: int, grant_id: str):
    journeys = schema.journeys
    consent = type_coerce(journeys.c.state, JSON)[FIELD]
    return select(journeys).where(
        journeys.c.owner_id == owner, journeys.c.grant_id.is_not(None),
        consent[0].as_string() == grant_id,
        consent[1].as_string() == journeys.c.grant_id,
        consent[2].as_string() == journeys.c.character_commitment,
    )


def preference(db, row, now):
    if row is None:
        return None
    saved = _saved(row)
    if saved is None and (not enabled() or not row['grant_id'] or not milestones.available(db)):
        return None
    revision = _revision(row)
    eligible = []
    try:
        ai.policy(db, row['owner_id'])
        ai.account(db, row['owner_id'])
        if enabled() and service.source_authorized(db, row, now, also_required=(service.PLAY_PROGRESS_SCOPE,)):
            eligible = [grant for grant in db.execute(_grants(db, row['owner_id'])).mappings()
                        if _eligible(grant, now)]
    except Denied:
        pass
    return {'active': any(_matches(row, saved, grant['id']) for grant in eligible),
            'can_revoke': saved is not None, 'revision': revision,
            'choices': [{'value': _digest([revision, grant['id']]),
                         'label': 'Alfador connection approved ' +
                         datetime.fromtimestamp(grant['created_at'], timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}
                        for grant in sorted(eligible, key=lambda item: item['created_at'], reverse=True)]}


def save(db, canonical, source, data, now):
    decision = data.get('decision')
    fields = {'action', 'decision', 'consent_revision'}
    if decision == 'allow':
        fields.add('connection')
    if (source is None or decision not in ('allow', 'revoke')
            or set(data) - {'csrfmiddlewaretoken'} != fields
            or any(len(data.getlist(field)) != 1 for field in data)
            or len(data['consent_revision']) != 64 or not data['consent_revision'].isascii()
            or (decision == 'allow' and (len(data['connection']) != 64 or not data['connection'].isascii()))):
        raise ValueError('Choose one saved collection access decision.')
    owner = canonical['user_id']
    grant = None
    if decision == 'allow':
        if not enabled():
            raise ValueError('Saved collection access is unavailable.')
        try:
            ai.policy(db, owner)
            ai.account(db, owner)
        except Denied:
            raise ValueError('Connect an eligible Alfador AI connection before allowing access.') from None
        query = _grants(db, owner)
        for candidate in db.execute(query).mappings():
            if compare_digest(data['connection'], _digest([data['consent_revision'], candidate['id']])):
                grant = db.execute(query.where(ai_schema.grants.c.id == candidate['id'])
                                   .with_for_update()).mappings().first()
                break
        if grant is None or not _eligible(grant, now):
            raise ValueError('The Alfador connection changed. Reload before saving.')
    row = service.owned(db, owner, source['id'], lock=True)
    if row['source_id'] != canonical['id'] or not compare_digest(data['consent_revision'], _revision(row)):
        raise ValueError('The Journey connection changed. Reload before saving.')
    value = json.loads(row['state'])
    if grant is not None:
        if canonical['ended_at'] is not None or not row['character_commitment']:
            raise ValueError('An active linked Journey is required.')
        milestones.authorized(db, owner, row['id'], now)
        journeys = schema.journeys
        # The grant lock serializes approvals for this AI connection. Read
        # the latest selections even if this transaction has a prior snapshot.
        previous = db.execute(_bound_journeys(owner, grant['id']).with_only_columns(journeys.c.id)
                              .where(journeys.c.id != row['id']).limit(1)
                              .with_for_update(read=True)).scalar_one_or_none()
        if previous is not None:
            raise ValueError('Revoke saved collection access on the previous Journey before approving this one.')
        value[FIELD] = [grant['id'], row['grant_id'], row['character_commitment'], opaque()]
    elif value.pop(FIELD, None) is None:
        return
    journeys = schema.journeys
    db.execute(update(journeys).where(journeys.c.id == row['id'], journeys.c.owner_id == owner)
               .values(state=service.encode(value)))
    ai.audit(db, 'ffxiv_saved_collections_' + decision, owner=owner,
             grant=grant['id'] if grant else _saved(row)[0], now=now)


def core_read(db, authorization: dict, data: dict, now: int) -> dict:
    service.require(enabled(), 'not_found', 404)
    fields(authorization, {'token', 'device_id', 'audience'})
    service.require(authorization['audience'] == AUDIENCE, 'invalid_token', 401)
    service.exact(data, ('schema', 'view', 'offset', 'limit'))
    view = data['view']
    service.require(data['schema'] == REQUEST and view in VIEWS)
    offset = service.number(data['offset'], 0, 2376)
    limit = service.number(data['limit'], 1, 24)
    service.require((limit == 24 and offset % 24 == 0) or (limit == 1 and offset == 0))
    grant = collections_views.ai_grant(db, authorization, now)
    owner = grant['owner_id']
    ai.rate(db, 'ffxiv-saved-collections:' + grant['id'], 30, now)
    choices = db.execute(_bound_journeys(owner, grant['id']).limit(2)
                         .with_for_update(read=True)).mappings().all()
    service.require(len(choices) == 1, 'collections_consent_required', 403)
    row = choices[0]
    choice = _saved(row)
    service.require(_matches(row, choice, grant['id']), 'collections_consent_required', 403)
    version = service.token(choice[3])
    milestones.authorized(db, owner, row['id'], now)
    service.require(companion_tracking.available(db), 'service_unavailable', 503)
    projection = presentation.collections(db, row, now, view, offset // 24 + 1, require_catalog=True)
    total = projection['total_verified']
    items = projection['rows'][:limit]
    service.require(len(items) == min(limit, max(0, total - offset)), 'service_unavailable', 503)
    rows = []
    for item in items:
        label = item['name']
        identity = item['achievement_id'] if view == 'relics' else item['id']
        service.require(type(identity) is int and identity > 0 and isinstance(label, str)
                        and label.strip() and len(label) <= 160
                        and not any(unicodedata.category(char)[0] == 'C'
                                    or unicodedata.category(char) in ('Zl', 'Zp') for char in label),
                        'service_unavailable', 503)
        rows.append({'id': identity, 'label': label, 'state': item['state']})
    fresh_now = max(now, int(time.time()))
    collections_views.ai_grant(db, authorization, fresh_now)
    milestones.authorized(db, owner, row['id'], fresh_now)
    return {'schema': REPLY, 'view': view, 'offset': offset, 'limit': limit,
            'total': total, 'access_version': version, 'rows': rows}
