"""Canonical Play Together requests and multi-channel notification delivery."""

import json
import os
import re
import secrets
import time

from sqlalchemy import text

from app.utils.encryption import encrypt_token
from app.questlog_web.helpers import create_notification, is_blocked
from .models import (
    WebDMConversation,
    WebDMMessage,
    WebDMReadState,
    WebFollow,
    WebPlayTogetherRequest,
    WebUser,
)


REQUEST_TTL_SECONDS = 2 * 60 * 60
STANDARD_MESSAGE_MARKER = '{"kty":"QL","mode":"standard","v":1}'
PUBLIC_URL = os.getenv("QUESTLOG_PUBLIC_URL", "https://questlog.casual-heroes.com").rstrip("/")


class PlayTogetherError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def clean_game_name(value):
    value = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))
    return re.sub(r"\s+", " ", value).strip()[:200]


def clean_note(value):
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+", "", str(value or ""))
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()[:500]


def _display_name(user):
    return (user.display_name or user.username or "QuestLog member")[:100]


def _are_friends(db, first_id, second_id):
    outbound = db.query(WebFollow.id).filter_by(
        follower_id=first_id, following_id=second_id,
    ).first()
    inbound = db.query(WebFollow.id).filter_by(
        follower_id=second_id, following_id=first_id,
    ).first()
    return bool(outbound and inbound)


def _share_community_scope(db, requester, recipient):
    if _are_friends(db, requester.id, recipient.id):
        return True
    if requester.discord_id and recipient.discord_id:
        shared = db.execute(text(
            "SELECT 1 FROM guild_members a JOIN guild_members b ON b.guild_id=a.guild_id "
            "WHERE a.user_id=:requester AND b.user_id=:recipient "
            "AND a.left_at IS NULL AND b.left_at IS NULL LIMIT 1"
        ), {"requester": int(requester.discord_id), "recipient": int(recipient.discord_id)}).fetchone()
        if shared:
            return True
    if requester.fluxer_id and recipient.fluxer_id:
        shared = db.execute(text(
            "SELECT 1 FROM web_fluxer_members a "
            "JOIN web_fluxer_members b ON b.guild_id=a.guild_id "
            "WHERE a.user_id=:requester AND b.user_id=:recipient "
            "AND a.left_at IS NULL AND b.left_at IS NULL LIMIT 1"
        ), {"requester": str(requester.fluxer_id), "recipient": str(recipient.fluxer_id)}).fetchone()
        if shared:
            return True
    return False


def _conversation(db, first_id, second_id):
    first_id, second_id = sorted((int(first_id), int(second_id)))
    row = db.query(WebDMConversation).filter_by(
        user_a_id=first_id, user_b_id=second_id,
    ).first()
    if row:
        return row
    now = int(time.time())
    row = WebDMConversation(
        user_a_id=first_id, user_b_id=second_id,
        last_message_at=now, created_at=now,
    )
    db.add(row)
    db.flush()
    return row


def _questlog_dm(db, play_request, sender, recipient, message):
    conversation = _conversation(db, sender.id, recipient.id)
    now = int(time.time())
    encrypted = encrypt_token(message[:2000])
    db.add(WebDMMessage(
        conversation_id=conversation.id,
        sender_id=sender.id,
        ciphertext_for_recipient=encrypted,
        ciphertext_for_sender=encrypted,
        ephemeral_pubkey=STANDARD_MESSAGE_MARKER,
        iv_recipient="-",
        iv_sender="-",
        is_deleted=False,
        created_at=now,
    ))
    conversation.last_message_at = now
    state = db.query(WebDMReadState).filter_by(
        conversation_id=conversation.id, user_id=sender.id,
    ).first()
    if state:
        state.last_read_at = now
    else:
        db.add(WebDMReadState(
            conversation_id=conversation.id, user_id=sender.id, last_read_at=now,
        ))


def _platform_payload(play_request, actor, recipient, event):
    detail_url = f"{PUBLIC_URL}/play-together/requests/{play_request.public_token}/"
    actor_name = _display_name(actor)
    if event == "new":
        title = f"{actor_name} wants to play {play_request.game_name}"
        description = play_request.note or "Open QuestLog to accept, decline, or turn this into a group."
    elif event == "accepted":
        title = f"{actor_name} accepted your join request"
        description = f"Your request to play {play_request.game_name} was accepted."
    elif event == "lfg_created":
        title = f"A {play_request.game_name} group is ready"
        description = f"{actor_name} created a Play Together group from your request."
    else:
        title = f"Play Together request updated"
        description = f"Your request for {play_request.game_name} is now {play_request.status}."
    return {
        "action": "dm_user",
        "title": title[:256],
        "description": description[:500],
        "url": detail_url,
        "color": 0x57F287,
        "fields": [{"name": "QuestLog", "value": f"[Open request]({detail_url})", "inline": False}],
        "footer": "Play Together - Powered by QuestLog",
    }


def _queue_platform_dm(db, platform, external_user_id, payload, now):
    if not external_user_id:
        return
    table = "discord_pending_broadcasts" if platform == "discord" else "fluxer_pending_broadcasts"
    payload = dict(payload, target_user_id=str(external_user_id))
    db.execute(text(
        f"INSERT INTO {table} (guild_id, channel_id, payload, created_at) "
        "VALUES (0, 0, :payload, :created_at)"
    ), {"payload": json.dumps(payload, separators=(",", ":")), "created_at": now})


def deliver_request_notifications(db, play_request, actor, recipient, event="new"):
    """Deliver selected channels. One request remains canonical across all copies."""
    now = int(time.time())
    detail_url = f"{PUBLIC_URL}/play-together/requests/{play_request.public_token}/"
    if event == "new":
        ql_message = (
            f"{_display_name(actor)} wants to join you in {play_request.game_name}."
            f"\n{play_request.note}" if play_request.note else
            f"{_display_name(actor)} wants to join you in {play_request.game_name}."
        )
        ql_message += f"\nOpen request: {detail_url}"
    elif event == "accepted":
        ql_message = f"{_display_name(actor)} accepted your request to play {play_request.game_name}.\n{detail_url}"
    elif event == "lfg_created":
        ql_message = f"{_display_name(actor)} created a {play_request.game_name} group from your request.\n{detail_url}"
    else:
        ql_message = f"Your {play_request.game_name} request is now {play_request.status}.\n{detail_url}"

    # The site notification is the durable fallback when a platform refuses
    # bot DMs. The preference controls whether a full QuestLog DM is also made.
    create_notification(
        db, recipient.id, actor.id, "play_together", "play_request",
        play_request.id, ql_message[:500],
    )
    if recipient.notify_play_together_questlog:
        _questlog_dm(db, play_request, actor, recipient, ql_message)
    payload = _platform_payload(play_request, actor, recipient, event)
    if recipient.notify_play_together_discord and recipient.discord_id:
        _queue_platform_dm(db, "discord", recipient.discord_id, payload, now)
    if recipient.notify_play_together_fluxer and recipient.fluxer_id:
        _queue_platform_dm(db, "fluxer", recipient.fluxer_id, payload, now)


def create_play_request(db, requester, recipient, *, game_name, steam_appid, session_started_at, note=""):
    now = int(time.time())
    game_name = clean_game_name(game_name)
    try:
        session_started_at = int(session_started_at)
        steam_appid = int(steam_appid) if steam_appid else None
    except (TypeError, ValueError):
        raise PlayTogetherError("invalid_session", "This game session is invalid.")
    if requester.id == recipient.id:
        raise PlayTogetherError("invalid_recipient", "You cannot request to join yourself.")
    if is_blocked(db, requester.id, recipient.id):
        raise PlayTogetherError("blocked", "This request is not available.", 403)
    if not recipient.allow_play_together_requests:
        raise PlayTogetherError("requests_disabled", "This player is not accepting join requests.", 403)
    if not _share_community_scope(db, requester, recipient):
        raise PlayTogetherError("not_in_scope", "Join requests are limited to friends and shared communities.", 403)
    if (
        not game_name
        or recipient.current_game != game_name
        or int(recipient.current_game_started_at or 0) != session_started_at
        or (steam_appid and int(recipient.current_game_appid or 0) != steam_appid)
    ):
        raise PlayTogetherError("session_ended", "This player is no longer in that game session.", 409)

    existing = db.query(WebPlayTogetherRequest).filter(
        WebPlayTogetherRequest.requester_id == requester.id,
        WebPlayTogetherRequest.recipient_id == recipient.id,
        WebPlayTogetherRequest.session_started_at == session_started_at,
        WebPlayTogetherRequest.status == "pending",
        WebPlayTogetherRequest.expires_at > now,
    ).first()
    if existing:
        return existing, False
    recent_count = db.query(WebPlayTogetherRequest.id).filter(
        WebPlayTogetherRequest.requester_id == requester.id,
        WebPlayTogetherRequest.created_at >= now - 3600,
    ).count()
    if recent_count >= 10:
        raise PlayTogetherError("rate_limited", "Too many recent join requests. Try again later.", 429)

    play_request = WebPlayTogetherRequest(
        public_token=secrets.token_urlsafe(24),
        requester_id=requester.id,
        recipient_id=recipient.id,
        game_name=game_name,
        steam_appid=steam_appid,
        session_started_at=session_started_at,
        note=clean_note(note) or None,
        status="pending",
        created_at=now,
        expires_at=now + REQUEST_TTL_SECONDS,
    )
    db.add(play_request)
    db.flush()
    deliver_request_notifications(db, play_request, requester, recipient, "new")
    return play_request, True


def load_visible_request(db, token, viewer_id, *, lock=False):
    query = db.query(WebPlayTogetherRequest).filter_by(public_token=str(token or "")[:48])
    if lock:
        query = query.with_for_update()
    row = query.first()
    if not row or int(viewer_id) not in (row.requester_id, row.recipient_id):
        raise PlayTogetherError("not_found", "Join request not found.", 404)
    if row.status == "pending" and row.expires_at <= int(time.time()):
        row.status = "expired"
        row.responded_at = int(time.time())
    return row


def respond_to_request(db, play_request, actor, action):
    if play_request.recipient_id != actor.id:
        raise PlayTogetherError("forbidden", "Only the invited player can respond.", 403)
    if play_request.status != "pending":
        raise PlayTogetherError("already_resolved", "This request has already been resolved.", 409)
    if play_request.expires_at <= int(time.time()):
        play_request.status = "expired"
        play_request.responded_at = int(time.time())
        return play_request
    if action not in {"accept", "decline"}:
        raise PlayTogetherError("invalid_action", "Choose accept or decline.")
    play_request.status = "accepted" if action == "accept" else "declined"
    play_request.responded_at = int(time.time())
    requester = db.query(WebUser).filter_by(id=play_request.requester_id).first()
    if requester:
        deliver_request_notifications(
            db, play_request, actor, requester,
            "accepted" if action == "accept" else "declined",
        )
    return play_request


def attach_request_to_lfg(db, token, actor, group):
    """Resolve a pending request by creating a host-owned LFG and joining its requester."""
    from .lfg_service import join_group

    play_request = db.query(WebPlayTogetherRequest).filter_by(
        public_token=str(token or "")[:48],
    ).with_for_update().first()
    if not play_request or play_request.recipient_id != actor.id:
        raise PlayTogetherError("invalid_play_request", "This join request cannot create that group.", 403)
    if play_request.status != "pending" or play_request.expires_at <= int(time.time()):
        raise PlayTogetherError("request_unavailable", "This join request is no longer pending.", 409)
    if clean_game_name(group.game_name).casefold() != play_request.game_name.casefold():
        raise PlayTogetherError("game_mismatch", "The group must use the requested game.", 409)
    requester = db.query(WebUser).filter_by(
        id=play_request.requester_id, is_banned=False, is_disabled=False,
    ).first()
    if not requester or is_blocked(db, requester.id, actor.id):
        raise PlayTogetherError("requester_unavailable", "The requesting player is unavailable.", 409)
    join_group(db, requester, group.id, {})
    play_request.status = "lfg_created"
    play_request.lfg_group_id = group.id
    play_request.responded_at = int(time.time())
    deliver_request_notifications(db, play_request, actor, requester, "lfg_created")
    return play_request
