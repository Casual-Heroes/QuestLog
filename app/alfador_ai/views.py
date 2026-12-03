"""Independent browser consent and strict native JSON endpoints."""
from functools import wraps
import json
import logging
import re
from urllib.parse import urlencode

from django.http import JsonResponse, HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt, csrf_protect, ensure_csrf_cookie
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from app.questlog_web.helpers import get_web_user, get_client_ip
from . import service, schema as s
from .protocol import CONSENT, CONSENT_V2, CONSENT_V3, ACTIVITY_SCOPE, RESEARCH_SCOPE, Denied, opaque, redirect

log = logging.getLogger(__name__)


def private(response):
    response['Cache-Control'] = 'no-store'
    response['Pragma'] = 'no-cache'
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Vary'] = 'Authorization, Cookie'
    return response


def error(exc, request_id):
    response = JsonResponse({'error': exc.code, 'request_id': request_id}, status=exc.status)
    if exc.status == 429:
        response['Retry-After'] = '60'
    return private(response)


def body(request):
    length = request.META.get('CONTENT_LENGTH', '')
    if not length.isascii() or not length.isdecimal() or int(length) > 4096:
        raise Denied('request_too_large', 413)
    if request.content_type != 'application/json':
        raise Denied('unsupported_media_type', 415)
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise Denied()
            result[key] = value
        return result
    try:
        result = json.loads(request.body.decode('utf-8'), object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (UnicodeError, ValueError, RecursionError):
        raise Denied() from None
    if not isinstance(result, dict):
        raise Denied()
    return result


def native(function):
    @wraps(function)
    def wrapped(request):
        request_id = opaque()
        try:
            if request.method != 'POST':
                raise Denied('method_not_allowed', 405)
            if request.GET or request.META.get('QUERY_STRING') or request.COOKIES or request.headers.get('Origin') or any(
                key in request.headers for key in ('Authorization', 'X-Listener-Key', 'X-Owner-User', 'X-QuestLog-Actor-User', 'X-User-Id')):
                raise Denied()
            data = body(request)
            with session() as db:
                try:
                    service.rate(db, 'native:' + str(get_client_ip(request)), 30)
                    db.commit()  # Invalid credentials must still consume the rate budget.
                    result = function(db, data)
                    return private(JsonResponse(result))
                except Denied as exc:
                    if not exc.persist:
                        db.rollback()
                    service.audit(db, function.__name__, 'deny', request_id=request_id)
                    return error(exc, request_id)
        except Denied as exc:
            return error(exc, request_id)
        except (SQLAlchemyError, ValueError, KeyError, TypeError):
            log.error('AI authorization unavailable request_id=%s', request_id)
            return error(Denied('service_unavailable', 503), request_id)
    return csrf_exempt(wrapped)


@native
def authorize_request(db, data):
    return service.begin(db, data)


@native
def token(db, data):
    if data.get('grant_type') == 'authorization_code':
        return service.exchange(db, data)
    if data.get('grant_type') == 'refresh_token':
        return service.refresh(db, data)
    raise Denied('unsupported_grant_type')


@native
def revoke(db, data):
    return service.revoke(db, data)


def manifest(request):
    from .wire import descriptor
    if request.method != 'GET' or request.GET:
        return error(Denied(), opaque())
    enabled = False
    activity_enabled = False
    research_enabled = False
    try:
        with session() as db:
            service.policy(db)
            enabled = True
            activity_enabled = service.activity_enabled(db)
            from .research_policy import enabled as research_gate
            research_enabled = research_gate(db)
    except (Denied, SQLAlchemyError, ValueError, KeyError):
        pass
    return private(JsonResponse(descriptor(enabled, activity_enabled, research_enabled)))


def research_manifest(request):
    from .research_policy import descriptor
    if request.method != 'GET' or request.GET:
        return error(Denied(), opaque())
    try:
        with session() as db:
            service.policy(db)
            return private(JsonResponse(descriptor(db)))
    except (Denied, SQLAlchemyError, ValueError, KeyError, TypeError):
        return error(Denied('service_unavailable', 503), opaque())


def research_openapi(request):
    from .research_wire import document
    if request.method != 'GET' or request.GET:
        return error(Denied(), opaque())
    return private(JsonResponse(document()))


def openapi(request):
    from .wire import document
    if request.method != 'GET' or request.GET:
        return error(Denied(), opaque())
    return private(JsonResponse(document()))


def introspect_public(request):
    # Only the separate private mTLS-terminator listener can introspect.
    # Public Django must never interpret caller-provided identity headers.
    return error(Denied('workload_authentication_required', 403), opaque())


def activity_manifest(request):
    from .activity import descriptor
    enabled = False
    if request.method != 'GET' or request.GET:
        return error(Denied(), opaque())
    try:
        with session() as db:
            service.policy(db)
            enabled = service.activity_enabled(db)
    except (Denied, SQLAlchemyError, ValueError, KeyError):
        pass
    return private(JsonResponse(descriptor(enabled)))


def browser_response(response, callback=None):
    private(response)
    allowed_callback = ' ' + redirect(callback) if callback else ''
    response['Content-Security-Policy'] = "frame-ancestors 'none'; form-action 'self'" + allowed_callback + "; base-uri 'self'"
    if callback:
        # The submitting document's policy may also cover its 303 destination.
        response._csp_update = {'form-action': (redirect(callback),)}
        if response.status_code == 200:
            # Keep a same-origin form's Origin usable for CSRF without sending its URL to loopback.
            response['Referrer-Policy'] = 'same-origin'
    response['X-Frame-Options'] = 'DENY'
    return response


@ensure_csrf_cookie
@csrf_protect
def authorize(request):
    request_id = opaque()
    try:
        if request.method not in ('GET', 'POST'):
            raise Denied('method_not_allowed', 405)
        if len(request.META.get('QUERY_STRING', '')) > 256:
            raise Denied()
        owner = get_web_user(request)
        if not owner:
            return browser_response(HttpResponseRedirect('/login/?' + urlencode({'next': request.get_full_path()})))
        if request.method == 'GET':
            if set(request.GET) != {'transaction'} or len(request.GET.getlist('transaction')) != 1:
                raise Denied()
            identity = request.GET['transaction']
        else:
            if request.GET or set(request.POST) - {'transaction', 'decision', 'consent_version', 'observations', 'activity', 'research', 'csrfmiddlewaretoken'}:
                raise Denied()
            if any(len(request.POST.getlist(key)) != 1 for key in request.POST):
                raise Denied()
            identity = request.POST.get('transaction', '')
            if (request.POST.get('consent_version') not in (CONSENT, CONSENT_V2, CONSENT_V3)
                    or request.POST.get('observations', 'no') not in ('yes', 'no')
                    or request.POST.get('activity', 'no') not in ('yes', 'no')
                    or request.POST.get('research', 'no') not in ('yes', 'no')):
                raise Denied()
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', identity):
            raise Denied('not_found', 404)
        binding = request.session.get('alfador_ai_browser')
        if not binding:
            binding = opaque()
            request.session['alfador_ai_browser'] = binding
        with session() as db:
            try:
                service.rate(db, 'browser:' + str(owner.id), 30)
                db.commit()
                row = service.browser_transaction(db, identity, owner.id, binding)
                if request.method == 'POST':
                    uri, query = service.consent(db, identity, owner.id, binding,
                        request.POST.get('decision'), request.POST.get('observations') == 'yes',
                        activity=request.POST.get('activity') == 'yes', research=request.POST.get('research') == 'yes',
                        consent_version=request.POST.get('consent_version'))
                    response = HttpResponseRedirect(uri + '?' + urlencode(query))
                    response.status_code = 303
                    return browser_response(response, uri)
                return browser_response(render(request, 'alfador_ai/consent.html', {
                    'web_user': owner, 'transaction': identity, 'consent_version': service.authorization_context(row)['consent_version'],
                    'observations_requested': 'ai:observations' in row['scopes'].split(),
                    'activity_requested': ACTIVITY_SCOPE in row['scopes'].split(),
                    'research_requested': RESEARCH_SCOPE in row['scopes'].split(),
                }), row['redirect_uri'])
            except Denied as exc:
                db.rollback()
                service.audit(db, 'browser_consent', 'deny', owner=owner.id, request_id=request_id)
                return error(exc, request_id)
    except Denied as exc:
        return error(exc, request_id)
    except (SQLAlchemyError, ValueError, KeyError, TypeError):
        log.error('AI browser authorization unavailable request_id=%s', request_id)
        return error(Denied('service_unavailable', 503), request_id)


@ensure_csrf_cookie
@csrf_protect
def connections(request):
    from .desktop_your_day import browser_permissions

    owner = get_web_user(request)
    if not owner:
        return browser_response(HttpResponseRedirect('/login/?next=/alfador-ai/connections/'))
    try:
        if request.method not in ('GET', 'POST') or request.GET:
            raise Denied()
        with session() as db:
            if request.method == 'POST':
                if set(request.POST) - {'grant_id', 'csrfmiddlewaretoken'} or len(request.POST.getlist('grant_id')) != 1:
                    raise Denied()
                identity = request.POST['grant_id']
                row = db.execute(select(s.grants).where(s.grants.c.id == identity, s.grants.c.owner_id == owner.id).with_for_update()).mappings().first()
                if not row:
                    raise Denied('not_found', 404)
                import time
                db.execute(update(s.grants).where(s.grants.c.id == identity, s.grants.c.owner_id == owner.id).values(revoked_at=int(time.time())))
                service.audit(db, 'browser_revoke', owner=owner.id, grant=identity)
                response = HttpResponseRedirect('/alfador-ai/connections/')
                response.status_code = 303
                return browser_response(response)
            rows = db.execute(select(s.grants).where(s.grants.c.owner_id == owner.id).order_by(s.grants.c.created_at.desc()).limit(100)).mappings().all()
            eligible, allowed = browser_permissions(db, owner, rows)
            response = browser_response(render(request, 'alfador_ai/connections.html', {
                'web_user': owner, 'connections': rows,
                'your_day_eligible': eligible, 'your_day_allowed': allowed,
            }))
            if eligible:
                response['Referrer-Policy'] = 'same-origin'
            return response
    except Denied as exc:
        return error(exc, opaque())
    except (SQLAlchemyError, ValueError, KeyError, TypeError):
        return error(Denied('service_unavailable', 503), opaque())
