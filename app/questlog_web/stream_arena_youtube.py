"""Trusted YouTube live-chat ingestion for the QuestLog stream arena."""

from __future__ import annotations

from datetime import datetime
from datetime import timedelta
import json
import logging
import time
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.db import get_db_session
from app.services.youtube_service import YouTubeAPIError, YouTubeService
from app.utils.encryption import decrypt_token, encrypt_token
from .stream_arena import parse_stream_command
from .stream_arena_chaos import DIRECT_SUPPORT_MULTIPLIER, record_chaos_event
from .stream_arena_engine import process_verified_action


logger = logging.getLogger(__name__)

YOUTUBE_SUPPORT_TYPES = frozenset({
    "superChatEvent", "superStickerEvent", "newSponsorEvent",
    "memberMilestoneChatEvent", "membershipGiftingEvent",
})
YOUTUBE_TIER_BASE_POINTS = {1: 10, 2: 20, 3: 50, 4: 100, 5: 200, 6: 500, 7: 1000}


class YouTubeWorkerOwnershipLost(RuntimeError):
    """Raised when another process owns the authoritative YouTube reader."""


def youtube_transient_backoff(attempt, retry_after=0):
    """Bound temporary YouTube backoff without sleeping until daily reset."""
    exponential = min(300, 15 * (2 ** min(5, max(0, int(attempt) - 1))))
    return min(300, max(exponential, int(retry_after or 0)))


def youtube_quota_reset_wait(now=None):
    """Seconds until shortly after YouTube's midnight-Pacific quota reset."""
    current = datetime.fromtimestamp(
        time.time() if now is None else now,
        tz=ZoneInfo("America/Los_Angeles"),
    )
    tomorrow = current.date() + timedelta(days=1)
    reset = datetime.combine(tomorrow, datetime.min.time(), tzinfo=current.tzinfo)
    return max(300, int((reset - current).total_seconds()) + 60)


def normalize_youtube_chat_message(item, broadcaster_channel_id):
    """Normalize an API-authenticated YouTube text message for the arena."""
    if not isinstance(item, dict):
        return {"supported": False}
    snippet = item.get("snippet") or {}
    author = item.get("authorDetails") or {}
    if snippet.get("type") != "textMessageEvent":
        return {"supported": False}
    message_id = str(item.get("id") or "").strip()[:180]
    channel_id = str(
        author.get("channelId") or snippet.get("authorChannelId") or ""
    ).strip()[:100]
    if not message_id or not channel_id:
        return {"supported": False}
    raw = str(
        (snippet.get("textMessageDetails") or {}).get("messageText")
        or snippet.get("displayMessage") or ""
    ).strip()
    command, command_arg = parse_stream_command(raw)
    if not command:
        return {"supported": False, "message_id": message_id}
    published = str(snippet.get("publishedAt") or "").strip()
    try:
        occurred_at = int(datetime.fromisoformat(
            published.replace("Z", "+00:00")
        ).timestamp())
    except (TypeError, ValueError):
        occurred_at = int(time.time())
    display_name = str(author.get("displayName") or "YouTube Viewer").strip()[:100]
    is_broadcaster = bool(author.get("isChatOwner")) or channel_id == str(
        broadcaster_channel_id or ""
    )
    return {
        "supported": True,
        "event_id": f"youtube:{message_id}",
        "provider_message_id": message_id,
        "platform": "youtube",
        "platform_user_id": channel_id,
        "sender_upid": f"{channel_id};YOUTUBE",
        "display_name": display_name or "YouTube Viewer",
        "command": command,
        "command_arg": command_arg,
        "occurred_at": occurred_at,
        "is_broadcaster": is_broadcaster,
    }


def normalize_youtube_support_event(item):
    """Normalize only provider-authenticated monetary/member chat events."""
    if not isinstance(item, dict):
        return {"supported": False}
    snippet = item.get("snippet") or {}
    author = item.get("authorDetails") or {}
    event_type = str(snippet.get("type") or "")
    message_id = str(item.get("id") or "").strip()[:255]
    if event_type not in YOUTUBE_SUPPORT_TYPES or not message_id:
        return {"supported": False}
    channel_id = str(
        author.get("channelId") or snippet.get("authorChannelId") or ""
    ).strip()[:100]
    display_name = str(author.get("displayName") or "YouTube Supporter").strip()[:100]
    published = str(snippet.get("publishedAt") or "").strip()
    try:
        occurred_at = int(datetime.fromisoformat(
            published.replace("Z", "+00:00")
        ).timestamp())
    except (TypeError, ValueError):
        occurred_at = int(time.time())

    amount_micros = None
    currency = None
    quantity = 1
    tier = 0
    level_name = ""
    if event_type in {"superChatEvent", "superStickerEvent"}:
        key = "superChatDetails" if event_type == "superChatEvent" else "superStickerDetails"
        details = snippet.get(key) or {}
        try:
            amount_micros = max(0, int(details.get("amountMicros") or 0))
            tier = max(0, int(details.get("tier") or 0))
        except (TypeError, ValueError):
            return {"supported": False}
        currency = str(details.get("currency") or "").upper()[:3] or None
        if not amount_micros or not currency:
            return {"supported": False}
        # Exact 10 points per currency unit is safe only for configured USD.
        # Other currencies use YouTube's provider-authored purchase tier rather
        # than pretending their nominal units are dollars.
        base_points = (
            max(1, int((amount_micros * 10 + 500_000) // 1_000_000))
            if currency == "USD"
            else YOUTUBE_TIER_BASE_POINTS.get(tier, 10)
        )
        support_type = "super_chat" if event_type == "superChatEvent" else "super_sticker"
    elif event_type == "membershipGiftingEvent":
        details = snippet.get("membershipGiftingDetails") or {}
        try:
            quantity = min(100, max(1, int(details.get("giftMembershipsCount") or 1)))
        except (TypeError, ValueError):
            return {"supported": False}
        level_name = str(details.get("giftMembershipsLevelName") or "")[:120]
        base_points = 50 * quantity
        support_type = "gift_memberships"
    elif event_type == "memberMilestoneChatEvent":
        details = snippet.get("memberMilestoneChatDetails") or {}
        level_name = str(details.get("memberLevelName") or "")[:120]
        base_points = 50
        support_type = "member_milestone"
    else:
        details = snippet.get("newSponsorDetails") or {}
        level_name = str(details.get("memberLevelName") or "")[:120]
        base_points = 50
        support_type = "new_membership"
    return {
        "supported": True,
        "provider_event_id": message_id,
        "platform": "youtube",
        "support_type": support_type,
        "platform_user_id": channel_id,
        "display_name": display_name or "YouTube Supporter",
        "amount_micros": amount_micros,
        "currency": currency,
        "quantity": quantity,
        "tier": tier,
        "level_name": level_name,
        "base_points": min(100000, base_points),
        "occurred_at": occurred_at,
    }


def _process_support_event(db, session_id, item, now):
    support = normalize_youtube_support_event(item)
    if not support.get("supported"):
        return None
    locked = db.execute(text(
        "SELECT active_mode FROM web_stream_sessions "
        "WHERE id=:session_id FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    if not locked:
        return None
    mode = str(locked["active_mode"])
    chaos = record_chaos_event(
        db, int(session_id), mode=mode, source_type="youtube_support",
        source_ref=support["provider_event_id"],
        action_key=support["support_type"], base_points=support["base_points"],
        multiplier=DIRECT_SUPPORT_MULTIPLIER,
        metadata={
            "platform_user_id": support["platform_user_id"],
            "display_name": support["display_name"],
            "amount_micros": support["amount_micros"],
            "currency": support["currency"], "quantity": support["quantity"],
            "tier": support["tier"], "level_name": support["level_name"],
        }, now=now,
    )
    support_id = uuid.uuid4().hex
    db.execute(text(
        "INSERT INTO web_stream_support_events "
        "(public_id, session_id, mode, platform, provider_event_id, support_type, "
        "supporter_platform_user_id, supporter_display_name, amount_micros, "
        "currency, quantity, base_points, multiplier, applied_points, "
        "metadata_json, created_at) VALUES "
        "(:public_id, :session_id, :mode, 'youtube', :provider_event_id, "
        ":support_type, :platform_user_id, :display_name, :amount_micros, "
        ":currency, :quantity, :base_points, :multiplier, :applied_points, "
        ":metadata_json, :now)"
    ), {
        **support, "public_id": support_id, "session_id": session_id,
        "mode": mode, "multiplier": str(DIRECT_SUPPORT_MULTIPLIER),
        "applied_points": int(chaos.get("applied_points") or 0),
        "metadata_json": json.dumps({
            "tier": support["tier"], "level_name": support["level_name"],
        }, separators=(",", ":")), "now": now,
    })
    payload = {
        "support_id": support_id, "mode": mode,
        "support_type": support["support_type"],
        "display_name": support["display_name"],
        "amount_micros": support["amount_micros"],
        "currency": support["currency"], "quantity": support["quantity"],
        "multiplier": 2, "chaos": chaos,
    }
    db.execute(text(
        "INSERT INTO web_stream_overlay_events "
        "(session_id, encounter_id, event_type, payload_json, created_at) "
        "VALUES (:session_id, NULL, 'support_received', :payload_json, :now)"
    ), {
        "session_id": session_id,
        "payload_json": json.dumps(payload, separators=(",", ":")), "now": now,
    })
    return payload


def _linked_youtube_user_id(db, channel_id):
    row = db.execute(text(
        "SELECT user_id FROM web_creator_profiles "
        "WHERE youtube_channel_id=:channel_id "
        "UNION SELECT id AS user_id FROM web_users "
        "WHERE youtube_channel_id=:channel_id LIMIT 1"
    ), {"channel_id": channel_id}).first()
    return int(row[0]) if row else None


def _access_token(db, profile, service, now):
    access_token = decrypt_token(profile["youtube_access_token"])
    expires_at = int(profile["youtube_token_expires"] or 0)
    if expires_at > now + 60:
        return access_token
    if not profile["youtube_refresh_token"]:
        raise YouTubeAPIError("YouTube connection has no refresh token")
    refreshed = service.refresh_access_token(
        decrypt_token(profile["youtube_refresh_token"])
    )
    access_token = str(refreshed.get("access_token") or "")
    if not access_token:
        raise YouTubeAPIError("YouTube token refresh returned no access token")
    db.execute(text(
        "UPDATE web_creator_profiles SET youtube_access_token=:token, "
        "youtube_token_expires=:expires, youtube_last_synced=:now, updated_at=:now "
        "WHERE id=:profile_id"
    ), {
        "token": encrypt_token(access_token),
        "expires": now + int(refreshed.get("expires_in") or 3600),
        "now": now,
        "profile_id": profile["profile_id"],
    })
    db.commit()
    return access_token


def _chat_state(db, session_id):
    return db.execute(text(
        "SELECT session_id, broadcast_id, live_chat_id, next_page_token, "
        "bootstrapped, status, polling_interval_ms, discovered_at, "
        "last_polled_at, updated_at FROM web_stream_youtube_chats "
        "WHERE session_id=:session_id LIMIT 1"
    ), {"session_id": session_id}).mappings().first()


def _set_discovered_chat(db, session_id, live_chat, now):
    db.execute(text(
        "INSERT INTO web_stream_youtube_chats "
        "(session_id, broadcast_id, live_chat_id, next_page_token, bootstrapped, "
        "status, polling_interval_ms, discovered_at, updated_at) VALUES "
        "(:session_id, :broadcast_id, :live_chat_id, NULL, 0, 'active', 5000, "
        ":now, :now) ON DUPLICATE KEY UPDATE "
        "next_page_token=IF(live_chat_id=VALUES(live_chat_id),next_page_token,NULL), "
        "bootstrapped=IF(live_chat_id=VALUES(live_chat_id),bootstrapped,0), "
        "status='active', discovered_at=IF(live_chat_id=VALUES(live_chat_id),"
        "discovered_at,VALUES(discovered_at)), broadcast_id=VALUES(broadcast_id), "
        "live_chat_id=VALUES(live_chat_id), updated_at=VALUES(updated_at)"
    ), {
        "session_id": session_id,
        "broadcast_id": live_chat["broadcast_id"],
        "live_chat_id": live_chat["live_chat_id"],
        "now": now,
    })


def _mark_offline(db, session_id, now):
    db.execute(text(
        "INSERT INTO web_stream_youtube_chats "
        "(session_id, status, polling_interval_ms, updated_at) "
        "VALUES (:session_id, 'offline', 30000, :now) "
        "ON DUPLICATE KEY UPDATE status='offline', polling_interval_ms=30000, "
        "last_polled_at=:now, updated_at=:now"
    ), {"session_id": session_id, "now": now})


def _mark_chat_ended(db, session_id, now):
    db.execute(text(
        "UPDATE web_stream_youtube_chats SET broadcast_id=NULL, live_chat_id=NULL, "
        "next_page_token=NULL, bootstrapped=0, status='ended', "
        "polling_interval_ms=30000, last_polled_at=:now, updated_at=:now "
        "WHERE session_id=:session_id"
    ), {"session_id": session_id, "now": now})


def _mark_quota_exhausted(db, session_id, now, wait_seconds):
    db.execute(text(
        "UPDATE web_stream_youtube_chats SET status='quota_exhausted', "
        "polling_interval_ms=:interval_ms, last_polled_at=:now, updated_at=:now "
        "WHERE session_id=:session_id"
    ), {
        "session_id": session_id,
        "interval_ms": min(int(wait_seconds) * 1000, 2147483647),
        "now": now,
    })


def _mark_temporarily_limited(db, session_id, now, wait_seconds):
    db.execute(text(
        "UPDATE web_stream_youtube_chats SET status='rate_limited', "
        "polling_interval_ms=:interval_ms, last_polled_at=:now, updated_at=:now "
        "WHERE session_id=:session_id"
    ), {
        "session_id": session_id,
        "interval_ms": min(int(wait_seconds) * 1000, 2147483647),
        "now": now,
    })


def _session_rows(db):
    return db.execute(text(
        "SELECT s.id AS session_id, s.youtube_channel_id, "
        "s.active_encounter_id, p.id AS profile_id, p.youtube_access_token, "
        "p.youtube_refresh_token, p.youtube_token_expires "
        "FROM web_stream_sessions s JOIN web_creator_profiles p "
        "ON p.user_id=s.owner_user_id "
        "WHERE s.status IN ('testing','active') "
        "AND s.youtube_channel_id IS NOT NULL "
        "AND p.youtube_channel_id=s.youtube_channel_id "
        "AND p.youtube_access_token IS NOT NULL "
        "ORDER BY CASE WHEN s.status='active' THEN 0 ELSE 1 END, s.updated_at DESC"
    )).mappings().all()


def _record_backlog(db, session_id, live_chat_id, item, now):
    message_id = str(item.get("id") or "").strip()[:180]
    if not message_id:
        return
    db.execute(text(
        "INSERT IGNORE INTO web_stream_youtube_deliveries "
        "(message_id, live_chat_id, session_id, status, received_at, processed_at) "
        "VALUES (:message_id, :live_chat_id, :session_id, 'backlog_ignored', :now, :now)"
    ), {
        "message_id": message_id, "live_chat_id": live_chat_id,
        "session_id": session_id, "now": now,
    })


def _process_message(db, session, live_chat_id, item, secret, now):
    message_id = str(item.get("id") or "").strip()[:180]
    if not message_id:
        return None
    inserted = db.execute(text(
        "INSERT IGNORE INTO web_stream_youtube_deliveries "
        "(message_id, live_chat_id, session_id, status, received_at) "
        "VALUES (:message_id, :live_chat_id, :session_id, 'received', :now)"
    ), {
        "message_id": message_id, "live_chat_id": live_chat_id,
        "session_id": session["session_id"], "now": now,
    })
    if inserted.rowcount == 0:
        return None
    support = _process_support_event(db, int(session["session_id"]), item, now)
    if support:
        db.execute(text(
            "UPDATE web_stream_youtube_deliveries SET status='processed', "
            "processed_at=:now WHERE message_id=:message_id"
        ), {"now": now, "message_id": message_id})
        return support

    event = normalize_youtube_chat_message(item, session["youtube_channel_id"])
    if not event.get("supported"):
        db.execute(text(
            "UPDATE web_stream_youtube_deliveries SET status='ignored', "
            "processed_at=:now WHERE message_id=:message_id"
        ), {"now": now, "message_id": message_id})
        return None

    web_user_id = _linked_youtube_user_id(db, event["platform_user_id"])
    db.execute(text(
        "INSERT INTO web_stream_viewer_identities "
        "(platform, platform_user_id, web_user_id, platform_username, display_name, "
        "verified_at, last_seen_at, created_at, updated_at) VALUES "
        "('youtube', :platform_user_id, :web_user_id, :display_name, :display_name, "
        ":now, :now, :now, :now) ON DUPLICATE KEY UPDATE "
        "web_user_id=VALUES(web_user_id), platform_username=VALUES(platform_username), "
        "display_name=VALUES(display_name), verified_at=VALUES(verified_at), "
        "last_seen_at=VALUES(last_seen_at), updated_at=VALUES(updated_at)"
    ), {**event, "web_user_id": web_user_id, "now": now})

    existing = db.execute(text(
        "SELECT id, verification_status, result_json FROM web_stream_actions "
        "WHERE session_id=:session_id AND event_id=:event_id LIMIT 1 FOR UPDATE"
    ), {
        "session_id": session["session_id"], "event_id": event["event_id"],
    }).mappings().first()
    verified = json.dumps({
        "status": "verified", "command": event["command"],
        "display_name": event["display_name"],
        "identity_linked": web_user_id is not None,
        "is_broadcaster": bool(event["is_broadcaster"]),
    }, separators=(",", ":"))
    values = {
        **event, "session_id": session["session_id"],
        "encounter_id": session["active_encounter_id"],
        "result_json": verified, "now": now,
    }
    if existing and existing["verification_status"] in {"applied", "ignored", "rejected"}:
        action_id = int(existing["id"])
    elif existing:
        action_id = int(existing["id"])
        db.execute(text(
            "UPDATE web_stream_actions SET encounter_id=:encounter_id, "
            "provider_message_id=:provider_message_id, platform_user_id=:platform_user_id, "
            "sender_upid=:sender_upid, display_name=:display_name, command=:command, "
            "occurred_at=:occurred_at, verification_status='verified', "
            "verification_ref=:provider_message_id, result_json=:result_json, "
            "verified_at=:now WHERE id=:action_id"
        ), {**values, "action_id": action_id})
    else:
        inserted_action = db.execute(text(
            "INSERT INTO web_stream_actions "
            "(session_id, encounter_id, event_id, provider_message_id, platform, "
            "platform_user_id, sender_upid, display_name, command, occurred_at, "
            "verification_status, verification_ref, result_json, created_at, verified_at) "
            "VALUES (:session_id, :encounter_id, :event_id, :provider_message_id, "
            "'youtube', :platform_user_id, :sender_upid, :display_name, :command, "
            ":occurred_at, 'verified', :provider_message_id, :result_json, :now, :now)"
        ), values)
        action_id = int(inserted_action.lastrowid)

    process_verified_action(
        db, int(session["session_id"]), action_id, event, secret, now=now
    )
    db.execute(text(
        "UPDATE web_stream_youtube_deliveries SET status='processed', processed_at=:now "
        "WHERE message_id=:message_id"
    ), {"now": now, "message_id": message_id})
    return action_id


class YouTubeArenaWorker:
    """Incrementally poll every configured arena channel's active live chat."""

    def __init__(self, secret, ownership_check=None):
        self.secret = secret
        self.service = YouTubeService()
        self.stopping = False
        self.ownership_check = ownership_check
        self.resource_exhaustion_attempts = 0

    def stop(self):
        self.stopping = True
        self.service.stop_live_chat_stream()

    def _assert_ownership(self):
        if self.ownership_check is not None and not self.ownership_check():
            self.stop()
            raise YouTubeWorkerOwnershipLost(
                "QuestLog YouTube worker database lease was lost"
            )

    def _handle_api_error(self, session_id, exc):
        reason = exc.reason or "unknown"
        logger.warning(
            "YouTube arena stream failed for session %s: reason=%s "
            "provider_reason=%s details=%s",
            session_id, reason, exc.provider_reason or "unknown",
            exc.details or str(exc),
        )
        if reason == "live_chat_ended":
            with get_db_session() as db:
                _mark_chat_ended(db, session_id, int(time.time()))
            self.resource_exhaustion_attempts = 0
            return 30
        if reason == "daily_quota_exhausted":
            wait_seconds = youtube_quota_reset_wait()
            with get_db_session() as db:
                _mark_quota_exhausted(
                    db, session_id, int(time.time()), wait_seconds
                )
            self.resource_exhaustion_attempts = 0
            return wait_seconds
        if reason in {"resource_exhausted", "rate_limited"}:
            self.resource_exhaustion_attempts += 1
            wait_seconds = youtube_transient_backoff(
                self.resource_exhaustion_attempts, exc.retry_after
            )
            with get_db_session() as db:
                _mark_temporarily_limited(
                    db, session_id, int(time.time()), wait_seconds
                )
            return wait_seconds
        self.resource_exhaustion_attempts = 0
        return max(5, min(300, int(exc.retry_after or 0)))

    def run_once(self, now=None):
        current = int(now if now is not None else time.time())
        minimum_wait = 30
        with get_db_session() as db:
            sessions = _session_rows(db)
            for session in sessions:
                try:
                    wait = self._poll_session(db, session, current)
                    minimum_wait = min(minimum_wait, wait)
                except YouTubeAPIError as exc:
                    logger.warning(
                        "YouTube arena poll failed for session %s: %s",
                        session["session_id"], exc,
                    )
                    _mark_offline(db, session["session_id"], current)
                except Exception:
                    logger.exception(
                        "Unexpected YouTube arena failure for session %s",
                        session["session_id"],
                    )
            db.commit()
        return max(1, minimum_wait)

    def stream_once(self):
        """Consume one persistent Google live-chat stream.

        The arena currently provisions one active creator session.  Re-querying
        after every streamed page keeps encounter state current without holding a
        database connection open while Google waits for the next message.
        """
        current = int(time.time())
        session = None
        try:
            self._assert_ownership()
            with get_db_session() as db:
                sessions = _session_rows(db)
                if not sessions:
                    return 30
                session = sessions[0]
                access_token = _access_token(db, session, self.service, current)
                state = _chat_state(db, session["session_id"])
                if not state or not state["live_chat_id"]:
                    live_chat = self.service.get_active_live_chat(access_token)
                    if not live_chat:
                        _mark_offline(db, session["session_id"], current)
                        db.commit()
                        return 30
                    _set_discovered_chat(db, session["session_id"], live_chat, current)
                    db.commit()
                    state = _chat_state(db, session["session_id"])
                live_chat_id = state["live_chat_id"]
                page_token = state["next_page_token"]
                initial_backlog = not bool(state["bootstrapped"])

            pages = self.service.stream_live_chat_messages(
                access_token,
                live_chat_id,
                page_token=page_token,
            )
            for page in pages:
                self._assert_ownership()
                if self.stopping:
                    return 1
                self.resource_exhaustion_attempts = 0
                now = int(time.time())
                with get_db_session() as db:
                    fresh = db.execute(text(
                        "SELECT id AS session_id, youtube_channel_id, "
                        "active_encounter_id FROM web_stream_sessions "
                        "WHERE id=:session_id AND status IN ('testing','active')"
                    ), {"session_id": session["session_id"]}).mappings().first()
                    if not fresh:
                        return 30
                    for item in page["items"]:
                        if initial_backlog:
                            _record_backlog(db, fresh["session_id"], live_chat_id, item, now)
                        else:
                            _process_message(
                                db, fresh, live_chat_id, item, self.secret, now
                            )
                    initial_backlog = False
                    db.execute(text(
                        "UPDATE web_stream_youtube_chats SET next_page_token=:page_token, "
                        "bootstrapped=1, status=:status, last_polled_at=:now, "
                        "updated_at=:now WHERE session_id=:session_id"
                    ), {
                        "page_token": page["next_page_token"],
                        "status": "ended" if page["offline_at"] else "streaming",
                        "now": now,
                        "session_id": fresh["session_id"],
                    })
                    if page["offline_at"]:
                        _mark_chat_ended(db, fresh["session_id"], now)
                    db.commit()
                if page["offline_at"]:
                    return 30
        except YouTubeAPIError as exc:
            if self.stopping:
                return 1
            if session is None:
                logger.warning(
                    "YouTube arena setup failed before a session was selected: %s",
                    exc.details or str(exc),
                )
                return max(30, int(exc.retry_after or 0))
            return self._handle_api_error(session["session_id"], exc)
        return 1

    def _poll_session(self, db, session, now):
        state = _chat_state(db, session["session_id"])
        if state and state["status"] == "offline" and state["last_polled_at"]:
            elapsed = now - int(state["last_polled_at"])
            if elapsed < 30:
                return 30 - elapsed
        access_token = _access_token(db, session, self.service, now)
        if not state or state["status"] != "active" or not state["live_chat_id"]:
            live_chat = self.service.get_active_live_chat(access_token)
            if not live_chat:
                _mark_offline(db, session["session_id"], now)
                return 30
            _set_discovered_chat(db, session["session_id"], live_chat, now)
            db.commit()
            state = _chat_state(db, session["session_id"])

        page = self.service.list_live_chat_messages(
            access_token, state["live_chat_id"], state["next_page_token"]
        )
        initial_backlog = not bool(state["bootstrapped"])
        for item in page["items"]:
            if initial_backlog:
                _record_backlog(
                    db, session["session_id"], state["live_chat_id"], item, now
                )
            else:
                _process_message(
                    db, session, state["live_chat_id"], item, self.secret, now
                )
        status = "ended" if page["offline_at"] else "active"
        db.execute(text(
            "UPDATE web_stream_youtube_chats SET next_page_token=:page_token, "
            "bootstrapped=1, status=:status, polling_interval_ms=:interval_ms, "
            "last_polled_at=:now, updated_at=:now WHERE session_id=:session_id"
        ), {
            "page_token": page["next_page_token"], "status": status,
            "interval_ms": page["polling_interval_ms"], "now": now,
            "session_id": session["session_id"],
        })
        db.commit()
        return max(1, int(page["polling_interval_ms"] / 1000))
