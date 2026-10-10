"""Versioned public API for the Meld-backed QuestLog stream arena.

The command route is intentionally pending-only. Provider verification is a
separate trust boundary and must complete before combat or rewards are applied.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import get_db_session
from .stream_arena import (
    StreamArenaValidationError,
    normalize_arena_mode,
    normalize_meld_command,
)
from .stream_arena_engine import process_verified_action
from .stream_arena_engine import advance_session_clock
from .stream_arena_chaos import chaos_snapshot
from .stream_arena_scene import (
    verify_command_ingest_token,
    verify_scene_bridge_token,
)
from .stream_arena_twitch import (
    TwitchEventSubError,
    normalize_twitch_chat_notification,
    resolve_twitch_web_user_id,
    verify_eventsub_request,
)


logger = logging.getLogger(__name__)
DEFAULT_MELD_ORIGINS = frozenset({"https://elements.meldstudio.co"})
OVERLAY_CLOCK_INTERVAL_SECONDS = 1.0
_overlay_clock_lock = threading.Lock()
_overlay_clock_last_run = {}


def _advance_overlay_clock_if_due(db, session_id, secret):
    """Bound write-heavy Arena clock work across high-frequency Meld polls."""
    current = time.monotonic()
    with _overlay_clock_lock:
        previous = _overlay_clock_last_run.get(session_id, 0.0)
        if current - previous < OVERLAY_CLOCK_INTERVAL_SECONDS:
            return None
        _overlay_clock_last_run[session_id] = current
        if len(_overlay_clock_last_run) > 1024:
            stale_before = current - 300
            for key, last_run in tuple(_overlay_clock_last_run.items()):
                if last_run < stale_before:
                    _overlay_clock_last_run.pop(key, None)
    return advance_session_clock(db, session_id, secret)


def _truthy_env(name):
    return (os.getenv(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def _allowed_meld_origins():
    configured = {
        value.strip().rstrip("/")
        for value in (os.getenv("QUESTLOG_MELD_ORIGINS") or "").split(",")
        if value.strip()
    }
    return DEFAULT_MELD_ORIGINS | configured


def _with_overlay_headers(request, response):
    origin = (request.headers.get("Origin") or "").strip().rstrip("/")
    if origin in _allowed_meld_origins():
        response["Access-Control-Allow-Origin"] = request.headers.get("Origin")
        response["Vary"] = "Origin"
    response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response["Access-Control-Allow-Headers"] = (
        "Content-Type, Accept, X-QuestLog-Arena-Token"
    )
    response["Cache-Control"] = "no-store"
    return response


def _success(request, data, status=200):
    return _with_overlay_headers(
        request,
        JsonResponse({"data": data}, status=status),
    )


def _error(request, code, message, status=400, details=None):
    payload = {"error": {"code": code, "message": message}}
    if details:
        payload["error"]["details"] = details
    return _with_overlay_headers(request, JsonResponse(payload, status=status))


def _event_success(request, data):
    """Keep the canonical envelope while supporting early Meld pollers.

    The documented API remains ``body.data``.  The top-level aliases are
    additive and let already-published browser artifacts consume the cursor
    safely without requiring another scene-layer replacement.
    """
    return _with_overlay_headers(
        request,
        JsonResponse({"data": data, **data}),
    )


def _session_row(db, public_id):
    return db.execute(text(
        "SELECT id, public_id, title, status, rewards_enabled, "
        "twitch_channel_login, youtube_channel_id, active_encounter_id, "
        "allow_twitch_actions, allow_youtube_actions, allow_stream_rewards, active_mode, "
        "scene_key_version "
        "FROM web_stream_sessions WHERE public_id=:public_id "
        "AND status IN ('testing','active') LIMIT 1"
    ), {"public_id": public_id}).mappings().first()


def _json_body(request):
    if len(request.body or b"") > 8192:
        raise StreamArenaValidationError(
            "payload_too_large", "Request body exceeds 8 KiB", status=413
        )
    try:
        value = json.loads(request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        raise StreamArenaValidationError(
            "invalid_json", "Request body must be valid JSON"
        ) from exc
    return value


def _action_response(row):
    result = None
    if row.get("result_json"):
        try:
            result = json.loads(row["result_json"])
        except (TypeError, ValueError):
            result = None
    return {
        "event_id": row["event_id"],
        "status": row["verification_status"],
        "result": result,
    }


def _verified_action_row(db, session_id, event_id):
    """Return a named row so the Twitch-first and Meld-first paths match."""
    return db.execute(text(
        "SELECT id, verification_status, result_json FROM web_stream_actions "
        "WHERE session_id=:session_id AND event_id=:event_id LIMIT 1"
    ), {
        "session_id": session_id,
        "event_id": event_id,
    }).mappings().first()


@require_GET
@ratelimit(key="ip", rate="120/m", block=True)
def api_stream_arena_session(request, public_id):
    """Return the public authoritative snapshot for one arena session."""
    try:
        with get_db_session() as db:
            session = _session_row(db, public_id)
            if not session:
                return _error(request, "session_not_found", "Stream session not found", 404)
            _advance_overlay_clock_if_due(
                db, int(session["id"]),
                getattr(settings, "STREAM_ARENA_COMBAT_SECRET", "") or settings.SECRET_KEY,
            )
            session = _session_row(db, public_id)
            encounter = None
            telegraph = None
            party = []
            chaos_rows = db.execute(text(
                "SELECT mode, current_points, threshold_points, cycle, status, "
                "version, triggered_at FROM web_stream_chaos_meters "
                "WHERE session_id=:session_id"
            ), {"session_id": session["id"]}).mappings().all()
            chaos_spins = db.execute(text(
                "SELECT public_id, mode, cycle, outcome_key, outcome_label, "
                "effect_json, status, created_at FROM web_stream_chaos_spins "
                "WHERE session_id=:session_id AND status='ready'"
            ), {"session_id": session["id"]}).mappings().all()
            automation_rules = db.execute(text(
                "SELECT id, rule_name, enabled, target_type, event_key, "
                "interval_seconds, encounter_type, game_filter, next_run_at, "
                "last_run_at, last_encounter_key FROM web_stream_automation_rules "
                "WHERE session_id=:session_id ORDER BY id"
            ), {"session_id": session["id"]}).mappings().all()
            arena_event = db.execute(text(
                "SELECT id, public_id, event_key, event_name, status, rounds_total, "
                "current_round, wins, losses, next_round_at, started_at, ended_at "
                "FROM web_stream_events WHERE session_id=:session_id "
                "ORDER BY CASE WHEN status='active' THEN 0 ELSE 1 END, id DESC LIMIT 1"
            ), {"session_id": session["id"]}).mappings().first()
            event_rounds = []
            if arena_event:
                event_rounds = db.execute(text(
                    "SELECT round_number, encounter_key, encounter_id, hp_multiplier, "
                    "duration_multiplier, status, started_at, ended_at "
                    "FROM web_stream_event_rounds WHERE event_id=:event_id "
                    "ORDER BY round_number"
                ), {"event_id": arena_event["id"]}).mappings().all()
            if session["active_mode"] == "souls" and session["active_encounter_id"]:
                encounter = db.execute(text(
                    "SELECT id, encounter_key, encounter_name, game_name, tier, "
                    "is_boss, status, max_hp, current_hp, version, started_at, "
                    "expires_at, ended_at FROM web_stream_encounters "
                    "WHERE id=:encounter_id AND session_id=:session_id LIMIT 1"
                ), {
                    "encounter_id": session["active_encounter_id"],
                    "session_id": session["id"],
                }).mappings().first()
                telegraph = db.execute(text(
                    "SELECT attack_name, state, cycle, opens_at, closes_at "
                    "FROM web_stream_telegraphs WHERE encounter_id=:encounter_id LIMIT 1"
                ), {"encounter_id": session["active_encounter_id"]}).mappings().first()
                party = db.execute(text(
                    "SELECT viewer_identity_id, display_name, joined, felled, "
                    "armor_equipped, reserve_armor_count, dodged_cycle "
                    "FROM web_stream_party_members WHERE encounter_id=:encounter_id "
                    "ORDER BY id"
                ), {"encounter_id": session["active_encounter_id"]}).mappings().all()
        return _success(request, {
            "session": {
                "id": session["public_id"],
                "title": session["title"],
                "status": session["status"],
                "rewards_enabled": bool(session["rewards_enabled"]),
                "twitch_channel": session["twitch_channel_login"] or "",
                "youtube_channel_id": session["youtube_channel_id"] or "",
                "allowed_action_platforms": [
                    platform for platform, enabled in (
                        ("twitch", session["allow_twitch_actions"]),
                        ("youtube", session["allow_youtube_actions"]),
                    ) if bool(enabled)
                ],
                "stream_rewards_enabled": bool(
                    session["allow_stream_rewards"] and session["active_mode"] == "souls"
                ),
                "active_mode": session["active_mode"],
            },
            "encounter": dict(encounter) if encounter else None,
            "telegraph": dict(telegraph) if telegraph else None,
            "party": [dict(member) for member in party],
            "party_size": len(party),
            "event": (
                dict(arena_event)
                if arena_event and session["active_mode"] == "souls" else None
            ),
            "event_rounds": (
                [dict(round_item) for round_item in event_rounds]
                if session["active_mode"] == "souls" else []
            ),
            "automation_rules": [
                {**dict(rule), "enabled": bool(rule["enabled"])}
                for rule in automation_rules
            ],
            "chaos": chaos_snapshot(chaos_rows, chaos_spins),
            "server_time": int(time.time()),
        })
    except Exception:
        logger.exception("Stream arena snapshot failed")
        return _error(
            request, "stream_arena_unavailable",
            "The stream arena is temporarily unavailable", 503,
        )


@require_GET
@ratelimit(key="ip", rate="3600/m", block=False)
def api_stream_arena_events(request, public_id):
    """Return ordered overlay events after an opaque numeric cursor.

    A single Meld production can host several same-origin presentation
    elements.  The per-IP allowance supports multiple 350ms renderers without
    forcing verified actions through slower public chat.  Keep rate-limit
    errors inside the view so Meld receives the same CORS headers as successful
    polls instead of reporting a misleading browser CORS failure.
    """
    if getattr(request, "limited", False):
        return _error(
            request,
            "overlay_poll_rate_limited",
            "The overlay is polling too quickly; retry shortly.",
            429,
        )
    raw_after = str(request.GET.get("after") or "0").strip().lower()
    latest_requested = raw_after == "latest"
    if latest_requested:
        after = 0
    else:
        try:
            after = max(0, int(raw_after))
        except (TypeError, ValueError):
            return _error(
                request, "invalid_cursor",
                "after must be a non-negative integer or 'latest'",
            )
    try:
        with get_db_session() as db:
            session = _session_row(db, public_id)
            if not session:
                return _error(request, "session_not_found", "Stream session not found", 404)
            _advance_overlay_clock_if_due(
                db, int(session["id"]),
                getattr(settings, "STREAM_ARENA_COMBAT_SECRET", "") or settings.SECRET_KEY,
            )
            if latest_requested:
                latest_cursor = int(db.execute(text(
                    "SELECT COALESCE(MAX(id), 0) FROM web_stream_overlay_events "
                    "WHERE session_id=:session_id"
                ), {"session_id": session["id"]}).scalar() or 0)
                return _event_success(request, {
                    "events": [], "next_cursor": latest_cursor,
                })
            rows = db.execute(text(
                "SELECT id, encounter_id, event_type, payload_json, created_at "
                "FROM web_stream_overlay_events WHERE session_id=:session_id "
                "AND id>:after ORDER BY id ASC LIMIT 100"
            ), {"session_id": session["id"], "after": after}).mappings().all()
        events = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, ValueError):
                payload = {}
            events.append({
                "cursor": int(row["id"]),
                "encounter_id": row["encounter_id"],
                "type": row["event_type"],
                "payload": payload,
                "created_at": int(row["created_at"]),
            })
        return _event_success(request, {
            "events": events,
            "next_cursor": events[-1]["cursor"] if events else after,
        })
    except Exception:
        logger.exception("Stream arena event feed failed")
        return _error(
            request, "stream_arena_unavailable",
            "The stream arena is temporarily unavailable", 503,
        )


@csrf_exempt
@require_http_methods(["POST", "OPTIONS"])
@ratelimit(key="ip", rate="60/m", block=True)
def api_stream_arena_scene_mode(request, public_id):
    """Accept a mode-only signal from a scoped local Meld scene bridge."""
    if request.method == "OPTIONS":
        return _with_overlay_headers(request, HttpResponse(status=204))
    try:
        payload = _json_body(request)
        if not isinstance(payload, dict):
            raise StreamArenaValidationError(
                "invalid_json", "Request body must be a JSON object"
            )
        mode = normalize_arena_mode(payload.get("mode"))
        token = str(payload.get("token") or "")
        scene_name = " ".join(str(payload.get("scene_name") or "").split())[:120]
        scene_id = str(payload.get("scene_id") or "").strip()[:64]
        if not scene_name or not scene_id:
            raise StreamArenaValidationError(
                "scene_evidence_required", "Current Meld scene name and ID are required"
            )
        now = int(time.time())
        with get_db_session() as db:
            session = _session_row(db, public_id)
            if not session:
                return _error(request, "session_not_found", "Stream session not found", 404)
            verify_scene_bridge_token(
                token, public_id, mode, session["scene_key_version"],
            )
            changed = session["active_mode"] != mode
            if changed:
                db.execute(text(
                    "UPDATE web_stream_sessions SET active_mode=:active_mode, "
                    "updated_at=:now WHERE id=:session_id"
                ), {
                    "active_mode": mode, "now": now, "session_id": session["id"],
                })
                db.execute(text(
                    "INSERT INTO web_stream_overlay_events "
                    "(session_id, encounter_id, event_type, payload_json, created_at) "
                    "VALUES (:session_id, NULL, 'scene_mode_changed', :payload_json, :now)"
                ), {
                    "session_id": session["id"],
                    "payload_json": json.dumps({
                        "active_mode": mode,
                        "previous_mode": session["active_mode"],
                        "source": "meld-local-scene-bridge",
                        "scene_name": scene_name,
                        "scene_id": scene_id,
                    }, separators=(",", ":")),
                    "now": now,
                })
            db.commit()
        return _success(request, {
            "active_mode": mode,
            "changed": changed,
            "scene_name": scene_name,
        })
    except StreamArenaValidationError as exc:
        return _error(request, exc.code, exc.message, exc.status, exc.details)
    except Exception:
        logger.exception("Stream arena scene mode bridge failed")
        return _error(
            request, "scene_bridge_unavailable",
            "The scene bridge is temporarily unavailable", 503,
        )


@csrf_exempt
@require_http_methods(["POST", "OPTIONS"])
@ratelimit(key="ip", rate="120/m", block=True)
def api_stream_arena_command(request, public_id):
    """Store Meld intent, with a non-rewarding YouTube testing fallback."""
    if request.method == "OPTIONS":
        return _with_overlay_headers(request, HttpResponse(status=204))
    if not _truthy_env("QUESTLOG_STREAM_ARENA_INGEST"):
        return _error(
            request, "meld_ingest_disabled",
            "Meld command intake is not enabled", 503,
        )
    try:
        payload = _json_body(request)
    except StreamArenaValidationError as exc:
        return _error(request, exc.code, exc.message, exc.status, exc.details)

    now = int(time.time())
    try:
        with get_db_session() as db:
            session = _session_row(db, public_id)
            if not session:
                return _error(request, "session_not_found", "Stream session not found", 404)
            try:
                verify_command_ingest_token(
                    request.headers.get("X-QuestLog-Arena-Token"),
                    public_id,
                    session["scene_key_version"],
                )
            except StreamArenaValidationError as exc:
                return _error(request, exc.code, exc.message, exc.status, exc.details)
            try:
                command = normalize_meld_command(
                    payload,
                    allow_test_identifiers=(
                        session["status"] == "testing"
                        and not bool(session["rewards_enabled"])
                    ),
                )
            except StreamArenaValidationError as exc:
                return _error(request, exc.code, exc.message, exc.status, exc.details)
            if command["platform"] == "youtube":
                # Provider-authenticated Google ingestion remains mandatory for
                # active/rewarding sessions.  Meld may only keep an explicitly
                # rewards-disabled testing session usable during quota outages.
                if session["status"] != "testing" or bool(session["rewards_enabled"]):
                    return _success(request, {
                        "event_id": command["event_id"],
                        "status": "awaiting_youtube_api",
                        "result": None,
                    }, status=202)

                sender_upid = str(command.get("sender_upid") or "").upper()
                streamer_upid = str(command.get("streamer_upid") or "").upper()
                command["is_broadcaster"] = bool(
                    sender_upid and streamer_upid and sender_upid == streamer_upid
                )
                linked = db.execute(text(
                    "SELECT user_id FROM web_creator_profiles "
                    "WHERE youtube_channel_id=:channel_id "
                    "UNION SELECT id AS user_id FROM web_users "
                    "WHERE youtube_channel_id=:channel_id LIMIT 1"
                ), {"channel_id": command["platform_user_id"]}).first()
                web_user_id = int(linked[0]) if linked else None
                db.execute(text(
                    "INSERT INTO web_stream_viewer_identities "
                    "(platform, platform_user_id, web_user_id, platform_username, "
                    "display_name, verified_at, last_seen_at, created_at, updated_at) "
                    "VALUES ('youtube', :platform_user_id, :web_user_id, "
                    ":display_name, :display_name, NULL, :now, :now, :now) "
                    "ON DUPLICATE KEY UPDATE web_user_id=VALUES(web_user_id), "
                    "platform_username=VALUES(platform_username), "
                    "display_name=VALUES(display_name), last_seen_at=VALUES(last_seen_at), "
                    "updated_at=VALUES(updated_at)"
                ), {
                    **command,
                    "web_user_id": web_user_id,
                    "now": now,
                })

                existing = db.execute(text(
                    "SELECT id, event_id, verification_status, result_json "
                    "FROM web_stream_actions WHERE session_id=:session_id "
                    "AND event_id=:event_id LIMIT 1 FOR UPDATE"
                ), {
                    "session_id": session["id"],
                    "event_id": command["event_id"],
                }).mappings().first()
                if existing and existing["verification_status"] in {
                    "applied", "ignored", "rejected"
                }:
                    return _success(request, _action_response(existing))

                result_json = json.dumps({
                    "status": "test_only",
                    "command": command["command"],
                    "display_name": command["display_name"],
                    "identity_linked": web_user_id is not None,
                    "is_broadcaster": command["is_broadcaster"],
                    "provider_verified": False,
                }, separators=(",", ":"))
                values = {
                    **command,
                    "session_id": session["id"],
                    "encounter_id": session["active_encounter_id"],
                    "result_json": result_json,
                    "now": now,
                }
                if existing:
                    action_id = int(existing["id"])
                    db.execute(text(
                        "UPDATE web_stream_actions SET encounter_id=:encounter_id, "
                        "platform_user_id=:platform_user_id, sender_upid=:sender_upid, "
                        "display_name=:display_name, command=:command, "
                        "occurred_at=:occurred_at, verification_status='test_only', "
                        "result_json=:result_json, verified_at=:now WHERE id=:action_id"
                    ), {**values, "action_id": action_id})
                else:
                    inserted = db.execute(text(
                        "INSERT INTO web_stream_actions "
                        "(session_id, encounter_id, event_id, provider_message_id, "
                        "platform, platform_user_id, sender_upid, display_name, command, "
                        "occurred_at, verification_status, verification_ref, result_json, "
                        "created_at, verified_at) VALUES "
                        "(:session_id, :encounter_id, :event_id, :provider_message_id, "
                        "'youtube', :platform_user_id, :sender_upid, :display_name, "
                        ":command, :occurred_at, 'test_only', 'meld-testing-fallback', "
                        ":result_json, :now, :now)"
                    ), values)
                    action_id = int(inserted.lastrowid)

                result = process_verified_action(
                    db,
                    int(session["id"]),
                    action_id,
                    command,
                    getattr(settings, "STREAM_ARENA_COMBAT_SECRET", "") or settings.SECRET_KEY,
                    now=now,
                )
                db.commit()
                return _success(request, {
                    "event_id": command["event_id"],
                    "status": result.get("status", "test_only"),
                    "result": result,
                    "source": "meld_testing_fallback",
                })
            verification_status = (
                "test_only" if command.pop("is_test_event") else "pending"
            )
            existing = db.execute(text(
                "SELECT event_id, verification_status, result_json "
                "FROM web_stream_actions WHERE session_id=:session_id "
                "AND event_id=:event_id LIMIT 1"
            ), {
                "session_id": session["id"],
                "event_id": command["event_id"],
            }).mappings().first()
            if existing:
                status = 202 if existing["verification_status"] in {"pending", "test_only"} else 200
                return _success(request, _action_response(existing), status=status)
            try:
                db.execute(text(
                    "INSERT INTO web_stream_actions "
                    "(session_id, encounter_id, event_id, provider_message_id, "
                    "platform, platform_user_id, sender_upid, display_name, "
                    "command, occurred_at, verification_status, created_at) "
                    "VALUES (:session_id, :encounter_id, :event_id, "
                    ":provider_message_id, :platform, :platform_user_id, "
                    ":sender_upid, :display_name, :command, :occurred_at, "
                    ":verification_status, :created_at)"
                ), {
                    **command,
                    "session_id": session["id"],
                    "encounter_id": session["active_encounter_id"],
                    "created_at": now,
                    "verification_status": verification_status,
                })
                db.commit()
            except IntegrityError:
                db.rollback()
                existing = db.execute(text(
                    "SELECT event_id, verification_status, result_json "
                    "FROM web_stream_actions WHERE session_id=:session_id "
                    "AND event_id=:event_id LIMIT 1"
                ), {
                    "session_id": session["id"],
                    "event_id": command["event_id"],
                }).mappings().first()
                if existing:
                    status = 202 if existing["verification_status"] in {"pending", "test_only"} else 200
                    return _success(request, _action_response(existing), status=status)
                raise
        return _success(request, {
            "event_id": command["event_id"],
            "status": verification_status,
            "result": None,
        }, status=202)
    except Exception:
        logger.exception("Stream arena command intake failed")
        return _error(
            request, "stream_arena_unavailable",
            "The stream arena is temporarily unavailable", 503,
        )


@csrf_exempt
@require_http_methods(["POST"])
@ratelimit(key="ip", rate="600/m", block=True)
def api_stream_arena_twitch_eventsub(request):
    """Receive signed Twitch chat evidence without retaining general chat."""
    body = request.body or b""
    if len(body) > 1_048_576:
        return _error(request, "payload_too_large", "EventSub body exceeds 1 MiB", 413)
    try:
        envelope = verify_eventsub_request(
            request.headers,
            body,
            getattr(settings, "TWITCH_EVENTSUB_SECRET", ""),
        )
    except TwitchEventSubError as exc:
        logger.warning("Twitch EventSub rejected: %s", exc.code)
        return _error(request, exc.code, exc.message, exc.status)

    payload = envelope["payload"]
    if envelope["message_type"] == "webhook_callback_verification":
        challenge = str(payload.get("challenge") or "")
        if not challenge:
            return _error(request, "eventsub_challenge_missing", "Twitch challenge is missing", 400)
        return HttpResponse(challenge, content_type="text/plain; charset=utf-8")

    subscription_type = str((payload.get("subscription") or {}).get("type") or "")[:80]
    if envelope["message_type"] not in {"notification", "revocation"}:
        return HttpResponse(status=204)

    now = int(time.time())
    try:
        with get_db_session() as db:
            inserted = db.execute(text(
                "INSERT IGNORE INTO web_stream_twitch_deliveries "
                "(message_id, message_type, subscription_type, status, received_at) "
                "VALUES (:message_id, :message_type, :subscription_type, "
                "'received', :received_at)"
            ), {
                "message_id": envelope["message_id"],
                "message_type": envelope["message_type"],
                "subscription_type": subscription_type or None,
                "received_at": now,
            })
            if inserted.rowcount == 0:
                return HttpResponse(status=204)

            if envelope["message_type"] == "revocation":
                db.execute(text(
                    "UPDATE web_stream_twitch_deliveries SET status='revoked', "
                    "processed_at=:now WHERE message_id=:message_id"
                ), {"now": now, "message_id": envelope["message_id"]})
                db.commit()
                return HttpResponse(status=204)

            event = normalize_twitch_chat_notification(payload)
            if not event or not event.get("supported"):
                db.execute(text(
                    "UPDATE web_stream_twitch_deliveries SET status='ignored', "
                    "processed_at=:now WHERE message_id=:message_id"
                ), {"now": now, "message_id": envelope["message_id"]})
                db.commit()
                return HttpResponse(status=204)

            session = db.execute(text(
                "SELECT id, active_encounter_id FROM web_stream_sessions "
                "WHERE twitch_broadcaster_id=:broadcaster_id "
                "AND status IN ('testing','active') "
                "ORDER BY CASE WHEN status='active' THEN 0 ELSE 1 END, "
                "updated_at DESC LIMIT 1"
            ), {"broadcaster_id": event["broadcaster_id"]}).mappings().first()
            if not session:
                db.execute(text(
                    "UPDATE web_stream_twitch_deliveries SET status='no_session', "
                    "processed_at=:now WHERE message_id=:message_id"
                ), {"now": now, "message_id": envelope["message_id"]})
                db.commit()
                return HttpResponse(status=204)

            web_user_id = resolve_twitch_web_user_id(
                db, event["platform_user_id"]
            )
            db.execute(text(
                "INSERT INTO web_stream_viewer_identities "
                "(platform, platform_user_id, web_user_id, platform_username, "
                "display_name, verified_at, last_seen_at, created_at, updated_at) "
                "VALUES ('twitch', :platform_user_id, :web_user_id, "
                ":platform_username, :display_name, :now, :now, :now, :now) "
                "ON DUPLICATE KEY UPDATE web_user_id=VALUES(web_user_id), "
                "platform_username=VALUES(platform_username), "
                "display_name=VALUES(display_name), verified_at=VALUES(verified_at), "
                "last_seen_at=VALUES(last_seen_at), updated_at=VALUES(updated_at)"
            ), {
                "platform_user_id": event["platform_user_id"],
                "web_user_id": web_user_id,
                "platform_username": event["display_name"],
                "display_name": event["display_name"],
                "now": now,
            })

            verified_result = {
                "status": "verified",
                "command": event["command"],
                "display_name": event["display_name"],
                "identity_linked": web_user_id is not None,
                "is_broadcaster": bool(event["is_broadcaster"]),
            }
            existing = _verified_action_row(
                db, session["id"], event["event_id"]
            )
            values = {
                **event,
                "session_id": session["id"],
                "encounter_id": session["active_encounter_id"],
                "occurred_at": envelope["message_timestamp"],
                "verification_ref": envelope["message_id"],
                "result_json": json.dumps(verified_result, separators=(",", ":")),
                "now": now,
            }
            if existing and existing["verification_status"] in {"applied", "ignored", "rejected"}:
                action_id = int(existing["id"])
            elif existing:
                action_id = int(existing["id"])
                db.execute(text(
                    "UPDATE web_stream_actions SET encounter_id=:encounter_id, "
                    "provider_message_id=:provider_message_id, "
                    "platform_user_id=:platform_user_id, sender_upid=:sender_upid, "
                    "display_name=:display_name, command=:command, "
                    "occurred_at=:occurred_at, verification_status='verified', "
                    "verification_ref=:verification_ref, result_json=:result_json, "
                    "verified_at=:now WHERE id=:action_id"
                ), {**values, "action_id": action_id})
            else:
                inserted_action = db.execute(text(
                    "INSERT INTO web_stream_actions "
                    "(session_id, encounter_id, event_id, provider_message_id, "
                    "platform, platform_user_id, sender_upid, display_name, command, "
                    "occurred_at, verification_status, verification_ref, result_json, "
                    "created_at, verified_at) VALUES "
                    "(:session_id, :encounter_id, :event_id, :provider_message_id, "
                    "'twitch', :platform_user_id, :sender_upid, :display_name, :command, "
                    ":occurred_at, 'verified', :verification_ref, :result_json, :now, :now)"
                ), values)
                action_id = int(inserted_action.lastrowid)

            event["occurred_at"] = envelope["message_timestamp"]
            process_verified_action(
                db,
                int(session["id"]),
                action_id,
                event,
                getattr(settings, "STREAM_ARENA_COMBAT_SECRET", "") or settings.SECRET_KEY,
                now=now,
            )
            db.execute(text(
                "UPDATE web_stream_twitch_deliveries SET status='processed', "
                "processed_at=:now WHERE message_id=:message_id"
            ), {"now": now, "message_id": envelope["message_id"]})
            db.commit()
        return HttpResponse(status=204)
    except TwitchEventSubError as exc:
        logger.warning("Twitch EventSub payload rejected: %s", exc.code)
        return _error(request, exc.code, exc.message, exc.status)
    except Exception:
        logger.exception("Twitch EventSub processing failed")
        return _error(
            request, "eventsub_processing_failed",
            "Twitch EventSub could not be processed", 503,
        )
