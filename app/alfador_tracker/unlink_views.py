"""One human Unlink button; Desktop opens the same owner-authenticated action."""
from uuid import uuid4
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import select
from app.questlog_web.helpers import get_web_user
from . import unlink as core, service, reads
from .database import session
from .protocol import SCOPES, TrackerError, opaque
from .views import endpoint, private, failure, _form
from .recovery_views import _private_browser


@endpoint(['GET'], native=False)
def manifest(request, db, principal):
    return {'schema': 'questlog.tracker-unlink-manifest.v1', 'implemented': True, 'enabled': core.ready(db),
        'info_url_template': '/api/v1/alfador-tracker/me/journeys/{id}/tracker-link/',
        'action': 'open_returned_owner_browser_url', 'native_read_scope': SCOPES[2],
        'native_write_scope': None, 'browser_confirmation_required': True, 'deletes_journey': False,
        'relink': 'normal_new_enrollment', 'existing_grants_elevated': False}


@endpoint(['GET'], scope=SCOPES[2])
def info(request, db, principal, journey_id):
    mapping = reads._resource(db, principal.owner, 'journey', journey_id)
    journey, binding = core.owned(db, principal.owner, mapping['source_id'])
    receipt = None
    if binding and core.is_unlinked(db, binding):
        receipt = db.execute(select(core.s.events).where(core.s.events.c.owner_id==principal.owner,
            core.s.events.c.binding_id==binding['id'], core.s.events.c.unlinked_revision==binding['revision'])).mappings().first()
    return {'schema': 'questlog.tracker-link.v1', 'journey_id': journey_id,
        'linked': bool(binding and not core.is_unlinked(db, binding)),
        'unlink_url': '/alfador-tracker/unlink/'+str(journey['id'])+'/',
        'new_sign_in_required_to_unlink': False, 'journey_history_preserved': True,
        'binding_id': binding['id'] if binding else None, 'binding_revision': binding['revision'] if binding else None,
        'unlink_receipt': {'event_id': receipt['id'], 'binding_id': receipt['binding_id'],
            'previous_binding_revision': receipt['previous_revision'], 'unlinked_revision': receipt['unlinked_revision'],
            'unlinked_at': reads.timestamp(receipt['created_at']), 'proof': 'owner_browser_unlink'} if receipt else None}


@_private_browser
@ensure_csrf_cookie
@csrf_protect
def browser(request, source_id):
    correlation = opaque()
    try:
        if request.method not in ('GET', 'POST') or request.GET:
            raise TrackerError('invalid_request')
        owner = get_web_user(request)
        if not owner:
            return private(HttpResponseRedirect('/login/?next=/alfador-tracker/unlink/'+str(source_id)+'/'))
        with session() as db:
            service.rate(db, 'unlink-browser:'+str(owner.id), 20); db.commit()
            try:
                journey, binding = core.owned(db, owner.id, source_id)
                linked = bool(binding and not core.is_unlinked(db, binding))
                done = False
                if request.method == 'POST':
                    data = _form(request, {'confirm', 'revision', 'operation_key', 'csrfmiddlewaretoken'},
                        {'confirm', 'revision', 'operation_key'})
                    if data['confirm'] != 'unlink':
                        raise TrackerError('explicit_unlink_required')
                    core.revoke(db, owner.id, source_id, data['revision'], data['operation_key'])
                    linked = False; done = True
                return private(render(request, 'alfador_tracker/unlink.html', {'web_user': owner,
                    'journey': journey, 'linked': linked, 'done': done,
                    'revision': binding['revision'] if binding else '', 'operation_key': str(uuid4())}))
            except TrackerError as exc:
                db.rollback(); return failure(exc, correlation)
    except TrackerError as exc:
        return failure(exc, correlation)
    except (SQLAlchemyError, TypeError, ValueError):
        return failure(TrackerError('service_unavailable', status=503), correlation)
