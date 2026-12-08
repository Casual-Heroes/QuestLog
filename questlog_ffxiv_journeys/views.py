"""Native Tracker-only ingress and distinct owner browser review. No AI writes."""
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode

from django.http import HttpResponse, HttpResponseRedirect
from django.template import engines, RequestContext
from django.views.decorators.csrf import csrf_exempt, csrf_protect, ensure_csrf_cookie
from sqlalchemy import select, func, text
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.views import endpoint, private, failure, _form
from app.alfador_tracker.enrollment_views import body
from app.alfador_tracker.database import session
from app.alfador_tracker.protocol import (TrackerError, SCOPES, ENROLLMENT_SCOPE,
    PLAY_CONTROL_SCOPE, opaque)
from app.alfador_tracker import service as auth
from app.questlog_web.helpers import get_web_user, get_client_ip
from . import native_plan, service as core, schema as s


def watchlist_discovery(request, db) -> bool:
    value = request.tracker_query.get('watchlist')
    core.require(value in (None, '1'))
    return value == '1' and core.watchlist_pilot_ready(db, int(time.time()))


@endpoint(['GET'], native=False, query=('watchlist',))
def manifest(request, db, principal):
    installed = s.ready(db)
    configured = False
    if installed:
        row = db.execute(select(s.policy).where(s.policy.c.id == 'ffxiv')).mappings().first()
        configured = bool(row and row['enabled'])
    return {'schema': 'questlog.ffxiv-journeys-manifest.v1', 'version': '1.0.0',
            'game': 'ffxiv', 'enabled': configured, 'schema_installed': installed,
            'root': core.ROOT, 'openapi_url': core.ROOT+'openapi/',
            'browser_url': '/ffxiv/journeys/', 'minimum_poll_seconds': 2,
            'source_lease_seconds': 10, 'maximum_chunk_rows': 64, 'maximum_request_bytes': 16384,
            'maximum_page_rows': 100, 'selected_achievement_limit': 3, 'source_watchlist_limit': None,
            'explicit_character_browser_link_required': True, 'ai_credentials_accepted': False,
            'independent_game_attestation': False, 'xp_or_competitive_updates': False,
            'watchlist_producer_compatibility_verified': watchlist_discovery(request, db),
            'required_scopes': list((SCOPES[2], ENROLLMENT_SCOPE, *core.GAMEPLAY_REQUIRED)),
            'sse_supported': False, 'delivery': 'revision_bound_polling'}


@endpoint(['GET'], native=False, query=('watchlist',))
def openapi(request, db, principal):
    from .wire import document
    # Installed Desktop builds require the exact v1 discovery document.
    return document(include_planning=False, watchlist_compatible=watchlist_discovery(request, db))


@endpoint(['GET'], native=False)
def planning_openapi_v1(request, db, principal):
    from .wire import document
    return document(include_planning=True)


@endpoint(['GET'], scope=SCOPES[2], query=('offset', 'limit'))
def journeys(request, db, principal):
    core.authorize(db, principal, SCOPES[2], int(time.time()))
    offset, limit = page(request)
    query = select(s.journeys).where(s.journeys.c.owner_id == principal.owner).order_by(s.journeys.c.created_at, s.journeys.c.id)
    now = int(time.time())
    return {'results': [core.read_output(db, row, now) for row in db.execute(query.offset(offset).limit(limit)).mappings()],
            'offset': offset, 'limit': limit}


def page(request):
    values = []
    for key, default in (('offset', 0), ('limit', 50)):
        raw = request.tracker_query.get(key, str(default))
        core.require(re.fullmatch(r'[0-9]{1,12}', raw) is not None)
        values.append(int(raw))
    core.number(values[1], 1, 100)
    return values


@endpoint(['GET'], scope=SCOPES[2])
def detail(request, db, principal, journey_id):
    return core.get(db, principal, journey_id)


@endpoint(['GET'], scope=SCOPES[2])
def goals(request, db, principal, journey_id):
    return core.goals(db, principal, journey_id)


@endpoint(['GET'], scope=SCOPES[2])
def operation(request, db, principal, journey_id, operation_id):
    return core.operation(db, principal, journey_id, operation_id)


@endpoint(['GET'], scope=SCOPES[2], query=('offset', 'limit', 'expected_revision', 'expected_snapshot_id'))
def watchlist(request, db, principal, journey_id):
    offset, limit = page(request)
    raw = request.tracker_query.get('expected_revision')
    expected = None
    if raw is not None:
        core.require(re.fullmatch(r'[0-9]{1,12}', raw) is not None)
        expected = int(raw)
    return core.watch_page(db, principal, journey_id, offset, limit, expected_revision=expected,
                           expected_snapshot_id=request.tracker_query.get('expected_snapshot_id'))


@endpoint(['POST'], scope=ENROLLMENT_SCOPE)
def begin_link(request, db, principal):
    auth.rate(db, 'ffxiv-link:'+str(principal.owner), 5)
    db.commit()
    return core.begin_link(db, principal, body(request))


@endpoint(['GET'], scope=ENROLLMENT_SCOPE)
def link_status(request, db, principal, link_id):
    now = int(time.time())
    core.authorize(db, principal, ENROLLMENT_SCOPE, now)
    row = db.execute(select(s.links).where(s.links.c.id == core.token(link_id),
        s.links.c.owner_id == principal.owner, s.links.c.grant_id == principal.grant)).mappings().first()
    core.require(row is not None, 'not_found', 404)
    return {'id': row['id'], 'status': row['status'] if now < row['expires_at'] or row['status'] != 'pending' else 'expired',
            'journey_id': row['journey_id'], 'expires_at': row['expires_at']}


def write_endpoint(function, *, setup_tracking=False):
    scope = SCOPES[2] if setup_tracking else PLAY_CONTROL_SCOPE

    @endpoint(['POST'], scope=scope, body_max=16384)
    def call(request, db, principal, journey_id):
        auth.rate(db, 'ffxiv-writes:'+principal.grant, 40)
        db.commit()
        return function(db, principal, journey_id, body(request))
    return call


control = write_endpoint(core.control, setup_tracking=True)
event = write_endpoint(core.event, setup_tracking=True)
select_goals = write_endpoint(core.select_goals)
watch_snapshot = write_endpoint(core.pilot_watchlist)
write_quest_journal = write_endpoint(core.observe_quest_journal, setup_tracking=True)


@endpoint(['GET'], scope=SCOPES[2])
def read_quest_journal(request, db, principal, journey_id):
    return core.get_quest_journal(db, principal, journey_id)


@endpoint(['GET'], scope=SCOPES[2])
def read_plan(request, db, principal, journey_id):
    return native_plan.read_plan(db, principal, journey_id)


write_plan = write_endpoint(native_plan.write_plan)


@csrf_exempt
def plan(request, journey_id):
    view = write_plan if request.method == 'POST' else read_plan
    response = view(request, journey_id=journey_id)
    if response.status_code == 405:
        response['Allow'] = 'GET, POST'
    return response


@endpoint(['GET'], scope=SCOPES[2])
def moments(request, db, principal, journey_id):
    return native_plan.read_moments(db, principal, journey_id)


@csrf_exempt
def quest_journal(request, journey_id):
    view = write_quest_journal if request.method == 'POST' else read_quest_journal
    response = view(request, journey_id=journey_id)
    if response.status_code == 405:
        response['Allow'] = 'GET, POST'
    return response


def html(request, context):
    source = (Path(__file__).parent/'templates/link_review.html').read_text()
    template = engines['django'].engine.from_string(source)
    from .workspace import browser_private
    return browser_private(HttpResponse(template.render(RequestContext(request, context))))


def workspace_redirect(db, owner, identity):
    from .workspace import ROOT, browser_private
    row = core.owned(db,owner,identity)
    token = db.execute(text("SELECT session_token FROM sl_collection_sessions WHERE id=:id "
        "AND user_id=:owner AND game='ffxiv' AND COALESCE(is_archived,0)!=2"),
        {'id':row['source_id'],'owner':owner}).scalar()
    core.require(isinstance(token,str) and 16 <= len(token) <= 100,'not_found',404)
    return browser_private(HttpResponseRedirect(ROOT+token+'/'))


@ensure_csrf_cookie
@csrf_protect
def browser(request, link_id=None, journey_id=None):
    request_id = opaque()
    if request.method not in ('GET', 'POST'):
        return failure(TrackerError('method_not_allowed', status=405), request_id)
    owner = get_web_user(request)
    if not owner:
        return private(HttpResponseRedirect('/login/?'+urlencode({'next': request.path})))
    try:
        allowed_query = {'page'} if journey_id else set()
        core.require(set(request.GET) <= allowed_query and all(len(request.GET.getlist(k)) == 1 for k in request.GET))
        with session() as db:
            core.policy(db, owner.id)
            auth.account(db, owner.id)
            auth.rate(db, 'ffxiv-browser-ip:'+str(get_client_ip(request)), 60)
            auth.rate(db, 'ffxiv-browser-owner:'+str(owner.id), 30)
            db.commit()
            if link_id:
                decision = None
                if request.method == 'POST':
                    data = _form(request, {'decision', 'confirm_character', 'csrfmiddlewaretoken'}, {'decision'})
                    decision = data['decision']
                    core.require(decision != 'approve' or data.get('confirm_character') == 'yes', 'explicit_character_confirmation_required')
                result = core.review(db, owner.id, link_id, decision)
                if decision:
                    if result['journey_id']:
                        return workspace_redirect(db,owner.id,result['journey_id'])
                    return html(request, {'web_user': owner, 'message': 'Connection cancelled. Your Journeys are unchanged.'})
                return html(request, {'web_user': owner, 'link': result})
            if journey_id:
                core.require(request.method == 'GET','method_not_allowed',405)
                return workspace_redirect(db,owner.id,journey_id)
            core.require(request.method == 'GET')
            from .workspace import ROOT,browser_private
            return browser_private(HttpResponseRedirect(ROOT))
    except TrackerError as error:
        return failure(error, request_id)
    except (SQLAlchemyError, ValueError, TypeError, KeyError):
        return failure(TrackerError('service_unavailable', status=503), request_id)
