"""Additive admission on the existing reserved mTLS research control listener."""
import json
import logging
import time

from app.alfador_ai import research_wsgi as legacy, service
from app.alfador_ai.protocol import Denied,opaque
from app.alfador_tracker.database import session
from . import admission

logger=logging.getLogger('questlog.public_research')
PATHS={admission.ROOT+suffix+'/' for suffix in ('public-start','public-manifest','public-openapi')}


def control_application(environ,start_response):
    path=environ.get('PATH_INFO')
    if path not in PATHS:return legacy.control_application(environ,start_response)
    correlation=opaque();started=time.monotonic();status=200;reason='completed'
    try:
        if path.endswith('/public-start/'):
            size=environ.get('CONTENT_LENGTH','')
            if not isinstance(size,str) or not size.isascii() or not size.isdecimal() or len(size)>5 or not 0<int(size)<=4096:
                raise Denied('request_too_large',413)
            # Reuse the exact existing workload, forbidden-header and body parser.
            translated={**environ,'PATH_INFO':admission.ROOT+'session-request/'}
            _,data=legacy.parse(translated)
            with session() as db:
                service.rate(db,'research-public-workload',admission.MAX_WORKLOAD_REQUESTS)
                result=admission.begin(db,data['authorization'],data['request'])
        else:
            if (environ.get('REQUEST_METHOD')!='GET' or environ.get('QUERY_STRING')
                    or environ.get('CONTENT_LENGTH') not in (None,'','0')
                    or any(environ.get(k) for k in ('HTTP_COOKIE','HTTP_AUTHORIZATION','HTTP_ORIGIN',
                        'HTTP_X_LISTENER_KEY','HTTP_X_OWNER_USER','HTTP_X_QUESTLOG_ACTOR_USER','HTTP_X_USER_ID'))):
                raise Denied('invalid_request')
            legacy.verify_workload(environ)
            if path.endswith('/public-openapi/'):
                from .wire import document
                result=document()
            else:
                with session() as db:result=admission.descriptor(db)
    except Denied as exc:
        reason=exc.code if isinstance(exc.code,str) and __import__('re').fullmatch('[a-z0-9_]{1,64}',exc.code) else 'request_denied'
        status=exc.status if exc.status in (400,401,403,404,409,413,415,429,503) else 503
        result={'error':reason,'request_id':correlation}
    except Exception:
        reason='service_unavailable';status=503;result={'error':reason,'request_id':correlation}
    if status>=400:
        logger.warning('research_public_start_result request_id=%s status=%s reason=%s duration_ms=%s',
            correlation,status,reason,int((time.monotonic()-started)*1000))
    raw=json.dumps(result,allow_nan=False,separators=(',',':')).encode()
    headers=[('Content-Type','application/json'),('Content-Length',str(len(raw))),
        ('Cache-Control','private, no-store'),('Pragma','no-cache'),('Referrer-Policy','no-referrer'),
        ('X-Content-Type-Options','nosniff'),('X-Request-ID',correlation)]
    if status in (429,503):headers.append(('Retry-After','30'))
    label={200:'OK',400:'Bad Request',401:'Unauthorized',403:'Forbidden',404:'Not Found',409:'Conflict',
        413:'Payload Too Large',415:'Unsupported Media Type',429:'Too Many Requests',503:'Service Unavailable'}[status]
    start_response(str(status)+' '+label,headers)
    return [raw]
