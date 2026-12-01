"""Tracker-authenticated setup and owner-only browser review."""
from urllib.parse import urlencode

from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from sqlalchemy.exc import SQLAlchemyError

from app.questlog_web.helpers import get_client_ip, get_web_user
from . import service, tracking_setup as core
from .database import session
from .enrollment_views import body
from .protocol import ENROLLMENT_SCOPE, SCOPES, TrackerError, opaque
from .views import _form, endpoint, failure, private


@endpoint(['GET'], native=False)
def manifest(request, db, principal):
    return core.manifest(db)


@endpoint(['POST'], scope=ENROLLMENT_SCOPE)
def proof(request, db, principal):
    return core.issue_proof(db, principal, body(request))


@endpoint(['POST'], scope=ENROLLMENT_SCOPE)
def begin(request, db, principal):
    return core.begin(db, principal, body(request))


@endpoint(['GET'], scope=SCOPES[2])
def status(request, db, principal, operation_id):
    return core.status(db, principal, operation_id)


@endpoint(['GET'], scope=ENROLLMENT_SCOPE)
def ffxiv_binding(request, db, principal, operation_id):
    return core.ffxiv_binding(db, principal, operation_id)


@endpoint(['POST'], scope=ENROLLMENT_SCOPE)
def complete(request, db, principal, operation_id):
    return core.complete(db, principal, operation_id, body(request))


@endpoint(['POST'], scope=ENROLLMENT_SCOPE)
def reconnect(request, db, principal, operation_id):
    return core.reconnect(db, principal, operation_id, body(request))


@ensure_csrf_cookie
@csrf_protect
def review(request, review_id):
    request_id = opaque()
    try:
        core.operation_id(review_id)
        core.require(request.method in ('GET', 'POST'), 'method_not_allowed', 405)
        core.require(not request.GET)
        owner = get_web_user(request)
        if not owner:
            return private(HttpResponseRedirect('/login/?' + urlencode({'next': core.BROWSER + review_id + '/'})))
        with session() as db:
            service.rate(db, 'tracking-setup-browser-ip:' + str(get_client_ip(request)), 30)
            service.rate(db, 'tracking-setup-browser-owner:' + str(owner.id), 20)
            db.commit()
            decision = None
            if request.method == 'POST':
                data = _form(request, {'decision', 'csrfmiddlewaretoken'}, {'decision'})
                decision = data['decision']
                core.require(decision in ('approve', 'deny'))
            context = core.review(db, owner.id, review_id, decision)
            context['web_user'] = owner
            response = render(request, 'alfador_tracker/tracking_setup.html', context)
            # Chromium can send Origin:null on a same-site form under no-referrer.
            response['Referrer-Policy'] = 'same-origin'
            return private(response)
    except TrackerError as exc:
        return failure(exc, request_id)
    except (SQLAlchemyError, ValueError, TypeError, KeyError):
        return failure(TrackerError('service_unavailable', status=503), request_id)
