"""Dedicated bounded research listener; never mounted on public Django/TCP."""
import json
import logging
import os
import time

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
import django
django.setup()

from app.alfador_tracker.database import session
from app.alfador_tracker.protocol import TrackerError
from questlog_ffxiv_journeys import saved_collection_access
from .introspection_wsgi import verify_workload
from .protocol import Denied, opaque
from . import research_broker as broker, service


def parse(environ):
    path = environ.get('PATH_INFO')
    saved = path == saved_collection_access.PATH
    if (environ.get('REQUEST_METHOD') != 'POST' or (not saved and path not in {
            broker.ROOT+op+'/' for op in ('session-request', 'session-status', 'execute', 'end')})
            or environ.get('QUERY_STRING') or any(environ.get(k) for k in (
                'HTTP_COOKIE', 'HTTP_AUTHORIZATION', 'HTTP_ORIGIN', 'HTTP_X_LISTENER_KEY',
                'HTTP_X_OWNER_USER', 'HTTP_X_QUESTLOG_ACTOR_USER', 'HTTP_X_USER_ID'))):
        raise Denied()
    verify_workload(environ)
    raw_size = environ.get('CONTENT_LENGTH', '')
    ceiling = 4096 if saved else 131072
    if not raw_size.isascii() or not raw_size.isdecimal() or (saved and len(raw_size) > 4) or not 0 < int(raw_size) <= ceiling:
        raise Denied('request_too_large', 413)
    if environ.get('CONTENT_TYPE', '').split(';')[0] != 'application/json':
        raise Denied('unsupported_media_type', 415)
    def pairs(items):
        if len(dict(items)) != len(items):
            raise Denied('duplicate_field')
        return dict(items)
    try:
        raw = environ['wsgi.input'].read(int(raw_size))
        if len(raw) != int(raw_size):
            raise Denied()
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        broker.exact(data, {'authorization', 'request'})
        return ('saved-read' if saved else path.removeprefix(broker.ROOT).strip('/')), data
    except (ValueError, UnicodeError, RecursionError):
        raise Denied() from None


def application(environ, start_response):
    correlation = opaque(); status = 200
    owner = None; receipt = None; data = None; operation = None
    try:
        operation, data = parse(environ)
        # Separate processes/sockets reserve control capacity even when both
        # calculation workers are occupied. Never dispatch execute on control.
        control = environ.get('questlog.research.control_only', False)
        if control == (operation in ('execute', 'saved-read')):
            raise Denied('wrong_research_listener', 403)
        if operation == 'saved-read':
            with session() as db:
                service.rate(db, 'saved-collection-workload', 120)
            with session() as db:
                try:
                    result = saved_collection_access.core_read(db, data['authorization'], data['request'],
                                                               int(time.time()))
                except TrackerError as exc:
                    raise Denied(exc.code, exc.status) from None
        else:
            with session() as db:
                service.rate(db, 'research-control-workload' if control else 'research-workload', 240)
            with session() as db:
                owner, receipt = broker.authorize(db, data['authorization'], int(time.time()))
                # A spent calculation budget must never prevent session end.
                lane = 'research-end-' if operation == 'end' else 'research-'
                service.rate(db, lane+'owner:'+str(owner), 120)
                service.rate(db, lane+'grant:'+receipt['grant_id'], 120)
            if operation == 'execute':
                result = broker.execute(data['authorization'], data['request'])
            else:
                with session() as db:
                    if operation == 'session-request':
                        result = broker.begin(db, data['authorization'], data['request'])
                    else:
                        broker.exact(data['request'], {'session_id'})
                        result = (broker.status if operation == 'session-status' else broker.end)(
                            db, data['authorization'], data['request']['session_id'])
    except Denied as exc:
        result, status = {'error': exc.code, 'request_id': correlation}, exc.status
        try:
            import re
            from sqlalchemy import insert, update
            from . import research_sessions_schema as s
            with session() as db:
                if broker.ready(db):
                    request = data.get('request', {}) if isinstance(data, dict) else {}
                    sid = request.get('session_id') if isinstance(request, dict) else None
                    if not isinstance(sid, str) or not re.fullmatch('[A-Za-z0-9_-]{43}', sid):
                        sid = None
                    db.execute(insert(s.security_events).values(id=opaque(), owner_id=owner,
                        grant_id=receipt['grant_id'] if receipt else None, session_id=None,
                        reason=exc.code if re.fullmatch('[a-z0-9_]{1,64}', exc.code) else 'request_denied',
                        request_id=correlation, created_at=int(time.time())))
                    if owner is not None and receipt and sid and (exc.code == 'unsupported_operation'
                            or exc.code == 'not_found' and request.get('operation') in broker.PRIVATE):
                        db.execute(update(s.sessions).where(s.sessions.c.id == sid, s.sessions.c.owner_id == owner,
                            s.sessions.c.grant_id == receipt['grant_id']).values(status='ended'))
        except Exception:
            # Still fail closed; never log failed audit SQL or the request body.
            logging.getLogger(__name__).error('research_security_audit_unavailable request_id=%s', correlation)
    except Exception:
        # Never include exception values, SQL, credentials, request or private data.
        result, status = {'error': 'service_unavailable', 'request_id': correlation}, 503
    content = json.dumps(result, default=str, allow_nan=False, separators=(',', ':')).encode()
    ceiling = 16384 if operation == 'saved-read' else broker.MAX_RESULT
    if len(content) > ceiling:
        content = json.dumps({'error': 'response_too_large', 'request_id': correlation}).encode(); status = 413
    headers = [('Content-Type', 'application/json'), ('Content-Length', str(len(content))),
        ('Cache-Control', 'private, no-store'), ('Pragma', 'no-cache'), ('Referrer-Policy', 'no-referrer'),
        ('X-Content-Type-Options', 'nosniff'), ('X-Request-ID', correlation)]
    if status in (429, 503):
        headers.append(('Retry-After', '30'))
    start_response(str(status)+' '+{200: 'OK', 400: 'Bad Request', 401: 'Unauthorized', 403: 'Forbidden',
        404: 'Not Found', 409: 'Conflict', 413: 'Payload Too Large', 415: 'Unsupported Media Type',
        429: 'Too Many Requests', 503: 'Service Unavailable'}.get(status, 'Error'), headers)
    return [content]


def control_application(environ, start_response):
    environ['questlog.research.control_only'] = True
    return application(environ, start_response)
