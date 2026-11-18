"""Fixed private Unix listeners behind existing verified mTLS; no public Django mount."""
import json
import logging
import os
import time
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django
django.setup()
from app.alfador_ai.introspection_wsgi import verify_workload
from app.alfador_ai.protocol import Denied,opaque
from app.alfador_ai import service as identity
from app.alfador_tracker.database import session
from . import broker as b,broker_schema as s,broker_wire as wire,release
from .index import decode,WorldError


def descriptor(db):
    installed=s.ready(db);enabled=False;info=None
    if installed:
        row=b.policy(db,enabled=False)
        enabled=bool(row['enabled'])
        info=release.describe(json.loads(row['release_json']))
    props=wire.document()['components']['schemas']['Manifest']['properties']
    result={name:spec['const'] for name,spec in props.items() if 'const' in spec}
    result.update(schema_installed=installed,enabled=enabled,release=info,
        limits={key:spec['const'] for key,spec in props['limits']['properties'].items()},
        operations=['record','search','quest-work-reference','target-reference','next-start'])
    return result


def parse(environ):
    path=environ.get('PATH_INFO','')
    paths={b.ROOT+name+'/':name for name in ('start','status','end','execute','manifest','openapi')}
    if path not in paths:raise Denied('not_found',404)
    if environ.get('QUERY_STRING') or any(environ.get(name) for name in ('HTTP_COOKIE','HTTP_AUTHORIZATION','HTTP_ORIGIN',
        'HTTP_X_LISTENER_KEY','HTTP_X_OWNER_USER','HTTP_X_QUESTLOG_ACTOR_USER','HTTP_X_USER_ID')):raise Denied()
    verify_workload(environ)
    operation=paths[path]
    if operation in ('manifest','openapi'):
        if environ.get('REQUEST_METHOD')!='GET' or environ.get('CONTENT_LENGTH') not in (None,'','0'):raise Denied()
        return operation,None
    if environ.get('REQUEST_METHOD')!='POST':raise Denied()
    size=environ.get('CONTENT_LENGTH','')
    if not isinstance(size,str) or len(size)>5 or not size.isascii() or not size.isdecimal() or not 0<int(size)<=8192:raise Denied('request_too_large',413)
    if environ.get('CONTENT_TYPE','').split(';')[0]!='application/json':raise Denied('unsupported_media_type',415)
    raw=environ['wsgi.input'].read(int(size))
    if len(raw)!=int(size):raise Denied()
    value=decode(raw)
    pending=[(value,0)]
    while pending:
        item,depth=pending.pop()
        if depth>16:raise Denied('request_too_deep',413)
        if isinstance(item,dict):pending.extend((v,depth+1) for v in item.values())
        elif isinstance(item,list):pending.extend((v,depth+1) for v in item)
    b.exact(value,{'authorization','request'})
    wire.validate('Authorization',value['authorization'])
    wire.validate({'start':'Start','status':'SessionRequest','end':'SessionRequest','execute':'Execute'}[operation],value['request'])
    return operation,value


def application(environ,start_response):
    correlation=opaque();status=200;began=time.monotonic()
    try:
        operation,data=parse(environ)
        control=environ.get('questlog.ffxiv-world.control_only',False)
        if (control and operation=='execute') or (not control and operation!='execute'):raise Denied('wrong_reference_listener',403)
        with session() as db:
            lane='ffworld-workload-end' if operation=='end' else 'ffworld-workload-control' if control else 'ffworld-workload-read'
            identity.rate(db,lane,240)
        if operation in ('manifest','openapi'):
            if operation=='openapi':result=wire.document()
            else:
                with session() as db:result=descriptor(db)
        elif operation=='execute':result=b.execute(data['authorization'],data['request'])
        else:
            with session() as db:
                if operation=='start':result=b.start(db,data['authorization'],data['request'])
                else:result=b.status_or_end(db,data['authorization'],data['request'],operation=='end')
    except Denied as error:
        status=error.status if error.status in (400,401,403,404,409,413,415,429,503) else 503
        result={'error':error.code,'request_id':correlation}
    except WorldError:
        status=400;result={'error':'invalid_or_unavailable_reference','request_id':correlation}
    except Exception:
        status=503;result={'error':'world_reference_unavailable','request_id':correlation}
    raw=json.dumps(result,allow_nan=False,separators=(',',':')).encode()
    if len(raw)>b.MAX_RESULT:
        status=413;raw=json.dumps({'error':'response_too_large','request_id':correlation}).encode()
    if status>=400:
        logging.getLogger('questlog.ffxiv_world').warning('reference_request request_id=%s status=%s duration_ms=%s',
            correlation,status,int((time.monotonic()-began)*1000))
    headers=[('Content-Type','application/json'),('Content-Length',str(len(raw))),('Cache-Control','private, no-store'),
        ('Pragma','no-cache'),('Referrer-Policy','no-referrer'),('X-Content-Type-Options','nosniff'),('X-Request-ID',correlation)]
    if status in (429,503):headers.append(('Retry-After','30'))
    label={200:'OK',400:'Bad Request',401:'Unauthorized',403:'Forbidden',404:'Not Found',409:'Conflict',
        413:'Payload Too Large',415:'Unsupported Media Type',429:'Too Many Requests',503:'Service Unavailable'}[status]
    start_response(str(status)+' '+label,headers)
    return [raw]


def control_application(environ,start_response):
    environ={**environ,'questlog.ffxiv-world.control_only':True}
    return application(environ,start_response)
