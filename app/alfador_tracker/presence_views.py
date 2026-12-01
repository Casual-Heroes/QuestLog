"""Presence uses independently granted Desktop publishing permission."""
from django.views.decorators.csrf import csrf_exempt
from .views import endpoint
from .protocol import SCOPES
from .enrollment_views import body
from . import service
from app.questlog_web import desktop_presence as core

@endpoint(['GET'],native=False)
def manifest(request,db,principal):
    return core.descriptor()

@endpoint(['GET'],scope=SCOPES[0])
def state(request,db,principal):
    return core.read(db,principal)

@endpoint(['POST'],scope=SCOPES[0],body_max=2048)
def heartbeat(request,db,principal):
    service.rate(db,'presence:'+principal.grant,6)
    db.commit()
    return core.ingest(db,principal,body(request))

@csrf_exempt
def dispatch(request):
    return state(request) if request.method=='GET' else heartbeat(request)

from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from sqlalchemy import select, insert, update
from sqlalchemy.exc import SQLAlchemyError
import re
import time
from .database import session
from .views import private, failure, _form
from .protocol import TrackerError, opaque
from . import schema as auth_schema
from app.questlog_web.helpers import get_web_user


@ensure_csrf_cookie
@csrf_protect
def consent(request, grant_id):
    request_id=opaque()
    if request.method not in ('GET','POST'):
        return failure(TrackerError('method_not_allowed',status=405),request_id)
    user=get_web_user(request)
    if not user:
        return private(HttpResponseRedirect('/login/'))
    try:
        if not re.fullmatch(r'[A-Za-z0-9_-]{22,80}',grant_id):
            raise TrackerError('not_found',status=404)
        with session() as db:
            service.account(db,user.id,lock=request.method=='POST')
            grant=db.execute(select(auth_schema.grants).where(
                auth_schema.grants.c.id==grant_id,auth_schema.grants.c.owner_id==user.id)).mappings().first()
            if not grant:
                raise TrackerError('not_found',status=404)
            service._valid_grant(db,grant,now=int(time.time()))
            if SCOPES[0] not in grant['scopes'].split():
                raise TrackerError('insufficient_scope',status=403)
            existing=db.execute(select(core.consent).where(core.consent.c.grant_id==grant_id)).mappings().first()
            if request.method=='POST':
                data=_form(request,{'sharing','csrfmiddlewaretoken'},{'sharing'})
                if data['sharing'] not in ('on','off'):
                    raise TrackerError('invalid_request')
                on=data['sharing']=='on'
                if on and not core.enabled():
                    raise TrackerError('presence_disabled',status=403)
                actor=core._user(db,user.id)
                now=int(time.time())
                if not on:
                    current=db.execute(select(core.state).where(core.state.c.owner_id==user.id,
                        core.state.c.grant_id==grant_id).with_for_update()).mappings().first()
                    if current and current['running']:
                        core.queue(db,actor,{**current,'running':False},now)
                        db.execute(update(core.state).where(core.state.c.owner_id==user.id).values(running=False,stop_reason='stopped'))
                values=dict(grant_id=grant_id,owner_id=user.id,enabled=on,updated_at=now)
                if existing:db.execute(update(core.consent).where(core.consent.c.grant_id==grant_id).values(**values))
                else:db.execute(insert(core.consent).values(**values))
                service.audit(db,'desktop_presence_consent','allow','enabled' if on else 'disabled',owner=user.id,grant=grant_id)
                return private(HttpResponseRedirect('/alfador-tracker/presence/'+grant_id+'/'))
            return private(render(request,'alfador_tracker/presence_consent.html',{
                'web_user':user,'device_name':grant['device_name'],
                'sharing_enabled':bool(existing and existing['enabled']),
                'available':core.enabled()}))
    except TrackerError as exc:
        return failure(exc,request_id)
    except SQLAlchemyError:
        return failure(TrackerError('service_unavailable',status=503),request_id)
