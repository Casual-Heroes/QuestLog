"""Private additive endpoints for the FFXIV collection pilot."""
from hmac import compare_digest
import os
import re
import time

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_ai import schema as ai_schema, service as ai
from app.alfador_ai.protocol import Denied, DEVICE_RE, TOKEN_RE
from app.alfador_tracker.database import session
from app.alfador_tracker.enrollment_views import body
from app.alfador_tracker.protocol import TrackerError, opaque
from app.alfador_tracker.views import _form, endpoint, failure, private
from app.questlog_web.helpers import get_web_user
from . import collections_pilot as pilot, service


@endpoint(['GET'], scope=pilot.READ)
def discovery(request, db, principal):
    pilot.configured(db, principal.owner)
    service.policy(db, principal.owner)
    return pilot.document()


@endpoint(['GET', 'POST'], scope=pilot.READ, query=('record_id',), body_max=16384)
def collection(request, db, principal, journey_id, category):
    if request.method == 'POST':
        service.require(not request.tracker_query)
        return pilot.tracker_write(db, principal, journey_id, category, body(request))
    raw = request.tracker_query.get('record_id', '')
    service.require(re.fullmatch(r'[1-9][0-9]{0,9}', raw) is not None)
    return pilot.tracker_read(db, principal, journey_id, category, int(raw))


AI_SCOPES = {'ai:conversation', 'ai:observations'}
PUBLIC_ITEMS = {
    'relic_possession': ('Elemental Armor of Fending +2', '/ffxiv/items/24759/'),
    'triple_triad_cards': ('Kobold', '/ffxiv/collections/cards/17/'),
}


def ai_grant(db, data, now):
    token, device = data['token'], data['device_id']
    service.require(type(token) is str and TOKEN_RE.fullmatch(token)
                    and type(device) is str and DEVICE_RE.fullmatch(device))
    grant, credential = ai.grant_for(db, token, 'access', device, now)
    service.require(credential['consumed_at'] is None and AI_SCOPES <= set(grant['scopes'].split()),
                    'insufficient_scope', 403)
    return grant


def core_read(db, data, now):
    service.exact(data, ('schema', 'token', 'device_id', 'journey_id', 'category', 'record_id'))
    service.require(data['schema'] == 'alfador.ffxiv-collection-lookup.v1')
    grant = ai_grant(db, data, now)
    reviewed = pilot.configured(db, grant['owner_id'])
    row = pilot.bound(db, grant['owner_id'], data['journey_id'], now, reviewed=reviewed)
    consent = db.execute(select(pilot.consents.c.journey_id).where(
        pilot.consents.c.journey_id == row['id'], pilot.consents.c.ai_grant_id == grant['id'],
        pilot.consents.c.tracker_grant_id == row['grant_id'],
        pilot.consents.c.character_commitment == row['character_commitment']
    ).with_for_update(read=True)).scalar_one_or_none()
    service.require(consent is not None, 'collections_consent_required', 403)
    return pilot.project(db, row, data['category'], data['record_id'], reviewed, now)


def core_selected_journey(db, data, now):
    service.exact(data, ('schema', 'token', 'device_id'))
    service.require(data['schema'] == 'alfador.ffxiv-collection-selection.v1')
    grant = ai_grant(db, data, now)
    reviewed = pilot.configured(db, grant['owner_id'])
    source = pilot.schema.journeys
    match = source.join(pilot.consents, (
        (source.c.id == pilot.consents.c.journey_id)
        & (source.c.grant_id == pilot.consents.c.tracker_grant_id)
        & (source.c.character_commitment == pilot.consents.c.character_commitment)
    ))
    selected = db.execute(select(source.c.id).select_from(match).where(
        source.c.owner_id == grant['owner_id'], source.c.id == reviewed['journey_id'],
        pilot.consents.c.ai_grant_id == grant['id']
    ).limit(2)).scalars().all()
    service.require(len(selected) == 1, 'collections_selection_required', 409)
    pilot.bound(db, grant['owner_id'], selected[0], now, reviewed=reviewed)
    return {'schema': 'questlog.ffxiv-collection-selection.v1', 'journey_id': selected[0]}


@csrf_exempt
def core_lookup(request):
    return core_response(request, core_read)


@csrf_exempt
def core_selection(request):
    return core_response(request, core_selected_journey)


def core_response(request, operation):
    request_id = opaque()
    try:
        expected = os.environ.get('ALFADOR_FFXIV_COLLECTION_CORE_TOKEN', '')
        header = request.headers.get('Authorization', '')
        service.require(request.is_secure() and not request.GET and not request.headers.get('Cookie')
                        and len(expected) >= 43
                        and compare_digest(header.encode(), ('Bearer ' + expected).encode()),
                        'not_found', 404)
        service.require(request.method == 'POST', 'method_not_allowed', 405)
        length = request.META.get('CONTENT_LENGTH', '')
        service.require(length.isascii() and length.isdecimal() and len(length) <= 5 and int(length) <= 16384,
                        'request_too_large', 413)
        with session() as db:
            result = operation(db, body(request), int(time.time()))
        return private(JsonResponse(result))
    except TrackerError as exc:
        return failure(exc, request_id)
    except Denied as exc:
        return failure(TrackerError(exc.code, status=exc.status), request_id)
    except (SQLAlchemyError, ValueError, KeyError, TypeError):
        return failure(TrackerError('service_unavailable', status=503), request_id)


def set_consent(db, owner, journey, ai_grant_id, *, allow, now):
    if allow:
        ai.policy(db, owner)
    ai.account(db, owner)
    service.token(ai_grant_id)
    grant = db.execute(select(ai_schema.grants).where(ai_schema.grants.c.id == ai_grant_id,
        ai_schema.grants.c.owner_id == owner).with_for_update()).mappings().first()
    service.require(grant is not None, 'not_found', 404)
    key = (pilot.consents.c.journey_id == journey, pilot.consents.c.ai_grant_id == ai_grant_id)
    if not allow:
        service.owned(db, owner, journey)
        if not pilot.tables_available(db):
            return
        db.execute(delete(pilot.consents).where(*key))
        return
    service.require(grant['revoked_at'] is None and min(grant['idle_expires_at'],
        grant['absolute_expires_at']) > now and {'ai:conversation', 'ai:observations'} <= set(grant['scopes'].split()),
        'insufficient_scope', 403)
    reviewed = pilot.configured(db, owner)
    row = pilot.bound(db, owner, journey, now, reviewed=reviewed)
    db.execute(delete(pilot.consents).where(*key))
    db.execute(insert(pilot.consents).values(journey_id=journey, ai_grant_id=ai_grant_id,
        tracker_grant_id=row['grant_id'], character_commitment=row['character_commitment']))


@csrf_protect
def browser_collection(request, journey_id):
    request_id = opaque()
    try:
        owner = get_web_user(request)
        service.require(owner is not None, 'not_found', 404)
        service.require(not request.GET)
        now = int(time.time())
        with session() as db:
            if request.method == 'POST':
                fields = {'ai_grant_id', 'decision'}
                data = _form(request, fields | {'csrfmiddlewaretoken'}, fields)
                service.require(data['decision'] in ('allow', 'revoke'))
                allow = data['decision'] == 'allow'
                set_consent(db, owner.id, journey_id, data['ai_grant_id'], allow=allow, now=now)
                return private(JsonResponse({'collection_access': 'allowed' if allow else 'revoked'}))
            service.require(request.method == 'GET', 'method_not_allowed', 405)
            reviewed = pilot.configured(db, owner.id)
            row = pilot.bound(db, owner.id, journey_id, now, reviewed=reviewed)
            records = [pilot.project(db, row, category, record_id, reviewed, now)
                       for category, record_id in pilot.RECORDS.items()]
        return private(JsonResponse({'items': records}))
    except TrackerError as exc:
        return failure(exc, request_id)
    except Denied as exc:
        return failure(TrackerError(exc.code, status=exc.status), request_id)
    except (SQLAlchemyError, ValueError, KeyError, TypeError):
        return failure(TrackerError('service_unavailable', status=503), request_id)


def owner_panel(db, canonical):
    if not pilot.tables_available(db):
        return None
    source = pilot.schema.journeys
    owner = canonical['user_id']
    row = db.execute(select(source).where(source.c.source_id == canonical['id'],
                                           source.c.owner_id == owner)).mappings().first()
    if row is None:
        return None
    now = int(time.time())
    try:
        reviewed = pilot.configured(db, owner)
        row = pilot.bound(db, owner, row['id'], now, reviewed=reviewed)
    except TrackerError:
        return None
    items = []
    for category, record_id in pilot.RECORDS.items():
        name, url = PUBLIC_ITEMS[category]
        items.append({**pilot.project(db, row, category, record_id, reviewed, now),
                      'name': name, 'url': url})
    return {'items': items}


def _journey_consents(owner, journey):
    grants = ai_schema.grants
    return (pilot.consents.c.journey_id == journey,
            pilot.consents.c.ai_grant_id.in_(select(grants.c.id).where(grants.c.owner_id == owner)))


def owner_access(db, source, now):
    if source is None or not pilot.tables_available(db):
        return None
    grants = ai_schema.grants
    consents = db.execute(select(
        pilot.consents.c.tracker_grant_id, pilot.consents.c.character_commitment,
        grants.c.revoked_at, grants.c.idle_expires_at, grants.c.absolute_expires_at, grants.c.scopes
    ).join(grants, grants.c.id == pilot.consents.c.ai_grant_id)
     .where(*_journey_consents(source['owner_id'], source['id']))).mappings().all()
    active = any(row['tracker_grant_id'] == source['grant_id']
                 and row['character_commitment'] == source['character_commitment']
                 and row['revoked_at'] is None and min(row['idle_expires_at'], row['absolute_expires_at']) > now
                 and AI_SCOPES <= set(row['scopes'].split()) for row in consents)
    if active:
        try:
            ai.policy(db, source['owner_id'])
            reviewed = pilot.configured(db, source['owner_id'])
            pilot.bound(db, source['owner_id'], source['id'], now, reviewed=reviewed)
        except (Denied, TrackerError):
            active = False
    return {'active': active, 'can_revoke': bool(consents)}


def update_owner_choice(db, canonical, data, now):
    from django.http import QueryDict
    fields = {'action', 'decision', 'ai_grant_id', 'csrfmiddlewaretoken'}
    service.require(isinstance(data, QueryDict) and set(data) <= fields
                    and all(len(data.getlist(key)) == 1 for key in data)
                    and data.get('decision') in ('allow', 'revoke'))
    if data['decision'] == 'allow':
        raise ValueError('Open Alfador Desktop to set up collection access for this Journey.')
    source = pilot.schema.journeys
    owner = canonical['user_id']
    journey = db.execute(select(source.c.id).where(source.c.source_id == canonical['id'],
                                                   source.c.owner_id == owner)).scalar_one_or_none()
    service.require(journey is not None, 'not_found', 404)
    if not pilot.tables_available(db):
        return
    if data.get('ai_grant_id'):
        # A pre-update page may still submit withdrawal for one grant.
        try:
            set_consent(db, owner, journey, data['ai_grant_id'], allow=False, now=now)
        except Denied as exc:
            raise TrackerError(exc.code, status=exc.status) from None
    else:
        db.execute(delete(pilot.consents).where(*_journey_consents(owner, journey)))
