"""Server-side QuestLink authentication and signed device request helpers."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text

from .questlink_economy import (
    QuestLinkEconomyError,
    expire_and_refund_tickets,
    reserve_ticket_hero_points,
)
from .questlink_protocol import (
    MORTAL_SHELL_2_ADAPTER_ID,
    MORTAL_SHELL_2_GAME_ID,
    MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
    MORTAL_SHELL_2_PILOT_RUNTIME_TARGET,
    MORTAL_SHELL_2_SIMULATOR_ADAPTER_VERSION,
    QuestLinkValidationError,
    base64url_encode,
    build_action_ticket,
    pkce_s256_challenge,
    validate_device_id,
    validate_mortal_shell_2_live_capability,
    verify_device_request_signature,
)


QUESTLINK_CLIENT = "questlink-windows"
QUESTLINK_CLIENT_VERSION = 5
AUTH_GRANT_TTL_SECONDS = 60
NONCE_RETENTION_SECONDS = 300

_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_DEVICE_NAME_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,80}$")
_BEARER_RE = re.compile(r"^Bearer (qlt_[A-Za-z0-9_-]{43,128})$")
_TICKET_REQUEST_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")


class QuestLinkServiceError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _sha256(value: str | bytes) -> str:
    payload = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(payload).hexdigest()


def _credential_cipher() -> Fernet:
    key = (os.getenv("QUESTLINK_CREDENTIAL_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise QuestLinkServiceError(
            "credential_encryption_unavailable",
            "QuestLink credential encryption is not configured.",
            503,
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError) as exc:
        raise QuestLinkServiceError(
            "credential_encryption_unavailable",
            "QuestLink credential encryption is misconfigured.",
            503,
        ) from exc


def encrypt_signing_secret(secret: bytes) -> str:
    if not isinstance(secret, bytes) or len(secret) != 32:
        raise QuestLinkServiceError(
            "invalid_signing_secret", "Signing secrets must contain 32 bytes."
        )
    return _credential_cipher().encrypt(secret).decode("ascii")


def decrypt_signing_secret(value: str) -> bytes:
    try:
        secret = _credential_cipher().decrypt(str(value).encode("ascii"))
    except (InvalidToken, ValueError, TypeError) as exc:
        raise QuestLinkServiceError(
            "credential_decryption_failed",
            "The QuestLink device credential cannot be decrypted.",
            503,
        ) from exc
    if len(secret) != 32:
        raise QuestLinkServiceError(
            "credential_decryption_failed",
            "The QuestLink device credential is invalid.",
            503,
        )
    return secret


def validate_auth_request(
    *, state: Any, code_challenge: Any, code_challenge_method: Any,
    client: Any,
) -> tuple[str, str]:
    normalized_state = str(state or "")
    normalized_challenge = str(code_challenge or "")
    if str(client or "") != QUESTLINK_CLIENT:
        raise QuestLinkServiceError(
            "unsupported_client", "The QuestLink client is unsupported.", 409
        )
    if str(code_challenge_method or "") != "S256":
        raise QuestLinkServiceError(
            "unsupported_pkce_method", "QuestLink requires PKCE S256.", 400
        )
    if not _STATE_RE.fullmatch(normalized_state):
        raise QuestLinkServiceError(
            "invalid_state", "The QuestLink login state is invalid."
        )
    if not _PKCE_CHALLENGE_RE.fullmatch(normalized_challenge):
        raise QuestLinkServiceError(
            "invalid_pkce_challenge", "The PKCE challenge is invalid."
        )
    return normalized_state, normalized_challenge


def create_auth_grant(
    db, *, user_id: int, state: str, code_challenge: str,
    source_ip: str = "", now: int | None = None,
) -> str:
    current_time = int(time.time()) if now is None else int(now)
    account = db.execute(text(
        "SELECT id FROM web_users WHERE id=:uid "
        "AND is_banned=0 AND is_disabled=0 LIMIT 1"
    ), {"uid": int(user_id)}).fetchone()
    if not account:
        raise QuestLinkServiceError(
            "account_ineligible", "This QuestLog account cannot use QuestLink.", 403
        )
    normalized_ip = str(source_ip or "")[:45]
    recent = db.execute(text(
        "SELECT COUNT(*) FROM web_questlink_auth_grants "
        "WHERE created_at>=:window_start AND "
        "(user_id=:uid OR (:source_ip!='' AND source_ip=:source_ip))"
    ), {
        "window_start": current_time - 60,
        "uid": int(user_id),
        "source_ip": normalized_ip,
    }).scalar() or 0
    if int(recent) >= 5:
        raise QuestLinkServiceError(
            "rate_limited", "Too many QuestLink login attempts.", 429
        )
    code = secrets.token_urlsafe(32)
    db.execute(text(
        "INSERT INTO web_questlink_auth_grants "
        "(user_id, code_hash, state_hash, pkce_challenge, client, source_ip, "
        "created_at, expires_at, consumed_at) VALUES "
        "(:uid, :code_hash, :state_hash, :challenge, :client, :source_ip, "
        ":created_at, :expires_at, NULL)"
    ), {
        "uid": int(user_id),
        "code_hash": _sha256(code),
        "state_hash": _sha256(state),
        "challenge": code_challenge,
        "client": QUESTLINK_CLIENT,
        "source_ip": normalized_ip or None,
        "created_at": current_time,
        "expires_at": current_time + AUTH_GRANT_TTL_SECONDS,
    })
    return code


def _validated_device_name(value: Any) -> str:
    normalized = " ".join(str(value or "").split())
    if not _DEVICE_NAME_RE.fullmatch(normalized):
        raise QuestLinkServiceError(
            "invalid_device_name", "The QuestLink device name is invalid."
        )
    return normalized


def exchange_auth_grant(
    db, *, code: Any, code_verifier: Any, state: Any, device_id: Any,
    device_name: Any, client: Any, client_version: Any,
    now: int | None = None,
) -> dict[str, Any]:
    current_time = int(time.time()) if now is None else int(now)
    normalized_code = str(code or "")
    normalized_state = str(state or "")
    normalized_device_id = validate_device_id(device_id)
    normalized_device_name = _validated_device_name(device_name)
    if str(client or "") != QUESTLINK_CLIENT:
        raise QuestLinkServiceError(
            "unsupported_client", "The QuestLink client is unsupported.", 409
        )
    if isinstance(client_version, bool) or client_version != QUESTLINK_CLIENT_VERSION:
        raise QuestLinkServiceError(
            "unsupported_client_version",
            "This QuestLink version is unsupported.",
            409,
        )
    if not _STATE_RE.fullmatch(normalized_state):
        raise QuestLinkServiceError("invalid_state", "The login state is invalid.")
    try:
        supplied_challenge = pkce_s256_challenge(str(code_verifier or ""))
    except QuestLinkValidationError as exc:
        raise QuestLinkServiceError(exc.code, exc.message) from exc
    if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", normalized_code):
        raise QuestLinkServiceError(
            "invalid_authorization_code", "The authorization code is invalid.", 401
        )

    grant = db.execute(text(
        "SELECT g.id, g.user_id, g.state_hash, g.pkce_challenge, g.client, "
        "g.expires_at, g.consumed_at, u.username "
        "FROM web_questlink_auth_grants g "
        "JOIN web_users u ON u.id=g.user_id "
        "WHERE g.code_hash=:code_hash AND u.is_banned=0 AND u.is_disabled=0 "
        "LIMIT 1 FOR UPDATE"
    ), {"code_hash": _sha256(normalized_code)}).mappings().first()
    if not grant or grant["consumed_at"] is not None:
        raise QuestLinkServiceError(
            "invalid_authorization_code",
            "The authorization code is invalid or already used.",
            401,
        )
    if int(grant["expires_at"] or 0) < current_time:
        raise QuestLinkServiceError(
            "authorization_code_expired", "The authorization code expired.", 401
        )
    if grant["client"] != QUESTLINK_CLIENT:
        raise QuestLinkServiceError(
            "authorization_binding_mismatch", "The authorization binding failed.", 401
        )
    if not hmac.compare_digest(str(grant["state_hash"]), _sha256(normalized_state)):
        raise QuestLinkServiceError(
            "authorization_binding_mismatch", "The authorization binding failed.", 401
        )
    if not hmac.compare_digest(str(grant["pkce_challenge"]), supplied_challenge):
        raise QuestLinkServiceError(
            "pkce_verification_failed", "The PKCE verification failed.", 401
        )

    consumed = db.execute(text(
        "UPDATE web_questlink_auth_grants SET consumed_at=:now "
        "WHERE id=:grant_id AND consumed_at IS NULL"
    ), {"now": current_time, "grant_id": grant["id"]})
    if consumed.rowcount != 1:
        raise QuestLinkServiceError(
            "invalid_authorization_code",
            "The authorization code is invalid or already used.",
            401,
        )

    device_token = "qlt_" + secrets.token_urlsafe(32)
    signing_secret = secrets.token_bytes(32)
    encrypted_secret = encrypt_signing_secret(signing_secret)
    existing = db.execute(text(
        "SELECT id FROM web_questlink_devices "
        "WHERE user_id=:uid AND device_id=:device_id LIMIT 1 FOR UPDATE"
    ), {
        "uid": grant["user_id"], "device_id": normalized_device_id,
    }).fetchone()
    values = {
        "uid": grant["user_id"],
        "device_id": normalized_device_id,
        "device_name": normalized_device_name,
        "client": QUESTLINK_CLIENT,
        "client_version": QUESTLINK_CLIENT_VERSION,
        "token_hash": _sha256(device_token),
        "secret": encrypted_secret,
        "now": current_time,
    }
    if existing:
        db.execute(text(
            "UPDATE web_questlink_devices SET device_name=:device_name, "
            "client=:client, client_version=:client_version, "
            "token_hash=:token_hash, signing_secret_encrypted=:secret, "
            "rotated_at=:now, last_seen_at=NULL, revoked_at=NULL "
            "WHERE id=:device_record_id"
        ), {**values, "device_record_id": existing[0]})
    else:
        db.execute(text(
            "INSERT INTO web_questlink_devices "
            "(user_id, device_id, device_name, client, client_version, "
            "token_hash, signing_secret_encrypted, created_at, rotated_at, "
            "last_seen_at, revoked_at) VALUES "
            "(:uid, :device_id, :device_name, :client, :client_version, "
            ":token_hash, :secret, :now, NULL, NULL, NULL)"
        ), values)
    return {
        "ok": True,
        "username": str(grant["username"]),
        "device_id": normalized_device_id,
        "device_token": device_token,
        "signing_secret": base64url_encode(signing_secret),
    }


def authenticate_device_request(db, request, *, now: int | None = None):
    current_time = int(time.time()) if now is None else int(now)
    authorization = str(request.headers.get("Authorization") or "")
    matched = _BEARER_RE.fullmatch(authorization)
    if not matched:
        raise QuestLinkServiceError(
            "invalid_device_credentials", "Device authentication failed.", 401
        )
    device_id = str(request.headers.get("X-QuestLink-Device") or "")
    try:
        device_id = validate_device_id(device_id)
    except QuestLinkValidationError as exc:
        raise QuestLinkServiceError(exc.code, exc.message, 401) from exc
    device = db.execute(text(
        "SELECT d.id, d.user_id, d.device_id, d.client_version, "
        "d.signing_secret_encrypted, u.username "
        "FROM web_questlink_devices d JOIN web_users u ON u.id=d.user_id "
        "WHERE d.token_hash=:token_hash AND d.device_id=:device_id "
        "AND d.revoked_at IS NULL AND u.is_banned=0 AND u.is_disabled=0 "
        "LIMIT 1"
    ), {
        "token_hash": _sha256(matched.group(1)),
        "device_id": device_id,
    }).mappings().first()
    if not device:
        raise QuestLinkServiceError(
            "invalid_device_credentials", "Device authentication failed.", 401
        )
    try:
        timestamp = int(request.headers.get("X-QuestLink-Timestamp") or "")
    except (TypeError, ValueError) as exc:
        raise QuestLinkServiceError(
            "invalid_timestamp", "The signed request timestamp is invalid.", 401
        ) from exc
    nonce = str(request.headers.get("X-QuestLink-Nonce") or "")
    body_hash = str(request.headers.get("X-QuestLink-Body-SHA256") or "")
    signature = str(request.headers.get("X-QuestLink-Signature") or "")
    secret = decrypt_signing_secret(device["signing_secret_encrypted"])
    try:
        verify_device_request_signature(
            secret=secret,
            method=request.method,
            path=request.path,
            query=request.META.get("QUERY_STRING", ""),
            timestamp=timestamp,
            nonce=nonce,
            device_id=device_id,
            body=request.body or b"",
            body_sha256=body_hash,
            signature=signature,
            now=current_time,
        )
    except QuestLinkValidationError as exc:
        raise QuestLinkServiceError(exc.code, exc.message, 401) from exc

    db.execute(text(
        "DELETE FROM web_questlink_request_nonces "
        "WHERE device_record_id=:device_id AND expires_at<:now"
    ), {"device_id": device["id"], "now": current_time})
    inserted = db.execute(text(
        "INSERT IGNORE INTO web_questlink_request_nonces "
        "(device_record_id, nonce_hash, used_at, expires_at) "
        "VALUES (:device_id, :nonce_hash, :now, :expires_at)"
    ), {
        "device_id": device["id"],
        "nonce_hash": _sha256(nonce),
        "now": current_time,
        "expires_at": current_time + NONCE_RETENTION_SECONDS,
    })
    if inserted.rowcount != 1:
        raise QuestLinkServiceError(
            "request_replayed", "This signed request was already used.", 409
        )
    db.execute(text(
        "UPDATE web_questlink_devices SET last_seen_at=:now WHERE id=:device_id"
    ), {"now": current_time, "device_id": device["id"]})
    result = dict(device)
    result["signing_secret"] = secret
    return result


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False,
        sort_keys=True, separators=(",", ":"),
    )


def queue_simulator_ticket(
    db, *, device_id: str, capability_id: str, parameters: dict[str, Any],
    viewer_display_name: str = "QuestLog Test", now: int | None = None,
) -> dict[str, Any]:
    """Queue one zero-cost simulator ticket for controlled acceptance testing."""
    current_time = int(time.time()) if now is None else int(now)
    normalized_device_id = validate_device_id(device_id)
    device = db.execute(text(
        "SELECT d.id, d.user_id, d.device_id, d.signing_secret_encrypted, "
        "d.last_runtime_at, d.last_runtime_mode, d.last_game_build, "
        "d.last_adapter_version, d.last_verified_capabilities_json "
        "FROM web_questlink_devices d JOIN web_users u ON u.id=d.user_id "
        "WHERE d.device_id=:device_id AND d.revoked_at IS NULL "
        "AND u.is_banned=0 AND u.is_disabled=0 LIMIT 1"
    ), {"device_id": normalized_device_id}).mappings().first()
    if not device:
        raise QuestLinkServiceError(
            "device_not_found", "An active QuestLink device was not found.", 404
        )
    secret = decrypt_signing_secret(device["signing_secret_encrypted"])
    ticket_id = "ticket-" + secrets.token_hex(16)
    idempotency_key = "redeem-" + secrets.token_hex(16)
    session_id = "simulator-" + secrets.token_hex(8)
    ticket = build_action_ticket(
        secret=secret,
        ticket_id=ticket_id,
        creator_id=f"user-{int(device['user_id'])}",
        session_id=session_id,
        device_id=normalized_device_id,
        adapter_id=MORTAL_SHELL_2_ADAPTER_ID,
        game_id=MORTAL_SHELL_2_GAME_ID,
        game_build=MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
        capability_id=capability_id,
        parameters=parameters,
        viewer_identity_id="site-test",
        viewer_display_name=viewer_display_name,
        hero_points_reserved=0,
        idempotency_key=idempotency_key,
        now=current_time,
        ttl_seconds=60,
    )
    db.execute(text(
        "INSERT INTO web_questlink_tickets "
        "(ticket_id, idempotency_key, device_record_id, user_id, session_id, "
        "capability_id, required_runtime_mode, required_adapter_version, "
        "ticket_json, status, hero_points_reserved, "
        "settlement_status, queued_at, delivered_at, expires_at, completed_at) "
        "VALUES (:ticket_id, :idempotency_key, :device_record_id, :user_id, "
        ":session_id, :capability_id, 'simulator', :adapter_version, "
        ":ticket_json, 'queued', 0, 'unreserved', "
        ":queued_at, NULL, :expires_at, NULL)"
    ), {
        "ticket_id": ticket_id,
        "idempotency_key": idempotency_key,
        "device_record_id": device["id"],
        "user_id": device["user_id"],
        "session_id": session_id,
        "capability_id": capability_id,
        "adapter_version": MORTAL_SHELL_2_SIMULATOR_ADAPTER_VERSION,
        "ticket_json": canonical_json(ticket),
        "queued_at": current_time,
        "expires_at": ticket["expires_at"],
    })
    return ticket


def queue_stream_hero_point_ticket(
    db,
    *,
    device_id: str,
    web_user_id: int,
    stream_session_id: int,
    request_id: str,
    capability_id: str,
    parameters: dict[str, Any],
    hero_points_cost: int,
    viewer_display_name: str,
    viewer_identity_id: str | None = None,
    charge_during_testing: bool = False,
    required_runtime_mode: str = "simulator",
    required_adapter_version: str | None = None,
    required_capability_tier: str = "verified",
    now: int | None = None,
) -> dict[str, Any]:
    """Queue one idempotent, stream-bound ticket with an atomic HP reserve."""
    current_time = int(time.time()) if now is None else int(now)
    normalized_device_id = validate_device_id(device_id)
    normalized_request_id = str(request_id or "").strip()
    if not _TICKET_REQUEST_RE.fullmatch(normalized_request_id):
        raise QuestLinkServiceError(
            "invalid_request_id", "The QuestLink redemption request ID is invalid."
        )
    if isinstance(web_user_id, bool) or not isinstance(web_user_id, int):
        raise QuestLinkServiceError(
            "invalid_viewer", "The QuestLink viewer account is invalid."
        )
    if isinstance(hero_points_cost, bool) or not isinstance(hero_points_cost, int):
        raise QuestLinkServiceError(
            "invalid_hero_point_cost", "The Hero Point cost must be an integer."
        )
    if hero_points_cost < 0 or hero_points_cost > 100_000:
        raise QuestLinkServiceError(
            "invalid_hero_point_cost", "The Hero Point cost is outside its safe range."
        )
    runtime_mode = str(required_runtime_mode or "").strip().lower()
    if runtime_mode not in {"simulator", "live"}:
        raise QuestLinkServiceError(
            "invalid_runtime_mode", "The QuestLink execution mode is invalid."
        )
    capability_tier = str(required_capability_tier or "").strip().lower()
    if capability_tier not in {"verified", "testable"}:
        raise QuestLinkServiceError(
            "invalid_capability_tier",
            "The QuestLink capability tier is invalid.",
        )
    if runtime_mode != "live" and capability_tier != "verified":
        raise QuestLinkServiceError(
            "invalid_capability_tier",
            "Simulator tickets cannot use the live testable tier.",
        )
    adapter_version = str(required_adapter_version or (
        MORTAL_SHELL_2_LIVE_ADAPTER_VERSION
        if runtime_mode == "live"
        else MORTAL_SHELL_2_SIMULATOR_ADAPTER_VERSION
    )).strip()
    expected_version = (
        MORTAL_SHELL_2_LIVE_ADAPTER_VERSION
        if runtime_mode == "live"
        else MORTAL_SHELL_2_SIMULATOR_ADAPTER_VERSION
    )
    if adapter_version != expected_version:
        raise QuestLinkServiceError(
            "adapter_version_mismatch",
            "The QuestLink adapter version does not match the execution mode.",
            409,
        )
    if runtime_mode == "live":
        try:
            parameters = validate_mortal_shell_2_live_capability(
                capability_id, parameters,
            )
        except QuestLinkValidationError as exc:
            raise QuestLinkServiceError(exc.code, exc.message, 409) from exc

    device = db.execute(text(
        "SELECT d.id, d.user_id, d.device_id, d.signing_secret_encrypted, "
        "d.last_runtime_at, d.last_runtime_mode, d.last_game_build, "
        "d.last_adapter_version, d.last_verified_capabilities_json, "
        "d.last_testable_capabilities_json, d.last_life_state_json "
        "FROM web_questlink_devices d JOIN web_users u ON u.id=d.user_id "
        "WHERE d.device_id=:device_id AND d.revoked_at IS NULL "
        "AND u.is_banned=0 AND u.is_disabled=0 LIMIT 1 FOR UPDATE"
    ), {"device_id": normalized_device_id}).mappings().first()
    if not device:
        raise QuestLinkServiceError(
            "device_not_found", "An active QuestLink device was not found.", 404
        )
    if runtime_mode == "live":
        try:
            roster_column = (
                "last_testable_capabilities_json"
                if capability_tier == "testable"
                else "last_verified_capabilities_json"
            )
            advertised_capabilities = set(json.loads(
                device.get(roster_column) or "[]"
            ))
        except (TypeError, ValueError):
            advertised_capabilities = set()
        try:
            life_state = json.loads(device.get("last_life_state_json") or "null")
        except (TypeError, ValueError):
            life_state = None
        current_game_state = (
            life_state.get("game_state")
            if isinstance(life_state, dict)
            else None
        )
        if (
            not device["last_runtime_at"]
            or current_time - int(device["last_runtime_at"]) > 20
            or str(device.get("last_runtime_mode") or "") != "live"
            or str(device.get("last_game_build") or "")
            != MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"]
            or str(device.get("last_adapter_version") or "")
            != MORTAL_SHELL_2_LIVE_ADAPTER_VERSION
            or capability_id not in advertised_capabilities
        ):
            raise QuestLinkServiceError(
                "capability_not_verified",
                f"The live adapter is not currently advertising {capability_id} in the required {capability_tier} roster.",
                409,
            )
        if current_game_state and current_game_state not in {
            "playing", "severed",
        }:
            raise QuestLinkServiceError(
                "invalid_game_state",
                f"QuestLink cannot execute actions while the game state is {current_game_state}.",
                409,
            )
        if capability_id == "ms2.shell_eject" and current_game_state == "severed":
            raise QuestLinkServiceError(
                "invalid_game_state",
                "Shell ejection cannot run while the player is already severed.",
                409,
            )
    expire_and_refund_tickets(
        db, device_record_id=int(device["id"]), now=current_time
    )
    existing = db.execute(text(
        "SELECT ticket_json FROM web_questlink_tickets "
        "WHERE device_record_id=:device_record_id AND idempotency_key=:request_id "
        "LIMIT 1"
    ), {
        "device_record_id": device["id"],
        "request_id": normalized_request_id,
    }).scalar()
    if existing:
        return json.loads(existing)

    session = db.execute(text(
        "SELECT id, public_id, owner_user_id, status, active_mode, "
        "allow_stream_rewards, active_encounter_id FROM web_stream_sessions "
        "WHERE id=:session_id LIMIT 1 FOR UPDATE"
    ), {"session_id": int(stream_session_id)}).mappings().first()
    if not session or int(session["owner_user_id"]) != int(device["user_id"]):
        raise QuestLinkServiceError(
            "stream_device_binding_mismatch",
            "The QuestLink device is not registered to this broadcaster.",
            409,
        )
    if session["status"] not in {"testing", "active"}:
        raise QuestLinkServiceError(
            "stream_session_inactive", "The Stream Arena session is not active.", 409
        )
    if session["active_mode"] != "souls" or not bool(session["allow_stream_rewards"]):
        raise QuestLinkServiceError(
            "stream_action_unavailable",
            "QuestLink game actions are paused for this stream.",
            409,
        )

    reserved = (
        hero_points_cost
        if session["status"] == "active" or charge_during_testing
        else 0
    )
    secret = decrypt_signing_secret(device["signing_secret_encrypted"])
    ticket_id = "ticket-" + secrets.token_hex(16)
    try:
        ticket = build_action_ticket(
            secret=secret,
            ticket_id=ticket_id,
            creator_id=f"user-{int(device['user_id'])}",
            session_id=f"stream-{session['public_id']}",
            device_id=normalized_device_id,
            adapter_id=MORTAL_SHELL_2_ADAPTER_ID,
            game_id=MORTAL_SHELL_2_GAME_ID,
            game_build=MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
            capability_id=capability_id,
            parameters=parameters,
            viewer_identity_id=(
                str(viewer_identity_id or "").strip() or f"user-{web_user_id}"
            ),
            viewer_display_name=viewer_display_name,
            hero_points_reserved=reserved,
            idempotency_key=normalized_request_id,
            now=current_time,
            ttl_seconds=60,
        )
    except QuestLinkValidationError as exc:
        raise QuestLinkServiceError(exc.code, exc.message, 409) from exc
    inserted = db.execute(text(
        "INSERT INTO web_questlink_tickets "
        "(ticket_id, idempotency_key, device_record_id, user_id, session_id, "
        "capability_id, required_runtime_mode, required_adapter_version, "
        "required_capability_tier, "
        "ticket_json, status, hero_points_reserved, "
        "settlement_status, queued_at, delivered_at, expires_at, completed_at) "
        "VALUES (:ticket_id, :idempotency_key, :device_record_id, :user_id, "
        ":session_id, :capability_id, :runtime_mode, :adapter_version, "
        ":capability_tier, "
        ":ticket_json, 'queued', :reserved, "
        "'unreserved', :queued_at, NULL, :expires_at, NULL)"
    ), {
        "ticket_id": ticket_id,
        "idempotency_key": normalized_request_id,
        "device_record_id": device["id"],
        "user_id": web_user_id,
        "session_id": ticket["session_id"],
        "capability_id": capability_id,
        "runtime_mode": runtime_mode,
        "adapter_version": adapter_version,
        "capability_tier": capability_tier,
        "ticket_json": canonical_json(ticket),
        "reserved": reserved,
        "queued_at": current_time,
        "expires_at": ticket["expires_at"],
    })
    ticket_record_id = getattr(inserted, "lastrowid", None)
    if not ticket_record_id:
        raise QuestLinkServiceError(
            "ticket_queue_failed", "The QuestLink ticket could not be queued.", 503
        )
    try:
        reserve_ticket_hero_points(
            db,
            ticket_record_id=int(ticket_record_id),
            ticket_id=ticket_id,
            web_user_id=web_user_id,
            amount=reserved,
            stream_session_id=int(session["id"]),
            stream_encounter_id=session["active_encounter_id"],
            now=current_time,
        )
    except QuestLinkEconomyError as exc:
        raise QuestLinkServiceError(exc.code, exc.message, exc.status) from exc
    return ticket
