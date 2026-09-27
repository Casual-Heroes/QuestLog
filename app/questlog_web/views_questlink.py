"""QuestLink v1 authentication, ticket delivery, and receipt endpoints."""

from __future__ import annotations

import hashlib
import json
import time

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text

from app.db import get_db_session
from .questlink_economy import (
    QuestLinkEconomyError,
    expire_and_refund_tickets,
    settle_ticket_receipt,
    ticket_settlement_status,
)
from .questlink_protocol import (
    MORTAL_SHELL_2_ADAPTER_ID,
    MORTAL_SHELL_2_GAME_ID,
    MORTAL_SHELL_2_PILOT_RUNTIME_TARGET,
    QuestLinkValidationError,
    validate_device_id,
    verify_execution_receipt,
)
from .questlink_service import (
    QUESTLINK_CLIENT,
    QUESTLINK_CLIENT_VERSION,
    QuestLinkServiceError,
    authenticate_device_request,
    canonical_json,
    exchange_auth_grant,
)
from .helpers import api_login_required


MAX_JSON_BODY_BYTES = 32 * 1024


def _headers(response):
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    response["Referrer-Policy"] = "no-referrer"
    return response


def _success(data=None, *, status=200):
    return _headers(JsonResponse({"ok": True, **(data or {})}, status=status))


def _ticket_delivery(ticket):
    """Return the strict poll envelope consumed by QuestLink v5."""
    return _headers(JsonResponse({"ticket": ticket}))


def _error(code, message, status=400):
    return _headers(JsonResponse({
        "ok": False,
        "error": str(code),
        "message": str(message),
    }, status=status))


def _json_body(request):
    if request.content_type != "application/json":
        raise QuestLinkServiceError(
            "unsupported_media_type", "Content-Type must be application/json.", 415
        )
    if len(request.body or b"") > MAX_JSON_BODY_BYTES:
        raise QuestLinkServiceError(
            "payload_too_large", "The request body exceeds 32 KiB.", 413
        )
    try:
        value = json.loads((request.body or b"{}").decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        raise QuestLinkServiceError(
            "invalid_json", "The request body must be valid JSON."
        ) from exc
    if not isinstance(value, dict):
        raise QuestLinkServiceError(
            "invalid_json", "The request body must be a JSON object."
        )
    return value


@csrf_exempt
@ratelimit(key="ip", rate="10/m", block=False)
@require_http_methods(["POST"])
def api_questlink_auth_exchange(request):
    """Consume one PKCE-bound grant and rotate one device credential."""
    if getattr(request, "limited", False):
        return _error("rate_limited", "Try again later.", 429)
    try:
        payload = _json_body(request)
        required = {
            "code", "code_verifier", "state", "device_id", "device_name",
            "client", "client_version",
        }
        if set(payload) != required:
            raise QuestLinkServiceError(
                "invalid_request_fields", "The authentication fields are invalid."
            )
        with get_db_session() as db:
            result = exchange_auth_grant(db, **payload)
        return _headers(JsonResponse(result))
    except QuestLinkServiceError as exc:
        return _error(exc.code, exc.message, exc.status)
    except QuestLinkValidationError as exc:
        return _error(exc.code, exc.message, 400)


def _validated_runtime(payload):
    required = {
        "protocol_version", "client_version", "game_id", "game_build",
        "adapter_id", "adapter_version", "runtime_mode",
    }
    if set(payload) != required:
        raise QuestLinkServiceError(
            "invalid_runtime_fields", "The runtime fields are invalid."
        )
    if payload["protocol_version"] != 1:
        raise QuestLinkServiceError(
            "unsupported_protocol", "The QuestLink protocol is unsupported.", 409
        )
    if payload["client_version"] != QUESTLINK_CLIENT_VERSION:
        raise QuestLinkServiceError(
            "unsupported_client_version", "This QuestLink version is unsupported.", 409
        )
    expected = {
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
    }
    if any(payload.get(key) != value for key, value in expected.items()):
        raise QuestLinkServiceError(
            "runtime_binding_mismatch", "The QuestLink runtime binding failed.", 409
        )
    if payload["runtime_mode"] not in {"simulator", "live"}:
        raise QuestLinkServiceError(
            "invalid_runtime_mode", "The QuestLink runtime mode is invalid."
        )
    if payload["runtime_mode"] == "live":
        raise QuestLinkServiceError(
            "live_adapter_unavailable",
            "No Mortal Shell II live-game loader is approved.",
            409,
        )
    adapter_version = str(payload.get("adapter_version") or "")
    if not adapter_version or len(adapter_version) > 80:
        raise QuestLinkServiceError(
            "invalid_adapter_version", "The adapter version is invalid."
        )
    return payload


def _validated_revoke_payload(payload, *, authenticated_device_id):
    required = {"protocol_version", "client_version", "device_id"}
    if set(payload) != required:
        raise QuestLinkServiceError(
            "invalid_request_fields", "The revoke request fields are invalid."
        )
    if payload["protocol_version"] != 1:
        raise QuestLinkServiceError(
            "unsupported_protocol", "The QuestLink protocol is unsupported.", 409
        )
    if payload["client_version"] != QUESTLINK_CLIENT_VERSION:
        raise QuestLinkServiceError(
            "unsupported_client_version", "This QuestLink version is unsupported.", 409
        )
    try:
        supplied_device_id = validate_device_id(payload["device_id"])
    except QuestLinkValidationError as exc:
        raise QuestLinkServiceError(exc.code, exc.message, 409) from exc
    if supplied_device_id != authenticated_device_id:
        raise QuestLinkServiceError(
            "device_binding_mismatch",
            "The revoke request is bound to a different device.",
            409,
        )
    return payload


@csrf_exempt
@ratelimit(key="ip", rate="90/m", block=False)
@require_http_methods(["POST"])
def api_questlink_ticket_next(request):
    """Deliver at most one unexpired, signed ticket to its bound device."""
    if getattr(request, "limited", False):
        return _error("rate_limited", "Try again later.", 429)
    try:
        payload = _json_body(request)
        now = int(time.time())
        with get_db_session() as db:
            device = authenticate_device_request(db, request, now=now)
            _validated_runtime(payload)
            expire_and_refund_tickets(
                db, device_record_id=device["id"], now=now
            )
            ticket = db.execute(text(
                "SELECT id, ticket_json FROM web_questlink_tickets "
                "WHERE device_record_id=:device_id "
                "AND status IN ('queued','delivered') "
                "AND expires_at>=:now ORDER BY queued_at, id LIMIT 1 FOR UPDATE"
            ), {"device_id": device["id"], "now": now}).mappings().first()
            if not ticket:
                response = HttpResponse(status=204)
                return _headers(response)
            db.execute(text(
                "UPDATE web_questlink_tickets SET status='delivered', "
                "delivered_at=:now WHERE id=:ticket_id AND status='queued'"
            ), {"now": now, "ticket_id": ticket["id"]})
            document = json.loads(ticket["ticket_json"])
        return _ticket_delivery(document)
    except (QuestLinkServiceError, QuestLinkEconomyError) as exc:
        return _error(exc.code, exc.message, exc.status)
    except (QuestLinkValidationError, ValueError, TypeError) as exc:
        code = getattr(exc, "code", "invalid_ticket")
        message = getattr(exc, "message", "The queued ticket is invalid.")
        return _error(code, message, 400)


def _validate_receipt(receipt, ticket, device):
    required = {
        "schema_version", "ticket_id", "idempotency_key", "capability_id",
        "outcome", "code", "executed_at", "safe_state_evidence", "result",
        "signature",
    }
    if not isinstance(receipt, dict) or set(receipt) != required:
        raise QuestLinkServiceError(
            "invalid_receipt", "The execution receipt fields are invalid."
        )
    if receipt["outcome"] not in {"applied", "rejected", "indeterminate"}:
        raise QuestLinkServiceError(
            "invalid_receipt", "The receipt outcome is invalid."
        )
    result_code = str(receipt.get("code") or "")
    if (
        not result_code
        or len(result_code) > 60
        or not all(char.isalnum() or char in "_.-" for char in result_code)
    ):
        raise QuestLinkServiceError(
            "invalid_receipt", "The receipt result code is invalid."
        )
    if not isinstance(receipt["executed_at"], int) or isinstance(
        receipt["executed_at"], bool
    ):
        raise QuestLinkServiceError(
            "invalid_receipt", "The receipt timestamp is invalid."
        )
    expected = {
        "ticket_id": ticket["ticket_id"],
        "idempotency_key": ticket["idempotency_key"],
        "capability_id": ticket["capability_id"],
    }
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise QuestLinkServiceError(
            "receipt_binding_mismatch", "The receipt binding failed.", 409
        )
    evidence = receipt.get("safe_state_evidence")
    if not isinstance(evidence, dict):
        raise QuestLinkServiceError(
            "invalid_receipt", "Safe-state evidence is required."
        )
    bindings = {
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
    }
    if any(evidence.get(key) != value for key, value in bindings.items()):
        raise QuestLinkServiceError(
            "receipt_binding_mismatch", "The receipt runtime binding failed.", 409
        )
    if receipt["outcome"] == "applied" and (
        evidence.get("single_player") is not True
        or evidence.get("offline") is not True
        or evidence.get("emergency_stopped") is not False
    ):
        raise QuestLinkServiceError(
            "unsafe_applied_receipt",
            "An applied receipt must prove the safe single-player state.",
            409,
        )
    if not isinstance(receipt.get("result"), dict):
        raise QuestLinkServiceError(
            "invalid_receipt", "The receipt result must be an object."
        )


@csrf_exempt
@ratelimit(key="ip", rate="120/m", block=False)
@require_http_methods(["POST"])
def api_questlink_receipts(request):
    """Accept one signed, device-bound receipt idempotently."""
    if getattr(request, "limited", False):
        return _error("rate_limited", "Try again later.", 429)
    try:
        payload = _json_body(request)
        if set(payload) != {"receipt"}:
            raise QuestLinkServiceError(
                "invalid_request_fields", "The receipt request fields are invalid."
            )
        receipt = payload["receipt"]
        now = int(time.time())
        with get_db_session() as db:
            device = authenticate_device_request(db, request, now=now)
            try:
                verify_execution_receipt(receipt, device["signing_secret"])
            except QuestLinkValidationError as exc:
                raise QuestLinkServiceError(exc.code, exc.message, 401) from exc
            ticket_row = db.execute(text(
                "SELECT id, ticket_id, idempotency_key, capability_id, status, "
                "user_id, hero_points_reserved, settlement_status, ticket_json, "
                "delivered_at, expires_at "
                "FROM web_questlink_tickets WHERE ticket_id=:ticket_id "
                "AND device_record_id=:device_id LIMIT 1 FOR UPDATE"
            ), {
                "ticket_id": str(receipt.get("ticket_id") or "")[:100],
                "device_id": device["id"],
            }).mappings().first()
            if not ticket_row:
                raise QuestLinkServiceError(
                    "ticket_not_found", "The receipt ticket was not found.", 404
                )
            ticket = dict(ticket_row)
            try:
                ticket_document = json.loads(ticket["ticket_json"])
            except (TypeError, ValueError) as exc:
                raise QuestLinkServiceError(
                    "invalid_ticket", "The stored ticket is invalid.", 500
                ) from exc
            ticket["viewer_display_name"] = str(
                ticket_document.get("viewer_display_name") or "Viewer"
            )[:80]
            _validate_receipt(receipt, ticket, device)
            if (
                not ticket["delivered_at"]
                or receipt["executed_at"] < int(ticket["delivered_at"]) - 30
                or receipt["executed_at"] > int(ticket["expires_at"]) + 30
            ):
                raise QuestLinkServiceError(
                    "receipt_time_invalid",
                    "The receipt execution time is outside the ticket window.",
                    409,
                )
            receipt_json = canonical_json(receipt)
            receipt_hash = hashlib.sha256(receipt_json.encode("utf-8")).hexdigest()
            prior = db.execute(text(
                "SELECT receipt_hash FROM web_questlink_receipts "
                "WHERE ticket_id=:ticket_id LIMIT 1 FOR UPDATE"
            ), {"ticket_id": ticket["ticket_id"]}).fetchone()
            if prior:
                if prior[0] != receipt_hash:
                    raise QuestLinkServiceError(
                        "receipt_collision",
                        "A different receipt already exists for this ticket.",
                        409,
                    )
                return _success({
                    "duplicate": True,
                    "settlement": ticket_settlement_status(
                        db, ticket["id"], ticket["settlement_status"]
                    ),
                })
            db.execute(text(
                "INSERT INTO web_questlink_receipts "
                "(ticket_record_id, ticket_id, device_record_id, "
                "idempotency_key, capability_id, outcome, result_code, "
                "receipt_hash, receipt_json, received_at) VALUES "
                "(:ticket_record_id, :ticket_id, :device_id, :idempotency_key, "
                ":capability_id, :outcome, :result_code, :receipt_hash, "
                ":receipt_json, :received_at)"
            ), {
                "ticket_record_id": ticket["id"],
                "ticket_id": ticket["ticket_id"],
                "device_id": device["id"],
                "idempotency_key": ticket["idempotency_key"],
                "capability_id": ticket["capability_id"],
                "outcome": receipt["outcome"],
                "result_code": str(receipt["code"] or "")[:60],
                "receipt_hash": receipt_hash,
                "receipt_json": receipt_json,
                "received_at": now,
            })
            db.execute(text(
                "UPDATE web_questlink_tickets SET status=:status, "
                "completed_at=:now WHERE id=:ticket_id"
            ), {
                "status": receipt["outcome"],
                "now": now,
                "ticket_id": ticket["id"],
            })
            settlement = settle_ticket_receipt(
                db, ticket=ticket, receipt=receipt, now=now
            )
        return _success({
            "duplicate": False,
            "settlement": settlement["status"],
            "hero_points_refunded": settlement["hero_points_refunded"],
        })
    except (QuestLinkServiceError, QuestLinkEconomyError) as exc:
        return _error(exc.code, exc.message, exc.status)


@csrf_exempt
@ratelimit(key="ip", rate="10/m", block=False)
@require_http_methods(["POST"])
def api_questlink_device_revoke(request):
    """Revoke the calling device before the desktop deletes local DPAPI data."""
    if getattr(request, "limited", False):
        return _error("rate_limited", "Try again later.", 429)
    try:
        payload = _json_body(request)
        now = int(time.time())
        with get_db_session() as db:
            device = authenticate_device_request(db, request, now=now)
            _validated_revoke_payload(
                payload, authenticated_device_id=device["device_id"]
            )
            db.execute(text(
                "UPDATE web_questlink_devices SET revoked_at=:now "
                "WHERE id=:device_id AND revoked_at IS NULL"
            ), {"now": now, "device_id": device["id"]})
        return _success({"revoked": True})
    except QuestLinkServiceError as exc:
        return _error(exc.code, exc.message, exc.status)


@api_login_required
@require_http_methods(["GET"])
def api_questlink_devices(request):
    """List non-secret QuestLink device metadata for the signed-in account."""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT device_id, device_name, client, client_version, created_at, "
            "rotated_at, last_seen_at, revoked_at FROM web_questlink_devices "
            "WHERE user_id=:uid ORDER BY created_at DESC"
        ), {"uid": request.web_user.id}).mappings().all()
    return _success({"devices": [dict(row) for row in rows]})


@api_login_required
@require_http_methods(["POST"])
def api_questlink_account_device_revoke(request, device_id):
    """Revoke one account-owned device from the QuestLog security UI."""
    try:
        from .questlink_protocol import validate_device_id

        normalized_device_id = validate_device_id(device_id)
    except QuestLinkValidationError as exc:
        return _error(exc.code, exc.message, 400)
    now = int(time.time())
    with get_db_session() as db:
        result = db.execute(text(
            "UPDATE web_questlink_devices SET revoked_at=:now "
            "WHERE user_id=:uid AND device_id=:device_id AND revoked_at IS NULL"
        ), {
            "now": now,
            "uid": request.web_user.id,
            "device_id": normalized_device_id,
        })
    if result.rowcount != 1:
        return _error("device_not_found", "An active device was not found.", 404)
    return _success({"device_id": normalized_device_id, "revoked": True})


@api_login_required
@require_http_methods(["POST"])
def api_questlink_account_devices_revoke_all(request):
    """Revoke every active QuestLink credential owned by the account."""
    now = int(time.time())
    with get_db_session() as db:
        result = db.execute(text(
            "UPDATE web_questlink_devices SET revoked_at=:now "
            "WHERE user_id=:uid AND revoked_at IS NULL"
        ), {"now": now, "uid": request.web_user.id})
    return _success({"revoked": int(result.rowcount or 0)})
