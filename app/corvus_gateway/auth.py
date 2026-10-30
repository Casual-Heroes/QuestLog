"""Authentication and method enforcement for the Corvus gateway."""

from __future__ import annotations

from functools import wraps
import logging
import time

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from app.lfg.lfg_api_auth import APIAuthError, resolve_api_principal


CORVUS_READ_SCOPE = "corvus:read:self"
CORVUS_CALCULATE_SCOPE = "corvus:calculate:self"
CORVUS_ALLOWED_SCOPES = frozenset({
    CORVUS_READ_SCOPE,
    CORVUS_CALCULATE_SCOPE,
})
logger = logging.getLogger(__name__)


def _corvus_required(*, required_scope, methods):
    """Require one owner-bound Corvus capability with no unrelated authority."""

    allowed_methods = frozenset(methods)

    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if request.method not in allowed_methods:
                allow = ", ".join(sorted(allowed_methods))
                response = JsonResponse(
                    {
                        "error": {
                            "code": "method_not_allowed",
                            "message": "This Corvus capability does not allow that method.",
                        }
                    },
                    status=405,
                )
                response["Allow"] = allow
                return response
            if request.headers.get("X-QuestLog-Actor-User"):
                logger.warning(
                    "Corvus actor override rejected",
                    extra={
                        "corvus_required_scope": required_scope,
                        "corvus_request_method": request.method,
                        "corvus_request_path": request.path,
                    },
                )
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
                    required_scope=required_scope,
                )
            except APIAuthError as error:
                logger.warning(
                    "Corvus capability authorization rejected",
                    extra={
                        "corvus_required_scope": required_scope,
                        "corvus_request_method": request.method,
                        "corvus_request_path": request.path,
                        "corvus_authorization_code": error.code,
                    },
                )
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
            if (
                required_scope not in principal.scopes
                or not principal.scopes <= CORVUS_ALLOWED_SCOPES
            ):
                logger.warning(
                    "Corvus unsupported authority rejected",
                    extra={
                        "corvus_client_key": principal.client_key,
                        "corvus_owner_user_id": principal.actor.id,
                        "corvus_required_scope": required_scope,
                        "corvus_request_method": request.method,
                        "corvus_request_path": request.path,
                    },
                )
                return JsonResponse(
                    {
                        "error": {
                            "code": "corvus_scope_mismatch",
                            "message": "The Corvus token carries unsupported authority.",
                        }
                    },
                    status=403,
                )
            request.corvus_principal = principal
            started = time.monotonic()
            try:
                response = view(request, *args, **kwargs)
            except Exception:
                logger.exception(
                    "Corvus capability request failed",
                    extra={
                        "corvus_client_key": principal.client_key,
                        "corvus_owner_user_id": principal.actor.id,
                        "corvus_required_scope": required_scope,
                        "corvus_request_method": request.method,
                        "corvus_request_path": request.path,
                        "corvus_duration_ms": round(
                            (time.monotonic() - started) * 1000, 3,
                        ),
                    },
                )
                raise
            response["Cache-Control"] = "no-store"
            response["X-Content-Type-Options"] = "nosniff"
            logger.info(
                "Corvus capability request",
                extra={
                    "corvus_client_key": principal.client_key,
                    "corvus_owner_user_id": principal.actor.id,
                    "corvus_required_scope": required_scope,
                    "corvus_request_method": request.method,
                    "corvus_request_path": request.path,
                    "corvus_response_status": response.status_code,
                    "corvus_response_bytes": len(response.content),
                    "corvus_duration_ms": round(
                        (time.monotonic() - started) * 1000, 3,
                    ),
                },
            )
            return response

        return wrapped

    return decorate


def corvus_read_required(view):
    """Require owner-bound read authority for GET/HEAD gateway requests."""

    return _corvus_required(
        required_scope=CORVUS_READ_SCOPE,
        methods={"GET", "HEAD"},
    )(view)


def corvus_calculate_required(view):
    """Allow bounded, non-persistent calculations without granting writes."""

    # These machine-to-machine requests authenticate with a narrowly scoped
    # bearer capability, not a browser cookie. CSRF middleware must therefore
    # allow the request to reach the capability enforcement wrapper.
    return csrf_exempt(_corvus_required(
        required_scope=CORVUS_CALCULATE_SCOPE,
        methods={"POST"},
    )(view))
