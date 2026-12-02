"""QuestLog pages and scoped service APIs for Highlight Hunter."""

from __future__ import annotations

import json
import logging

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST, require_safe
from django_ratelimit.decorators import ratelimit

from app.public_errors import PublicInputError, public_validation_message
from app.db import get_db_session
from app.lfg.lfg_api_auth import (
    APIAuthError, api_error, remember_idempotent_response,
    replay_idempotent_response, resolve_api_principal,
)
from app.questlog_web.helpers import (
    add_web_user_context, is_blocked, log_admin_action, web_verified_required,
)
from app.questlog_web.models import WebCreatorProfile, WebUser

from .core import (
    _bounded_int, authorize_cleanup, complete_session, creator_queue, pending_deliveries,
    public_clip, public_feed_status, record_clip, record_delivery, record_retention_audit,
    remove_from_feed, set_pin, service_clip_page, missing_drive_file_count,
    start_session, transition_clip,
)
from .schema import schema_available


logger = logging.getLogger(__name__)


def _payload(request):
    try:
        value = json.loads(request.body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PublicInputError("Send a valid JSON object.") from exc
    if not isinstance(value, dict):
        raise PublicInputError("Send a valid JSON object.")
    return value


def _service_write(request, operation):
    try:
        principal = resolve_api_principal(request, "highlight:write")
        if not principal.is_token:
            return api_error("token_required", "Highlight service writes require a client token", 401)
        key, fingerprint, replay = replay_idempotent_response(request, principal)
        if replay:
            return replay
        payload = _payload(request)
        with get_db_session() as db:
            if not schema_available(db):
                return api_error("schema_unavailable", "Highlight Hunter schema is not installed", 503)
            result = operation(db, principal.actor.id, payload)
        response = JsonResponse({"ok": True, "result": result or {}}, status=201)
        remember_idempotent_response(request, principal, key, fingerprint, response)
        return response
    except APIAuthError as exc:
        return api_error(exc.code, exc.message, exc.status)
    except (TypeError, ValueError, PermissionError) as exc:
        return api_error("invalid_highlight_update", public_validation_message(exc, "Invalid Highlight Hunter request."), 400)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="120/m", method="POST", block=True)
def api_highlight_session_start(request):
    return _service_write(request, start_session)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="120/m", method="POST", block=True)
def api_highlight_session_complete(request, session_id):
    return _service_write(
        request,
        lambda db, user_id, payload: complete_session(
            db, user_id, session_id, payload.get("ended_at_ms")
        ),
    )


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="120/m", method="POST", block=True)
def api_highlight_clip_create(request):
    return _service_write(request, record_clip)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="120/m", method="POST", block=True)
def api_highlight_clip_transition(request, clip_id):
    return _service_write(
        request,
        lambda db, user_id, payload: transition_clip(db, user_id, clip_id, payload),
    )


@csrf_exempt
@require_GET
@ratelimit(key="ip", rate="120/m", method="GET", block=True)
def api_highlight_delivery_queue(request):
    try:
        principal = resolve_api_principal(request, "highlight:write")
        if not principal.is_token:
            return api_error("token_required", "Highlight service reads require a client token", 401)
        with get_db_session() as db:
            if not schema_available(db):
                return api_error("schema_unavailable", "Highlight Hunter schema is not installed", 503)
            deliveries = pending_deliveries(db, principal.actor.id)
        return JsonResponse({"ok": True, "deliveries": deliveries})
    except APIAuthError as exc:
        return api_error(exc.code, exc.message, exc.status)


@csrf_exempt
@require_GET
@ratelimit(key="ip", rate="120/m", method="GET", block=True)
def api_highlight_service_state(request):
    try:
        principal = resolve_api_principal(request, "highlight:write")
        if not principal.is_token:
            return api_error("token_required", "Highlight service reads require a client token", 401)
        with get_db_session() as db:
            if not schema_available(db):
                return api_error("schema_unavailable", "Highlight Hunter schema is not installed", 503)
            after_id = _bounded_int(request.GET.get("after_id", "0"), "Cursor", 0, 2**63 - 1)
            clips, next_after_id = service_clip_page(db, principal.actor.id, after_id)
        return JsonResponse({"ok": True, "clips": clips, "next_after_id": next_after_id})
    except APIAuthError as exc:
        return api_error(exc.code, exc.message, exc.status)
    except ValueError as exc:
        return api_error("invalid_cursor", public_validation_message(exc, "Invalid Highlight Hunter limit or cursor."), 400)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="120/m", method="POST", block=True)
def api_highlight_delivery_update(request, delivery_id):
    return _service_write(
        request,
        lambda db, user_id, payload: record_delivery(
            db, user_id, delivery_id,
            delivered=payload.get("delivered") is True,
            error=payload.get("error"),
        ),
    )


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="60/m", method="POST", block=True)
def api_highlight_retention_audit(request):
    return _service_write(request, record_retention_audit)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="30/m", method="POST", block=True)
def api_highlight_cleanup_authorize(request):
    return _service_write(request, authorize_cleanup)


@web_verified_required
@require_GET
def highlight_review_queue(request):
    missing_count = 0
    with get_db_session() as db:
        if not schema_available(db):
            queue = []
            schema_ready = False
        else:
            queue = creator_queue(db, request.web_user.id)
            missing_count = missing_drive_file_count(db, request.web_user.id)
            schema_ready = True
    return render(request, "questlog_web/highlight_review_queue.html", {
        "web_user": request.web_user,
        "active_page": "creator_studio",
        "highlight_queue": queue,
        "highlight_missing_drive_count": missing_count,
        "highlight_schema_ready": schema_ready,
    })


@web_verified_required
@require_POST
@ratelimit(key="ip", rate="30/m", method="POST", block=True)
def api_highlight_pin(request, clip_id):
    value = str(request.POST.get("pinned") or "").lower() in {"1", "true", "on", "yes"}
    try:
        with get_db_session() as db:
            if not schema_available(db):
                return JsonResponse({"ok": False, "error": "Highlight Hunter is not installed."}, status=503)
            set_pin(db, request.web_user.id, clip_id, value)
        return JsonResponse({"ok": True, "pinned": value})
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": public_validation_message(exc, "Invalid Highlight Hunter request.")}, status=400)


@web_verified_required
@require_POST
@ratelimit(key="ip", rate="30/m", method="POST", block=True)
def api_highlight_remove(request, clip_id):
    try:
        with get_db_session() as db:
            if not schema_available(db):
                return JsonResponse({"ok": False, "error": "Highlight Hunter is not installed."}, status=503)
            remove_from_feed(db, clip_id, user_id=request.web_user.id)
        return JsonResponse({"ok": True, "removed": True})
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": public_validation_message(exc, "Invalid Highlight Hunter request.")}, status=400)


@web_verified_required
@require_POST
@ratelimit(key="ip", rate="60/m", method="POST", block=True)
def api_admin_highlight_remove(request, clip_id):
    if not (request.web_user.is_admin or request.web_user.is_mod):
        raise Http404
    try:
        reason = str(request.POST.get("reason") or "").strip()[:500]
        with get_db_session() as db:
            if not schema_available(db):
                return JsonResponse({"ok": False, "error": "Highlight Hunter is not installed."}, status=503)
            remove_from_feed(db, clip_id)
        try:
            log_admin_action(
                request,
                "remove_highlight_clip",
                target_type="highlight_clip",
                target_id=clip_id,
                details={"public_id": clip_id, "reason": reason or None},
            )
        except Exception:
            logger.exception(
                "Highlight takedown audit failed after removal: clip_id=%s", clip_id,
            )
        return JsonResponse({"ok": True, "removed": True})
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": public_validation_message(exc, "Invalid Highlight Hunter request.")}, status=400)


@add_web_user_context
@require_safe
def highlight_clip_page(request, clip_id):
    with get_db_session() as db:
        if not schema_available(db):
            raise Http404
        clip = public_clip(db, clip_id)
        if not clip:
            raise Http404
        row = (
            db.query(WebCreatorProfile, WebUser)
            .join(WebUser, WebUser.id == WebCreatorProfile.user_id)
            .filter(WebUser.username == clip["creator_username"])
            .first()
        )
        if not row:
            raise Http404
        profile, owner = row
        if (owner.is_banned or owner.is_disabled or owner.is_hidden
                or not owner.allow_discovery or not profile.allow_discovery):
            raise Http404
        if request.web_user and is_blocked(db, request.web_user.id, owner.id):
            raise Http404
    return render(request, "questlog_web/highlight_clip.html", {
        "web_user": request.web_user,
        "active_page": "creators",
        "clip": clip,
        "creator_username": owner.username,
    })


@add_web_user_context
@require_GET
@ratelimit(key="ip", rate="120/m", method="GET", block=True)
def api_public_creator_highlights(request, username):
    try:
        limit = _bounded_int(request.GET.get("limit") or 5, "limit", 1, 5)
    except ValueError as exc:
        return JsonResponse({"error": public_validation_message(exc, "Invalid Highlight Hunter limit or cursor.")}, status=400)
    with get_db_session() as db:
        if not schema_available(db):
            return JsonResponse({
                "clips": [], "active_session": None,
                "processing": 0, "unavailable": 0,
            })
        row = (
            db.query(WebCreatorProfile, WebUser)
            .join(WebUser, WebUser.id == WebCreatorProfile.user_id)
            .filter(WebUser.username == username)
            .first()
        )
        if not row:
            raise Http404
        profile, user = row
        if (user.is_banned or user.is_disabled or user.is_hidden
                or not user.allow_discovery or not profile.allow_discovery):
            raise Http404
        if request.web_user and is_blocked(db, request.web_user.id, user.id):
            raise Http404
        feed = public_feed_status(db, user.id, limit)
    return JsonResponse({
        "clips": feed["clips"], "active_session": feed["session"],
        "processing": feed["processing"], "unavailable": feed["unavailable"],
    })
