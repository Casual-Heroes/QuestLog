"""New enrollment API and separate owner-only CSRF-protected review screen."""
import json
from urllib.parse import urlencode

from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from sqlalchemy.exc import SQLAlchemyError

from . import enrollment as core, service
from .database import session
from .protocol import ENROLLMENT_SCOPE, TrackerError, opaque
from .views import endpoint, private, failure, _form
from app.questlog_web.helpers import get_web_user, get_client_ip


def body(request):
    if request.content_type!='application/json':
        raise TrackerError('unsupported_media_type', status=415)
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError()
            result[key] = value
        return result
    try:
        data = json.loads(request.body.decode('utf-8'), object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        if not isinstance(data, dict):
            raise ValueError()
    except (ValueError, UnicodeError, RecursionError):
        raise TrackerError('invalid_request') from None
    return data


def require_tables(db):
    if not core.ready(db):
        raise TrackerError('enrollment_not_installed', status=503)


@endpoint(['GET'], native=False)
def manifest(request, db, principal):
    return core.descriptor(db)


@endpoint(['GET'], native=False)
def openapi(request, db, principal):
    from .openapi_enrollment import document
    return document()


@endpoint(['POST'], scope=ENROLLMENT_SCOPE)
def begin(request, db, principal):
    require_tables(db)
    service.rate(db, 'enrollment-create:'+str(principal.owner), 5)
    db.commit()  # Persist the attempt budget; no enrollment is created yet.
    return core.begin(db, principal, body(request), request.headers.get('Idempotency-Key'))


@endpoint(['GET'], scope=ENROLLMENT_SCOPE)
def get(request, db, principal, request_id):
    require_tables(db)
    return core.get(db, principal, request_id)


@endpoint(['POST'], scope=ENROLLMENT_SCOPE)
def consume(request, db, principal, request_id):
    require_tables(db)
    return core.consume(db, principal, request_id, body(request), request.headers.get('Idempotency-Key'))


@ensure_csrf_cookie
@csrf_protect
def review(request, request_id):
    request_id_for_audit = opaque()
    if request.method not in ('GET', 'POST'):
        return failure(TrackerError('method_not_allowed', status=405), request_id_for_audit)
    owner = get_web_user(request)
    if not owner:
        from .protocol import identifier
        try:
            identifier(request_id)
        except TrackerError as exc:
            return failure(exc, request_id_for_audit)
        return private(HttpResponseRedirect('/login/?'+urlencode({'next': '/alfador-tracker/enrollments/'+request_id+'/'})))
    try:
        if request.GET:
            raise TrackerError('invalid_request')
        with session() as db:
            try:
                require_tables(db)
                service.rate(db, 'enrollment-review-ip:'+str(get_client_ip(request)), 30)
                service.rate(db, 'enrollment-review-owner:'+str(owner.id), 20)
                decision = None
                if request.method=='POST':
                    data = _form(request, {'decision', 'confirm_new_enrollment', 'csrfmiddlewaretoken'}, {'decision'})
                    decision = data['decision']
                    if decision=='approve' and data.get('confirm_new_enrollment')!='yes':
                        raise TrackerError('explicit_enrollment_confirmation_required')
                    if data.get('confirm_new_enrollment') not in (None, 'yes'):
                        raise TrackerError('invalid_request')
                context = core.review(db, owner.id, request_id, decision)
                context.update(web_user=owner, decision=decision)
                response = render(request, 'alfador_tracker/enrollment.html', context)
                # Preserve the origin for this same-origin browser form POST.
                response['Referrer-Policy'] = 'same-origin'
                return private(response)
            except TrackerError as exc:
                db.rollback()
                service.audit(db, 'enrollment_review', 'deny', exc.code, owner=owner.id, request_id=request_id_for_audit)
                return failure(exc, request_id_for_audit)
    except (TrackerError, SQLAlchemyError, ValueError, KeyError, TypeError):
        return failure(TrackerError('service_unavailable', status=503), request_id_for_audit)
