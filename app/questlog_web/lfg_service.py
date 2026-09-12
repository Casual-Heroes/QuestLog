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

from sqlalchemy import and_, or_

from .game_artwork import normalize_game_artwork_url
from .helpers import generate_post_public_id, sanitize_text, safe_int
from .models import (
    WebCommunity,
    WebCommunityMember,
    WebLFGGroup,
    WebLFGMember,
    WebUser,
)
from .lfg_schema import (
    LFGSchemaError,
    load_group_schema_snapshot,
    resolve_lfg_schema,
    save_group_schema_snapshot,
    validate_field_values,
)


ACTIVE_STATUSES = {"open", "full", "started"}
TERMINAL_STATUSES = {"completed", "cancelled", "closed"}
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


def _actor_can_manage(actor, group):
    return bool(
        actor
        and (
            group.creator_id == actor.id
            or getattr(actor, "is_admin", False)
            or getattr(actor, "is_mod", False)
        )
    )


def _community_ids(db, community):
    if not community.community_group_id:
        return [community.id]
    rows = db.query(WebCommunity.id).filter(
        WebCommunity.community_group_id == community.community_group_id,
        WebCommunity.is_active == True,
    ).all()
    return [row[0] for row in rows] or [community.id]


def _require_community_access(db, actor, community_id):
    if not community_id:
        return None
    community = db.query(WebCommunity).filter_by(
        id=community_id,
        is_active=True,
        is_banned=False,
    ).first()
    if not community:
        raise LFGError("community_not_found", "Community not found", 404)
    ids = _community_ids(db, community)
    owner = db.query(WebCommunity).filter(
        WebCommunity.id.in_(ids),
        WebCommunity.owner_id == actor.id,
    ).first()
    member = db.query(WebCommunityMember).filter(
        WebCommunityMember.community_id.in_(ids),
        WebCommunityMember.user_id == actor.id,
    ).first()
    if not owner and not member and not getattr(actor, "is_admin", False):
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


def create_group(db, actor, payload, *, origin=None):
    """Create one canonical LFG and its creator membership row."""
    if not actor:
        raise LFGError("authentication_required", "Login required", 401)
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
    community = _require_community_access(db, actor, community_id)
    resolved_schema = resolve_lfg_schema(db, game_name, community.id if community else None)
    try:
        member_selections, group_values = validate_field_values(
            resolved_schema.schema,
            _clean_selections(payload.get("selections")),
        )
    except LFGSchemaError as error:
        raise LFGError("invalid_lfg_setup", str(error), 400, {"field": "selections"})
    now = int(time.time())
    origin = origin or {}
    group = WebLFGGroup(
        creator_id=actor.id,
        community_id=community.id if community else None,
        title=title,
        description=_clean_text(payload.get("description"), 2000),
        game_name=game_name,
        game_id=_clean_text(payload.get("game_id"), 50),
        game_image_url=normalize_game_artwork_url(payload.get("game_image_url")) or None,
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
        voice_platform=_clean_text(payload.get("voice_platform"), 50),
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
    save_group_schema_snapshot(db, group.id, resolved_schema, group_values)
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
        from .legacy_history import record_legacy_history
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
    return LFGMutation(
        group,
        previous_status=current,
        completion_reward_eligible=reward,
    )


def archive_stale_groups(db, *, now=None, stale_days=7, scheduled_grace_seconds=7200):
    """Close stale canonical groups through the shared domain layer."""
    now = int(now or time.time())
    stale_cutoff = now - (int(stale_days) * 86400)
    groups = db.query(WebLFGGroup).filter(
        WebLFGGroup.status.in_(["open", "full"]),
        or_(WebLFGGroup.recurrence.is_(None), WebLFGGroup.recurrence == "none"),
    ).all()
    archived = []
    for group in groups:
        scheduled_has_ended = bool(
            group.scheduled_time
            and group.scheduled_time + int(scheduled_grace_seconds) < now
        )
        flexible_is_stale = bool(
            not group.scheduled_time and (group.updated_at or 0) < stale_cutoff
        )
        if scheduled_has_ended or flexible_is_stale:
            group.status = "closed"
            group.updated_at = now
            archived.append(group)
    return archived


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
            query = query.filter(WebLFGGroup.allow_network_discovery == True)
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
    return {
        "id": group.id,
        "share_token": group.share_token,
        "title": group.title,
        "description": group.description,
        "game": {
            "name": group.game_name,
            "id": group.game_id,
            "image_url": normalize_game_artwork_url(group.game_image_url) or None,
        },
        "capacity": {"current": group.current_size, "maximum": group.group_size},
        "status": group.status,
        "scheduled_time": group.scheduled_time,
        "duration_hours": group.duration_hours,
        "timezone": group.timezone,
        "community_id": group.community_id,
        "network_visible": bool(group.allow_network_discovery),
        "voice": {"platform": group.voice_platform, "link": group.voice_link},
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
    }
