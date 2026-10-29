"""Authentication and method enforcement for the Corvus gateway."""

from __future__ import annotations

from functools import wraps
import logging

from django.http import JsonResponse

from app.lfg.lfg_api_auth import APIAuthError, resolve_api_principal


CORVUS_READ_SCOPE = "corvus:read:self"
logger = logging.getLogger(__name__)


def corvus_read_required(view):
    """Require an owner-bound Corvus token and reject ambient write authority."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method not in {"GET", "HEAD"}:
            response = JsonResponse(
                {"error": {"code": "read_only", "message": "Corvus is read-only."}},
                status=405,
            )
            response["Allow"] = "GET, HEAD"
            return response
        if request.headers.get("X-QuestLog-Actor-User"):
            return JsonResponse(
                {
                    "error": {
                        "code": "actor_override_forbidden",
                        "message": "Corvus tokens cannot select another QuestLog actor.",
                    }
                },
                status=403,
            )
        try:
            principal = resolve_api_principal(
                request,
                required_scope=CORVUS_READ_SCOPE,
            )
        except APIAuthError as error:
            return JsonResponse(
                {"error": {"code": error.code, "message": error.message}},
                status=error.status,
            )
        if not principal.is_token or not principal.actor:
            return JsonResponse(
                {
                    "error": {
                        "code": "service_token_required",
                        "message": "A Corvus service token is required.",
                    }
                },
                status=401,
            )
        if principal.scopes != frozenset({CORVUS_READ_SCOPE}):
            return JsonResponse(
                {
                    "error": {
                        "code": "corvus_scope_mismatch",
                        "message": "Corvus tokens must carry only the owner read scope.",
                    }
                },
                status=403,
            )
        request.corvus_principal = principal
        response = view(request, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        response["X-Content-Type-Options"] = "nosniff"
        logger.info(
            "Corvus read request",
            extra={
                "corvus_client_key": principal.client_key,
                "corvus_owner_user_id": principal.actor.id,
                "corvus_request_method": request.method,
                "corvus_request_path": request.path,
                "corvus_response_status": response.status_code,
            },
        )
        return response

    return wrapped
