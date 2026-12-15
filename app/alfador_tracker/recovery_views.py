"""Fixed recovery routes for main to wire; native and browser authority separate."""
from functools import wraps
from urllib.parse import urlencode

from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from sqlalchemy.exc import SQLAlchemyError

from . import recovery as core, service
from .database import session
from .enrollment_views import body
from .protocol import RECOVERY_SCOPE, SCOPES, TrackerError, identifier, opaque
from .views import endpoint, private, failure, _form
from app.questlog_web.helpers import get_web_user, get_client_ip


@endpoint(['GET'],native=False)
def authorization_manifest(request,db,principal):
    return core.authorization_descriptor(db)


@endpoint(['GET'], scope=RECOVERY_SCOPE)
def info(request, db, principal, journey_id):
    return core.info(db, principal, journey_id)


@endpoint(['POST'], scope=RECOVERY_SCOPE)
def begin(request, db, principal):
    service.rate(db, 'recovery-begin:'+str(principal.owner), 5)
    db.commit()  # Attempt budget survives rejected payloads, no transfer yet.
    return core.begin(db, principal, body(request), request.headers.get('Idempotency-Key'))


@endpoint(['GET'], scope=RECOVERY_SCOPE)
def get(request, db, principal, request_id):
    service.rate(db, 'recovery-state:'+principal.grant, 30)
    db.commit()
    return core.get(db, principal, request_id)


@endpoint(['POST'], scope=RECOVERY_SCOPE)
def consume(request, db, principal, request_id):
    service.rate(db, 'recovery-consume:'+principal.grant, 10)
    db.commit()
    return core.consume(db, principal, request_id, body(request), request.headers.get('Idempotency-Key'))


def _private_browser(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        return private(function(*args, **kwargs))
    return wrapped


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
                'next': '/alfador-tracker/recovery/'+request_id+'/'})))
        with session() as db:
            try:
                service.rate(db, 'recovery-review-ip:'+str(get_client_ip(request)), 30)
                service.rate(db, 'recovery-review-owner:'+str(owner.id), 20)
                db.commit()
                decision = None
                if request.method == 'POST':
                    data = _form(request, {'decision', 'confirm_recovery', 'csrfmiddlewaretoken'}, {'decision'})
                    decision = data['decision']
                    if decision == 'approve' and data.get('confirm_recovery') != 'yes':
                        raise TrackerError('explicit_recovery_confirmation_required')
                    if data.get('confirm_recovery') not in (None, 'yes'):
                        raise TrackerError('invalid_request')
                context = core.review(db, owner.id, request_id, decision)
                context.update(web_user=owner, decision=decision)
                response = render(request, 'alfador_tracker/recovery.html', context)
                # Preserve the origin for this same-origin browser form POST.
                response['Referrer-Policy'] = 'same-origin'
                return private(response)
            except TrackerError as exc:
                db.rollback()
                service.audit(db, 'recovery_review', 'deny', exc.code, owner=owner.id, request_id=correlation)
                return failure(exc, correlation)
    except TrackerError as exc:
        return failure(exc, correlation)
    except (SQLAlchemyError, ValueError, KeyError, TypeError):
        return failure(TrackerError('service_unavailable', status=503), correlation)


def document():
    """Exact standalone OpenAPI fragment; main merges paths and schemas."""
    hex64 = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    identity = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,80}$'}
    release = {'type': 'object', 'additionalProperties': False,
               'required': ['game', 'version', 'sha256'], 'properties': {
                   'game': {'enum': ['err', 'elden_ring']}, 'version': {'type': 'string'}, 'sha256': hex64}}
    def obj(properties):
        return {'type': 'object', 'additionalProperties': False,
                'required': list(properties), 'properties': properties}
    def ref(name):
        return {'$ref': '#/components/schemas/'+name}
    common = {'journey_id': identity, 'binding_id': identity,
              'game': {'enum': ['err', 'elden_ring']}, 'release': release}
    schemas = {
        'RecoveryRequest': obj({**common, 'binding_revision': hex64,
            'save_identity': hex64, 'character_identity': {'type': 'string', 'pattern': '^[a-f0-9]{32}$'},
            'save_slot': {'type': 'integer', 'minimum': 0, 'maximum': 9},
            'existing_lock_commitment': hex64, 'preserve_existing_locks': {'const': True}}),
        'RecoveryInfo': obj({'schema': {'const': 'questlog.tracker-recovery-info.v1'},
                             **common, 'binding_revision': hex64}),
        'RecoveryRequestState': obj({'schema': {'const': 'questlog.tracker-recovery-request.v1'},
            **common, 'id': identity, 'status': {'enum': ['pending', 'approved', 'denied', 'expired', 'consumed']},
            'expires_at': {'type': 'string', 'format': 'date-time'},
            'review_url': {'type': 'string', 'pattern': '^/alfador-tracker/recovery/[A-Za-z0-9_-]+/$'},
            'approval_permit': {'anyOf': [hex64, {'type': 'null'}]},
            'legacy_migration_verified': {'const': False}}),
        'RecoveryConsume': obj({'approval_permit': hex64, 'existing_lock_commitment': hex64,
                                'preserved_existing_locks': {'const': True}}),
        'RecoveryReceipt': obj({'schema': {'const': 'questlog.tracker-recovery-receipt.v1'},
            **common, 'request_id': identity, 'binding_revision': hex64,
            'recovered_at': {'type': 'string', 'format': 'date-time'}, 'state': {'const': 'disarmed'},
            'existing_locks_preserved': {'const': True}, 'legacy_migration_verified': {'const': False},
            'tracking_activated': {'const': False}}),
        'RecoveryError': obj({'error': {'type': 'string'}, 'error_description': {'type': 'string'},
                              'request_id': identity}),
        'RecoveryBrowserDecision': {
            'type': 'object', 'additionalProperties': False, 'required': ['decision'],
            'properties': {'decision': {'enum': ['approve', 'deny']},
                'confirm_recovery': {'const': 'yes'}, 'csrfmiddlewaretoken': {'type': 'string'}},
            'if': {'properties': {'decision': {'const': 'approve'}}},
            'then': {'required': ['confirm_recovery']}},
    }
    def operation(name, response, request=None, parameter=None):
        parameters = []
        if parameter:
            parameters.append({'name': parameter, 'in': 'path', 'required': True, 'schema': identity})
        for header, schema in [('X-App-Version', {'type': 'string', 'pattern': '^[0-9]+\\.[0-9]+\\.[0-9]+$'}),
                               ('X-QuestLog-Protocol', {'const': '1'})]:
            parameters.append({'name': header, 'in': 'header', 'required': True, 'schema': schema})
        result = {'operationId': name, 'security': [{'TrackerBearer': []}],
            'x-required-scopes': [SCOPES[2], RECOVERY_SCOPE], 'parameters': parameters,
            'responses': {'200': {'description': 'Private, Cache-Control: no-store',
                'content': {'application/json': {'schema': ref(response)}}}}}
        for code in ('400', '401', '403', '404', '409', '413', '415', '429', '503'):
            result['responses'][code] = {'description': 'Safe rejection; no credentials or claims returned',
                'content': {'application/json': {'schema': ref('RecoveryError')}}}
        if request:
            parameters.append({'name': 'Idempotency-Key', 'in': 'header', 'required': True,
                               'schema': {'type': 'string', 'format': 'uuid'}})
            result['requestBody'] = {'required': True, 'content': {'application/json': {'schema': ref(request)}}}
        return result
    root = core.ROOT
    return {'openapi': '3.1.0', 'info': {'title': 'Independent enrollment recovery', 'version': '1.0.0',
        'description': 'Source-only. No legacy migration. Five-minute pending/approval windows; ten-minute absolute bound. '
            'Only GET state on the originating active newly consented grant returns the recovery permit. '
            'Exact UUID idempotency replay requires current authorization and an unchanged transferred binding. '
            'No raw claims in info/state; no DELETE, automatic activation or local save action. '
            'Consume disarms old native gameplay after accruing its valid lease. '
            'Main must re-read and authorize gameplay binding under the parent Journey lock to reject concurrent old-device writes. '
            'Browser review is first-party session/CSRF protected at /alfador-tracker/recovery/{request_id}/; '
            'POST decision=approve requires confirm_recovery=yes. Cancel uses decision=deny. '
            'Native bodies max 8192 bytes; begin 5/minute/owner, state 30/minute/grant, consume 10/minute/grant; '
            'existing wrapper bounds and final authorization apply. Retain ledger until a separately approved retention policy.'},
        'paths': {
            root+'recovery-info/{journey_id}/': {'get': operation('trackerRecoveryInfo', 'RecoveryInfo', parameter='journey_id')},
            root+'recovery/': {'post': operation('trackerRecoveryBegin', 'RecoveryRequestState', 'RecoveryRequest')},
            root+'recovery/{request_id}/': {'get': operation('trackerRecoveryState', 'RecoveryRequestState', parameter='request_id')},
            root+'recovery/{request_id}/consume/': {'post': operation('trackerRecoveryConsume', 'RecoveryReceipt', 'RecoveryConsume', 'request_id')},
            '/alfador-tracker/recovery/{request_id}/': {
                'parameters': [{'name': 'request_id', 'in': 'path', 'required': True, 'schema': identity}],
                'get': {'operationId': 'trackerRecoveryBrowserReview', 'security': [],
                    'x-browser-session-required': True,
                    'description': 'Own logged-in QuestLog account required, no native bearer fallback. No permit in HTML.',
                    'responses': {'200': {'description': 'Private owner review HTML'},
                                  '302': {'description': 'First-party login required'},
                                  '404': {'description': 'Unknown or foreign request'},
                                  '409': {'description': 'Not pending or context changed'}}},
                'post': {'operationId': 'trackerRecoveryBrowserDecision', 'security': [],
                    'x-browser-session-required': True, 'x-csrf-required': True,
                    'description': 'Own logged-in QuestLog account, valid Django CSRF and explicit checkbox required. No bearer fallback.',
                    'requestBody': {'required': True, 'content': {'application/x-www-form-urlencoded': {
                        'schema': ref('RecoveryBrowserDecision')}}},
                    'responses': {'200': {'description': 'Private decision HTML; never a recovery permit'},
                                  '400': {'description': 'Explicit confirmation missing or invalid form'},
                                  '403': {'description': 'CSRF or account authorization denied'},
                                  '404': {'description': 'Unknown or foreign request'},
                                  '409': {'description': 'Not pending or context changed'}}}}},
        'components': {'schemas': schemas, 'securitySchemes': {'TrackerBearer': {'type': 'http', 'scheme': 'bearer'}}}}
