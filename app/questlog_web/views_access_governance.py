"""Default-off self-service access request endpoints."""

from __future__ import annotations

import json

from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

from app.db import get_engine
from app.warden import (
    REQUESTABLE_ENTITLEMENTS,
    WardenContractError,
    access_requests_available,
    create_access_request,
    list_access_requests,
    load_master_key,
    persist_access_request,
)

from .helpers import web_verified_required


def _request_rate_limited(user_id: int) -> bool:
    key = f"warden:access-request:{int(user_id)}"
    return not cache.add(key, 1, timeout=60)


@web_verified_required
@require_http_methods(["GET", "POST"])
def api_access_requests(request):
    if not access_requests_available():
        return JsonResponse({
            "ok": False,
            "code": "access_requests_unavailable",
            "error": "Access requests are not available yet.",
        }, status=503)

    actor_id = f"human:{int(request.web_user.id)}"
    if request.method == "GET":
        try:
            with get_engine().connect() as connection:
                rows = list_access_requests(connection, subject_id=actor_id)
        except Exception:
            return JsonResponse({
                "ok": False,
                "code": "access_governance_storage_unavailable",
                "error": "Access request storage is not ready.",
            }, status=503)
        return JsonResponse({
            "ok": True,
            "requests": [dict(row) for row in rows],
            "requestable_entitlements": sorted(REQUESTABLE_ENTITLEMENTS),
        })

    if _request_rate_limited(request.web_user.id):
        return JsonResponse({"ok": False, "error": "Please wait before trying again."}, status=429)
    try:
        body = json.loads(request.body or b"{}")
        if not isinstance(body, dict):
            raise WardenContractError("request body must be a JSON object")
        access_request, normalized_reason = create_access_request(
            requester_id=actor_id,
            subject_id=actor_id,
            entitlement=body.get("entitlement"),
            reason=body.get("reason"),
        )
        with get_engine().begin() as connection:
            persist_access_request(
                connection, access_request, normalized_reason, master_key=load_master_key(),
            )
    except json.JSONDecodeError:
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    except WardenContractError as error:
        return JsonResponse({"ok": False, "error": error.public_message}, status=400)
    except Exception:
        return JsonResponse({
            "ok": False,
            "code": "access_governance_storage_unavailable",
            "error": "Access request storage is not ready.",
        }, status=503)
    from .observability import capture_request_event
    capture_request_event(
        request,
        event_type="identity.entitlement.requested",
        outcome="queued",
        actor_type="human",
        actor_id=actor_id,
        subject_type="user-entitlement",
        subject_id=actor_id,
        reason_code="self-service-request",
        attributes={
            "entitlement": access_request.entitlement,
            "request_reason_digest": access_request.reason_digest,
        },
    )
    return JsonResponse({
        "ok": True,
        "request": {
            "request_id": access_request.request_id,
            "entitlement": access_request.entitlement,
            "state": "requested",
            "created_at": access_request.created_at,
            "expires_at": access_request.expires_at,
        },
        "message": "Your request is queued for human review. No access has been granted.",
    }, status=201)
