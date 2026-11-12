"""Separate private mTLS activity listener; never mount on public Django/TCP."""
import json
import logging
import os

from app.alfador_tracker.database import session
from . import activity, service
from .introspection_wsgi import verify_workload
from .protocol import Denied, opaque

log = logging.getLogger(__name__)


def parse(environ):
    if (environ.get('REQUEST_METHOD') != 'POST' or environ.get('PATH_INFO') != activity.ROUTE
            or environ.get('QUERY_STRING') or any(environ.get(key) for key in (
                'HTTP_COOKIE', 'HTTP_AUTHORIZATION', 'HTTP_ORIGIN', 'HTTP_X_LISTENER_KEY',
                'HTTP_X_OWNER_USER', 'HTTP_X_QUESTLOG_ACTOR_USER', 'HTTP_X_USER_ID'))):
        raise Denied()
    verify_workload(environ)
    length = environ.get('CONTENT_LENGTH', '')
    if not length.isascii() or not length.isdecimal() or not 0 < int(length) <= 4096:
        raise Denied('request_too_large', 413)
    if environ.get('CONTENT_TYPE', '').split(';')[0] != 'application/json':
        raise Denied('unsupported_media_type', 415)
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise Denied()
            result[key] = value
        return result
    try:
        raw = environ['wsgi.input'].read(int(length))
        if len(raw) != int(length):
            raise Denied()
        return json.loads(raw, object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise Denied() from None


def application(environ, start_response):
    request_id = opaque()
    admitted = False
    try:
        data = parse(environ)
        with session() as db:
            service.rate(db, 'mtls-activity:alfador-core-server-b', 360)
        admitted = True
        # introspection_wsgi initialized the approved settings/env boundary.
        # Do not import page/account helpers into this standalone worker.
        result, status = activity.read(data, os.environ.get('STEAM_API_KEY', ''), request_id)
    except Denied as exc:
        result, status = {'error': exc.code, 'request_id': request_id}, exc.status
        if admitted:
            try:
                with session() as db:
                    count = service.rate(db, 'activity-rejection:' + exc.code, 3600)
                    if count == 1:
                        service.audit(db, 'activity_rejected', 'deny', request_id=request_id)
            except Exception:
                log.error('AI activity audit unavailable request_id=%s', request_id)
    except Exception as exc:
        # No request, SQL, exception value, certificate or credentials in logs.
        log.error('AI activity unavailable request_id=%s error_type=%s', request_id, type(exc).__name__)
        result, status = {'error': 'service_unavailable', 'request_id': request_id}, 503
    content = json.dumps(result, separators=(',', ':')).encode()
    if len(content) > 16384:
        result, status = {'error': 'service_unavailable', 'request_id': request_id}, 503
        content = json.dumps(result).encode()
    headers = [('Content-Type', 'application/json'), ('Content-Length', str(len(content))),
        ('X-Request-ID', request_id), ('Cache-Control', 'private, no-store'),
        ('Pragma', 'no-cache'), ('Referrer-Policy', 'no-referrer'), ('X-Content-Type-Options', 'nosniff')]
    if status in (429, 503):
        headers.append(('Retry-After', str(result.get('next_poll_after_seconds', 60))))
    start_response(str(status) + ' ' + {200: 'OK', 400: 'Bad Request', 401: 'Unauthorized',
        403: 'Forbidden', 413: 'Payload Too Large', 415: 'Unsupported Media Type',
        429: 'Too Many Requests', 503: 'Service Unavailable'}.get(status, 'Error'), headers)
    return [content]
