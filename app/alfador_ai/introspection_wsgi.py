"""Private Unix-only WSGI listener behind an authenticated mTLS terminator.

Never mount this application on the public Django listener or a TCP socket.
The operator must verify proxy header stripping, CA/CRL validation, Unix socket
permissions and workload certificate provisioning before registration is enabled.
"""
from datetime import datetime, timezone
import json
import logging
import os
from time import monotonic
from urllib.parse import unquote

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def initialize_runtime_settings():
    """Load the approved settings/env boundary before opening the DB pool.

    This WSGI application does not pass through get_wsgi_application(), unlike
    the main site. Merely setting DJANGO_SETTINGS_MODULE does not initialize
    LazySettings or load its approved environment configuration.
    """
    try:
        getattr(settings, 'INSTALLED_APPS')
        from app.db import get_database_url
        get_database_url()  # Validate presence only; never log/retain the URL.
    except (ImproperlyConfigured, ValueError):
        raise RuntimeError('AI listener approved runtime configuration is unavailable') from None


initialize_runtime_settings()

from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.alfador_tracker.database import session
from .protocol import WORKLOAD, Denied, opaque
from . import service

log = logging.getLogger(__name__)
DB_ERROR_CATEGORIES = {
    1040: 'connection_limit',
    1205: 'lock_timeout',
    1213: 'deadlock',
    2002: 'connection_failed',
    2003: 'connection_failed',
    2006: 'connection_lost',
    2013: 'connection_lost',
}


def database_error_category(exc: Exception) -> str:
    if isinstance(exc, DBAPIError) and exc.orig.args and type(exc.orig.args[0]) is int:
        return DB_ERROR_CATEGORIES.get(exc.orig.args[0], 'unclassified')
    return 'unclassified'


def verify_workload(environ):
    # These headers are trustworthy ONLY on the dedicated protected Unix socket.
    # A public request with identical headers is denied by views.introspect_public.
    if os.environ.get('QUESTLOG_AI_PRIVATE_MTLS_LISTENER') != '1' or environ.get('HTTP_X_QUESTLOG_MTLS_VERIFY') != 'SUCCESS':
        raise Denied('workload_authentication_required', 403)
    pem = environ.get('HTTP_X_QUESTLOG_MTLS_CERT', '')
    if not pem or len(pem) > 16384:
        raise Denied('workload_authentication_required', 403)
    try:
        cert = x509.load_pem_x509_certificate(unquote(pem).encode('ascii'))
        sans = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        now = datetime.now(timezone.utc)
        if (sans.get_values_for_type(x509.UniformResourceIdentifier) != [WORKLOAD]
                or ExtendedKeyUsageOID.CLIENT_AUTH not in usage
                or not cert.not_valid_before_utc <= now < cert.not_valid_after_utc):
            raise ValueError()
    except (ValueError, UnicodeError, x509.ExtensionNotFound):
        raise Denied('workload_authentication_required', 403) from None


def application(environ, start_response):
    started = monotonic()
    request_id = opaque()
    status = 200
    stage = 'request_validation'
    try:
        if (environ.get('REQUEST_METHOD') != 'POST' or environ.get('PATH_INFO') != '/api/v1/alfador-ai/introspect/'
                or environ.get('QUERY_STRING') or environ.get('HTTP_COOKIE') or environ.get('HTTP_AUTHORIZATION') or environ.get('HTTP_ORIGIN')):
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
            data = json.loads(environ['wsgi.input'].read(int(length)), object_pairs_hook=pairs,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError, UnicodeError, RecursionError):
            raise Denied() from None
        stage = 'database_open'
        with session() as db:
            try:
                stage = 'workload_rate'
                service.rate(db, 'mtls:alfador-core-server-b', 3600)
                stage = 'workload_rate_commit'
                db.commit()
                stage = 'introspection'
                result = service.introspect(db, data)
                # Record every check in bounded short-lived counters, rather
                # than persisting one 180-day audit row per two-second watcher.
                # Security lifecycle events remain individually append-only.
                outcome = 'active:' + result['grant_id'] if result.get('active') else 'inactive'
                stage = 'introspection_metrics'
                count = service.rate(db, 'introspection-metrics:' + outcome, 3600)
                if count == 1:
                    stage = 'introspection_audit'
                    service.audit(db, 'introspect_window', 'allow' if result.get('active') else 'deny',
                        grant=result.get('grant_id'), request_id=request_id)
            except Denied as exc:
                if not exc.persist:
                    stage = 'rejection_rollback'
                    db.rollback()
                stage = 'rejection_audit'
                service.audit(db, 'introspect_rejected', 'deny', request_id=request_id)
                result, status = {'error': exc.code, 'request_id': request_id}, exc.status
            stage = 'introspection_commit'
    except Denied as exc:
        result, status = {'error': exc.code, 'request_id': request_id}, exc.status
    except (SQLAlchemyError, ValueError, KeyError, TypeError) as exc:
        # No exception values, SQL, credentials, bodies or certificates in logs.
        log.error('AI introspection unavailable request_id=%s stage=%s error_type=%s db_error=%s elapsed_ms=%d',
            request_id, stage, type(exc).__name__, database_error_category(exc), int((monotonic() - started) * 1000))
        result, status = {'error': 'service_unavailable', 'request_id': request_id}, 503
    content = json.dumps(result, separators=(',', ':')).encode()
    headers = [('Content-Type', 'application/json'), ('Content-Length', str(len(content))),
               ('X-Request-ID', request_id),
               ('Cache-Control', 'no-store'), ('Pragma', 'no-cache'), ('Referrer-Policy', 'no-referrer'),
               ('X-Content-Type-Options', 'nosniff')]
    if status == 429:
        headers.append(('Retry-After', '60'))
    start_response(str(status) + ' ' + {200: 'OK', 400: 'Bad Request', 403: 'Forbidden',
        413: 'Payload Too Large', 415: 'Unsupported Media Type', 429: 'Too Many Requests', 503: 'Service Unavailable'}.get(status, 'Error'), headers)
    return [content]
