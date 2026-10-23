"""Scoped first-party API authentication for QuestLog clients."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass

from django.http import JsonResponse
from sqlalchemy import text

from app.db import get_db_session
from .models import WebUser
from app.questlog_web.discord_protection import is_discord_restricted


@dataclass(frozen=True)
class APIPrincipal:
    key: str
    actor: WebUser | object | None
    scopes: frozenset[str]
    client_key: str | None = None
    is_token: bool = False

    def has_scope(self, required):
        namespace = required.split(":", 1)[0] if ":" in required else required
        return (
            required in self.scopes
            or f"{namespace}:*" in self.scopes
            or "*" in self.scopes
        )


class APIAuthError(Exception):
    def __init__(self, code, message, status=401):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def api_error(code, message, status=400, details=None):
    payload = {"error": {"code": code, "message": message}}
    if details:
        payload["error"]["details"] = details
    return JsonResponse(payload, status=status)


def _bearer_value(request):
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        return None
    token = authorization[7:].strip()
    return token if 20 <= len(token) <= 255 else None


def _require_active_actor(actor, *, token_owner=False):
    if not actor:
        message = (
            "The API token owner no longer exists"
            if token_owner else "The requested QuestLog actor does not exist"
        )
        raise APIAuthError("invalid_actor", message, 401 if token_owner else 400)
    if actor.is_banned or actor.is_disabled:
        raise APIAuthError(
            "account_restricted",
            "This QuestLog account is suspended or disabled",
            403,
        )


def resolve_api_principal(request, required_scope=None, *, allow_public=False):
    token = _bearer_value(request)
    if token:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = int(time.time())
        with get_db_session() as db:
            row = db.execute(text(
                "SELECT id, client_key, owner_user_id, scopes, token_hash "
                "FROM web_api_clients WHERE token_hash=:token_hash AND is_active=1 "
                "AND (expires_at IS NULL OR expires_at>:now) LIMIT 1"
            ), {"token_hash": token_hash, "now": now}).fetchone()
            if not row or not hmac.compare_digest(row[4], token_hash):
                raise APIAuthError("invalid_token", "The API token is invalid or expired", 401)
            scopes = frozenset(str(row[3] or "").split())
            owner = db.query(WebUser).filter_by(id=row[2]).first()
            _require_active_actor(owner, token_owner=True)
            actor_id = row[2]
            requested_actor = request.headers.get("X-QuestLog-Actor-User")
            if requested_actor and not ({"lfg:act-as", "lfg:*"} & scopes):
                raise APIAuthError(
                    "insufficient_scope",
                    "Selecting a QuestLog actor requires the lfg:act-as scope",
                    403,
                )
            if requested_actor:
                try:
                    actor_id = int(requested_actor)
                except (TypeError, ValueError):
                    raise APIAuthError("invalid_actor", "The requested QuestLog actor is invalid", 400)
            actor = (
                owner
                if actor_id == row[2]
                else db.query(WebUser).filter_by(id=actor_id).first()
            )
            _require_active_actor(actor, token_owner=(actor_id == row[2]))
            if is_discord_restricted(actor):
                raise APIAuthError(
                    "discord_account_restricted",
                    "Re-authorize Discord or submit an appeal to continue",
                    403,
                )
            db.execute(text(
                "UPDATE web_api_clients SET last_used_at=:now WHERE id=:id"
            ), {"now": now, "id": row[0]})
            principal = APIPrincipal(
                key=f"client:{row[1]}:actor:{actor_id}",
                actor=actor,
                scopes=scopes,
                client_key=row[1],
                is_token=True,
            )
    else:
        actor = getattr(request, "web_user", None)
        if actor:
            _require_active_actor(actor)
            if is_discord_restricted(actor):
                raise APIAuthError(
                    "discord_account_restricted",
                    "Re-authorize Discord or submit an appeal to continue",
                    403,
                )
            principal = APIPrincipal(
                key=f"user:{actor.id}",
                actor=actor,
                scopes=frozenset({"lfg:read", "lfg:write"}),
            )
        elif allow_public:
            principal = APIPrincipal(
                key="public",
                actor=None,
                scopes=frozenset({"lfg:read"}),
            )
        else:
            raise APIAuthError("authentication_required", "Authentication is required", 401)
    if required_scope and not principal.has_scope(required_scope):
        raise APIAuthError(
            "insufficient_scope",
            f"This operation requires the {required_scope} scope",
            403,
        )
    return principal


def request_fingerprint(request):
    return hashlib.sha256(
        b"\n".join([
            request.method.encode("utf-8"),
            request.path.encode("utf-8"),
            request.body or b"",
        ])
    ).hexdigest()


def replay_idempotent_response(request, principal):
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key:
        raise APIAuthError(
            "idempotency_key_required",
            "Send an Idempotency-Key header for write operations",
            428,
        )
    if len(key) > 120:
        raise APIAuthError("invalid_idempotency_key", "Idempotency-Key is too long", 400)
    fingerprint = request_fingerprint(request)
    with get_db_session() as db:
        row = db.execute(text(
            "SELECT request_hash, response_status, response_body "
            "FROM web_api_idempotency WHERE principal_key=:principal "
            "AND idempotency_key=:key AND expires_at>:now LIMIT 1"
        ), {
            "principal": principal.key,
            "key": key,
            "now": int(time.time()),
        }).fetchone()
    if not row:
        return key, fingerprint, None
    if row[0] != fingerprint:
        raise APIAuthError(
            "idempotency_conflict",
            "That Idempotency-Key was already used for a different request",
            409,
        )
    return key, fingerprint, JsonResponse(
        json.loads(row[2]), status=int(row[1]), headers={"Idempotent-Replay": "true"}
    )


def remember_idempotent_response(request, principal, key, fingerprint, response):
    try:
        body = response.content.decode("utf-8")
        json.loads(body)
    except (UnicodeDecodeError, ValueError):
        return
    now = int(time.time())
    with get_db_session() as db:
        db.execute(text(
            "INSERT INTO web_api_idempotency "
            "(principal_key,idempotency_key,method,request_path,request_hash,response_status,"
            "response_body,created_at,expires_at) VALUES "
            "(:principal,:key,:method,:path,:hash,:status,:body,:now,:expires) "
            "ON DUPLICATE KEY UPDATE id=id"
        ), {
            "principal": principal.key,
            "key": key,
            "method": request.method,
            "path": request.path[:255],
            "hash": fingerprint,
            "status": response.status_code,
            "body": body,
            "now": now,
            "expires": now + 86400,
        })
