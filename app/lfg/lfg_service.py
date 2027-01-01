"""Canonical QuestLog LFG domain operations.

This module owns LFG validation and state transitions. Django views, first-party
API clients, and platform adapters should call these functions instead of
writing ``web_lfg_groups`` or ``web_lfg_members`` directly.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import and_, case, func, or_

from app.questlog_web.game_artwork import normalize_game_artwork_url
from app.questlog_web.helpers import generate_post_public_id, sanitize_text, safe_int
from app.questlog_web.content_moderation import detect_executable_markup
from .models import (
    WebCommunity,
    WebCommunityMember,
    WebCommunityPost,
    WebLFGGroup,
    WebLFGMember,
    WebPost,
    WebUser,
)
from .lfg_schema import (
    LFGSchemaError,
    load_group_schema_snapshot,
    load_group_schema_snapshots,
    resolve_lfg_schema,
    save_group_schema_snapshot,
    validate_field_values,
)


ACTIVE_STATUSES = {"open", "full", "started"}
TERMINAL_STATUSES = {"completed", "cancelled", "closed", "archived"}
PUBLIC_STATUSES = {"open", "full"}
VALID_TRANSITIONS = {
    "open": {"started", "completed", "cancelled"},
    "full": {"started", "completed", "cancelled"},
    "started": {"completed", "cancelled"},
}
INVITE_DOMAINS = {
    "discord.gg",
    "discord.com",
    "fluxer.gg",
    "fluxer.app",
    "rootapp.gg",
    "teamspeak.com",
}
GAMING_PLATFORMS = {
    "pc": "PC",
    "playstation": "PlayStation",
    "xbox": "Xbox",
    "switch": "Nintendo Switch",
    "mobile": "Mobile",
    "cross-platform": "Cross-platform",
    "other": "Other",
}
COMMUNICATION_PREFERENCES = {
    "voice_required": "Voice required",
    "voice_optional": "Voice optional",
    "text_only": "Text only",
    "no_preference": "No preference",
}
LFG_FEED_WINDOW_SECONDS = 7 * 86400


def lfg_feed_expires_at(group):
    published_at = int(
        getattr(group, "feed_published_at", None)
        or getattr(group, "created_at", 0)
        or 0
    )
    return published_at + LFG_FEED_WINDOW_SECONDS


def lfg_feed_is_active(group, *, now=None):
    now = int(now or time.time())
    return bool(
        group.status in ACTIVE_STATUSES
        and int(
            getattr(group, "feed_published_at", None)
            or getattr(group, "created_at", 0)
            or 0
        )
        and lfg_feed_expires_at(group) > now
    )


class LFGError(Exception):
    """A safe domain error that API and web views may expose to a caller."""

    def __init__(self, code: str, message: str, status: int = 400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


@dataclass(frozen=True)
class LFGMutation:
    group: WebLFGGroup
    previous_status: str | None = None
    became_full: bool = False
    reopened: bool = False
    completion_reward_eligible: bool = False
    unchanged: bool = False


def _clean_text(value: Any, maximum: int, required=False, label="Value"):
    cleaned = sanitize_text(str(value or "").strip(), max_length=maximum)
    if required and not cleaned:
        raise LFGError("validation_error", f"{label} is required", 400, {"field": label.lower()})
    return cleaned or None


def _clean_selections(value):
    if not isinstance(value, dict):
        return {}
    cleaned = {}
    for key, selection in value.items():
        if not isinstance(key, str):
            continue
        safe_key = sanitize_text(key, max_length=80)
        if not safe_key:
            continue
        if isinstance(selection, list):
            cleaned[safe_key] = [
                sanitize_text(str(item), max_length=200)
                for item in selection[:20]
                if isinstance(item, (str, int, float))
            ]
        elif isinstance(selection, (str, int, float, bool)):
            cleaned[safe_key] = sanitize_text(str(selection), max_length=200)
    return cleaned


def _clean_role_schema(value):
    if not value:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            raise LFGError("validation_error", "Role schema must be valid JSON", 400)
    if not isinstance(value, list):
        raise LFGError("validation_error", "Role schema must be a list", 400)
    cleaned = []
    for item in value[:12]:
        if not isinstance(item, dict):
            continue
        cleaned.append({
            "slot": _clean_text(item.get("slot"), 40) or f"role_{len(cleaned) + 1}",
            "label": _clean_text(item.get("label"), 60) or "Role",
            "color": _clean_text(item.get("color"), 30) or "indigo",
            "icon": _clean_text(item.get("icon"), 50) or "user",
        })
    return json.dumps(cleaned) if cleaned else None


def _safe_json(value, fallback):
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _clean_link(value):
    if not value:
        return None
    value = str(value).strip()[:500]
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    host = parsed.hostname.lower().lstrip("www.")
    if not any(host == domain or host.endswith("." + domain) for domain in INVITE_DOMAINS):
        return None
    return value


def _choice(value, choices, *, field, default=None):
    normalized = str(value or "").strip().casefold()
    if not normalized:
        return default
    if normalized not in choices:
        raise LFGError(
            "validation_error",
            f"Choose a valid {field.replace('_', ' ')}",
            400,
            {"field": field},
        )
    return normalized


def _group_experience_payload(payload):
    """Validate player-facing platform and communication expectations."""
    gaming_platform = _choice(
        payload.get("gaming_platform"),
        GAMING_PLATFORMS,
        field="gaming_platform",
    )
    communication = _choice(
        payload.get("communication_preference"),
        COMMUNICATION_PREFERENCES,
        field="communication_preference",
        default="no_preference",
    )
    voice_service = _clean_text(
        payload.get("voice_service") or payload.get("voice_platform"),
        50,
    )
    if communication == "voice_required" and not voice_service:
        raise LFGError(
            "validation_error",
            "Choose the voice service players are required to use",
            400,
            {"field": "voice_service"},
        )
    return {
        "gaming_platform": gaming_platform,
        "voice_service": voice_service,
        "communication_preference": communication,
    }


def group_experience(group, snapshot=None):
    """Read canonical expectations with a legacy voice-field fallback."""
    values = (snapshot or {}).get("group_values") or {}
    stored = values.get("_questlog_play_together") or {}
    if not isinstance(stored, dict):
        stored = {}
    gaming_key = str(stored.get("gaming_platform") or "").casefold()
    communication_key = str(
        stored.get("communication_preference") or "no_preference"
    ).casefold()
    voice_service = (
        stored.get("voice_service") or group.voice_platform or None
    )
    return {
        "gaming_platform": gaming_key or None,
        "gaming_platform_label": GAMING_PLATFORMS.get(gaming_key),
        "voice_service": voice_service,
        "communication_preference": communication_key,
        "communication_label": COMMUNICATION_PREFERENCES.get(
            communication_key,
            COMMUNICATION_PREFERENCES["no_preference"],
        ),
    }


def group_experience_map(db, groups):
    """Resolve experience metadata for a list without per-group queries."""
    groups = list(groups)
    snapshots = load_group_schema_snapshots(db, [group.id for group in groups])
    return {
        group.id: group_experience(group, snapshots.get(group.id))
        for group in groups
    }


def _group_post_value(value):
    if isinstance(value, list):
        return ", ".join(str(item) for item in value if item not in (None, ""))
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value or "").strip()


def build_group_post_payload(db, group, *, snapshot=None, member_selections=None,
                             community=None, viewer=None, now=None):
    """Build the single player-facing representation used by feed and wall cards."""
    snapshot = snapshot or load_group_schema_snapshot(db, group.id) or {}
    schema = snapshot.get("schema") or {}
    group_values = dict(snapshot.get("group_values") or {})
    group_values.pop("_questlog_play_together", None)
    label_by_key = {}
    for field in list(schema.get("group_fields") or []) + list(schema.get("member_fields") or []):
        key = str(field.get("key") or "").strip()
        if key:
            label_by_key[key] = str(field.get("label") or key).strip()

    tags = []
    seen = set()
    for values in (group_values, member_selections or {}):
        for key, value in values.items():
            rendered = _group_post_value(value)
            if not rendered:
                continue
            label = label_by_key.get(str(key), str(key).replace("-", " ").replace("_", " ").title())
            identity = (label.casefold(), rendered.casefold())
            if identity in seen:
                continue
            seen.add(identity)
            tags.append({"label": label[:80], "value": rendered[:200]})

    experience = group_experience(group, snapshot)
    role_needs = []
    for label, value in (
        ("Tank", group.tanks_needed),
        ("Healer", group.healers_needed),
        ("DPS", group.dps_needed),
        ("Support", group.support_needed),
    ):
        if group.use_roles and value:
            role_needs.append({"label": label, "count": int(value)})

    community = community or getattr(group, "community", None)
    group_url = f"/lfg/{group.share_token or group.id}/"
    now = int(now or time.time())
    feed_active = lfg_feed_is_active(group, now=now)
    return {
        "type": "lfg_group",
        "group_id": group.id,
        "url": group_url,
        "title": group.title,
        "description": group.description or "",
        "game_name": group.game_name,
        "image_url": normalize_game_artwork_url(
            group.game_image_url, name=group.game_name,
        ) or "",
        "status": group.status or "open",
        "scheduled_time": group.scheduled_time,
        "duration_hours": group.duration_hours,
        "timezone": group.timezone or "",
        "current_size": int(group.current_size or 1),
        "group_size": int(group.group_size or 1),
        "openings": max(0, int(group.group_size or 1) - int(group.current_size or 1)),
        "gaming_platform": experience.get("gaming_platform_label") or "Platform not specified",
        "communication": experience.get("communication_label") or "No preference",
        "voice_service": experience.get("voice_service") or "",
        "tags": tags,
        "role_needs": role_needs,
        "community": {
            "id": community.id,
            "name": community.name,
        } if community else None,
        "feed_published_at": int(
            getattr(group, "feed_published_at", None)
            or getattr(group, "created_at", 0)
            or 0
        ),
        "feed_expires_at": lfg_feed_expires_at(group),
        "feed_is_active": feed_active,
        "can_repost_to_feed": bool(
            not feed_active
            and group.status in ACTIVE_STATUSES
            and _actor_can_manage(viewer, group)
        ),
    }


def build_group_post_payload_map(db, groups, *, viewer=None, now=None):
    """Build identical LFG cards for every list surface without N+1 reads."""
    groups = list(groups)
    if not groups:
        return {}
    group_ids = [group.id for group in groups]
    snapshots = load_group_schema_snapshots(db, group_ids)
    community_ids = {
        group.community_id for group in groups
        if getattr(group, "community_id", None)
    }
    communities = {
        community.id: community
        for community in db.query(WebCommunity).filter(
            WebCommunity.id.in_(community_ids),
        ).all()
    } if community_ids else {}
    creator_rows = db.query(
        WebLFGMember.group_id,
        WebLFGMember.selections,
    ).filter(
        WebLFGMember.group_id.in_(group_ids),
        WebLFGMember.is_creator == True,
        WebLFGMember.status == "joined",
    ).all()
    creator_selections = {}
    for group_id, raw in creator_rows:
        value = _safe_json(raw, {})
        creator_selections[group_id] = value if isinstance(value, dict) else {}
    return {
        group.id: build_group_post_payload(
            db,
            group,
            snapshot=snapshots.get(group.id) or {
                "schema": {},
                "group_values": {},
            },
            member_selections=creator_selections.get(group.id),
            community=communities.get(getattr(group, "community_id", None)),
            viewer=viewer,
            now=now,
        )
        for group in groups
    }


def _group_post_content(group_payload):
    """Keep wall posts useful even in clients that do not render the rich card."""
    lines = [
        f"Started a Play Together group: {group_payload['title']}",
        group_payload["game_name"],
    ]
    if group_payload.get("description"):
        lines.extend(("", group_payload["description"]))
    if group_payload.get("scheduled_time"):
        from datetime import datetime, timezone
        starts = datetime.fromtimestamp(
            int(group_payload["scheduled_time"]), tz=timezone.utc,
        ).strftime("%a, %b %-d at %-I:%M %p UTC")
    else:
        starts = "Playing now or flexible"
    if group_payload.get("duration_hours"):
        starts += f" ({group_payload['duration_hours']}h)"
    lines.extend((
        "",
        f"When: {starts}",
        f"Platform: {group_payload['gaming_platform']}",
        f"Openings: {group_payload['openings']}",
        f"Communication: {group_payload['communication']}"
        + (f" via {group_payload['voice_service']}" if group_payload.get("voice_service") else ""),
    ))
    for tag in group_payload.get("tags") or []:
        lines.append(f"{tag['label']}: {tag['value']}")
    if group_payload.get("role_needs"):
        roles = ", ".join(
            f"{role['count']} {role['label']}" for role in group_payload["role_needs"]
        )
        lines.append(f"Roles needed: {roles}")
    lines.extend(("", f"Open group: https://questlog.casual-heroes.com{group_payload['url']}"))
    return "\n".join(lines)[:2000]


def publish_group_creation_post(db, actor, group, *, snapshot=None,
                                member_selections=None, community=None):
    """Publish exactly one creation post to the appropriate QuestLog surface."""
    if not getattr(group, "feed_published_at", None):
        group.feed_published_at = group.created_at
    payload = build_group_post_payload(
        db,
        group,
        snapshot=snapshot,
        member_selections=member_selections,
        community=community,
    )
    content = _group_post_content(payload)
    if community:
        post = WebCommunityPost(
            community_id=community.id,
            author_id=actor.id,
            content=content,
            game_tag_name=group.game_name,
            lfg_group_id=group.id,
            is_pinned=False,
            is_deleted=False,
            like_count=0,
            reply_count=0,
            created_at=group.created_at,
            updated_at=group.created_at,
        )
    else:
        post = WebPost(
            author_id=actor.id,
            public_id=generate_post_public_id(),
            content=content,
            post_type="lfg_group",
            lfg_group_id=group.id,
            game_tag_name=group.game_name,
            link_preview=json.dumps(payload, separators=(",", ":")),
            is_pinned=False,
            is_deleted=False,
            is_hidden=False,
            like_count=0,
            comment_count=0,
            repost_count=0,
            created_at=group.created_at,
            updated_at=group.created_at,
        )
    db.add(post)
    return post


def _actor_can_manage(actor, group):
    return bool(
        actor
        and (
            group.creator_id == actor.id
            or getattr(actor, "is_admin", False)
            or getattr(actor, "is_mod", False)
        )
    )


def hide_group_activity_posts(db, group_id, *, now=None):
    """Remove terminal groups from social/community activity surfaces."""
    now = int(now or time.time())
    db.query(WebPost).filter(
        WebPost.lfg_group_id == group_id,
        WebPost.post_type == "lfg_group",
    ).update({WebPost.is_deleted: True, WebPost.updated_at: now}, synchronize_session=False)
    db.query(WebCommunityPost).filter(
        WebCommunityPost.lfg_group_id == group_id,
        WebCommunityPost.community_id.is_not(None),
        WebCommunityPost.parent_id.is_(None),
    ).update({
        WebCommunityPost.is_deleted: True,
        WebCommunityPost.updated_at: now,
    }, synchronize_session=False)


def repost_group_to_feed(db, actor, identifier, *, now=None):
    """Reactivate an archive or restart an active group's promotion window."""
    group = get_group(db, identifier, lock=True)
    if not _actor_can_manage(actor, group):
        raise LFGError("not_group_manager", "Only the group creator can repost it", 403)
    archived = group.status in {"archived", "closed"}
    if group.status not in ACTIVE_STATUSES and not archived:
        raise LFGError("lfg_closed", "Completed or cancelled groups cannot be reposted", 409)
    now = int(now or time.time())
    if lfg_feed_is_active(group, now=now):
        raise LFGError("feed_promotion_active", "This group is already active in the feed", 409)
    if archived:
        group.status = (
            "full"
            if int(group.current_size or 0) >= int(group.group_size or 1)
            else "open"
        )
    group.feed_published_at = now
    group.updated_at = now
    payload = build_group_post_payload(db, group, viewer=actor, now=now)
    regular_updated = db.query(WebPost).filter(
        WebPost.lfg_group_id == group.id,
        WebPost.post_type == "lfg_group",
    ).update({
        WebPost.is_deleted: False,
        WebPost.link_preview: json.dumps(payload, separators=(",", ":")),
        WebPost.created_at: now,
        WebPost.updated_at: now,
    }, synchronize_session=False)
    community_updated = db.query(WebCommunityPost).filter(
        WebCommunityPost.lfg_group_id == group.id,
        WebCommunityPost.community_id.is_not(None),
        WebCommunityPost.parent_id.is_(None),
    ).update({
        WebCommunityPost.is_deleted: False,
        WebCommunityPost.created_at: now,
        WebCommunityPost.updated_at: now,
    }, synchronize_session=False)
    if not regular_updated and not community_updated:
        activity_post = publish_group_creation_post(
            db,
            actor,
            group,
            community=getattr(group, "community", None),
        )
        activity_post.created_at = now
        activity_post.updated_at = now
    return group


def _community_ids(db, community):
    if not community.community_group_id:
        return [community.id]
    rows = db.query(WebCommunity.id).filter(
        WebCommunity.community_group_id == community.community_group_id,
        WebCommunity.is_active == True,
    ).all()
    return [row[0] for row in rows] or [community.id]


def can_create_community_group(db, actor, community):
    """Only owners and members may create LFGs under this logical group."""
    if not actor or not community.is_active or community.is_banned:
        return False
    ids = _community_ids(db, community)
    if db.query(WebCommunity.id).filter(
        WebCommunity.id.in_(ids), WebCommunity.owner_id == actor.id,
        WebCommunity.is_banned.is_(False),
    ).first():
        return True
    return db.query(WebCommunityMember.id).join(
        WebCommunity, WebCommunity.id == WebCommunityMember.community_id,
    ).filter(
        WebCommunityMember.community_id.in_(ids), WebCommunityMember.user_id == actor.id,
        WebCommunity.is_banned.is_(False),
    ).first() is not None


def require_community_creation_access(db, actor, community_id):
    if not community_id:
        return None
    community = db.query(WebCommunity).filter_by(
        id=community_id,
        is_active=True,
        is_banned=False,
    ).first()
    if not community:
        raise LFGError("community_not_found", "Community not found", 404)
    if not can_create_community_group(db, actor, community):
        raise LFGError(
            "community_membership_required",
            "You must belong to that community to post an LFG there",
            403,
        )
    return community


def _new_share_token(db):
    token = generate_post_public_id()
    while db.query(WebLFGGroup.id).filter_by(share_token=token).first():
        token = generate_post_public_id()
    return token


def create_group(db, actor, payload, *, origin=None, publish_activity=False):
    """Create one canonical LFG and its creator membership row."""
    if not actor:
        raise LFGError("authentication_required", "Login required", 401)
    if any(
        detect_executable_markup(payload.get(field))
        for field in ("game_name", "title", "description")
    ):
        raise LFGError(
            "content_security_rejected",
            "This group was removed because it contained executable web markup.",
            422,
        )
    game_name = _clean_text(payload.get("game_name"), 200, True, "Game name")
    title = _clean_text(payload.get("title"), 200, True, "Group title")
    group_size = safe_int(payload.get("group_size"), default=4, min_val=2, max_val=40)
    if not 2 <= group_size <= 40:
        raise LFGError(
            "validation_error",
            "Group size must be between 2 and 40",
            400,
            {"field": "group_size"},
        )
    community_id = safe_int(payload.get("community_id"), default=None, min_val=1)
    community = require_community_creation_access(db, actor, community_id)
    resolved_schema = resolve_lfg_schema(db, game_name, community.id if community else None)
    try:
        member_selections, group_values = validate_field_values(
            resolved_schema.schema,
            _clean_selections(payload.get("selections")),
        )
    except LFGSchemaError as error:
        raise LFGError("invalid_lfg_setup", str(error), 400, {"field": "selections"})
    experience = _group_experience_payload(payload)
    group_values["_questlog_play_together"] = experience
    now = int(time.time())
    origin = origin or {}
    group = WebLFGGroup(
        creator_id=actor.id,
        community_id=community.id if community else None,
        title=title,
        description=_clean_text(payload.get("description"), 2000),
        game_name=game_name,
        game_id=_clean_text(payload.get("game_id"), 50),
        game_image_url=normalize_game_artwork_url(
            payload.get("game_image_url"), name=game_name,
        ) or None,
        group_size=group_size,
        current_size=1,
        use_roles=bool(payload.get("use_roles", False)),
        tanks_needed=safe_int(payload.get("tanks_needed"), default=0, min_val=0, max_val=40),
        healers_needed=safe_int(payload.get("healers_needed"), default=0, min_val=0, max_val=40),
        dps_needed=safe_int(payload.get("dps_needed"), default=0, min_val=0, max_val=40),
        support_needed=safe_int(payload.get("support_needed"), default=0, min_val=0, max_val=40),
        role_schema=_clean_role_schema(payload.get("role_schema")),
        scheduled_time=safe_int(
            payload.get("scheduled_time"), default=None, min_val=0, max_val=9999999999
        ),
        duration_hours=safe_int(payload.get("duration_hours"), default=None, min_val=1, max_val=24),
        timezone=_clean_text(payload.get("timezone"), 50),
        voice_platform=experience["voice_service"],
        voice_link=_clean_link(payload.get("voice_link")),
        server_invite_link=_clean_link(payload.get("server_invite_link")),
        status="open",
        allow_network_discovery=bool(payload.get("allow_network_discovery", False)),
        origin_platform=_clean_text(origin.get("platform"), 20),
        origin_group_id=safe_int(origin.get("group_id"), default=None, min_val=1),
        origin_guild_id=_clean_text(origin.get("guild_id"), 64),
        origin_guild_name=_clean_text(origin.get("guild_name"), 200),
        share_token=_new_share_token(db),
        created_at=now,
        updated_at=now,
    )
    db.add(group)
    db.flush()
    snapshot_saved = save_group_schema_snapshot(
        db, group.id, resolved_schema, group_values,
    )
    experience_requested = any(
        field in payload
        for field in (
            "gaming_platform", "communication_preference", "voice_service",
        )
    )
    if not snapshot_saved and experience_requested:
        raise LFGError(
            "lfg_configuration_unavailable",
            "Group configuration storage is temporarily unavailable",
            503,
        )
    db.add(WebLFGMember(
        group_id=group.id,
        user_id=actor.id,
        role=_clean_text(payload.get("selected_role") or payload.get("role"), 100),
        selections=json.dumps(member_selections) if member_selections else None,
        is_creator=True,
        is_co_leader=False,
        status="joined",
        joined_at=now,
    ))
    if publish_activity:
        publish_group_creation_post(
            db,
            actor,
            group,
            snapshot={
                "schema": resolved_schema.schema,
                "group_values": group_values,
            },
            member_selections=member_selections,
            community=community,
        )
    return group


def get_group(db, identifier, *, lock=False):
    query = db.query(WebLFGGroup)
    if lock:
        query = query.with_for_update()
    if isinstance(identifier, int) or str(identifier).isdigit():
        group = query.filter(WebLFGGroup.id == int(identifier)).first()
    else:
        token = str(identifier or "")[:32]
        group = query.filter(WebLFGGroup.share_token == token).first()
    if not group:
        raise LFGError("lfg_not_found", "LFG group not found", 404)
    return group


def join_group(db, actor, identifier, payload=None):
    payload = payload or {}
    group = get_group(db, identifier, lock=True)
    if group.status != "open":
        raise LFGError("lfg_not_open", "Group is not open for joining", 409)
    if group.current_size >= group.group_size:
        raise LFGError("lfg_full", "Group is full", 409)
    member = db.query(WebLFGMember).filter_by(group_id=group.id, user_id=actor.id).first()
    if member and member.status == "joined":
        raise LFGError("already_joined", "You are already in this group", 409)
    now = int(time.time())
    role = _clean_text(payload.get("role"), 100)
    snapshot = load_group_schema_snapshot(db, group.id)
    schema = snapshot["schema"] if snapshot else resolve_lfg_schema(db, group.game_name, group.community_id).schema
    try:
        selections, _ = validate_field_values(
            schema, _clean_selections(payload.get("selections")), include_group=False
        )
    except LFGSchemaError as error:
        raise LFGError("invalid_lfg_setup", str(error), 400, {"field": "selections"})
    if member:
        member.status = "joined"
        member.left_at = None
        member.role = role
        member.selections = json.dumps(selections) if selections else None
        member.joined_at = now
    else:
        db.add(WebLFGMember(
            group_id=group.id,
            user_id=actor.id,
            role=role,
            selections=json.dumps(selections) if selections else None,
            is_creator=False,
            is_co_leader=False,
            status="joined",
            joined_at=now,
        ))
    previous = group.status
    group.current_size += 1
    became_full = group.current_size >= group.group_size
    if became_full:
        group.status = "full"
    group.updated_at = now
    return LFGMutation(group, previous_status=previous, became_full=became_full)


def leave_group(db, actor, identifier, *, allow_creator=False):
    group = get_group(db, identifier, lock=True)
    member = db.query(WebLFGMember).filter_by(
        group_id=group.id,
        user_id=actor.id,
        status="joined",
    ).first()
    if not member:
        raise LFGError("not_a_member", "You are not in this group", 409)
    if member.is_creator and not allow_creator:
        raise LFGError(
            "creator_cannot_leave",
            "Creators cannot leave their own group - cancel it instead",
            409,
        )
    now = int(time.time())
    previous = group.status
    member.status = "left"
    member.left_at = now
    minimum = 0 if allow_creator and member.is_creator else 1
    group.current_size = max(minimum, group.current_size - 1)
    reopened = group.status == "full"
    if reopened:
        group.status = "open"
    group.updated_at = now
    return LFGMutation(group, previous_status=previous, reopened=reopened)


def remove_member(db, actor, identifier, target_user_id):
    """Remove one joined member as the creator or a co-leader."""
    group = get_group(db, identifier, lock=True)
    manager = db.query(WebLFGMember).filter_by(
        group_id=group.id,
        user_id=actor.id,
        status="joined",
    ).first()
    if not manager or (not manager.is_creator and not manager.is_co_leader):
        raise LFGError(
            "not_group_manager",
            "Only the group creator or a co-leader can remove members",
            403,
        )
    target = db.query(WebLFGMember).filter_by(
        group_id=group.id,
        user_id=target_user_id,
        status="joined",
    ).first()
    if not target:
        raise LFGError("member_not_found", "Member not found", 404)
    if target.is_creator:
        raise LFGError("cannot_remove_creator", "The group creator cannot be removed", 409)
    now = int(time.time())
    previous = group.status
    target.status = "kicked"
    target.left_at = now
    group.current_size = max(1, group.current_size - 1)
    reopened = group.status == "full"
    if reopened:
        group.status = "open"
    group.updated_at = now
    return LFGMutation(group, previous_status=previous, reopened=reopened)


def set_co_leaders(db, actor, identifier, user_ids):
    """Replace the canonical group's co-leader set."""
    group = get_group(db, identifier, lock=True)
    if group.creator_id != actor.id and not getattr(actor, "is_admin", False):
        raise LFGError(
            "not_group_creator",
            "Only the group creator can choose co-leaders",
            403,
        )
    clean_ids = set()
    for value in user_ids or []:
        try:
            clean_ids.add(int(value))
        except (TypeError, ValueError):
            raise LFGError("validation_error", "Co-leader IDs must be integers", 400)
    members = db.query(WebLFGMember).filter_by(
        group_id=group.id,
        status="joined",
    ).all()
    joined_ids = {member.user_id for member in members if not member.is_creator}
    if clean_ids - joined_ids:
        raise LFGError(
            "member_not_found",
            "Every co-leader must already be a joined member",
            409,
        )
    for member in members:
        if not member.is_creator:
            member.is_co_leader = member.user_id in clean_ids
    group.updated_at = int(time.time())
    return group


def update_member(db, actor, identifier, payload):
    group = get_group(db, identifier)
    member = db.query(WebLFGMember).filter_by(
        group_id=group.id,
        user_id=actor.id,
        status="joined",
    ).first()
    if not member:
        raise LFGError("not_a_member", "You are not in this group", 409)
    member.role = _clean_text(payload.get("role"), 100)
    snapshot = load_group_schema_snapshot(db, group.id)
    schema = snapshot["schema"] if snapshot else resolve_lfg_schema(db, group.game_name, group.community_id).schema
    try:
        selections, _ = validate_field_values(
            schema, _clean_selections(payload.get("selections")), include_group=False
        )
    except LFGSchemaError as error:
        raise LFGError("invalid_lfg_setup", str(error), 400, {"field": "selections"})
    member.selections = json.dumps(selections) if selections else None
    group.updated_at = int(time.time())
    return group


def update_group(db, actor, identifier, payload):
    group = get_group(db, identifier, lock=True)
    if not _actor_can_manage(actor, group):
        raise LFGError("not_group_manager", "Only the group creator can edit it", 403)
    if group.status in TERMINAL_STATUSES:
        raise LFGError("lfg_closed", "A closed group cannot be edited", 409)
    if any(
        detect_executable_markup(payload.get(field))
        for field in ("title", "description") if field in payload
    ):
        raise LFGError(
            "content_security_rejected",
            "This update was removed because it contained executable web markup.",
            422,
        )
    if "title" in payload:
        group.title = _clean_text(payload.get("title"), 200, True, "Group title")
    if "description" in payload:
        group.description = _clean_text(payload.get("description"), 2000)
    if "group_size" in payload:
        size = safe_int(payload.get("group_size"), default=group.group_size, min_val=2, max_val=40)
        if size < group.current_size:
            raise LFGError(
                "group_size_too_small",
                f"Group size cannot be less than current member count ({group.current_size})",
                409,
            )
        group.group_size = size
        group.status = "full" if group.current_size >= size else "open"
    if "scheduled_time" in payload:
        group.scheduled_time = safe_int(
            payload.get("scheduled_time"), default=None, min_val=0, max_val=9999999999
        )
    if "use_roles" in payload:
        group.use_roles = bool(payload.get("use_roles"))
    if "tanks_needed" in payload:
        group.tanks_needed = safe_int(payload.get("tanks_needed"), default=0, min_val=0, max_val=40)
    if "healers_needed" in payload:
        group.healers_needed = safe_int(payload.get("healers_needed"), default=0, min_val=0, max_val=40)
    if "dps_needed" in payload:
        group.dps_needed = safe_int(payload.get("dps_needed"), default=0, min_val=0, max_val=40)
    if "support_needed" in payload:
        group.support_needed = safe_int(payload.get("support_needed"), default=0, min_val=0, max_val=40)
    if "role_schema" in payload:
        group.role_schema = _clean_role_schema(payload.get("role_schema"))
    if "duration_hours" in payload:
        group.duration_hours = safe_int(payload.get("duration_hours"), default=None, min_val=1, max_val=24)
    if "timezone" in payload:
        group.timezone = _clean_text(payload.get("timezone"), 50)
    if "voice_platform" in payload:
        group.voice_platform = _clean_text(payload.get("voice_platform"), 50)
    if "voice_link" in payload:
        group.voice_link = _clean_link(payload.get("voice_link"))
    if "server_invite_link" in payload:
        group.server_invite_link = _clean_link(payload.get("server_invite_link"))
    if "allow_network_discovery" in payload:
        group.allow_network_discovery = bool(payload.get("allow_network_discovery"))
    group.updated_at = int(time.time())
    return group


def transition_group(db, actor, identifier, target):
    target = str(target or "").strip().lower()
    if target not in {"started", "completed", "cancelled"}:
        raise LFGError(
            "invalid_transition",
            "Status must be started, completed, or cancelled",
            400,
        )
    group = get_group(db, identifier, lock=True)
    if not _actor_can_manage(actor, group):
        raise LFGError(
            "not_group_manager",
            "Only the group creator can change its status",
            403,
        )
    current = group.status or "open"
    if current in TERMINAL_STATUSES:
        if current == target:
            return LFGMutation(group, previous_status=current, unchanged=True)
        raise LFGError("lfg_closed", f"A {current} group cannot be changed", 409)
    if target not in VALID_TRANSITIONS.get(current, set()):
        raise LFGError("invalid_transition", f"Cannot change {current} to {target}", 409)
    reward = bool(
        target == "completed"
        and (current in {"full", "started"} or (group.current_size or 1) > 1)
    )
    now = int(time.time())
    group.status = target
    group.updated_at = now
    if target == "started" and not group.started_at:
        group.started_at = now
    if target == "completed":
        group.completed_at = now
        # A completed group is part of every participant's permanent QuestLog
        # history. This is a receipt only; Legacy points are awarded separately
        # by the authoritative progression service after eligibility checks.
        from app.questlog_web.legacy_history import record_legacy_history
        participants = db.query(WebLFGMember).filter(
            WebLFGMember.group_id == group.id,
            WebLFGMember.status.in_(["joined", "confirmed"]),
        ).all()
        for participant in participants:
            record_legacy_history(
                db,
                user_id=participant.user_id,
                record_type="lfg",
                source_type="lfg_group",
                source_id=str(group.id),
                title=("Led " if participant.is_creator else "Completed ") + group.title,
                summary=group.description,
                game_name=group.game_name,
                image_url=group.game_image_url,
                record_url=f"/lfg/{group.share_token or group.id}/",
                occurred_at=now,
                is_public=bool(group.allow_network_discovery),
            )
    if target in TERMINAL_STATUSES:
        hide_group_activity_posts(db, group.id, now=now)
    return LFGMutation(
        group,
        previous_status=current,
        completion_reward_eligible=reward,
    )


def group_archive_window_days(group, *, standard_days=7, long_session_days=14):
    """Return the retention window selected through Expected Duration."""
    try:
        duration_hours = int(getattr(group, "duration_hours", 0) or 0)
    except (TypeError, ValueError):
        duration_hours = 0
    return int(long_session_days) if duration_hours >= 6 else int(standard_days)


def archive_stale_groups(db, *, now=None, stale_days=7, long_session_days=14):
    """Archive open/full groups after their duration-based retention window."""
    now = int(now or time.time())
    groups = db.query(WebLFGGroup).filter(
        WebLFGGroup.status.in_(["open", "full", "closed"]),
    ).all()
    archived = []
    for group in groups:
        activity_started_at = int(
            getattr(group, "feed_published_at", None)
            or getattr(group, "created_at", 0)
            or 0
        )
        retention_days = group_archive_window_days(
            group,
            standard_days=max(1, int(stale_days)),
            long_session_days=max(1, int(long_session_days)),
        )
        stale_before = now - (retention_days * 86400)
        creation_window_expired = bool(
            activity_started_at and activity_started_at <= stale_before
        )
        legacy_closed = group.status == "closed"
        if creation_window_expired or legacy_closed:
            group.status = "archived"
            group.updated_at = now
            hide_group_activity_posts(db, group.id, now=now)
            archived.append(group)
    return archived


def _network_discovery_groups(query):
    return query.filter(WebLFGGroup.allow_network_discovery == True)


def list_forming_groups(db, *, game_names, blocked_ids, now, limit, title_query=''):
    """Like network discovery, restricted to open groups with upcoming slots."""
    query = _network_discovery_groups(db.query(WebLFGGroup)).join(
        WebUser, WebLFGGroup.creator_id == WebUser.id,
    ).outerjoin(WebCommunity, WebLFGGroup.community_id == WebCommunity.id).filter(
        WebLFGGroup.status == 'open',
        WebLFGGroup.current_size < WebLFGGroup.group_size,
        or_(WebLFGGroup.scheduled_time.is_(None), WebLFGGroup.scheduled_time >= now),
        func.lower(WebLFGGroup.game_name).in_(game_names),
        WebUser.is_banned == False,
        WebUser.is_disabled == False,
        WebUser.is_hidden == False,
        WebUser.allow_discovery == True,
        or_(WebLFGGroup.community_id.is_(None), and_(
            WebCommunity.is_active == True,
            WebCommunity.is_banned == False,
            WebCommunity.allow_discovery == True,
        )),
    )
    if blocked_ids:
        query = query.filter(~WebLFGGroup.creator_id.in_(blocked_ids))
    if title_query:
        query = query.filter(WebLFGGroup.title.icontains(title_query, autoescape=True))
    return query.order_by(
        case((WebLFGGroup.scheduled_time.is_(None), 1), else_=0),
        WebLFGGroup.scheduled_time.asc(),
        WebLFGGroup.created_at.desc(),
        WebLFGGroup.id.desc(),
    ).limit(limit).all()


def list_groups(db, *, actor=None, game=None, community_id=None, mine=False,
                limit=25, before=None):
    """Return canonical groups only. Platform compatibility rows never enter here."""
    query = db.query(WebLFGGroup)
    if mine:
        if not actor:
            raise LFGError("authentication_required", "Login required", 401)
        membership_ids = db.query(WebLFGMember.group_id).filter(
            WebLFGMember.user_id == actor.id,
            WebLFGMember.status == "joined",
        )
        query = query.filter(WebLFGGroup.id.in_(membership_ids))
    else:
        query = query.filter(WebLFGGroup.status.in_(PUBLIC_STATUSES))
        if community_id:
            community = db.query(WebCommunity).filter_by(id=community_id, is_active=True).first()
            if not community:
                raise LFGError("community_not_found", "Community not found", 404)
            query = query.filter(WebLFGGroup.community_id.in_(_community_ids(db, community)))
        else:
            query = _network_discovery_groups(query)
    if game:
        normalized = re.sub(r"\s+", " ", str(game).strip()).casefold()[:200]
        query = query.filter(WebLFGGroup.game_name.ilike(normalized))
    if before:
        before_created, before_id = before
        query = query.filter(or_(
            WebLFGGroup.created_at < before_created,
            and_(WebLFGGroup.created_at == before_created, WebLFGGroup.id < before_id),
        ))
    return query.order_by(
        WebLFGGroup.created_at.desc(), WebLFGGroup.id.desc()
    ).limit(limit + 1).all()


def serialize_group(db, group, *, viewer=None, include_members=True):
    members = []
    viewer_member = None
    if include_members:
        rows = db.query(WebLFGMember, WebUser).join(
            WebUser, WebLFGMember.user_id == WebUser.id
        ).filter(
            WebLFGMember.group_id == group.id,
            WebLFGMember.status == "joined",
        ).order_by(WebLFGMember.joined_at.asc()).all()
        for member, user in rows:
            if viewer and member.user_id == viewer.id:
                viewer_member = member
            members.append({
                "user_id": member.user_id,
                "username": user.username,
                "display_name": user.display_name or user.username,
                "avatar_url": user.avatar_url,
                "role": member.role,
                "selections": _safe_json(member.selections, {}),
                "is_creator": bool(member.is_creator),
                "is_co_leader": bool(member.is_co_leader),
                "joined_at": member.joined_at,
            })
    snapshot = load_group_schema_snapshot(db, group.id)
    if not snapshot:
        resolved = resolve_lfg_schema(db, group.game_name, group.community_id)
        snapshot = {
            "game_key": resolved.game_key,
            "version": int(resolved.schema.get("version") or 1),
            "schema": resolved.schema,
            "checksum": resolved.checksum,
            "resolved_from": resolved.resolved_from,
            "source_schema_id": resolved.source_schema_id,
            "group_values": {},
            "frozen": False,
        }
    experience = group_experience(group, snapshot)
    return {
        "id": group.id,
        "share_token": group.share_token,
        "title": group.title,
        "description": group.description,
        "game": {
            "name": group.game_name,
            "id": group.game_id,
            "image_url": normalize_game_artwork_url(
                group.game_image_url, name=group.game_name,
            ) or None,
        },
        "capacity": {"current": group.current_size, "maximum": group.group_size},
        "status": group.status,
        "scheduled_time": group.scheduled_time,
        "duration_hours": group.duration_hours,
        "timezone": group.timezone,
        "community_id": group.community_id,
        "network_visible": bool(group.allow_network_discovery),
        "voice": {"platform": group.voice_platform, "link": group.voice_link},
        "gaming_platform": experience["gaming_platform"],
        "gaming_platform_label": experience["gaming_platform_label"],
        "voice_service": experience["voice_service"],
        "communication_preference": experience["communication_preference"],
        "communication_label": experience["communication_label"],
        "roles": {
            "enabled": bool(group.use_roles),
            "tanks_needed": group.tanks_needed or 0,
            "healers_needed": group.healers_needed or 0,
            "dps_needed": group.dps_needed or 0,
            "support_needed": group.support_needed or 0,
            "schema": _safe_json(group.role_schema, []),
        },
        "configuration": snapshot,
        "origin": {
            "platform": group.origin_platform or "questlog",
            "group_id": group.origin_group_id,
            "guild_id": group.origin_guild_id,
            "guild_name": group.origin_guild_name,
        },
        "creator_id": group.creator_id,
        "members": members,
        "permissions": {
            "is_member": bool(viewer_member),
            "can_manage": _actor_can_manage(viewer, group),
            "is_co_leader": bool(viewer_member and viewer_member.is_co_leader),
        },
        "created_at": group.created_at,
        "updated_at": group.updated_at,
        "started_at": group.started_at,
        "completed_at": group.completed_at,
        "feed_published_at": int(
            getattr(group, "feed_published_at", None)
            or getattr(group, "created_at", 0)
            or 0
        ),
        "feed_expires_at": lfg_feed_expires_at(group),
        "feed_is_active": lfg_feed_is_active(group),
        "can_repost_to_feed": bool(
            _actor_can_manage(viewer, group)
            and not lfg_feed_is_active(group)
            and group.status in ACTIVE_STATUSES
        ),
    }
