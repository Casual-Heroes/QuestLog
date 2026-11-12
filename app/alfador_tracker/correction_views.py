"""Fixed native routes; neutral, first-party CSRF-protected approval only."""
from urllib.parse import urlencode

from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from sqlalchemy.exc import SQLAlchemyError

from . import correction as core, service
from .database import session
from .enrollment_views import body
from .protocol import RECOVERY_SCOPE, TrackerError, identifier, opaque
from .recovery_views import _private_browser
from .views import endpoint, private, failure, _form
from app.questlog_web.helpers import get_web_user, get_client_ip


@endpoint(['GET'], native=False)
def manifest(request, db, principal):
    return core.descriptor(db)


@endpoint(['GET'], native=False)
def openapi(request, db, principal):
    from .openapi_correction import document
    return document()


def budget(db, principal, kind, limit):
    service.rate(db, 'binding-correction:'+kind+':'+str(principal.owner), limit)
    db.commit()  # Charge rejected attempts without committing any correction.


@endpoint(['POST'], scope=RECOVERY_SCOPE)
def begin(request, db, principal):
    budget(db, principal, 'begin', 5)
    return core.begin(db, principal, body(request), request.headers.get('Idempotency-Key'))


@endpoint(['GET'], scope=RECOVERY_SCOPE)
def get(request, db, principal, request_id):
    budget(db, principal, 'state', 30)
    return core.get(db, principal, request_id)


@endpoint(['POST'], scope=RECOVERY_SCOPE)
def evidence(request, db, principal, request_id):
    budget(db, principal, 'evidence', 5)
    return core.evidence(db, principal, request_id, body(request))


@endpoint(['POST'], scope=RECOVERY_SCOPE)
def consume(request, db, principal, request_id):
    budget(db, principal, 'consume', 10)
    return core.consume(db, principal, request_id, body(request), request.headers.get('Idempotency-Key'))


@_private_browser
@ensure_csrf_cookie
@csrf_protect
def review(request, request_id):
    correlation = opaque()
    if request.method not in ('GET', 'POST'):
        return failure(TrackerError('method_not_allowed', status=405), correlation)
    try:
        identifier(request_id)
        if request.GET:
            raise TrackerError('invalid_request')
        owner = get_web_user(request)
        if not owner:
            return private(HttpResponseRedirect('/login/?'+urlencode({
                'next': '/alfador-tracker/binding-corrections/'+request_id+'/'})))
        with session() as db:
            try:
                service.rate(db, 'correction-review-ip:'+str(get_client_ip(request)), 30)
                service.rate(db, 'correction-review-owner:'+str(owner.id), 20)
                db.commit()
                decision = None
                if request.method == 'POST':
                    data = _form(request, {'decision', 'confirm_correction', 'csrfmiddlewaretoken'}, {'decision'})
                    decision = data['decision']
                    if decision == 'approve' and data.get('confirm_correction') != 'yes':
                        raise TrackerError('explicit_correction_confirmation_required')
                    if data.get('confirm_correction') not in (None, 'yes'):
                        raise TrackerError('invalid_request')
                context = core.review(db, owner.id, request_id, decision)
                context.update(web_user=owner, decision=decision)
                return private(render(request, 'alfador_tracker/binding_correction.html', context))
            except TrackerError as exc:
                db.rollback()
                service.audit(db, 'binding_correction_review', 'deny', exc.code,
                    owner=owner.id, request_id=correlation)
                return failure(exc, correlation)
    except TrackerError as exc:
        return failure(exc, correlation)
    except (SQLAlchemyError, ValueError, KeyError, TypeError):
        return failure(TrackerError('service_unavailable', status=503), correlation)
