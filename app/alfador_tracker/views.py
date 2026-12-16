"""Native API endpoints and separate first-party browser consent surface."""
from functools import wraps
import json
import logging
import re
import secrets
import time
from urllib.parse import urlencode, parse_qsl

from django.http import JsonResponse, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt, csrf_protect, ensure_csrf_cookie
from sqlalchemy.exc import SQLAlchemyError
from app.questlog_web.helpers import get_web_user, get_client_ip
from .database import session
from .protocol import (CLIENT,AUDIENCE,SCOPES,BUILD_WRITE_SCOPE,JOURNEY_LIFECYCLE_SCOPE,ENROLLMENT_SCOPE,GAMEPLAY_SCOPES,RECOVERY_SCOPE,TrackerError,opaque,exact_fields,version)
from . import service, reads

log=logging.getLogger(__name__)
FORM_MAX=8192
RESPONSE_MAX=512*1024
ISSUER='https://questlog.casual-heroes.com'


def private(response):
    response['Cache-Control']='no-store'
    response['Pragma']='no-cache'
    if response.get('Referrer-Policy') != 'same-origin':
        response['Referrer-Policy']='no-referrer'
    response['X-Content-Type-Options']='nosniff'
    response['Vary']='Authorization'
    return response


def failure(error,request_id):
    payload = {'error': error.code, 'error_description': error.message, 'request_id': request_id}
    if error.code == 'planning_revision_conflict' and getattr(error, 'planning_revision', None):
        payload['planning_revision'] = error.planning_revision
    response = JsonResponse(payload, status=error.status)
    if error.status==401:response['WWW-Authenticate']='Bearer realm="alfador-tracker", error="invalid_token"'
    if error.status==429:response['Retry-After']='60'
    return private(response)


def _single(data,allowed,required=()):
    exact_fields(data,allowed,required)
    if any(len(data.getlist(k))!=1 for k in data):
        raise TrackerError('invalid_request')
    return {k:data[k] for k in data}


def _form(request,allowed,required=()):
    if request.content_type!='application/x-www-form-urlencoded':
        raise TrackerError('unsupported_media_type',status=415)
    length=request.META.get('CONTENT_LENGTH','')
    if not str(length).isdigit() or int(length)>FORM_MAX:
        raise TrackerError('request_too_large',status=413)
    try:
        pairs=parse_qsl(request.body.decode('utf-8'),keep_blank_values=True,
                        encoding='utf-8',errors='strict',max_num_fields=24)
    except (UnicodeError,ValueError):raise TrackerError('invalid_request') from None
    if len({key for key,value in pairs})!=len(pairs):raise TrackerError('invalid_request')
    data=dict(pairs);exact_fields(data,allowed,required)
    return data


def _native(request):
    if request.headers.get('Origin') or request.COOKIES or any(k in request.headers for k in (
            'X-Listener-Key','X-QuestLog-Actor-User','X-Owner-User','X-User-Id')):
        raise TrackerError('invalid_request')


def _safe_app(request):
    value=request.headers.get('X-App-Version','')
    return value if re.fullmatch(r'[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}',value) else None


def endpoint(methods, *, scope=None, query=(), native=True, body_max=FORM_MAX, producer_lane=None):
    # Only server registration selects an independent pre-signature IP budget.
    if producer_lane is not None and (scope or not native or producer_lane not in (
            'ffxiv-watchlist', 'ffxiv-collections')):
        raise ValueError('Invalid Tracker producer lane')

    def decorate(function):
        @wraps(function)
        def wrapped(request,*args,**kwargs):
            request_id=opaque();started=time.monotonic()
            if request.method not in methods:
                response=failure(TrackerError('method_not_allowed',status=405),request_id)
                response['Allow']=', '.join(methods)
                return response
            try:
                if native:_native(request)
                if len(request.META.get('QUERY_STRING','').encode())>4096:
                    raise TrackerError('request_too_large',status=413)
                request.tracker_query=_single(request.GET,query)
                if request.method in ('POST','PUT','PATCH') and (not request.META.get('CONTENT_LENGTH','').isdigit()
                        or int(request.META['CONTENT_LENGTH'])>body_max):
                    raise TrackerError('request_too_large',status=413)
                with session() as db:
                    principal=None
                    try:
                        ip=get_client_ip(request)
                        # Keep discovery/token traffic independent from normal
                        # authenticated requests; neither lane resets the other.
                        lane = 'authenticated' if scope else (producer_lane or 'public')
                        service.rate(db,'native-ip:'+lane+':'+str(ip),180 if scope else 30)
                        # Invalid requests must not roll back their rate charge.
                        db.commit()
                        if scope:
                            auth=request.headers.get('Authorization','')
                            matched=re.fullmatch(r'Bearer (qata_[A-Za-z0-9_-]{43})',auth)
                            if not matched:raise TrackerError('invalid_token',status=401)
                            raw=matched.group(1)
                            principal=service.authenticate(db,raw,scope,
                                request.headers.get('X-App-Version',''),request.headers.get('X-QuestLog-Protocol',''))
                            service.rate(db,'read:'+str(principal.owner)+':'+principal.grant,120)
                            service.rate(db,'burst:'+str(principal.owner)+':'+principal.grant,20,seconds=1)
                            if scope in (BUILD_WRITE_SCOPE, JOURNEY_LIFECYCLE_SCOPE, ENROLLMENT_SCOPE):
                                service.rate(db,'write:'+str(principal.owner)+':'+principal.grant,20)
                            db.commit()
                        result=function(request,db,principal,*args,**kwargs)
                        response=result if isinstance(result,HttpResponse) else JsonResponse(result)
                        if len(response.content)>RESPONSE_MAX:raise TrackerError('response_too_large',status=503)
                        if time.monotonic()-started>10:raise TrackerError('request_timeout',status=503)
                        if principal:
                            checked=service.authenticate(db,raw,scope,principal.app_version,'1',final=True)
                            if checked.grant!=principal.grant:raise TrackerError('invalid_token',status=401)
                        service.audit(db,function.__name__,'allow','completed',
                            owner=principal.owner if principal else None,grant=principal.grant if principal else None,
                            request_id=request_id,app_version=_safe_app(request),
                            duration_ms=(time.monotonic()-started)*1000,response_bytes=len(response.content))
                        return private(response)
                    except TrackerError as exc:
                        if not exc.persist:db.rollback()
                        service.audit(db,function.__name__,'deny',exc.code,
                            owner=principal.owner if principal else None,grant=principal.grant if principal else None,
                            request_id=request_id,app_version=_safe_app(request),
                            duration_ms=(time.monotonic()-started)*1000)
                        return failure(exc,request_id)
            except TrackerError as exc:
                log.warning('Tracker request rejected reason=%s request_id=%s',exc.code,request_id)
                return failure(exc,request_id)
            except (SQLAlchemyError,ValueError,KeyError,TypeError):
                # Never log SQL parameters, request headers/bodies or exception values.
                log.error('Tracker service unavailable request_id=%s',request_id)
                return failure(TrackerError('service_unavailable',status=503),request_id)
        return csrf_exempt(wrapped)
    return decorate


@endpoint(['GET'],native=False)
def manifest(request,db,principal):
    p=service.policy(db,active=False)
    return {'schema':'questlog.alfador-tracker.manifest.v1','enabled':bool(p['enabled']),
        'issuer':ISSUER,'client_id':CLIENT,'audience':AUDIENCE,
        'minimum_app_version':p['minimum_version'],'protocol_versions':[1], 'scopes':[value for value in p['scopes'].split() if value in SCOPES],
        'access_token_ttl_seconds':600,'refresh_idle_seconds':2592000,'refresh_absolute_seconds':7776000,
        'minimum_poll_seconds':30,'authorization_endpoint':ISSUER+'/alfador-tracker/authorize/',
        'token_endpoint':ISSUER+'/api/v1/alfador-tracker/token/',
        'revocation_endpoint':ISSUER+'/api/v1/alfador-tracker/revoke/',
        'openapi_url':ISSUER+'/api/v1/alfador-tracker/openapi/',
        'status_manifest_url':ISSUER+'/api/v1/alfador-tracker/status-manifest/',
        'enrollment_manifest_url':ISSUER+'/api/v1/alfador-tracker/enrollment-manifest/',
        'binding_correction_manifest_url':ISSUER+'/api/v1/alfador-tracker/binding-corrections/manifest/',
        'gameplay_manifest_url':ISSUER+'/api/v1/alfador-tracker/gameplay/manifest/'}


@endpoint(['GET'],native=False)
def editor_manifest(request,db,principal):
    p=service.policy(db,active=False)
    return {'schema':'questlog.alfador-tracker.editor-manifest.v1','enabled':bool(p['enabled']),
            'read_scope':SCOPES[1],'write_scope':BUILD_WRITE_SCOPE,
            'write_scope_registered':BUILD_WRITE_SCOPE in p['scopes'].split(),
            'editor_url_template':ISSUER+'/api/v1/alfador-tracker/me/builds/{id}/editor/',
            'save_url_template':ISSUER+'/api/v1/alfador-tracker/me/builds/{id}/save/',
            'catalog_url':ISSUER+'/api/v1/alfador-tracker/catalog/','maximum_save_bytes':65536,
            'requires_new_explicit_consent':True,'create_delete_publish_journey_writes':False}


@endpoint(['GET'],scope=SCOPES[1])
def build_editor(request,db,principal,build_id):
    from .editing import editor
    return editor(db,principal.owner,build_id)


@endpoint(['PUT'],scope=BUILD_WRITE_SCOPE,body_max=65536)
def build_update(request,db,principal,build_id):
    from .editing import save
    if request.content_type != 'application/json':
        raise TrackerError('unsupported_media_type',status=415)
    def pairs(values):
        result={}
        for key,value in values:
            if key in result:raise TrackerError('invalid_request')
            result[key]=value
        return result
    if len(request.body)>65536:raise TrackerError('request_too_large',status=413)
    try:
        data=json.loads(request.body.decode('utf-8'),object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError,UnicodeError,RecursionError):
        raise TrackerError('invalid_request') from None
    if not isinstance(data,dict):raise TrackerError('invalid_request')
    return save(db,principal.owner,build_id,data)


@endpoint(['GET'],scope=SCOPES[1],query=('game','category','q','slot','limit','offset'))
def catalog(request,db,principal):
    from .editing import picker
    return picker(db,request.tracker_query)


@endpoint(['GET'],native=False)
def openapi_document(request,db,principal):
    from pathlib import Path
    return json.loads(Path(__file__).with_name('openapi.json').read_text())


@endpoint(['POST'])
def token(request,db,principal):
    data=_form(request,{'grant_type','client_id','code','code_verifier','state','redirect_uri',
        'installation_id','device_name','refresh_token'},{'grant_type','client_id'})
    app=request.headers.get('X-App-Version','');protocol=request.headers.get('X-QuestLog-Protocol','')
    p=service.policy(db)
    version(app,protocol,p['minimum_version'])
    if data['grant_type']=='authorization_code':
        expected={'grant_type','client_id','code','code_verifier','state','redirect_uri','installation_id','device_name'}
        exact_fields(data,expected,expected)
        if any(len(data[k])>256 for k in data):raise TrackerError('invalid_request')
        result=service.exchange(db,data,app_version=app,protocol_version=protocol)
    elif data['grant_type']=='refresh_token':
        expected={'grant_type','client_id','refresh_token'};exact_fields(data,expected,expected)
        if not 43<=len(data['refresh_token'])<=256:raise TrackerError('invalid_grant')
        try:
            result=service.refresh(db,data,app_version=app,protocol_version=protocol)
        except TrackerError as exc:
            if exc.code=='invalid_token':raise TrackerError('invalid_grant') from None
            raise
    else:
        raise TrackerError('unsupported_grant_type')
    for key in ('refresh_idle_expires_at','refresh_absolute_expires_at'):
        result[key]=reads.timestamp(result[key])
    return result


@endpoint(['POST'])
def revoke(request,db,principal):
    p=service.policy(db,active=False)
    version(request.headers.get('X-App-Version',''),request.headers.get('X-QuestLog-Protocol',''),p['minimum_version'])
    fields={'client_id','token','token_type_hint'}
    data=_form(request,fields,fields)
    if data['token_type_hint']!='refresh_token' or not 1<=len(data['token'])<=256:raise TrackerError('invalid_request')
    service.revoke(db,data)
    return HttpResponse(status=200)


@endpoint(['GET'],scope=SCOPES[0])
def profile(request,db,principal):
    # Exchange created the subject under the owner lock; a valid grant has one.
    from sqlalchemy import select
    from .schema import subjects
    subject=db.execute(select(subjects.c.id).where(subjects.c.owner_id==principal.owner)).scalar_one()
    value={'subject_id':subject,'display_name':principal.username[:120]}
    return {'schema':'questlog.alfador-tracker.profile.v1',**value,'revision':reads.revision(value),'observed_at':reads.now_text()}


@endpoint(['GET'],scope=SCOPES[1],query=('game','limit','cursor'))
def builds(request,db,principal):
    return reads.builds(db,principal.owner,request.tracker_query)


@endpoint(['GET'],scope=SCOPES[1])
def build(request,db,principal,build_id):
    return reads.build_detail(db,principal.owner,build_id)


@endpoint(['GET'],scope=SCOPES[2],query=('game','limit','cursor'))
def journeys(request,db,principal):
    return reads.journeys(db,principal.owner,request.tracker_query)


@endpoint(['GET'],scope=SCOPES[2])
def journey(request,db,principal,journey_id):
    return reads.journey_detail(db,principal.owner,journey_id)


@endpoint(['GET'],native=False)
def status_manifest(request,db,principal):
    from .status import descriptor
    policy=service.policy(db,active=False)
    return descriptor(policy['enabled'],policy['scopes'].split())


@endpoint(['GET'],native=False)
def status_openapi(request,db,principal):
    from .openapi_status import document
    return document()


@endpoint(['GET'],scope=SCOPES[2],query=('limit','cursor','expected_revision'))
def tracker_status(request,db,principal,journey_id,section='summary'):
    from .status import read
    return read(db,principal.owner,journey_id,section,request.tracker_query)


@endpoint(['GET'],scope=SCOPES[2],query=('limit','cursor'))
def bosses(request,db,principal,journey_id):
    return reads.bosses(db,principal.owner,journey_id,request.tracker_query)


@endpoint(['GET'],native=False)
def journey_manifest(request,db,principal):
    p=service.policy(db,active=False)
    return {'schema':'questlog.alfador-tracker.journey-manifest.v1',
        'enabled':bool(p['enabled']),'supported_games':['elden_ring','err'],
        'read_scope':SCOPES[2],'lifecycle_scope':JOURNEY_LIFECYCLE_SCOPE,
        'lifecycle_scope_registered':JOURNEY_LIFECYCLE_SCOPE in p['scopes'].split(),
        'lifecycle_url_template':ISSUER+'/api/v1/alfador-tracker/me/journeys/{id}/lifecycle/',
        'actions':['end','reopen'],'requires_new_explicit_consent':True,
        'create_delete_progress_or_binding_writes':False}


@endpoint(['GET'],scope=SCOPES[2])
def journey_lifecycle(request,db,principal,journey_id):
    from .journeys import lifecycle
    return lifecycle(db,principal.owner,journey_id)


@endpoint(['POST'],scope=JOURNEY_LIFECYCLE_SCOPE,body_max=1024)
def journey_transition(request,db,principal,journey_id):
    from .journeys import transition
    if request.content_type!='application/json':
        raise TrackerError('unsupported_media_type',status=415)
    if len(request.body)>1024:raise TrackerError('request_too_large',status=413)
    def pairs(values):
        data={}
        for key,value in values:
            if key in data:raise TrackerError('invalid_request')
            data[key]=value
        return data
    try:
        data=json.loads(request.body.decode('utf-8'),object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError,UnicodeError,RecursionError):
        raise TrackerError('invalid_request') from None
    if not isinstance(data,dict):raise TrackerError('invalid_request')
    return transition(db,principal,journey_id,data)


@csrf_exempt
def journey_lifecycle_dispatch(request,journey_id):
    # Each branch enforces its own scope; never fall back to browser or Core auth.
    if request.method=='GET':return journey_lifecycle(request,journey_id)
    return journey_transition(request,journey_id)


AUTH_FIELDS={'response_type','client_id','redirect_uri','scope','state','code_challenge',
             'code_challenge_method','app_version','protocol_version'}


def consent_response(response,callback):
    """Permit only this transaction's validated loopback form redirect.

    Browsers can apply the submitting document's form-action policy to a 303
    destination. Keep the exception on consent responses, never site-wide or
    in connect/script/frame directives. The URI contains no code or state.
    """
    from .protocol import redirect_uri
    response._csp_update={'form-action':(redirect_uri(callback),)}
    private(response)
    if response.status_code == 200:
        # Preserve the same-origin POST's Origin for CSRF, and suppress the loopback referrer.
        response['Referrer-Policy']='same-origin'
    return response


@ensure_csrf_cookie
@csrf_protect
def authorize(request):
    request_id=opaque()
    if request.method not in ('GET','POST'):
        return failure(TrackerError('method_not_allowed',status=405),request_id)
    try:
        if len(request.META.get('QUERY_STRING','').encode())>4096:
            raise TrackerError('request_too_large',status=413)
        binding=request.session.get('alfador_tracker_browser_binding')
        if not binding:
            binding=secrets.token_urlsafe(32)
            request.session['alfador_tracker_browser_binding']=binding
        owner=get_web_user(request)
        with session() as db:
            try:
                initial=request.method=='GET' and set(request.GET)!= {'transaction'}
                service.rate(db,('authorize-start:' if initial else 'authorize-step:')+str(get_client_ip(request)),5 if initial else 60)
                if initial:
                    data=_single(request.GET,AUTH_FIELDS|{'authorization_purpose'},AUTH_FIELDS)
                    if owner:service.rate(db,'authorize-start-owner:'+str(owner.id),5)
                    transaction=service.begin_authorization(db,data,binding,owner=owner.id if owner else 0)
                    return private(HttpResponseRedirect('/alfador-tracker/authorize/?'+urlencode({'transaction':transaction})))
                if request.method=='GET':
                    query=_single(request.GET,{'transaction'},{'transaction'})
                    transaction=query['transaction']
                else:
                    if request.GET:raise TrackerError('invalid_request')
                    data=_form(request,{'authorization_request_id','decision','scope','csrfmiddlewaretoken','consent_version','approve_journey_tracking','approve_build_write','approve_journey_lifecycle','approve_enrollment','approve_gameplay_control','approve_gameplay_deaths','approve_gameplay_progress','approve_gameplay_items','approve_recovery'},
                               {'authorization_request_id','decision','scope'})
                    transaction=data['authorization_request_id']
                if not owner:
                    return private(HttpResponseRedirect('/login/?'+urlencode({'next':'/alfador-tracker/authorize/?'+urlencode({'transaction':transaction})})))
                service.rate(db,'authorize-step-owner:'+str(owner.id),30)
                row=service.authorization(db,transaction,binding,owner=owner.id)
                context=service.authorization_context(row)
                if request.method=='POST':
                    selected=data['scope']
                    if data.get('approve_build_write') not in (None,'yes'):raise TrackerError('invalid_request')
                    if data.get('approve_build_write')!='yes':
                        selected=' '.join(value for value in selected.split() if value!=BUILD_WRITE_SCOPE)
                    if data.get('approve_journey_lifecycle') not in (None,'yes'):raise TrackerError('invalid_request')
                    if data.get('approve_journey_lifecycle')!='yes':
                        selected=' '.join(value for value in selected.split() if value!=JOURNEY_LIFECYCLE_SCOPE)
                    if data.get('approve_enrollment') not in (None,'yes'):raise TrackerError('invalid_request')
                    if data.get('approve_enrollment')!='yes':
                        selected=' '.join(value for value in selected.split() if value!=ENROLLMENT_SCOPE)
                    for permission,field in zip(GAMEPLAY_SCOPES,('approve_gameplay_control','approve_gameplay_deaths','approve_gameplay_progress','approve_gameplay_items')):
                        if data.get(field) not in (None,'yes'):raise TrackerError('invalid_request')
                        if data.get(field)!='yes':selected=' '.join(value for value in selected.split() if value!=permission)
                    if GAMEPLAY_SCOPES[0] not in selected.split():
                        selected=' '.join(value for value in selected.split() if value not in GAMEPLAY_SCOPES[1:])
                    if data.get('approve_recovery') not in (None,'yes'):raise TrackerError('invalid_request')
                    if data.get('approve_recovery')!='yes':
                        selected=' '.join(value for value in selected.split() if value!=RECOVERY_SCOPE)
                    if 'consent_version' in data:
                        from .consent_ui import grouped_selection
                        selected=grouped_selection(data,purpose=context['purpose'])
                    uri,query=service.consent(db,transaction,binding,owner.id,data['decision'],selected)
                    if data.get('consent_version') and data['decision']=='approve':
                        from .consent_ui import choices,VERSION
                        for choice in choices(data['scope'].split(),context['purpose']):
                            granted=bool(set(choice['scopes'])&set(selected.split()))
                            service.audit(db,'tracker_consent_choice','allow',
                                VERSION+':'+choice['field']+(':+granted' if granted else ':-not_granted'),
                                owner=owner.id,request_id=transaction)
                    response=HttpResponseRedirect(uri+'?'+urlencode(query));response.status_code=303
                    return consent_response(response,uri)
                from .consent_ui import notices,choices,recovery_request,VERSION
                return consent_response(render(request,'alfador_tracker/consent.html',{
                    'web_user':owner,
                    'authorization_request_id':transaction,'scopes':row['scopes'].split(),
                    'scope_value':row['scopes'],'device_app_version':row['app_version'],
                    'connection_notices':notices(row['scopes'].split()),'consent_version':VERSION,
                    'connection_choices':choices(row['scopes'].split(),context['purpose']),
                    'recovery_request':recovery_request(row['scopes'].split(),context['purpose']),
                    'recovery_tracking':context['purpose']=='recover_tracking'}),row['redirect_uri'])
            except TrackerError as exc:
                if not exc.persist:db.rollback()
                service.audit(db,'authorize','deny',exc.code,owner=owner.id if owner else None,request_id=request_id)
                return failure(exc,request_id)
    except (SQLAlchemyError,ValueError,KeyError,TypeError):
        log.error('Tracker browser authorization unavailable request_id=%s',request_id)
        return failure(TrackerError('service_unavailable',status=503),request_id)


@ensure_csrf_cookie
@csrf_protect
def devices(request):
    """Human account recovery, not an additional native-client write scope."""
    from sqlalchemy import select,update
    from .schema import grants
    request_id=opaque()
    if request.method not in ('GET','POST'):return failure(TrackerError('method_not_allowed',status=405),request_id)
    try:
        if request.GET:raise TrackerError('invalid_request')
        owner=get_web_user(request)
        if not owner:return private(HttpResponseRedirect('/login/?next=/alfador-tracker/devices/'))
        with session() as db:
            service.account(db,owner.id)
            if request.method=='POST':
                data=_form(request,{'grant_id','decision','csrfmiddlewaretoken'},{'grant_id','decision'})
                from .protocol import identifier
                identifier(data['grant_id'])
                if data['decision']!='revoke':raise TrackerError('invalid_request')
                row=db.execute(select(grants).where(grants.c.id==data['grant_id'],grants.c.owner_id==owner.id,
                    grants.c.client_id==CLIENT,grants.c.audience==AUDIENCE).with_for_update()).mappings().first()
                if not row:raise TrackerError('not_found',status=404)
                db.execute(update(grants).where(grants.c.id==row['id']).values(revoked_at=int(time.time()),revocation_reason='owner_browser'))
                service.audit(db,'browser_revoke','allow','owner_browser',owner=owner.id,grant=row['id'],request_id=request_id)
                return private(HttpResponseRedirect('/alfador-tracker/devices/'))
            rows=db.execute(select(grants.c.id,grants.c.device_name,grants.c.created_at,grants.c.scopes,
                grants.c.absolute_expires_at,grants.c.idle_expires_at).where(grants.c.owner_id==owner.id,
                grants.c.client_id==CLIENT,grants.c.audience==AUDIENCE,grants.c.revoked_at.is_(None),
                grants.c.absolute_expires_at>int(time.time()),grants.c.idle_expires_at>int(time.time())
                ).order_by(grants.c.created_at.desc(),grants.c.id).limit(service.MAX_ACTIVE_TRACKER_CONNECTIONS)).mappings()
            values=[{'id':r['id'],'device_name':r['device_name'],'created_at':reads.timestamp(r['created_at']),
                    'expires_at':reads.timestamp(min(r['absolute_expires_at'],r['idle_expires_at'])),'scopes':r['scopes']} for r in rows]
            response = render(request, 'alfador_tracker/devices.html',
                              {'web_user': owner, 'tracker_devices': values})
            # HTTPS form submissions need a same-origin Origin or Referer for CSRF.
            response['Referrer-Policy'] = 'same-origin'
            return private(response)
    except TrackerError as exc:return failure(exc,request_id)
    except SQLAlchemyError:return failure(TrackerError('service_unavailable',status=503),request_id)
