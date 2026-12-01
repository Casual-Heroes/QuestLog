"""First-party selection review and credential-free broker discovery only."""
import re
import time
import json
from urllib.parse import urlencode

from django.shortcuts import render
from django.http import HttpResponseRedirect, JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie, csrf_protect
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from app.questlog_web.helpers import get_web_user
from . import research_broker as core, service
from .views import browser_response, private, error
from .protocol import Denied, opaque


def public_deny(request, operation):
    return error(Denied('workload_authentication_required', 403), opaque())


def manifest(request):
    if request.method != 'GET' or request.GET:
        return error(Denied(), opaque())
    try:
        with session() as db:
            return private(JsonResponse(core.descriptor(db)))
    except Exception:
        return error(Denied('service_unavailable', 503), opaque())


def openapi(request):
    if request.method != 'GET' or request.GET:
        return error(Denied(), opaque())
    from .research_broker_wire import document
    return private(JsonResponse(document()))


@ensure_csrf_cookie
@csrf_protect
def review(request, session_id):
    correlation = opaque()
    try:
        core.identity(session_id)
        if request.method not in ('GET', 'POST'):
            raise Denied('method_not_allowed', 405)
        owner = get_web_user(request)
        if not owner:
            return browser_response(HttpResponseRedirect('/login/?'+urlencode({
                'next': '/alfador-ai/research/'+session_id+'/'})))
        with session() as db:
            service.rate(db, 'research-browser:'+str(owner.id), 30); db.commit()
            try:
                if request.method == 'POST':
                    if request.GET or request.content_type != 'application/x-www-form-urlencoded':
                        raise Denied()
                    length = request.META.get('CONTENT_LENGTH', '')
                    if not length.isascii() or not length.isdecimal() or int(length) > 8192:
                        raise Denied('request_too_large', 413)
                    if set(request.POST)-{'decision', 'confirm', 'selection', 'csrfmiddlewaretoken'} or any(
                            len(request.POST.getlist(k)) != 1 for k in request.POST if k != 'selection'):
                        raise Denied()
                    decision = request.POST.get('decision')
                    if decision == 'approve' and request.POST.get('confirm') != 'yes':
                        raise Denied('explicit_context_approval_required')
                    core.review(db, owner.id, session_id, decision, request.POST.getlist('selection'))
                    if decision == 'stage':
                        response = HttpResponseRedirect('/alfador-ai/research/'+session_id+'/')
                        response.status_code = 303
                        return browser_response(response)
                    return browser_response(render(request, 'alfador_ai/research_review.html',
                        {'web_user': owner, 'decision': decision}))
                if set(request.GET)-{'kind', 'offset'} or any(len(request.GET.getlist(k)) != 1 for k in request.GET):
                    raise Denied()
                row = core.review(db, owner.id, session_id)
                kinds = []; choices = []; next_offset = None; offset = 0; selected_kind = ''
                if row['mode'] == 'selected':
                    from app.corvus_gateway.owned_games import SOURCES, page
                    kinds = [kind for kind, sources in SOURCES.items() if row['game'] in sources]
                    selected_kind = request.GET.get('kind', kinds[0] if kinds else '')
                    if selected_kind not in kinds:
                        raise Denied('unsupported_resource_kind')
                    raw_offset = request.GET.get('offset', '0')
                    if not re.fullmatch('[0-9]{1,6}', raw_offset):
                        raise Denied()
                    offset = int(raw_offset)
                    records = page(db, owner.id, row['game'], selected_kind, limit=25, offset=offset)
                    for record in records['results']:
                        # Use the full detail revision, not summary projection hash.
                        detail = core.adapters.owned(db, owner.id, row['game'], selected_kind, record['id'])
                        choices.append({'value': core.choice(row, selected_kind, detail), 'name':
                            record['data'].get('name') or record['data'].get('build_name') or str(record['id'])})
                    next_offset = records['next_offset']
                return browser_response(render(request, 'alfador_ai/research_review.html', {
                    'web_user': owner, 'row': row, 'session_id': session_id, 'kinds': kinds,
                    'selected_kind': selected_kind, 'choices': choices,
                    'draft': [{'kind': r['kind'], 'name': core.adapters.owned(db, owner.id, row['game'], r['kind'],
                        r['source_id'])['data'].get('name') or str(r['source_id'])}
                        for r in json.loads(row['resources_json'])],
                    'next_url': '?'+urlencode({'kind': selected_kind, 'offset': next_offset}) if next_offset is not None else None,
                    'previous_url': '?'+urlencode({'kind': selected_kind, 'offset': max(0, offset-25)}) if offset else None}))
            except Denied as exc:
                db.rollback(); service.audit(db, 'research_context_denied', 'deny', owner=owner.id, request_id=correlation)
                return error(exc, correlation)
    except Denied as exc:
        return error(exc, correlation)
    except Exception:
        return error(Denied('service_unavailable', 503), correlation)
