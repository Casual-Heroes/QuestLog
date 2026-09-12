"""Private TEST-only CreatorOS pages and browser APIs."""

from functools import wraps

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import csrf_exempt

from app.db import get_db_session
from .creator_os import (
    MARKER_TYPES, PROJECT_FORMATS, create_marker, create_project, create_stream,
    creator_os_user_allowed, load_dashboard, parse_payload, schema_available,
)
from .helpers import web_login_required
from .lfg_api_auth import (
    APIAuthError, api_error, remember_idempotent_response,
    replay_idempotent_response, resolve_api_principal,
)


def creator_os_required(view):
    @web_login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not creator_os_user_allowed(request.web_user):
            raise Http404
        return view(request, *args, **kwargs)
    return wrapped


def _error(exc):
    status = 403 if isinstance(exc, PermissionError) else 400
    return JsonResponse({"ok": False, "error": str(exc)}, status=status)


def _dashboard(user_id):
    with get_db_session() as db:
        if not schema_available(db):
            return None
        return load_dashboard(db, user_id)


@creator_os_required
@require_GET
def creator_os_dashboard(request):
    data = _dashboard(request.web_user.id)
    if data is None:
        return render(request, "questlog_web/creator_os_unavailable.html", {
            "web_user": request.web_user, "active_page": "creator_os"
        }, status=503)
    return render(request, "questlog_web/creator_os_dashboard.html", {
        "web_user": request.web_user, "active_page": "creator_os", "creator_os": data,
        "marker_types": sorted(MARKER_TYPES), "project_formats": sorted(PROJECT_FORMATS),
    })


@creator_os_required
@require_GET
def api_creator_os_dashboard(request):
    data = _dashboard(request.web_user.id)
    if data is None:
        return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
    return JsonResponse({"ok": True, **data})


def _create(request, operation):
    try:
        payload = parse_payload(request)
        with get_db_session() as db:
            if not schema_available(db):
                return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
            public_id = operation(db, request.web_user.id, payload)
        return JsonResponse({"ok": True, "id": public_id}, status=201)
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)


@creator_os_required
@require_POST
def api_creator_os_stream_create(request):
    return _create(request, create_stream)


@creator_os_required
@require_POST
def api_creator_os_marker_create(request):
    return _create(request, create_marker)


@creator_os_required
@require_POST
def api_creator_os_project_create(request):
    return _create(request, create_project)


@creator_os_required
@require_POST
def api_creator_os_inbox_convert(request, marker_id):
    return _create(request, lambda db, uid, payload: create_project(db, uid, payload, marker_id=marker_id))


@csrf_exempt
@require_POST
def api_v1_creator_os_marker_create(request):
    """Token-only marker capture for the Companion/Stream Deck bridge.

    Browser writes use the CSRF-protected endpoint above. External capture must
    use a scoped client token and an idempotency key so a retry cannot create a
    duplicate moment.
    """
    try:
        principal = resolve_api_principal(request)
        if not principal.is_token:
            return api_error("token_required", "External marker capture requires a client token", 401)
        if not principal.has_scope("creator:marker:write"):
            return api_error("insufficient_scope", "This operation requires the creator:marker:write scope", 403)
        if not creator_os_user_allowed(principal.actor):
            return api_error("creator_os_unavailable", "CreatorOS is not available for this account", 404)
        key, fingerprint, replay = replay_idempotent_response(request, principal)
        if replay:
            return replay
        payload = parse_payload(request)
        external_id = payload.get("external_event_id") or key
        with get_db_session() as db:
            if not schema_available(db):
                return api_error("schema_unavailable", "CreatorOS schema is not installed", 503)
            public_id = create_marker(
                db, principal.actor.id, payload,
                source=principal.client_key or "external", external_event_id=external_id,
            )
        response = JsonResponse({"ok": True, "id": public_id}, status=201)
        remember_idempotent_response(request, principal, key, fingerprint, response)
        return response
    except APIAuthError as exc:
        return api_error(exc.code, exc.message, exc.status)
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)
