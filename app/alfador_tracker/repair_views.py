"""Native repair protocol and separate CSRF-protected human review page."""
import json
from urllib.parse import urlencode

from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt,csrf_protect,ensure_csrf_cookie
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import repair,service
from .database import session
from .protocol import BUILD_WRITE_SCOPE,SCOPES,TrackerError,opaque,exact_fields
from .views import endpoint,private,failure,_form
from app.questlog_web.helpers import get_web_user,get_client_ip


@endpoint(['GET'],native=False)
def manifest(request,db,principal):
    p=service.policy(db,active=False)
    return {'schema':'questlog.alfador-tracker.repair-manifest.v1','enabled':bool(p['enabled']),
        'read_scope':SCOPES[1],'write_scope':BUILD_WRITE_SCOPE,
        'write_scope_registered':BUILD_WRITE_SCOPE in p['scopes'].split(),
        'repair_url_template':'/api/v1/alfador-tracker/me/builds/{id}/repair/',
        'browser_url_template':'/alfador-tracker/build-repair/{id}/',
        'supported_repairs':['missing_curio_effect_index'],'preview_seconds':repair.PREVIEW_SECONDS,
        'automatic_changes':False}


@endpoint(['GET'],scope=SCOPES[1])
def repair_detail(request,db,principal,build_id):
    return repair.describe(db,principal.owner,build_id)


@endpoint(['POST'],scope=BUILD_WRITE_SCOPE,body_max=8192)
def repair_update(request,db,principal,build_id):
    if request.content_type!='application/json':raise TrackerError('unsupported_media_type',status=415)
    if len(request.body)>8192:raise TrackerError('request_too_large',status=413)
    def pairs(values):
        result={}
        for key,value in values:
            if key in result:raise TrackerError('invalid_request')
            result[key]=value
        return result
    try:
        data=json.loads(request.body.decode('utf-8'),object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError,UnicodeError,RecursionError):raise TrackerError('invalid_request') from None
    if not isinstance(data,dict):raise TrackerError('invalid_request')
    exact_fields(data,{'action','game','expected_revision','selections','preview_token'},
                 {'action','game','expected_revision','selections'})
    action=data.pop('action')
    if action=='preview':return repair.preview(db,principal.owner,build_id,data)
    if action=='save':return repair.save(db,principal.owner,build_id,data)
    raise TrackerError('invalid_request')


@csrf_exempt
def dispatch(request,build_id):
    return repair_detail(request,build_id) if request.method=='GET' else repair_update(request,build_id)


@ensure_csrf_cookie
@csrf_protect
def browser(request,build_id):
    request_id=opaque()
    if request.method not in ('GET','POST'):
        return failure(TrackerError('method_not_allowed',status=405),request_id)
    owner=get_web_user(request)
    if not owner:
        return private(HttpResponseRedirect('/login/?'+urlencode({'next':f'/alfador-tracker/build-repair/{build_id}/'})))
    try:
        if request.GET:raise TrackerError('invalid_request')
        with session() as db:
            try:
                service.rate(db,'browser-repair-ip:'+str(get_client_ip(request)),30)
                service.rate(db,'browser-repair-owner:'+str(owner.id),20)
                db.commit()
                service.account(db,owner.id)
                policy=service.policy(db,owner=owner.id)
                verified=bool(db.execute(text('SELECT email_verified FROM web_users WHERE id=:owner'),{'owner':owner.id}).scalar())
                can_save=verified and BUILD_WRITE_SCOPE in policy['scopes'].split()
                state=repair.describe(db,owner.id,build_id)
                preview=None;saved=None
                if request.method=='POST':
                    if not can_save:raise TrackerError('insufficient_scope','Verified email and enabled build editing are required.',403)
                    fields={f'curio_{index}' for index in range(len(state['issues']))}
                    allowed={'action','game','expected_revision','preview_token','csrfmiddlewaretoken'}|fields
                    data=_form(request,allowed,{'action','game','expected_revision'}|fields)
                    selections={}
                    for index,issue in enumerate(state['issues']):
                        selected=data[f'curio_{index}']
                        if not selected.isdigit() or len(selected)>2:raise TrackerError('invalid_request','Choose an effect explicitly.')
                        selections[issue['curio']]=int(selected)
                    payload={'game':data['game'],'expected_revision':data['expected_revision'],'selections':selections}
                    if data['action']=='preview':preview=repair.preview(db,owner.id,build_id,payload)
                    elif data['action']=='save':
                        saved=repair.save(db,owner.id,build_id,{**payload,'preview_token':data.get('preview_token')})
                        state=repair.describe(db,owner.id,build_id)
                    else:raise TrackerError('invalid_request')
                    # Recheck account/policy under locks before committing Save.
                    service.account(db,owner.id,lock=True)
                    current=service.policy(db,owner=owner.id,current=True)
                    if BUILD_WRITE_SCOPE not in current['scopes'].split():raise TrackerError('insufficient_scope',status=403)
                    if not db.execute(text('SELECT email_verified FROM web_users WHERE id=:owner'),{'owner':owner.id}).scalar():
                        raise TrackerError('verify_email',status=403)
                    service.audit(db,'browser_build_repair_'+data['action'],'allow','completed',owner=owner.id,request_id=request_id)
                response=render(request,'alfador_tracker/build_repair.html',{
                    'web_user':owner,'repair':state,'preview':preview,'saved':saved,'can_save':can_save,
                    'action_url':f'/alfador-tracker/build-repair/{build_id}/'})
                return private(response)
            except TrackerError as exc:
                db.rollback()
                service.audit(db,'browser_build_repair','deny',exc.code,owner=owner.id,request_id=request_id)
                return failure(exc,request_id)
    except TrackerError as exc:return failure(exc,request_id)
    except (SQLAlchemyError,ValueError,KeyError,TypeError):
        # Deliberately do not log exception values, form values or signed previews.
        return failure(TrackerError('service_unavailable',status=503),request_id)
