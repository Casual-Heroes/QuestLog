"""Versioned, scoped API contracts for canonical QuestLog LFG groups."""

from __future__ import annotations

import base64
import json
import logging
import time

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text

from app.db import get_db_session
from app.questlog_web.helpers import add_web_user_context, create_notification, safe_int
from app.questlog_web.content_moderation import reject_executable_markup
from .lfg_api_auth import (
    APIAuthError,
    api_error,
    remember_idempotent_response,
    replay_idempotent_response,
    resolve_api_principal,
)
from .lfg_delivery import deliver_community_lfg, enqueue_webhook_fallback
from .lfg_service import (
    LFGError,
    create_group,
    get_group,
    join_group,
    leave_group,
    list_groups,
    serialize_group,
    transition_group,
    update_group,
    update_member,
)
from .models import WebLFGMember, WebUser


logger = logging.getLogger(__name__)


def _json_body(request):
    try:
        value = json.loads(request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError):
        raise LFGError("invalid_json", "Request body must be valid JSON", 400)
    if not isinstance(value, dict):
        raise LFGError("invalid_json", "Request body must be a JSON object", 400)
    return value


def _success(data, status=200, meta=None):
    payload = {"data": data}
    if meta is not None:
        payload["meta"] = meta
    return JsonResponse(payload, status=status)


def _domain_error(error):
    return api_error(error.code, error.message, error.status, error.details)


def _cursor_encode(group):
    value = json.dumps([group.created_at, group.id], separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _cursor_decode(value):
    if not value:
        return None
    try:
        padded = value + "=" * (-len(value) % 4)
        created_at, group_id = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        return int(created_at), int(group_id)
    except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        raise LFGError("invalid_cursor", "The pagination cursor is invalid", 400)


def _write_context(request):
    principal = resolve_api_principal(request, "lfg:write")
    if not principal.is_token:
        raise APIAuthError(
            "api_token_required",
            "Versioned LFG writes require a scoped first-party API token",
            401,
        )
    actor = principal.actor
    if not getattr(actor, "email_verified", False):
        raise APIAuthError("verified_account_required", "The QuestLog actor must be verified", 403)
    key, fingerprint, replay = replay_idempotent_response(request, principal)
    return principal, actor, key, fingerprint, replay


def _remember(request, principal, key, fingerprint, response):
    if response.status_code < 500:
        remember_idempotent_response(request, principal, key, fingerprint, response)
    return response


def _queue_embed_refresh(group_id, pin_state=None, action="edit"):
    try:
        from app.fluxer_guild.webhooks import queue_lfg_embed_edit_for_group
        queue_lfg_embed_edit_for_group(
            group_id,
            "web",
            pin_state=pin_state,
            action=action,
        )
    except Exception as error:
        logger.warning("Could not queue canonical LFG embed refresh for %s: %s", group_id, error)


@csrf_exempt
@ratelimit(key="ip", rate="120/m", block=True)
@add_web_user_context
@require_http_methods(["GET", "POST"])
def api_v1_lfg_collection(request):
    """Browse canonical groups or create one through a scoped client."""
    try:
        if request.method == "GET":
            principal = resolve_api_principal(request, "lfg:read", allow_public=True)
            limit = safe_int(request.GET.get("limit"), default=25, min_val=1, max_val=50)
            before = _cursor_decode(request.GET.get("cursor"))
            community_id = safe_int(request.GET.get("community_id"), default=None, min_val=1)
            mine = request.GET.get("mine") == "true"
            with get_db_session() as db:
                rows = list_groups(
                    db,
                    actor=principal.actor,
                    game=request.GET.get("game"),
                    community_id=community_id,
                    mine=mine,
                    limit=limit,
                    before=before,
                )
                has_more = len(rows) > limit
                page = rows[:limit]
                data = [
                    serialize_group(db, group, viewer=principal.actor, include_members=False)
                    for group in page
                ]
                next_cursor = _cursor_encode(page[-1]) if has_more and page else None
            return _success(data, meta={
                "limit": limit,
                "next_cursor": next_cursor,
                "has_more": has_more,
            })

        principal, actor, key, fingerprint, replay = _write_context(request)
        if replay:
            return replay
        payload = _json_body(request)
        rejected = reject_executable_markup(
            request,
            '\n'.join(str(payload.get(field) or '') for field in ('game_name', 'title', 'description')),
            surface='Play Together API group',
            actor=actor,
        )
        if rejected:
            return _remember(request, principal, key, fingerprint, api_error(
                'content_security_rejected',
                json.loads(rejected.content).get('error'),
                422,
            ))
        origin = payload.pop("origin", None) or {}
        if not isinstance(origin, dict):
            raise LFGError("validation_error", "Origin must be a JSON object", 400)
        if origin and not principal.has_scope("lfg:act-as"):
            raise APIAuthError(
                "insufficient_scope",
                "Setting a platform origin requires the lfg:act-as scope",
                403,
            )
        with get_db_session() as db:
            group = create_group(db, actor, payload, origin=origin)
            db.commit()
            response_data = serialize_group(db, group, viewer=actor)
        delivery = deliver_community_lfg(group.id)
        response_data["delivery"] = delivery
        response = _success(response_data, status=201)
        return _remember(request, principal, key, fingerprint, response)
    except APIAuthError as error:
        return api_error(error.code, error.message, error.status)
    except LFGError as error:
        return _domain_error(error)


@csrf_exempt
@ratelimit(key="ip", rate="120/m", block=True)
@add_web_user_context
@require_http_methods(["GET", "PATCH", "DELETE"])
def api_v1_lfg_detail(request, identifier):
    try:
        if request.method == "GET":
            principal = resolve_api_principal(request, "lfg:read", allow_public=True)
            with get_db_session() as db:
                group = get_group(db, identifier)
                public_owner = db.query(WebUser.id).filter(
                    WebUser.id == group.creator_id,
                    WebUser.is_banned.is_(False),
                    WebUser.is_hidden.is_(False),
                ).first()
                if not public_owner:
                    raise LFGError("lfg_not_found", "LFG group not found", 404)
                data = serialize_group(db, group, viewer=principal.actor)
            return _success(data)

        principal, actor, key, fingerprint, replay = _write_context(request)
        if replay:
            return replay

        if request.method == "DELETE":
            with get_db_session() as db:
                group = get_group(db, identifier, lock=True)
                if group.creator_id != actor.id and not getattr(actor, "is_admin", False):
                    raise LFGError(
                        "not_group_creator",
                        "Only the group creator can delete it",
                        403,
                    )
                if group.status == "cancelled":
                    group_id = group.id
                    db.query(WebLFGMember).filter_by(group_id=group_id).delete()
                    db.delete(group)
                    db.commit()
                    response = _success({
                        "id": group_id,
                        "status": "deleted",
                        "deleted": True,
                    })
                    return _remember(
                        request, principal, key, fingerprint, response
                    )

                result = transition_group(db, actor, identifier, "cancelled")
                group = result.group
                group_id = group.id
                data = serialize_group(db, group, viewer=actor)
                data["deleted"] = False
                db.commit()
            _queue_embed_refresh(
                group_id,
                pin_state="unpin",
                action="delete",
            )
            response = _success(data)
            return _remember(request, principal, key, fingerprint, response)

        payload = _json_body(request)
        rejected = reject_executable_markup(
            request,
            '\n'.join(str(payload.get(field) or '') for field in ('title', 'description')),
            surface='Play Together API edit',
            actor=actor,
        )
        if rejected:
            return _remember(request, principal, key, fingerprint, api_error(
                'content_security_rejected',
                json.loads(rejected.content).get('error'),
                422,
            ))
        with get_db_session() as db:
            group = update_group(db, actor, identifier, payload)
            db.commit()
            data = serialize_group(db, group, viewer=actor)
        _queue_embed_refresh(group.id)
        response = _success(data)
        return _remember(request, principal, key, fingerprint, response)
    except APIAuthError as error:
        return api_error(error.code, error.message, error.status)
    except LFGError as error:
        return _domain_error(error)


@csrf_exempt
@ratelimit(key="ip", rate="60/m", block=True)
@add_web_user_context
@require_http_methods(["POST"])
def api_v1_lfg_join(request, identifier):
    try:
        principal, actor, key, fingerprint, replay = _write_context(request)
        if replay:
            return replay
        payload = _json_body(request)
        with get_db_session() as db:
            result = join_group(db, actor, identifier, payload)
            group = result.group
            creator_id = group.creator_id
            group_id = group.id
            title = group.title
            db.commit()
            data = serialize_group(db, group, viewer=actor)
            create_notification(
                db,
                creator_id,
                actor.id,
                "lfg_join",
                target_type="lfg_group",
                target_id=group_id,
                message=f"{actor.display_name or actor.username} joined your LFG group: {title}",
            )
        _queue_embed_refresh(group_id, "unpin" if result.became_full else None)
        if result.became_full:
            try:
                from app.questlog_web.helpers import award_legacy
                award_legacy(
                    creator_id,
                    "lfg_group_filled",
                    source="api_v1",
                    ref_id=f"lfg_fill_{group_id}",
                )
            except Exception as error:
                logger.warning("Could not award filled LFG Legacy for %s: %s", group_id, error)
        response = _success(data)
        return _remember(request, principal, key, fingerprint, response)
    except APIAuthError as error:
        return api_error(error.code, error.message, error.status)
    except LFGError as error:
        return _domain_error(error)


@csrf_exempt
@ratelimit(key="ip", rate="60/m", block=True)
@add_web_user_context
@require_http_methods(["POST"])
def api_v1_lfg_leave(request, identifier):
    try:
        principal, actor, key, fingerprint, replay = _write_context(request)
        if replay:
            return replay
        with get_db_session() as db:
            result = leave_group(db, actor, identifier)
            group = result.group
            db.commit()
            data = serialize_group(db, group, viewer=actor)
        _queue_embed_refresh(group.id, "pin" if result.reopened else None)
        response = _success(data)
        return _remember(request, principal, key, fingerprint, response)
    except APIAuthError as error:
        return api_error(error.code, error.message, error.status)
    except LFGError as error:
        return _domain_error(error)


@csrf_exempt
@ratelimit(key="ip", rate="60/m", block=True)
@add_web_user_context
@require_http_methods(["PATCH"])
def api_v1_lfg_member(request, identifier):
    try:
        principal, actor, key, fingerprint, replay = _write_context(request)
        if replay:
            return replay
        payload = _json_body(request)
        with get_db_session() as db:
            group = update_member(db, actor, identifier, payload)
            db.commit()
            data = serialize_group(db, group, viewer=actor)
        _queue_embed_refresh(group.id)
        response = _success(data)
        return _remember(request, principal, key, fingerprint, response)
    except APIAuthError as error:
        return api_error(error.code, error.message, error.status)
    except LFGError as error:
        return _domain_error(error)


@csrf_exempt
@ratelimit(key="ip", rate="60/m", block=True)
@add_web_user_context
@require_http_methods(["POST"])
def api_v1_lfg_transition(request, identifier):
    try:
        principal, actor, key, fingerprint, replay = _write_context(request)
        if replay:
            return replay
        payload = _json_body(request)
        with get_db_session() as db:
            result = transition_group(db, actor, identifier, payload.get("status"))
            group = result.group
            db.commit()
            data = serialize_group(db, group, viewer=actor)
        _queue_embed_refresh(
            group.id,
            "unpin" if group.status in {"completed", "cancelled"} else None,
        )
        if result.completion_reward_eligible:
            try:
                from app.questlog_web.helpers import award_legacy
                award_legacy(
                    group.creator_id,
                    "lfg_completed",
                    source="api_v1",
                    ref_id=f"lfg_done_{group.id}",
                )
            except Exception as error:
                logger.warning("Could not award LFG completion Legacy for %s: %s", group.id, error)
        data["transition"] = {
            "previous_status": result.previous_status,
            "unchanged": result.unchanged,
            "completion_reward_eligible": result.completion_reward_eligible,
        }
        response = _success(data)
        return _remember(request, principal, key, fingerprint, response)
    except APIAuthError as error:
        return api_error(error.code, error.message, error.status)
    except LFGError as error:
        return _domain_error(error)


@csrf_exempt
@ratelimit(key="ip", rate="120/m", block=True)
@add_web_user_context
@require_http_methods(["POST"])
def api_v1_lfg_delivery_result(request, job_id):
    """Accept an end-to-end delivery acknowledgement from a trusted bot."""
    try:
        principal, _actor, key, fingerprint, replay = _write_context(request)
        if replay:
            return replay
        if not principal.has_scope("lfg:act-as"):
            raise APIAuthError(
                "insufficient_scope",
                "Delivery acknowledgement requires the lfg:act-as scope",
                403,
            )
        payload = _json_body(request)
        result = str(payload.get("status") or "").strip().lower()
        allowed = {
            "delivered",
            "retrying",
            "permission_missing",
            "destination_missing",
            "failed",
        }
        if result not in allowed:
            raise LFGError(
                "validation_error",
                "Delivery status is invalid",
                400,
                {"field": "status"},
            )
        now = int(time.time())
        if result == "delivered":
            stored_status = "delivered"
            next_attempt = now
            code = None
            message = None
            delivered_at = now
        elif result in {"permission_missing", "destination_missing"}:
            stored_status = "dead_letter"
            next_attempt = now
            code = result
            message = str(payload.get("message") or "The bot could not use this destination")[:500]
            delivered_at = None
        else:
            stored_status = "retrying"
            next_attempt = now + 60
            code = "bot_delivery_failed"
            message = str(payload.get("message") or "The bot could not deliver this LFG")[:500]
            delivered_at = None
        with get_db_session() as db:
            row = db.execute(text(
                "SELECT id,group_id,status,last_error_code FROM web_lfg_delivery_jobs "
                "WHERE id=:id AND transport='bot' LIMIT 1"
            ), {"id": job_id}).fetchone()
            if not row:
                raise LFGError("delivery_not_found", "Delivery job not found", 404)
            if row[2] == "delivered" and result != "delivered":
                raise LFGError(
                    "delivery_already_completed",
                    "A delivered job cannot be moved back to a failed state",
                    409,
                )
            if not _delivery_ack_is_acceptable(row[2], row[3], result):
                raise LFGError(
                    "delivery_not_awaiting_acknowledgement",
                    "This delivery job is not waiting for a bot acknowledgement",
                    409,
                )
            fallback_queued = False
            if result in {"permission_missing", "destination_missing"}:
                fallback_queued = enqueue_webhook_fallback(
                    db,
                    job_id,
                    reason=(
                        str(payload.get("message") or "The bot could not use this destination")
                    ),
                )
                if fallback_queued:
                    stored_status = "fallback"
                    code = "bot_fallback"
                    message = "Bot delivery failed; QuestLog queued the saved LFG webhook instead."
            db.execute(text(
                "UPDATE web_lfg_delivery_jobs SET status=:status,next_attempt_at=:next_attempt,"
                "last_attempt_at=:now,delivered_at=:delivered,last_error_code=:code,"
                "last_error_message=:message,locked_at=NULL,locked_by=NULL,updated_at=:now "
                "WHERE id=:id"
            ), {
                "status": stored_status,
                "next_attempt": next_attempt,
                "now": now,
                "delivered": delivered_at,
                "code": code,
                "message": message,
                "id": job_id,
            })
            db.commit()
        response = _success({
            "job_id": job_id,
            "group_id": row[1],
            "status": stored_status,
            "webhook_fallback_queued": fallback_queued,
        })
        return _remember(request, principal, key, fingerprint, response)
    except APIAuthError as error:
        return api_error(error.code, error.message, error.status)
    except LFGError as error:
        return _domain_error(error)


def _delivery_ack_is_acceptable(current_status, last_error_code, result):
    """Allow a real bot result to arrive after the outbox timeout window.

    Warden persists the Discord result before acknowledging QuestLog. A token
    outage can therefore leave a proven Discord delivery receipt while the
    QuestLog timer advances the job to retrying or dead-letter. Accepting that
    late receipt is idempotent and prevents another Discord post.
    """
    if current_status in {"queued", "processing", "retrying"}:
        return True
    if current_status == "delivered":
        return result == "delivered"
    if (
        current_status == "dead_letter"
        and last_error_code == "bot_ack_timeout"
        and result == "delivered"
    ):
        return True
    return False
