"""Private owner endpoints for WebAuthn approval ceremonies."""

from __future__ import annotations

import json

from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from sqlalchemy import text

from app.db import get_engine
from app.warden import (
    WardenContractError,
    begin_passkey_registration,
    begin_passkey_management,
    begin_proposal_approval,
    finish_passkey_registration,
    finish_passkey_management,
    finish_proposal_approval,
    prepare_access_request_proposal,
    webauthn_approvals_available,
)

from .helpers import web_admin_required
from .views_operations import _is_operations_owner


def _json_body(request):
    try:
        value = json.loads(request.body or b"{}")
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise WardenContractError("request body must be valid JSON") from error
    if not isinstance(value, dict):
        raise WardenContractError("request body must be a JSON object")
    return value


def _owner_gate(request):
    if not _is_operations_owner(request.web_user):
        return JsonResponse({"ok": False, "error": "Owner authorization is required."}, status=403)
    if not webauthn_approvals_available():
        return JsonResponse({
            "ok": False,
            "code": "webauthn_approvals_unavailable",
            "error": "WebAuthn approvals are not configured.",
        }, status=503)
    route_name = getattr(getattr(request, "resolver_match", None), "url_name", "unknown")
    key = f"warden:webauthn-owner:{int(request.web_user.id)}:{route_name}"
    if not cache.add(key, 1, timeout=2):
        return JsonResponse({"ok": False, "error": "Please wait before trying again."}, status=429)
    return None


def _failure(error, status=400):
    if isinstance(error, WardenContractError):
        return JsonResponse({"ok": False, "error": error.public_message}, status=status)
    return JsonResponse({
        "ok": False,
        "code": "approval_storage_unavailable",
        "error": "The approval service is not ready.",
    }, status=503)


@web_admin_required
@require_POST
def api_passkey_registration_begin(request):
    gate = _owner_gate(request)
    if gate:
        return gate
    try:
        body = _json_body(request)
        with get_engine().begin() as connection:
            result = begin_passkey_registration(
                connection,
                actor_id=f"human:{int(request.web_user.id)}",
                user_name=request.web_user.username,
                bootstrap_code=str(body.get("bootstrap_code") or ""),
                management_authorization_id=str(
                    body.get("management_authorization_id") or ""
                ),
            )
        return JsonResponse({"ok": True, **result})
    except Exception as error:
        return _failure(error)


@web_admin_required
@require_POST
def api_passkey_management_begin(request):
    gate = _owner_gate(request)
    if gate:
        return gate
    try:
        body = _json_body(request)
        with get_engine().begin() as connection:
            result = begin_passkey_management(
                connection,
                actor_id=f"human:{int(request.web_user.id)}",
                action=str(body.get("action") or ""),
                target_credential_hash=str(
                    body.get("target_credential_hash") or ""
                ) or None,
            )
        return JsonResponse({"ok": True, **result})
    except Exception as error:
        return _failure(error)


@web_admin_required
@require_POST
def api_passkey_management_finish(request):
    gate = _owner_gate(request)
    if gate:
        return gate
    try:
        body = _json_body(request)
        if not isinstance(body.get("credential"), dict):
            raise WardenContractError("credential is required")
        with get_engine().begin() as connection:
            result = finish_passkey_management(
                connection,
                actor_id=f"human:{int(request.web_user.id)}",
                challenge_id=str(body.get("challenge_id") or ""),
                credential=body["credential"],
            )
        return JsonResponse({"ok": True, **result})
    except Exception as error:
        return _failure(error)


@web_admin_required
@require_POST
def api_passkey_registration_finish(request):
    gate = _owner_gate(request)
    if gate:
        return gate
    try:
        body = _json_body(request)
        if not isinstance(body.get("credential"), dict):
            raise WardenContractError("credential is required")
        with get_engine().begin() as connection:
            result = finish_passkey_registration(
                connection,
                actor_id=f"human:{int(request.web_user.id)}",
                challenge_id=str(body.get("challenge_id") or ""),
                credential=body["credential"],
                label=str(body.get("label") or "Passkey"),
            )
        return JsonResponse({"ok": True, "credential": result}, status=201)
    except Exception as error:
        return _failure(error)


@web_admin_required
@require_POST
def api_proposal_approval_begin(request):
    gate = _owner_gate(request)
    if gate:
        return gate
    try:
        body = _json_body(request)
        with get_engine().begin() as connection:
            result = begin_proposal_approval(
                connection,
                actor_id=f"human:{int(request.web_user.id)}",
                proposal_id=str(body.get("proposal_id") or ""),
            )
        return JsonResponse({"ok": True, **result})
    except Exception as error:
        return _failure(error)


@web_admin_required
@require_POST
def api_access_request_proposal_prepare(request):
    gate = _owner_gate(request)
    if gate:
        return gate
    try:
        body = _json_body(request)
        request_id = str(body.get("request_id") or "")
        with get_engine().begin() as connection:
            subject_id = connection.execute(text("""
                SELECT subject_id FROM warden_access_requests
                WHERE request_id=:request_id
            """), {"request_id": request_id}).scalar()
            if not subject_id or not str(subject_id).startswith("human:"):
                raise WardenContractError("access request is not available")
            subject_number = str(subject_id)[6:]
            if not subject_number.isdigit():
                raise WardenContractError("access request subject is invalid")
            subject = connection.execute(text("""
                SELECT is_admin,is_mod,is_contributor FROM web_users
                WHERE id=:subject_id
            """), {"subject_id": int(subject_number)}).mappings().first()
            if not subject:
                raise WardenContractError("access request subject is unavailable")
            current_entitlements = ["member"]
            if subject["is_admin"]:
                current_entitlements.append("administrator")
            if subject["is_mod"]:
                current_entitlements.append("moderator")
            if subject["is_contributor"]:
                current_entitlements.append("contributor")
            proposal = prepare_access_request_proposal(
                connection,
                request_id=request_id,
                reviewer_id=f"human:{int(request.web_user.id)}",
                current_entitlements=tuple(current_entitlements),
            )
        return JsonResponse({
            "ok": True,
            "proposal_id": proposal.proposal_id,
            "proposal_digest": proposal.digest,
            "action": proposal.action,
            "target_id": proposal.target_id,
            "expires_at": proposal.expires_at,
            "message": "Exact proposal prepared. No access was granted.",
        }, status=201)
    except Exception as error:
        return _failure(error)


@web_admin_required
@require_POST
def api_proposal_approval_finish(request):
    gate = _owner_gate(request)
    if gate:
        return gate
    try:
        body = _json_body(request)
        if not isinstance(body.get("credential"), dict):
            raise WardenContractError("credential is required")
        with get_engine().begin() as connection:
            bundle = finish_proposal_approval(
                connection,
                actor_id=f"human:{int(request.web_user.id)}",
                challenge_id=str(body.get("challenge_id") or ""),
                credential=body["credential"],
                written_reason=str(body.get("reason") or ""),
            )
        return JsonResponse({
            "ok": True,
            "approval_id": bundle.approval.approval_id,
            "proposal_digest": bundle.approval.proposal_digest,
            "permit_id": bundle.permit.permit_id,
            "permit_expires_at": bundle.permit.expires_at,
            "receipt_id": bundle.receipt_id,
            "receipt_digest": bundle.receipt_digest,
            "signing_key_id": bundle.signing_key_id,
            "message": "Approval verified and permit issued. No action was executed.",
        })
    except Exception as error:
        return _failure(error)
