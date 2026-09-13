"""Scoped provider-event ingestion for authoritative QuestLog progression."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text

from app.db import get_db_session
from .helpers import award_legacy, award_xp
from .lfg_api_auth import (
    APIAuthError,
    api_error,
    remember_idempotent_response,
    replay_idempotent_response,
    resolve_api_principal,
)


logger = logging.getLogger(__name__)

DISCORD_XP_EVENTS = frozenset({
    "discord_message",
    "discord_media",
    "discord_reaction",
    "discord_voice",
    "discord_gaming",
})
DISCORD_LEGACY_EVENTS = frozenset({
    "comment_helpful",
    "clean_record_30d",
    "clean_record_60d",
    "clean_record_90d",
})
DISCORD_EVENTS = DISCORD_XP_EVENTS | DISCORD_LEGACY_EVENTS

_SNOWFLAKE_RE = re.compile(r"^[0-9]{15,25}$")
_EVIDENCE_RE = re.compile(r"^[A-Za-z0-9_.:@/+-]{1,180}$")
_DISALLOWED_FIELDS = frozenset({
    "amount", "xp", "points", "hero_points", "level", "legacy",
    "message", "message_content", "content", "token", "access_token",
})


class ProgressionAPIError(Exception):
    def __init__(self, code, message, status=400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


def _json_body(request):
    try:
        value = json.loads(request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError):
        raise ProgressionAPIError(
            "invalid_json", "Request body must be valid JSON", 400
        )
    if not isinstance(value, dict):
        raise ProgressionAPIError(
            "invalid_json", "Request body must be a JSON object", 400
        )
    return value


def _validate_discord_event(payload, now=None):
    forbidden = sorted(_DISALLOWED_FIELDS.intersection(payload))
    if forbidden:
        raise ProgressionAPIError(
            "authoritative_values_not_accepted",
            "External providers report evidence; QuestLog calculates progression",
            400,
            {"fields": forbidden},
        )

    provider = str(payload.get("provider") or "").strip().lower()
    if provider != "discord":
        raise ProgressionAPIError(
            "unsupported_provider", "Only the Discord provider is enabled", 400
        )

    user_id = str(payload.get("provider_user_id") or "").strip()
    guild_id = str(payload.get("provider_guild_id") or "").strip()
    if not _SNOWFLAKE_RE.fullmatch(user_id):
        raise ProgressionAPIError(
            "invalid_provider_user", "provider_user_id must be a Discord ID", 400
        )
    if not _SNOWFLAKE_RE.fullmatch(guild_id):
        raise ProgressionAPIError(
            "invalid_provider_community",
            "provider_guild_id must be a Discord server ID",
            400,
        )

    event_type = str(payload.get("event_type") or "").strip().lower()
    if event_type not in DISCORD_EVENTS:
        raise ProgressionAPIError(
            "unsupported_event_type",
            "That Discord activity is not eligible for QuestLog XP",
            400,
            {"allowed": sorted(DISCORD_EVENTS)},
        )

    evidence_id = str(payload.get("evidence_id") or "").strip()
    if not _EVIDENCE_RE.fullmatch(evidence_id):
        raise ProgressionAPIError(
            "invalid_evidence_id",
            "evidence_id must be a stable provider identifier",
            400,
        )

    try:
        occurred_at = int(payload.get("occurred_at"))
    except (TypeError, ValueError):
        raise ProgressionAPIError(
            "invalid_occurred_at", "occurred_at must be Unix seconds", 400
        )
    current = int(now if now is not None else time.time())
    if occurred_at < current - (30 * 86400) or occurred_at > current + 300:
        raise ProgressionAPIError(
            "invalid_occurred_at",
            "occurred_at must be within the accepted delivery window",
            400,
        )

    evidence_hash = hashlib.sha256(
        f"{event_type}\n{evidence_id}".encode("utf-8")
    ).hexdigest()[:40]
    return {
        "provider": provider,
        "provider_user_id": user_id,
        "provider_guild_id": guild_id,
        "event_type": event_type,
        "evidence_id": evidence_id,
        "ledger": "xp" if event_type in DISCORD_XP_EVENTS else "legacy",
        "ledger_ref": f"discord:{evidence_hash}",
        "occurred_at": occurred_at,
    }


def _success(data, status=200):
    return JsonResponse({"data": data}, status=status)


def _remember(request, principal, key, fingerprint, response):
    if response.status_code < 500:
        remember_idempotent_response(request, principal, key, fingerprint, response)
    return response


@csrf_exempt
@ratelimit(key="ip", rate="240/m", block=True)
@require_http_methods(["POST"])
def api_v1_progression_events(request):
    """Accept evidence from a scoped adapter; never accept provider balances."""
    try:
        principal = resolve_api_principal(request, "progression:write")
        if not principal.is_token:
            raise APIAuthError(
                "api_token_required",
                "Progression ingestion requires a scoped first-party API token",
                401,
            )
        key, fingerprint, replay = replay_idempotent_response(request, principal)
        if replay:
            return replay

        event = _validate_discord_event(_json_body(request))
        with get_db_session() as db:
            community = db.execute(text(
                "SELECT id FROM web_communities WHERE platform='discord' "
                "AND platform_id=:guild_id AND network_status='approved' "
                "AND is_active=1 AND site_xp_to_guild=1 LIMIT 1"
            ), {"guild_id": event["provider_guild_id"]}).fetchone()
            if not community:
                raise ProgressionAPIError(
                    "community_not_eligible",
                    "This Discord community has not enabled unified QuestLog XP",
                    403,
                )
            user = db.execute(text(
                "SELECT id, web_xp, web_level, hero_points FROM web_users "
                "WHERE discord_id=:discord_id LIMIT 1"
            ), {"discord_id": event["provider_user_id"]}).fetchone()

        if not user:
            response = _success({
                "status": "identity_not_linked",
                "awarded_xp": 0,
                "awarded_legacy": 0,
                "identity_linked": False,
                "current_xp": None,
                "current_level": None,
                "hero_points": None,
                "previous_level": None,
                "level_changed": False,
                "ledger": event["ledger"],
                "event_type": event["event_type"],
            }, status=202)
            return _remember(request, principal, key, fingerprint, response)

        previous_level = int(user[2] or 1)
        award_service = award_xp if event["ledger"] == "xp" else award_legacy
        awarded = int(award_service(
            int(user[0]), event["event_type"], source="discord",
            ref_id=event["ledger_ref"],
        ) or 0)
        with get_db_session() as db:
            current = db.execute(text(
                "SELECT web_xp, web_level, hero_points FROM web_users "
                "WHERE id=:user_id LIMIT 1"
            ), {"user_id": int(user[0])}).fetchone()
        if not current:
            raise ProgressionAPIError(
                "identity_missing",
                "The linked QuestLog identity could not be reloaded",
                409,
            )
        current_xp = int(current[0] or 0)
        current_level = int(current[1] or 1)
        hero_points = int(current[2] or 0)
        response = _success({
            "status": "awarded" if awarded else "duplicate_or_capped",
            "awarded_xp": awarded if event["ledger"] == "xp" else 0,
            "awarded_legacy": awarded if event["ledger"] == "legacy" else 0,
            "identity_linked": True,
            "current_xp": current_xp,
            "current_level": current_level,
            "hero_points": hero_points,
            "previous_level": previous_level,
            "level_changed": (
                event["ledger"] == "xp"
                and awarded > 0
                and current_level > previous_level
            ),
            "ledger": event["ledger"],
            "event_type": event["event_type"],
        })
        return _remember(request, principal, key, fingerprint, response)
    except APIAuthError as error:
        return api_error(error.code, error.message, error.status)
    except ProgressionAPIError as error:
        return api_error(error.code, error.message, error.status, error.details)
    except Exception:
        logger.exception("Unexpected progression provider ingestion failure")
        return api_error(
            "internal_error", "QuestLog could not record this activity", 500
        )
