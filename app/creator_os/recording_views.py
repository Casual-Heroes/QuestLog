"""Private admin UI and separately scoped capture API for recording sessions."""
import json
import logging
import time
from functools import wraps
from contextlib import contextmanager

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.utils.http import content_disposition_header
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.db import get_engine
from app.questlog_web.helpers import get_web_user
from app.lfg.lfg_api_auth import APIAuthError, resolve_api_principal
from .recording import (CAPTURE_COMMANDS, COLORS, FPS, SEGMENTS, RecordingError, active_recording,
    create_recording, execute_command, export_recording, list_recordings, manage_recording,
    owned_recording, public_state, recording_summary, enforce_rate_limit, recording_export_filename)

log = logging.getLogger(__name__)


@contextmanager
def get_db_session():
    # Unlike the shared ORM helper, never log SQL parameter values containing
    # private recording notes when a transaction fails.
    with get_engine().begin() as connection:
        yield connection


def recording_user_allowed(user):
    from .core import creator_os_user_allowed
    return bool(user and getattr(user, "is_admin", False)
        and not getattr(user, "is_banned", False) and not getattr(user, "is_disabled", False)
        and creator_os_user_allowed(user))


def _response(payload, status=200):
    response = JsonResponse(payload, status=status)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response['Vary'] = 'Authorization, Cookie'
    if status in (429, 503):
        response['Retry-After'] = '60'
    return response


def _body(request):
    if request.content_type != "application/json" or len(request.body) > 16 * 1024:
        raise RecordingError("Send a JSON object smaller than 16 KiB.")
    try:
        body = json.loads(request.body, object_pairs_hook=_unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeDecodeError):
        raise RecordingError("Send valid JSON.") from None
    if not isinstance(body, dict):
        raise RecordingError("Send a JSON object.")
    return body


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _rate_limit(user_id, write=False, emergency=False):
    # SQL row locks, not process-local/file-cache increments, enforce one budget
    # across Gunicorn workers and browser/capture clients.
    with get_db_session() as db:
        allowed = enforce_rate_limit(db, user_id, write=write, emergency=emergency)
    if not allowed:
        raise RecordingError("Recording rate limit reached. Retry shortly.", 429)


def _deny(request, reason, message, status):
    log.warning('Recording authorization denied', extra={
        'recording_reason': reason, 'recording_http_status': status,
        'recording_owner_id': getattr(request, 'recording_owner_id', None),
        'recording_source': getattr(request, 'recording_source', 'unauthenticated')})
    return _response({'error': message, 'code': reason}, status)


def _guard(*, token=False, write=False):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                if not getattr(settings, 'CREATOR_RECORDING_ENABLED', False):
                    return _deny(request, 'feature_disabled', 'Recording feature is disabled.', 503)
                if token:
                    if not getattr(settings, 'CREATOR_RECORDING_CAPTURE_ENABLED', False):
                        return _deny(request, 'capture_disabled', 'Capture integration is disabled.', 503)
                    if request.headers.get("X-QuestLog-Actor-User"):
                        return _deny(request, 'actor_override', 'Actor override is not available.', 403)
                    principal = resolve_api_principal(request)
                    request.recording_owner_id = getattr(principal.actor, 'id', None)
                    request.recording_source = f"client:{principal.client_key}"[:80]
                    scope = "creator:recording:write" if write else "creator:recording:read"
                    # Exact scope; wildcard grants are not accepted on this boundary.
                    if not principal.is_token:
                        return _deny(request, 'token_required', 'A capture client token is required.', 401)
                    if scope not in principal.scopes:
                        return _deny(request, 'scope_missing', 'Capture token lacks the required scope.', 403)
                    if not principal.scopes <= {'creator:recording:read', 'creator:recording:write'}:
                        return _deny(request, 'scope_breach', 'A dedicated recording token is required.', 403)
                    if principal.client_key not in getattr(settings, 'CREATOR_RECORDING_CAPTURE_CLIENT_KEYS', ()):
                        return _deny(request, 'unapproved_workload', 'Capture workload is not approved.', 403)
                    if write:
                        timestamp = request.headers.get('X-QuestLog-Request-Timestamp', '')
                        if not timestamp.isascii() or not timestamp.isdigit() or len(timestamp) > 12 or abs(int(time.time()) - int(timestamp)) > 30:
                            raise RecordingError('A fresh request timestamp is required.', 403)
                    user = principal.actor
                else:
                    user = get_web_user(request)
                    request.recording_source = "browser"
                if not user:
                    return _deny(request, 'authentication_required', 'Authentication is required.', 401)
                request.recording_owner_id = user.id
                if not recording_user_allowed(user):
                    return _deny(request, 'feature_policy', 'Recording tools are unavailable.', 403)
                request.web_user = user
                emergency = False
                if request.method == 'POST':
                    body = _body(request)
                    emergency = not token and body.get('action') in ('end', 'disarm', 'pause')
                _rate_limit(user.id, write=request.method == 'POST', emergency=emergency)
                return view(request, *args, **kwargs)
            except RecordingError as exc:
                log.warning('Recording request rejected', extra={
                    'recording_http_status': exc.status,
                    'recording_owner_id': getattr(request, 'recording_owner_id', None),
                    'recording_source': getattr(request, 'recording_source', 'unauthenticated'),
                    'recording_external': token})
                return _response({"error": exc.public_message}, exc.status)
            except APIAuthError as exc:
                return _deny(request, exc.code, 'Capture authentication failed.', exc.status)
            except IntegrityError:
                return _response({"error": "Recording changed concurrently. Refresh before retrying."}, 409)
            except SQLAlchemyError:
                log.error("CreatorOS recording storage unavailable")
                return _response({"error": "Recording storage is unavailable. Check its schema installation."}, 503)
            except (ValueError, TypeError, KeyError, RecursionError):
                return _response({'error': 'Invalid recording request.'}, 400)
        return wrapped
    return decorator


@_guard()
@require_GET
def recording_page(request):
    response = render(request, "questlog_web/creator_os_recording.html", {
        "active_page": "creator_os", "web_user": request.web_user,
        "marker_categories": list(COLORS), "segment_categories": SEGMENTS,
        "frame_rates": FPS,
    })
    response["Cache-Control"] = "private, no-store"
    return response


@_guard()
@require_http_methods(["GET", "POST"])
def recording_collection(request):
    with get_db_session() as db:
        if request.method == "POST":
            state = create_recording(db, request.web_user.id, _body(request))
            return _response({"session": state}, 201)
        offset = request.GET.get('offset', '0')
        if not offset.isascii() or not offset.isdigit() or len(offset) > 6:
            raise RecordingError('Invalid history offset.')
        return _response({"sessions": list_recordings(db, request.web_user.id, int(offset)),
                          'offset': int(offset), 'limit': 25,
                          "active": active_recording(db, request.web_user.id)})


@_guard()
@require_GET
def recording_detail(request, session_id):
    with get_db_session() as db:
        summary = recording_summary(db, request.web_user.id, session_id)
        if request.GET.get('summary') == '1':
            return _response({'session': summary})
        row = owned_recording(db, request.web_user.id, session_id)
        state = public_state(json.loads(row["state_json"]), row["revision"], int(time.time() * 1000))
    return _response({"session": state})


def _command(request, session_id, *, external=False):
    payload = _body(request)
    with get_db_session() as db:
        if not external and payload.get('action') == 'metadata' and payload.get('recording_media_id') is not None:
            media_id = payload['recording_media_id']
            if type(media_id) is not int or not 1 <= media_id <= 2**63 - 1:
                raise RecordingError('Choose a valid recording source.')
            owned = db.execute(text("SELECT id FROM creator_media_assets WHERE id=:id AND user_id=:uid "
                                    "AND state!='deleted' AND asset_type IN ('recording','vod')"),
                               {'id': media_id, 'uid': request.web_user.id}).scalar()
            if not owned:
                raise RecordingError('Recording source was not found.', 404)
        state = execute_command(db, request.web_user.id, session_id, payload,
            request.headers.get("Idempotency-Key", ""), source=request.recording_source, external=external)
        # Inbox synchronization is a durable, separate outbox job: an unavailable
        # inbox must never roll back a disarm/end or lose a recording moment.
    if external:
        state = {key: state.get(key) for key in ("id", "revision", "replayed", "status")}
    return _response({"session": state})


@_guard()
@require_GET
def recording_media(request):
    with get_db_session() as db:
        rows = db.execute(text("SELECT id,title FROM creator_media_assets WHERE user_id=:uid "
                               "AND state!='deleted' AND asset_type IN ('recording','vod') "
                               "ORDER BY created_at DESC,id DESC LIMIT 100"), {'uid': request.web_user.id}).mappings()
        return _response({'sources': [dict(row) for row in rows], 'limit': 100})


def _sync_creator_moments(db, user_id, before, after):
    """Make recording moments available to CreatorOS's existing idea inbox."""
    from .core import create_marker, delete_marker
    from .recording_context_store import save_moment_context, session_context
    context = after.get('context')
    revision = after.get('revision', 1)
    if not context and after['entries']:
        saved = db.execute(text('SELECT state_json,revision FROM creator_recording_sessions '
                                'WHERE user_id=:uid AND public_id=:sid'),
                           {'uid': user_id, 'sid': after['id']}).mappings().first()
        if saved:
            context = session_context(json.loads(saved['state_json']))
            revision = saved['revision']
    if context and context.get('id') != after['id']:
        raise RecordingError('Recording context does not match its session.', 409)
    old = {entry['id']: entry for entry in before['entries']}
    new = {entry['id']: entry for entry in after['entries']}
    types = {'boss': 'boss_attempt', 'funny': 'funny', 'clip': 'clip',
             'build_loadout': 'build_explanation'}
    for entry_id in old.keys() | new.keys():
        if old.get(entry_id) == new.get(entry_id):
            continue
        external_id = f"recording:{after['id']}:{entry_id}"
        existing = db.execute(text('SELECT id FROM creator_markers WHERE user_id=:uid AND source=:source AND external_event_id=:external'),
            {'uid': user_id, 'source': 'recording', 'external': external_id}).scalar()
        entry = new.get(entry_id)
        if entry is None:
            if existing:
                linked = db.execute(text("SELECT COUNT(*) FROM creator_project_sources WHERE user_id=:uid AND source_type='marker' AND source_id=:mid"),
                    {'uid': user_id, 'mid': existing}).scalar()
                if linked:
                    # Removing a timeline entry must not delete project sources
                    # or poison the queue. The UI explicitly warns that these
                    # inbox moments are preserved; acknowledge this projection.
                    log.info('Recording project-linked inbox moment preserved', extra={'recording_owner_id': user_id})
                    continue
                delete_marker(db, user_id, existing)
            continue
        note = f"[{entry['category']}] {entry['name']}\n{entry['notes']}"[:1000]
        if existing:
            db.execute(text('UPDATE creator_markers SET note=:note,stream_offset_ms=:offset,updated_at=:now WHERE id=:id AND user_id=:uid'),
                {'note': note, 'offset': entry['timestamp_ms'], 'now': int(time.time()), 'id': existing, 'uid': user_id})
        else:
            create_marker(db, user_id, {'marker_type': types.get(entry['category'], 'note'),
                'note': note, 'stream_offset_ms': entry['timestamp_ms'],
                'occurred_at_ms': entry.get('occurred_at_ms')},
                source='recording', external_event_id=external_id)
            existing = db.execute(text('SELECT id FROM creator_markers WHERE user_id=:uid '
                                       'AND source=:source AND external_event_id=:external'),
                                  {'uid': user_id, 'source': 'recording', 'external': external_id}).scalar()
        if context:
            if not existing:
                raise RecordingError('Recording inbox projection is not available.', 503)
            save_moment_context(db, user_id, existing, context, entry, revision)


@_guard()
@require_POST
def recording_command(request, session_id):
    return _command(request, session_id)


@_guard()
@require_POST
def recording_manage(request, session_id):
    with get_db_session() as db:
        state = manage_recording(db, request.web_user.id, session_id, _body(request))
    return _response({'session': state})


@_guard()
@require_GET
def recording_export(request, session_id, format):
    with get_db_session() as db:
        row = owned_recording(db, request.web_user.id, session_id)
        state = json.loads(row["state_json"])
        body = export_recording(state, format)
        filename = recording_export_filename(state['name'], format)
    types = {"json": "application/json", "csv": "text/csv", "txt": "text/plain", "edl": "text/plain"}
    response = HttpResponse(body, content_type=types[format] + "; charset=utf-8")
    response["Content-Disposition"] = content_disposition_header(True, filename)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@csrf_exempt
@_guard(token=True)
@require_GET
def capture_active(request):
    with get_db_session() as db:
        state = active_recording(db, request.web_user.id)
    # Capture clients need routing metadata, not private notes/history.
    summary = {key: state[key] for key in ("id", "status", "revision", "controls_armed", "meld_sync")} if state else None
    return _response({"schema": "creatoros.recording.v1", "session": summary,
                      "allowed_actions": sorted(CAPTURE_COMMANDS | {'meld_state'}),
                      'write_contract': {'expected_revision': 'required',
                          'Idempotency-Key': 'required', 'X-QuestLog-Request-Timestamp': 'UTC epoch seconds, within 30 seconds',
                          'human_arming_required': True, 'maximum_grant_hours': 24}})


@csrf_exempt
@_guard(token=True, write=True)
@require_POST
def capture_command(request, session_id):
    return _command(request, session_id, external=True)
