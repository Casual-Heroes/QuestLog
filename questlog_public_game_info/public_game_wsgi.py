"""Dedicated Unix listener; never mount on the public Django application."""
import json
import os
import time
import logging

os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django
django.setup()

from app.alfador_ai.introspection_wsgi import verify_workload
from app.alfador_ai.protocol import Denied,opaque
from . import public_game_info as broker
logger=logging.getLogger('questlog.public_game_info')


def parse(environ):
    if (environ.get('REQUEST_METHOD')!='POST' or environ.get('PATH_INFO')!=broker.ROOT+'execute/'
        or environ.get('QUERY_STRING') or any(environ.get(k) for k in ('HTTP_COOKIE','HTTP_AUTHORIZATION','HTTP_ORIGIN',
            'HTTP_X_LISTENER_KEY','HTTP_X_OWNER_USER','HTTP_X_QUESTLOG_ACTOR_USER','HTTP_X_USER_ID'))):raise Denied('invalid_request',400)
    verify_workload(environ)
    size=environ.get('CONTENT_LENGTH','')
    if not size.isascii() or not size.isdecimal() or len(size)>6 or not 0<int(size)<=broker.MAX_INPUT:raise Denied('invalid_request',400)
    if environ.get('CONTENT_TYPE','').split(';')[0]!='application/json':raise Denied('invalid_request',400)
    def pairs(items):
        if len(dict(items))!=len(items):raise ValueError()
        return dict(items)
    def reject(_):raise ValueError()
    try:
        raw=environ['wsgi.input'].read(int(size))
        if len(raw)!=int(size):raise ValueError()
        value=json.loads(raw,object_pairs_hook=pairs,parse_float=reject,parse_constant=reject)
        if not isinstance(value,dict) or set(value)!={'authorization','request'}:raise ValueError()
        return value
    except (ValueError,UnicodeError,RecursionError):raise Denied('invalid_request',400) from None


def application(environ,start_response):
    correlation=opaque();status=200;retry=30;started=time.monotonic()
    operation='unknown';provider='unknown';reason='none';upstream_status=None
    try:
        if (environ.get('REQUEST_METHOD')=='GET' and environ.get('PATH_INFO') in (broker.ROOT+'manifest/',broker.ROOT+'openapi/')
            and not environ.get('QUERY_STRING')):
            result=broker.descriptor() if environ['PATH_INFO'].endswith('/manifest/') else broker.specification()
            raw=broker.canonical(result)
            start_response('200 OK',[('Content-Type','application/json'),('Content-Length',str(len(raw))),('Cache-Control','no-store'),('X-Content-Type-Options','nosniff')])
            return [raw]
        data=parse(environ)
        candidate=data.get('request')
        if isinstance(candidate,dict) and candidate.get('operation') in (*broker.OPERATIONS,broker.SEMANTIC_OPERATION):operation=candidate['operation']
        result=broker.execute(data['authorization'],data['request'],request_id=correlation)
    except Denied as exc:
        retry=getattr(exc,'retry_after',30)
        retry=max(1,min(3600,retry)) if type(retry) is int else 30
        provider=getattr(exc,'provider','unknown');reason=getattr(exc,'reason','request_rejected')
        upstream_status=getattr(exc,'upstream_status',None)
        allowed={'invalid_request','invalid_token','insufficient_scope','not_enabled','rate_limited',
            'provider_unavailable','provider_unconfigured','mapping_unavailable','unsupported_operation','response_too_large'}
        code=exc.code if exc.code in allowed else 'rate_limited' if exc.status==429 else 'invalid_token' if exc.status in (401,403) else 'provider_unavailable'
        status=exc.status if exc.status in (400,401,403,413,429,503) else 503
        result={'error':code,'request_id':correlation}
    except Exception:
        status=503;result={'error':'provider_unavailable','request_id':correlation}
        reason='internal_failure'
    raw=json.dumps(result,separators=(',',':'),allow_nan=False).encode()
    if len(raw)>broker.MAX_OUTPUT:
        raw=json.dumps({'error':'response_too_large','request_id':correlation}).encode();status=413
    headers=[('Content-Type','application/json'),('Content-Length',str(len(raw))),
        ('Cache-Control','private, no-store'),('Pragma','no-cache'),('Referrer-Policy','no-referrer'),
        ('X-Content-Type-Options','nosniff'),('X-Request-ID',correlation)]
    if status in (429,503):headers.append(('Retry-After',str(retry)))
    # Fixed metadata only. Never log bodies, URLs, headers, exception messages,
    # account/grant/device IDs, provider responses or credential material.
    if status>=400:
        provider=provider if provider in broker.PROVIDERS else 'unknown'
        reason=reason if reason in broker.REASONS|{'request_rejected','internal_failure'} else 'invalid_response'
        upstream_status=upstream_status if type(upstream_status) is int and 100<=upstream_status<=599 else None
        logger.warning('public_info_result request_id=%s operation=%s provider=%s status=%s code=%s reason=%s upstream_status=%s duration_ms=%s',
            correlation,operation,provider,status,result['error'],reason,upstream_status,
            int((time.monotonic()-started)*1000))
        headers.append(('X-QuestLog-Failure-Reason',reason))
        headers.append(('X-QuestLog-Provider',provider))
    start_response(str(status)+' '+{200:'OK',400:'Bad Request',401:'Unauthorized',403:'Forbidden',
        413:'Payload Too Large',429:'Too Many Requests',503:'Service Unavailable'}[status],headers)
    return [raw]
