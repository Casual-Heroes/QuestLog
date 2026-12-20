# fluxer_webhooks.py - Queue embeds for the Fluxer bot to post to configured channels
#
# Called from Django views (synchronous) when events occur:
#   - lfg_announce: user posts an LFG group on QuestLog
#   - new_post: user creates a QuestLog social post
#   - new_member: new user registers
#   - giveaway_start: admin launches a giveaway
#   - giveaway_winner: admin picks a winner
#
# Inserts into fluxer_pending_broadcasts. The bot polls this table every 5s
# and sends the embed to the configured channel directly.

import json
import logging
import os
import time
from datetime import datetime, timezone
from sqlalchemy import text
from app.db import get_db_session
from app.fluxer_guild.models import WebFluxerWebhookConfig
from app.questlog_web.models import WebSiteConfig
from app.questlog_web.lfg_delivery import read_webhook_secret

logger = logging.getLogger(__name__)

# Default embed colors
BRAND_COLOR  = 0x5865F2   # QuestLog blue
GREEN_COLOR  = 0x57F287   # New member green
GOLD_COLOR   = 0xFEE75C   # LFG/giveaway gold
PINK_COLOR   = 0xEB459E   # Giveaway pink
ORANGE_COLOR = 0xFF7043   # LFG orange
LIVE_COLOR   = 0xF43F5E   # rose-500 - live stream
SECURITY_COLOR = 0xEF4444  # red-500 - moderation/security alerts


_SPEC_TO_ROLE = {
    'tank':    {'blood', 'vengeance', 'guardian', 'brewmaster', 'protection'},
    'healer':  {'restoration', 'preservation', 'mistweaver', 'holy', 'discipline',
                'white mage', 'whm', 'scholar', 'sch', 'astrologian', 'ast', 'sage', 'sge'},
    'dps':     {'frost', 'unholy', 'havoc', 'balance', 'feral', 'devastation',
                'beast mastery', 'marksmanship', 'survival', 'arcane', 'fire',
                'windwalker', 'retribution', 'shadow', 'assassination', 'outlaw', 'subtlety',
                'elemental', 'enhancement', 'affliction', 'demonology', 'destruction', 'arms', 'fury',
                'monk', 'mnk', 'dragoon', 'drg', 'ninja', 'nin', 'samurai', 'sam',
                'reaper', 'rpr', 'viper', 'vpr', 'bard', 'brd', 'machinist', 'mch',
                'dancer', 'dnc', 'black mage', 'blm', 'summoner', 'smn', 'red mage', 'rdm',
                'pictomancer', 'pct'},
    'support': {'augmentation'},
}
_DIRECT_ROLE_VALUES = {'tank', 'healer', 'dps', 'support', 'flex'}


def _infer_role_from_selections(sel: dict) -> str | None:
    """Infer tank/healer/dps/support from member selections (spec, class, or Role key)."""
    # Direct Role key (GW2, ESO, Palworld, custom)
    rv = sel.get('Role') or sel.get('role')
    if rv:
        rl = (rv[0] if isinstance(rv, list) else rv).lower().strip()
        if rl in _DIRECT_ROLE_VALUES:
            return rl
        # Survival/custom labels that map to slots
        for slot, names in _SPEC_TO_ROLE.items():
            if any(rl == n or n in rl for n in names):
                return slot

    # Specialization first (more specific), then Class
    for key in ('Specialization', 'Spec', 'specialization', 'spec', 'Job', 'job'):
        val = sel.get(key)
        if val:
            v = (val[0] if isinstance(val, list) else val).lower().strip()
            for slot, specs in _SPEC_TO_ROLE.items():
                if any(v == s or s in v for s in specs):
                    return slot

    return None


def _hex_to_int(hex_color: str | None, fallback: int) -> int:
    """Convert #RRGGBB hex string to int, falling back to provided default."""
    if hex_color:
        try:
            return int(hex_color.lstrip('#'), 16)
        except (ValueError, AttributeError):
            pass
    return fallback


def _format_template(template: str, **kwargs) -> str:
    """Replace {variable} placeholders in a message template."""
    for key, value in kwargs.items():
        template = template.replace('{' + key + '}', str(value))
    return template


def _queue_notification(event_type: str, embed_data: dict, default_color: int):
    """
    Look up the webhook config for this event type and insert into
    fluxer_pending_broadcasts so the bot can send it.
    """
    try:
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type=event_type, is_enabled=True
            ).first()
            if not cfg or not cfg.channel_id:
                return False

            embed_data['color'] = _hex_to_int(cfg.embed_color, default_color)

            # Apply custom title/footer overrides if set
            if cfg.embed_title:
                embed_data['title'] = cfg.embed_title
            if cfg.embed_footer:
                embed_data['footer'] = cfg.embed_footer

            db.execute(text("""
                INSERT INTO fluxer_pending_broadcasts
                    (guild_id, channel_id, payload, created_at)
                VALUES (:guild_id, :channel_id, :payload, :now)
            """), {
                'guild_id': int(cfg.guild_id) if cfg.guild_id else 0,
                'channel_id': int(cfg.channel_id),
                'payload': json.dumps(embed_data),
                'now': int(time.time()),
            })
            db.commit()
            return True
    except Exception as e:
        logger.error(f"Failed to queue Fluxer notification for {event_type}: {e}")
        return False


def _safe_chat_text(value, limit):
    """Bound user text and suppress chat mentions/code formatting."""
    cleaned = ''.join(
        char for char in str(value or '')
        if char in {'\n', '\t'} or ord(char) >= 32
    )[:limit]
    return cleaned.replace('@', '@\u200b').replace('`', "'")


def notify_game_suggestion(
    *, username: str, game_name: str, reason: str,
    steam_url: str | None = None, steam_app_id: int | None = None,
) -> bool:
    """Notify the configured Post Broadcasts destinations after durable save."""
    embed_data = {
        'title': f"Game Suggestion: {_safe_chat_text(game_name, 200)}",
        'description': (
            '**Why CH should support it:**\n'
            f"{_safe_chat_text(reason, 1000)}"
        ),
        'color': BRAND_COLOR,
        'footer': f"Suggested by {_safe_chat_text(username, 100)}",
    }
    if steam_url:
        embed_data['url'] = steam_url
    if steam_app_id:
        embed_data['thumbnail'] = (
            'https://shared.steamstatic.com/store_item_assets/steam/apps/'
            f'{steam_app_id}/header.jpg'
        )

    notified = False
    try:
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type='new_post', is_enabled=True,
            ).first()
            if not cfg:
                return False

            embed_data['color'] = _hex_to_int(cfg.embed_color, BRAND_COLOR)
            if cfg.channel_id:
                db.execute(text("""
                    INSERT INTO fluxer_pending_broadcasts
                        (guild_id, channel_id, payload, created_at)
                    VALUES (:guild_id, :channel_id, :payload, :now)
                """), {
                    'guild_id': int(cfg.guild_id) if cfg.guild_id else 0,
                    'channel_id': int(cfg.channel_id),
                    'payload': json.dumps(embed_data),
                    'now': int(time.time()),
                })
                db.commit()
                notified = True
            webhook_url = read_webhook_secret(cfg.discord_webhook_url)

        if webhook_url:
            discord_embed = dict(embed_data)
            discord_embed['footer'] = {'text': embed_data['footer']}
            if discord_embed.get('thumbnail'):
                discord_embed['thumbnail'] = {
                    'url': discord_embed['thumbnail'],
                }
            response = _request_discord_webhook(
                'POST', webhook_url,
                {'embeds': [discord_embed], 'allowed_mentions': {'parse': []}},
                max_attempts=2,
            )
            notified = notified or bool(
                response is not None and 200 <= response.status_code < 300
            )
    except Exception as exc:
        logger.error("Failed to notify moderators of game suggestion: %s", exc)
    return notified


def notify_content_security_alert(
    *, user_id: int, username: str, surface: str, rule: str,
    attempted_content: str, ip_fingerprint: str,
):
    """Send a private moderator alert for rejected executable markup."""
    preview = " ".join(str(attempted_content or "").split())[:500]
    preview = preview.replace("`", "'").replace("@", "@\u200b")
    description = (
        f"**Member:** {username} (`{user_id}`)\n"
        f"**Surface:** {surface}\n"
        f"**Rule:** `{rule}`\n"
        f"**IP fingerprint:** `{ip_fingerprint}`\n\n"
        f"**Rejected content**\n```text\n{preview or '[empty]'}\n```"
    )
    embed_data = {
        "title": "QuestLog blocked an executable-markup probe",
        "description": description,
        "color": SECURITY_COLOR,
        "footer": "Content was rejected before publication",
    }

    try:
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type="content_security", is_enabled=True,
            ).first()
            if not cfg:
                return

            embed_data["color"] = _hex_to_int(cfg.embed_color, SECURITY_COLOR)
            if cfg.embed_title:
                embed_data["title"] = cfg.embed_title
            if cfg.embed_footer:
                embed_data["footer"] = cfg.embed_footer

            if cfg.channel_id:
                db.execute(text("""
                    INSERT INTO fluxer_pending_broadcasts
                        (guild_id, channel_id, payload, created_at)
                    VALUES (:guild_id, :channel_id, :payload, :now)
                """), {
                    "guild_id": int(cfg.guild_id) if cfg.guild_id else 0,
                    "channel_id": int(cfg.channel_id),
                    "payload": json.dumps(embed_data),
                    "now": int(time.time()),
                })
                db.commit()

            webhook_url = read_webhook_secret(cfg.discord_webhook_url)

        if webhook_url:
            _request_discord_webhook(
                "POST",
                webhook_url,
                {
                    "embeds": [{
                        **embed_data,
                        "footer": {"text": embed_data["footer"]},
                    }],
                    "allowed_mentions": {"parse": []},
                },
                max_attempts=2,
            )
    except Exception as e:
        logger.error("Failed to send content-security alert: %s", e)


def queue_lfg_embed_edit(group_id: int, group_platform: str, embed_data: dict,
                         pin_state: str | None = None,
                         action: str = 'edit'):
    """
    Queue an in-place embed edit for every channel/thread that has a stored
    message for this LFG group (both Fluxer and Discord).

    pin_state: None = no change, "pin" = re-pin, "unpin" = unpin
    action: "edit" refreshes the embed; "delete" removes its Discord thread
            or its non-thread platform message.
    """
    if action not in {'edit', 'delete'}:
        raise ValueError('Unsupported LFG embed action')
    try:
        with get_db_session() as db:
            rows = db.execute(text(
                "SELECT platform, guild_id, channel_id, message_id, thread_id "
                "FROM web_lfg_channel_messages "
                "WHERE group_id=:gid AND group_platform=:gp "
                "AND platform IN ('discord', 'fluxer')"
            ), {"gid": group_id, "gp": group_platform}).fetchall()

            now_ts = int(time.time())
            payload = dict(embed_data)
            payload['action'] = action
            payload['track_group_id'] = group_id
            payload['track_group_platform'] = group_platform
            if pin_state:
                payload['pin_state'] = pin_state

            for platform, guild_id, channel_id, message_id, thread_id in rows:
                payload_json = json.dumps(payload)
                if platform == 'discord':
                    db.execute(text(
                        "INSERT INTO discord_pending_broadcasts "
                        "(guild_id, channel_id, payload, created_at) "
                        "VALUES (:g, :c, :p, :t)"
                    ), {"g": int(guild_id), "c": int(thread_id or channel_id), "p": payload_json, "t": now_ts})
                else:
                    db.execute(text(
                        "INSERT INTO fluxer_pending_broadcasts "
                        "(guild_id, channel_id, payload, created_at) "
                        "VALUES (:g, :c, :p, :t)"
                    ), {"g": guild_id, "c": channel_id, "p": payload_json, "t": now_ts})
            db.commit()
    except Exception as e:
        logger.error(f"Failed to queue LFG embed edit for group {group_id}: {e}")

    # Community webhooks are destination adapters, not bot queues. Edit their
    # tracked embed directly so roster/status changes stay attached to the LFG.
    try:
        from app.questlog_web.lfg_delivery import refresh_community_webhook_lfg
        refresh_community_webhook_lfg(
            group_id,
            embed_data,
            action='delete' if action == 'delete' else 'update',
        )
    except Exception as e:
        logger.warning(f"Failed to refresh community LFG webhook for group {group_id}: {e}")


# ---------------------------------------------------------------------------
# Public API - call these from views
# ---------------------------------------------------------------------------

def build_lfg_embed_data(creator: str, game_name: str, title: str, description: str,
                         group_size: int, current_size: int, scheduled_time,
                         lfg_url: str, game_image_url: str | None = None,
                         tanks_needed: int = 0, healers_needed: int = 0,
                         dps_needed: int = 0, support_needed: int = 0,
                         use_roles: bool = False, role_schema: list | None = None,
                         duration_hours=None, creator_selections: dict | None = None,
                         group_id: int | None = None, voice_link: str | None = None,
                         group_platform: str = 'web', is_full: bool = False,
                         server_invite_link: str | None = None,
                         status: str | None = None) -> dict:
    """Build and return the LFG embed data dict (does not queue anything)."""
    import json as _json
    from app.questlog_web.models import WebLFGMember, WebUser as _WebUser
    from app.questlog_web.views_discovery import (
        _SURVIVAL_SUB_CHOICES, _detect_survival_game_type,
    )

    desc_preview = description[:300] + '...' if description and len(description) > 300 else (description or '')

    size_label = f"{current_size}/{group_size}"
    if is_full:
        size_label += " - FULL"

    _is_survival_game = bool(_detect_survival_game_type(game_name))
    _size_field_name = "Server Size" if _is_survival_game else "Group Size"

    fields = [
        {"name": "Game",            "value": game_name,    "inline": True},
        {"name": _size_field_name,  "value": size_label,   "inline": True},
        {"name": "Posted by",       "value": creator,      "inline": True},
    ]

    # Fetch current members from DB if group_id provided
    member_roster = []  # list of (WebLFGMember, WebUser, selections_dict)
    creator_sel = creator_selections or {}
    if group_id:
        try:
            with get_db_session() as db:
                rows = db.query(WebLFGMember, _WebUser).join(
                    _WebUser, WebLFGMember.user_id == _WebUser.id
                ).filter(
                    WebLFGMember.group_id == group_id,
                    WebLFGMember.status == 'joined',
                ).all()
                for m, u in rows:
                    try:
                        sel = _json.loads(m.selections) if m.selections else {}
                    except Exception:
                        sel = {}
                    if m.is_creator:
                        creator_sel = sel
                    member_roster.append((m, u, sel))
        except Exception as e:
            logger.warning(f"build_lfg_embed_data: could not fetch members for group {group_id}: {e}")

    # Activity (from creator's selections)
    activity_val = creator_sel.get("Activity", "")
    if isinstance(activity_val, list):
        activity_val = ", ".join(str(a) for a in activity_val if a)
    elif isinstance(activity_val, str) and activity_val.startswith('['):
        try:
            activity_val = ", ".join(str(a) for a in _json.loads(activity_val) if a)
        except Exception:
            pass
    elif not isinstance(activity_val, str):
        activity_val = str(activity_val) if activity_val else ""
    if activity_val:
        fields.append({"name": "🎮 Activity", "value": activity_val, "inline": True})

    # Survival / generic template fields - show any selections not already shown above
    _already_shown = {"Activity"}
    _field_icons = {"Platform": "🖥️", "Experience": "⭐", "Server Type": "🌐", "Server Info": "📋"}
    for _sel_key, _sel_val in creator_sel.items():
        if _sel_key in _already_shown:
            continue
        if isinstance(_sel_val, list):
            _sel_str = ", ".join(str(v) for v in _sel_val if v)
        elif isinstance(_sel_val, str) and _sel_val.startswith('['):
            try:
                _parsed = _json.loads(_sel_val)
                _sel_str = ", ".join(str(v) for v in _parsed if v)
            except Exception:
                _sel_str = _sel_val.strip()
        else:
            _sel_str = str(_sel_val).strip() if _sel_val else ""
        if not _sel_str:
            continue
        _icon = _field_icons.get(_sel_key, "")
        _label = f"{_icon} {_sel_key}" if _icon else _sel_key
        fields.append({"name": _label, "value": _sel_str, "inline": True})

    scheduled_timestamp = None
    # When and Duration - skip for survival games (servers are always-on, no session concept)
    if not _is_survival_game:
        if scheduled_time:
            try:
                dt = datetime.fromtimestamp(int(scheduled_time), tz=timezone.utc)
                fields.append({"name": "📅 When", "value": dt.strftime("%a, %b %-d at %-I:%M %p UTC"), "inline": True})
                scheduled_timestamp = int(dt.timestamp())
            except (ValueError, TypeError, OSError, OverflowError):
                pass
        else:
            fields.append({"name": "📅 When", "value": "Now / Flexible", "inline": True})

        if duration_hours:
            dur = duration_hours
            dur_text = f"{int(dur)}h" if dur == int(dur) else f"{dur}h"
        else:
            dur_text = "-"
        fields.append({"name": "⏱️ Duration", "value": dur_text, "inline": True})

    # Role slots with member roster
    if use_roles:
        schema = role_schema or []
        is_survival = bool(_detect_survival_game_type(game_name)) and any(
            r.get('slot') == 'tank' and (r.get('label') == 'Combat' or r.get('color') == 'orange')
            for r in schema
        )
        slot_icons = {'tank': '🛡', 'healer': '💚', 'dps': '⚔', 'support': '🔧'}
        slot_names = {'tank': 'Tank', 'healer': 'Healer', 'dps': 'DPS', 'support': 'Support'}

        if is_survival:
            surv_key = _detect_survival_game_type(game_name)
            sub_choices = _SURVIVAL_SUB_CHOICES.get(surv_key, [])
            sub_to_slot = {label: slot for label, slot in sub_choices}
            slot_members = {'tank': [], 'healer': [], 'dps': [], 'support': []}
            for m, u, sel in member_roster:
                role_sel = sel.get("Role", "")
                if isinstance(role_sel, list):
                    role_sel = role_sel[0] if role_sel else ""
                mapped_slot = sub_to_slot.get(role_sel)
                uname = u.display_name or u.username
                platform_val = sel.get("Platform", "")
                if isinstance(platform_val, list):
                    platform_val = platform_val[0] if platform_val else ""
                if role_sel and platform_val:
                    line = f"@{uname} - {role_sel}, {platform_val}"
                elif role_sel:
                    line = f"@{uname} - {role_sel}"
                elif platform_val:
                    line = f"@{uname} - {platform_val}"
                else:
                    line = f"@{uname}"
                slot_members[mapped_slot if mapped_slot else 'dps'].append(line)
            for slot in ('tank', 'healer', 'dps', 'support'):
                members_in = slot_members[slot]
                if members_in:
                    fields.append({
                        "name": f"{slot_icons[slot]} {slot_names[slot]} ({len(members_in)})",
                        "value": "\n".join(members_in[:8]),
                        "inline": True,
                    })
        else:
            slot_labels = {r['slot']: r['label'] for r in schema} if schema else {}
            slot_needed = {'tank': tanks_needed, 'healer': healers_needed, 'dps': dps_needed, 'support': support_needed}
            slot_members = {'tank': [], 'healer': [], 'dps': [], 'support': [], 'unassigned': []}
            for m, u, sel in member_roster:
                uname = u.display_name or u.username
                cls_val = sel.get("Class") or sel.get("Job") or ""
                if isinstance(cls_val, list):
                    cls_val = cls_val[0] if cls_val else ""
                spec_val = sel.get("Specialization") or sel.get("Spec") or sel.get("Subclass") or ""
                if isinstance(spec_val, list):
                    spec_val = spec_val[0] if spec_val else ""
                # Unified format: "Class - Spec" matching the web portal display
                if cls_val and spec_val and spec_val != cls_val:
                    display_cls = f"{cls_val} - {spec_val}"
                else:
                    display_cls = cls_val or spec_val
                platform_val = sel.get("Platform", "")
                if isinstance(platform_val, list):
                    platform_val = platform_val[0] if platform_val else ""
                if display_cls and platform_val:
                    line = f"@{uname} - {display_cls}, {platform_val}"
                elif display_cls:
                    line = f"@{uname} - {display_cls}"
                elif platform_val:
                    line = f"@{uname} - {platform_val}"
                else:
                    line = f"@{uname}"
                # Bucket by stored role (normalize to lowercase), fall back to inferring from selections
                _stored_role = (m.role or '').lower() or None
                bucket = _stored_role if _stored_role in slot_members else _infer_role_from_selections(sel)
                if bucket not in slot_members:
                    bucket = 'unassigned'
                slot_members[bucket].append(line)
            any_bucketed = any(slot_members[s] for s in ('tank', 'healer', 'dps', 'support'))
            if any_bucketed:
                for slot in ('tank', 'healer', 'dps', 'support'):
                    needed = slot_needed[slot]
                    members_in = slot_members[slot]
                    if needed or members_in:
                        label = slot_labels.get(slot, slot_names[slot])
                        val = "\n".join(members_in[:8]) if members_in else "-"
                        fields.append({
                            "name": f"{slot_icons[slot]} {label} ({len(members_in)}/{needed})",
                            "value": val,
                            "inline": True,
                        })
                if slot_members['unassigned']:
                    fields.append({
                        "name": f"❓ Unassigned ({len(slot_members['unassigned'])})",
                        "value": "\n".join(slot_members['unassigned'][:8]),
                        "inline": True,
                    })
            elif slot_members['unassigned']:
                # All members unassigned (role not stored) - show flat member list
                fields.append({
                    "name": f"👥 Members ({len(slot_members['unassigned'])})",
                    "value": "\n".join(slot_members['unassigned'][:8]),
                    "inline": True,
                })

    if server_invite_link:
        _sil = server_invite_link.lower()
        if 'discord.gg' in _sil or 'discord.com/invite' in _sil:
            _join_label = 'Join on Discord'
        elif 'fluxer' in _sil:
            _join_label = 'Join on Fluxer'
        elif 'stoat' in _sil:
            _join_label = 'Join on Stoat'
        elif 'teamspeak' in _sil or 'ts3' in _sil:
            _join_label = 'Join TeamSpeak'
        elif 'mumble' in _sil:
            _join_label = 'Join Mumble'
        else:
            _join_label = 'Join our Server'
        fields.append({"name": "Join Server", "value": f"[{_join_label}]({server_invite_link})", "inline": True})

    footer = "QuestLog LFG - questlog.casual-heroes.com/"
    if voice_link:
        footer += f" | {voice_link}"

    status = status or ('full' if is_full else 'open')
    title_prefix = {
        'full': 'FULL - ',
        'started': 'IN PROGRESS - ',
        'completed': 'COMPLETED - ',
        'cancelled': 'CANCELLED - ',
    }.get(status, 'LFG: ')
    embed_data = {
        "title": f"{title_prefix}{title}",
        "description": desc_preview or "",
        "url": lfg_url,
        "fields": fields,
        "footer": footer,
    }
    if scheduled_timestamp is not None:
        embed_data["lfg_scheduled_time"] = scheduled_timestamp
    if game_image_url:
        embed_data["thumbnail"] = game_image_url
    if group_id:
        embed_data["track_group_id"] = group_id
        embed_data["track_group_platform"] = group_platform
        embed_data["lfg_controls"] = {
            "enabled": status not in {"completed", "cancelled"},
            "use_roles": bool(use_roles),
            "role_schema": role_schema or [],
        }

    return embed_data


def notify_lfg_post(creator: str, game_name: str, title: str, description: str,
                    group_size: int, current_size: int, scheduled_time,
                    lfg_url: str, game_image_url: str | None = None,
                    tanks_needed: int = 0, healers_needed: int = 0,
                    dps_needed: int = 0, support_needed: int = 0,
                    use_roles: bool = False, role_schema: list | None = None,
                    duration_hours=None, creator_selections: dict | None = None,
                    group_id: int | None = None, voice_link: str | None = None,
                    group_platform: str = 'web', server_invite_link: str | None = None):
    """Queue a rich embed when a new LFG group is posted on QuestLog.
    Sends to all guilds subscribed via web_community_bot_configs (both Fluxer and Discord).
    """
    embed_data = build_lfg_embed_data(
        creator=creator, game_name=game_name, title=title, description=description,
        group_size=group_size, current_size=current_size, scheduled_time=scheduled_time,
        lfg_url=lfg_url, game_image_url=game_image_url,
        tanks_needed=tanks_needed, healers_needed=healers_needed,
        dps_needed=dps_needed, support_needed=support_needed,
        use_roles=use_roles, role_schema=role_schema, duration_hours=duration_hours,
        creator_selections=creator_selections, group_id=group_id, voice_link=voice_link,
        group_platform=group_platform, server_invite_link=server_invite_link,
    )
    embed_data['color'] = ORANGE_COLOR

    try:
        with get_db_session() as db:
            subscribers = db.execute(text(
                "SELECT platform, guild_id, channel_id FROM web_community_bot_configs "
                "WHERE event_type='lfg_announce' AND is_enabled=1 AND channel_id IS NOT NULL"
            )).fetchall()

            now_ts = int(time.time())
            for platform, guild_id, channel_id in subscribers:
                try:
                    payload = json.dumps(embed_data)
                    if platform == 'discord':
                        db.execute(text(
                            "INSERT INTO discord_pending_broadcasts "
                            "(guild_id, channel_id, payload, created_at) "
                            "VALUES (:g, :c, :p, :t)"
                        ), {'g': int(guild_id), 'c': int(channel_id), 'p': payload, 't': now_ts})
                    else:
                        db.execute(text(
                            "INSERT INTO fluxer_pending_broadcasts "
                            "(guild_id, channel_id, payload, created_at) "
                            "VALUES (:g, :c, :p, :t)"
                        ), {'g': guild_id, 'c': channel_id, 'p': payload, 't': now_ts})
                except Exception as e:
                    logger.error(f"Failed to queue LFG announce for {platform} guild {guild_id}: {e}")
            db.commit()
    except Exception as e:
        logger.error(f"notify_lfg_post fan-out failed: {e}")


def queue_lfg_embed_edit_for_group(group_id: int, group_platform: str = 'web',
                                   pin_state: str | None = None,
                                   action: str = 'edit'):
    """
    Rebuild the full LFG embed from DB and queue an in-place edit to every
    channel/thread that has a stored message for this group.
    Call this after any join, leave, or status change.
    """
    try:
        from app.questlog_web.models import WebLFGGroup, WebUser as _WU
        with get_db_session() as db:
            if group_platform == 'web':
                group = db.query(WebLFGGroup).filter_by(id=group_id).first()
                if not group:
                    return
                creator_row = db.query(_WU).filter_by(id=group.creator_id).first()
                creator_name = (creator_row.display_name or creator_row.username) if creator_row else 'Unknown'
                lfg_url = f"https://questlog.casual-heroes.com/lfg/{group.share_token or group.id}/"
                is_full = group.status == 'full'

                from app.lfg.lfg_delivery import _platform_thumbnail
                from app.questlog_web.views_discovery import _parse_role_schema
                embed_data = build_lfg_embed_data(
                    creator=creator_name,
                    game_name=group.game_name,
                    title=group.title,
                    description=group.description or '',
                    group_size=group.group_size,
                    current_size=group.current_size,
                    scheduled_time=group.scheduled_time,
                    lfg_url=lfg_url,
                    game_image_url=_platform_thumbnail(group.game_image_url),
                    use_roles=group.use_roles or False,
                    tanks_needed=group.tanks_needed or 0,
                    healers_needed=group.healers_needed or 0,
                    dps_needed=group.dps_needed or 0,
                    support_needed=group.support_needed or 0,
                    role_schema=_parse_role_schema(group.role_schema),
                    duration_hours=group.duration_hours,
                    voice_link=group.voice_link,
                    group_id=group_id,
                    group_platform=group_platform,
                    is_full=is_full,
                    server_invite_link=group.server_invite_link,
                    status=group.status,
                )
        queue_lfg_embed_edit(
            group_id,
            group_platform,
            embed_data,
            pin_state=pin_state,
            action=action,
        )
    except Exception as e:
        logger.error(f"queue_lfg_embed_edit_for_group failed for group {group_id}: {e}")


_SIGNUP_LOG_CONFIG_KEYS = (
    'signup_log_enabled',
    'signup_log_fluxer_guild_id',
    'signup_log_fluxer_channel_id',
    'signup_log_discord_guild_id',
    'signup_log_discord_channel_id',
)


def _signup_log_destinations(db):
    """Resolve Admin-configured signup logs with a legacy environment fallback."""
    rows = db.query(WebSiteConfig).filter(
        WebSiteConfig.key.in_(_SIGNUP_LOG_CONFIG_KEYS)
    ).all()
    configured = {row.key: (row.value or '').strip() for row in rows}

    if 'signup_log_enabled' in configured:
        enabled = configured['signup_log_enabled'].lower() in (
            '1', 'true', 'yes', 'on',
        )
        if not enabled:
            return {}
        destinations = {}
        for platform in ('fluxer', 'discord'):
            guild_id = configured.get(f'signup_log_{platform}_guild_id', '')
            channel_id = configured.get(f'signup_log_{platform}_channel_id', '')
            if guild_id.isdigit() and channel_id.isdigit():
                destinations[platform] = {
                    'guild_id': int(guild_id),
                    'channel_id': int(channel_id),
                }
        return destinations

    destinations = {}
    for platform, env_key in (
        ('fluxer', 'FLUXER_LOG_CHANNEL'),
        ('discord', 'DISCORD_LOG_CHANNEL'),
    ):
        channel_id = os.environ.get(env_key, '').strip()
        if channel_id.isdigit():
            destinations[platform] = {
                'guild_id': 0,
                'channel_id': int(channel_id),
            }
        elif channel_id:
            logger.error('%s in the environment is not a valid integer', env_key)
    return destinations


def notify_member_signup_log(
    username: str,
    profile_url: str,
    *,
    is_test: bool = False,
    event: str = 'email_verified',
    method: str = '',
    user_id: int | None = None,
    email_verified: bool | None = None,
    remote_ip: str = '',
    protection_status: str = '',
    risk_reasons=(),
):
    """Queue one private staff notice for an account lifecycle event."""

    event_copy = {
        'registered': (
            'New QuestLog Registration',
            'created a QuestLog account',
        ),
        'email_verified': (
            'QuestLog Email Verified',
            'verified their QuestLog email',
        ),
        'manual_verified': (
            'QuestLog Email Manually Verified',
            'was manually email-verified by staff',
        ),
        'discord_joined': (
            'New QuestLog Discord Member',
            'created a QuestLog account through Discord',
        ),
        'discord_restricted': (
            'Restricted Discord Registration',
            'created a restricted QuestLog account through Discord',
        ),
        'discord_review_requested': (
            'Discord Account Review Requested',
            'submitted a Discord account review request',
        ),
        'fluxer_joined': (
            'New QuestLog Fluxer Member',
            'created a QuestLog account through Fluxer',
        ),
    }
    title, action_copy = event_copy.get(
        str(event or ''), event_copy['email_verified']
    )
    # The registration event comes from the provider callback. Keep its SSO
    # label consistent in both the staff broadcast and the site notification.
    method = {
        'discord_joined': 'Discord SSO',
        'discord_restricted': 'Discord SSO',
        'fluxer_joined': 'Fluxer SSO',
    }.get(event, method)

    def clean(value, maximum=160):
        return str(value or '').replace('\r', ' ').replace('\n', ' ')[:maximum]

    details = []
    if user_id is not None:
        details.append(f"QuestLog user ID: `{int(user_id)}`")
    if method:
        details.append(f"Path: `{clean(method, 32)}`")
    if email_verified is not None:
        details.append(
            f"Email verified: `{'yes' if email_verified else 'no'}`"
        )
    if protection_status:
        details.append(f"Protection: `{clean(protection_status, 48)}`")
    clean_reasons = [clean(reason, 64) for reason in (risk_reasons or ()) if reason]
    if clean_reasons:
        details.append(f"Protection reasons: `{', '.join(clean_reasons)}`")
    if remote_ip:
        details.append(f"Source IP: `{clean(remote_ip, 64)}`")

    member_description = (
        f"**{clean(username, 80)}** {action_copy}.\n"
        + ('\n'.join(details) + '\n' if details else '')
        + f"[View Profile]({profile_url})"
    )

    embed_data = {
        "action": "direct",
        "title": (
            "QuestLog Verification Test"
            if is_test
            else title
        ),
        "description": (
            "Verification notices are working.\n"
            f"[Open QuestLog]({profile_url})"
            if is_test
            else member_description
        ),
        "footer": "QuestLog account security log",
        "color": BRAND_COLOR,
    }
    payload_json = json.dumps(embed_data)
    now_ts = int(time.time())
    site_notification_message = clean(
        f'{title}: {username} · {method or "account lifecycle"}'
        + (f' · {", ".join(clean_reasons)}' if clean_reasons else ''),
        500,
    )

    try:
        with get_db_session() as db:
            destinations = _signup_log_destinations(db)
            fluxer = destinations.get('fluxer')
            discord = destinations.get('discord')
            if fluxer:
                db.execute(text(
                    "INSERT INTO fluxer_pending_broadcasts (guild_id, channel_id, payload, created_at) "
                    "VALUES (:g, :c, :p, :t)"
                ), {
                    "g": fluxer['guild_id'],
                    "c": fluxer['channel_id'],
                    "p": payload_json,
                    "t": now_ts,
                })
            if discord:
                db.execute(text(
                    "INSERT INTO discord_pending_broadcasts (guild_id, channel_id, payload, created_at) "
                    "VALUES (:g, :c, :p, :t)"
                ), {
                    "g": discord['guild_id'],
                    "c": discord['channel_id'],
                    "p": payload_json,
                    "t": now_ts,
                })
            site_notified = False
            if user_id is not None and not is_test:
                result = db.execute(text("""
                    INSERT INTO web_notifications
                        (user_id, actor_id, notification_type, target_type,
                         target_id, message, is_read, created_at)
                    SELECT id, :actor_id, 'account_security', 'user',
                           :actor_id, :message, 0, :created_at
                    FROM web_users
                    WHERE COALESCE(is_admin, 0)=1
                      AND COALESCE(is_banned, 0)=0
                      AND COALESCE(is_disabled, 0)=0
                """), {
                    'actor_id': int(user_id),
                    'message': site_notification_message,
                    'created_at': now_ts,
                })
                site_notified = bool(getattr(result, 'rowcount', 0))
            if fluxer or discord or site_notified:
                db.commit()
                logger.info(
                    "Queued QuestLog account notice%s for: %s",
                    " test" if is_test else "",
                    ", ".join(
                        sorted(destinations)
                        + (['QuestLog admins'] if site_notified else [])
                    ),
                )
            else:
                logger.warning(
                    "QuestLog account notice was not queued because no "
                    "enabled destination is configured"
                )
            return {
                'queued': [
                    platform
                    for platform in ('fluxer', 'discord')
                    if destinations.get(platform)
                ],
                'configured': bool(destinations),
                'site_notified': site_notified,
            }
    except Exception as e:
        logger.error(f"Failed to queue member signup log: {e}")
        return {
            'queued': [],
            'configured': False,
            'error': str(e),
        }


def notify_new_member(username: str, profile_url: str):
    """Queue an embed when a new user registers on QuestLog - both Fluxer and Discord."""
    try:
        import requests as _req
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type='new_member', is_enabled=True
            ).first()
            if not cfg:
                return

            body = (
                _format_template(cfg.message_template, username=username, profile=profile_url)
                if cfg.message_template
                else f"Welcome **{username}** to QuestLog!\n\n[View Profile]({profile_url})"
            )
            embed_data = {
                "title": cfg.embed_title or "New Member Joined QuestLog!",
                "description": body,
                "footer": cfg.embed_footer or "QuestLog - questlog.casual-heroes.com/",
                "color": _hex_to_int(cfg.embed_color, GREEN_COLOR),
            }
            now_ts = int(time.time())

            # Fluxer channel broadcast
            if cfg.channel_id:
                db.execute(text("""
                    INSERT INTO fluxer_pending_broadcasts
                        (guild_id, channel_id, payload, created_at)
                    VALUES (:guild_id, :channel_id, :payload, :now)
                """), {
                    'guild_id': int(cfg.guild_id) if cfg.guild_id else 0,
                    'channel_id': int(cfg.channel_id),
                    'payload': json.dumps(embed_data),
                    'now': now_ts,
                })

            # Discord webhook broadcast
            webhook_url = read_webhook_secret(cfg.discord_webhook_url)
            if webhook_url:
                try:
                    _req.post(
                        webhook_url,
                        json={'embeds': [{
                            'title': embed_data['title'],
                            'description': embed_data['description'],
                            'color': embed_data['color'],
                            'footer': {'text': embed_data['footer']},
                        }]},
                        timeout=5,
                    )
                except Exception as e:
                    logger.warning(f"notify_new_member: Discord webhook failed: {e}")

            db.commit()
    except Exception as e:
        logger.error(f"Failed to queue new_member notification: {e}")


def _post_embed_data(username: str, game: str, content: str, post_url: str, image_url: str | None, prefix: str) -> dict:
    """Build shared embed dict for new/edited posts."""
    preview = content[:300] + "..." if len(content) > 300 else content
    title = f"{prefix} - {username} - Posted About {game}" if game else f"{prefix} - {username}"
    desc = preview
    embed = {
        "title": title,
        "description": desc,
        "url": post_url,
        "footer": "QuestLog - questlog.casual-heroes.com/",
    }
    image_url = _public_post_media_url(image_url)
    if image_url:
        embed["image"] = image_url
    return embed


def _public_post_media_url(image_url: str | None) -> str | None:
    """Convert a stored post image path into a URL external embeds can load."""
    from urllib.parse import urlparse

    value = str(image_url or '').strip()
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme in {'http', 'https'} and parsed.netloc:
        return value
    if value.startswith('/') and not value.startswith('//'):
        return f"https://questlog.casual-heroes.com{value}"
    return None


def notify_new_post(username: str, game: str, content: str, post_url: str,
                    image_url: str | None = None, post_id: int | None = None):
    """Queue a Fluxer embed when any user creates a QuestLog post."""
    embed_data = _post_embed_data(username, game, content, post_url, image_url, "\U0001f4dd New Post")
    if post_id:
        embed_data['track_post_id'] = post_id
    _queue_notification("new_post", embed_data, BRAND_COLOR)


def notify_post_edit(username: str, game: str, content: str, post_url: str,
                     image_url: str | None = None, post_id: int | None = None):
    """Edit the existing Fluxer broadcast message in-place, or post new if none tracked."""
    embed_data = _post_embed_data(username, game, content, post_url, image_url, "\U0001f4dd New Post")
    if not post_id:
        _queue_notification("new_post", embed_data, BRAND_COLOR)
        return
    try:
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type='new_post', is_enabled=True
            ).first()
            if not cfg or not cfg.channel_id:
                return
            embed_data['color'] = _hex_to_int(cfg.embed_color, BRAND_COLOR)
            tracked = db.execute(text(
                "SELECT message_id FROM web_post_broadcast_messages "
                "WHERE post_id=:pid AND platform='fluxer' LIMIT 1"
            ), {'pid': post_id}).fetchone()
            if tracked:
                embed_data['action'] = 'edit'
                embed_data['track_post_id'] = post_id
            else:
                embed_data['track_post_id'] = post_id
            db.execute(text("""
                INSERT INTO fluxer_pending_broadcasts
                    (guild_id, channel_id, payload, created_at)
                VALUES (:guild_id, :channel_id, :payload, :now)
            """), {
                'guild_id': int(cfg.guild_id) if cfg.guild_id else 0,
                'channel_id': int(cfg.channel_id),
                'payload': json.dumps(embed_data),
                'now': int(time.time()),
            })
            db.commit()
    except Exception as e:
        logger.error(f"notify_post_edit failed: {e}")


def notify_post_delete(post_id: int):
    """Queue deletion of the Fluxer broadcast message for a deleted post."""
    try:
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type='new_post', is_enabled=True
            ).first()
            if not cfg or not cfg.channel_id:
                return
            tracked = db.execute(text(
                "SELECT message_id FROM web_post_broadcast_messages "
                "WHERE post_id=:pid AND platform='fluxer' LIMIT 1"
            ), {'pid': post_id}).fetchone()
            if not tracked:
                return
            payload = {'action': 'delete', 'track_post_id': post_id}
            db.execute(text("""
                INSERT INTO fluxer_pending_broadcasts
                    (guild_id, channel_id, payload, created_at)
                VALUES (:guild_id, :channel_id, :payload, :now)
            """), {
                'guild_id': int(cfg.guild_id) if cfg.guild_id else 0,
                'channel_id': int(cfg.channel_id),
                'payload': json.dumps(payload),
                'now': int(time.time()),
            })
            db.commit()
    except Exception as e:
        logger.error(f"notify_post_delete (fluxer) failed: {e}")


def notify_new_post_discord(username: str, game: str, content: str, post_url: str,
                            image_url: str | None = None, post_id: int | None = None):
    """POST a Discord embed via webhook and store the message ID for future edits/deletes."""
    _send_post_discord_webhook(username, game, content, post_url, image_url,
                               "\U0001f4dd New Post", post_id=post_id, action='new')


def notify_post_edit_discord(username: str, game: str, content: str, post_url: str,
                              image_url: str | None = None, post_id: int | None = None):
    """Edit the existing Discord webhook message in-place, or post new if none tracked."""
    _send_post_discord_webhook(username, game, content, post_url, image_url,
                               "\U0001f4dd New Post", post_id=post_id, action='edit')


def notify_post_delete_discord(post_id: int):
    """Delete the Discord webhook message for a deleted post."""
    if not post_id:
        return
    try:
        import requests as _req
        with get_db_session() as db:
            row = db.execute(text(
                "SELECT message_id, webhook_url FROM web_post_broadcast_messages "
                "WHERE post_id=:pid AND platform='discord' LIMIT 1"
            ), {'pid': post_id}).fetchone()
            if not row:
                return
            msg_id, webhook_url = row
        if webhook_url and msg_id:
            _req.delete(f"{webhook_url}/messages/{msg_id}", timeout=5)
        with get_db_session() as db:
            db.execute(text(
                "DELETE FROM web_post_broadcast_messages WHERE post_id=:pid AND platform='discord'"
            ), {'pid': post_id})
            db.commit()
    except Exception as e:
        logger.error(f"notify_post_delete_discord failed: {e}")


def _request_discord_webhook(method: str, url: str, payload: dict,
                             *, wait_for_message: bool = False,
                             max_attempts: int = 3):
    """Send a Discord webhook request, retrying explicit transient responses."""
    import requests as _req

    response = None
    for attempt in range(max(1, max_attempts)):
        try:
            response = _req.request(
                method,
                url,
                params={'wait': 'true'} if wait_for_message else None,
                json=payload,
                timeout=8,
            )
        except _req.RequestException as exc:
            # A timeout can happen after Discord accepted the message. Do not
            # blindly retry an uncertain request and create duplicate posts.
            logger.error(
                "Discord post webhook request failed before confirmation: %s",
                exc,
            )
            return None

        if 200 <= response.status_code < 300:
            return response

        retryable = response.status_code == 429 or response.status_code >= 500
        if not retryable or attempt + 1 >= max_attempts:
            logger.error(
                "Discord post webhook returned HTTP %s after %s attempt(s)",
                response.status_code,
                attempt + 1,
            )
            return response

        retry_after = 0.5 * (attempt + 1)
        if response.status_code == 429:
            try:
                retry_after = float(response.json().get('retry_after', retry_after))
            except (TypeError, ValueError, AttributeError):
                pass
        time.sleep(max(0.05, min(retry_after, 5.0)))

    return response


def _send_post_discord_webhook(username: str, game: str, content: str, post_url: str,
                               image_url: str | None, prefix: str,
                               post_id: int | None = None, action: str = 'new'):
    try:
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type='new_post', is_enabled=True
            ).first()
            if not cfg or not cfg.discord_webhook_url:
                return
            webhook_url = read_webhook_secret(cfg.discord_webhook_url)
            if not webhook_url:
                return
            existing_msg_id = None
            if post_id:
                row = db.execute(text(
                    "SELECT message_id FROM web_post_broadcast_messages "
                    "WHERE post_id=:pid AND platform='discord' LIMIT 1"
                ), {'pid': post_id}).fetchone()
                if row:
                    existing_msg_id = row[0]

        preview = content[:300] + "..." if len(content) > 300 else content
        title = f"{prefix} - {username} - Posted About {game}" if game else f"{prefix} - {username}"
        embed = {
            "title": title,
            "description": preview,
            "url": post_url,
            "color": BRAND_COLOR,
            "footer": {"text": "QuestLog - questlog.casual-heroes.com/"},
        }
        public_image_url = _public_post_media_url(image_url)
        if public_image_url:
            embed["image"] = {"url": public_image_url}

        if action == 'edit' and existing_msg_id:
            # Edit the existing webhook message
            resp = _request_discord_webhook(
                'PATCH',
                f"{webhook_url}/messages/{existing_msg_id}",
                {"embeds": [embed]},
            )
        else:
            # wait=true returns the created message so delivery can be tracked.
            resp = _request_discord_webhook(
                'POST',
                webhook_url,
                {"embeds": [embed]},
                wait_for_message=True,
            )
            if post_id and resp is not None and 200 <= resp.status_code < 300:
                msg_id = resp.json().get('id')
                if msg_id:
                    with get_db_session() as db:
                        db.execute(text("""
                            INSERT INTO web_post_broadcast_messages
                                (post_id, platform, channel_id, message_id, webhook_url, created_at)
                            VALUES (:pid, 'discord', :ch, :mid, :wurl, :now)
                            ON DUPLICATE KEY UPDATE message_id=:mid, webhook_url=:wurl
                        """), {
                            'pid': post_id, 'ch': '0', 'mid': str(msg_id),
                            'wurl': webhook_url, 'now': int(time.time()),
                        })
                        db.commit()
                else:
                    logger.error(
                        "Discord accepted post %s but did not return a message ID",
                        post_id,
                    )
    except Exception as e:
        logger.error(f"Failed to send Discord post webhook: {e}")


def notify_new_comment(username: str, post_author: str, comment: str, post_url: str):
    """Queue a Fluxer embed when any user replies to a QuestLog post."""
    preview = comment[:200] + "..." if len(comment) > 200 else comment
    embed_data = {
        "title": f"\U0001f4ac {username} replied to {post_author}'s post",
        "description": preview,
        "url": post_url,
        "footer": "QuestLog - questlog.casual-heroes.com/",
    }
    _queue_notification("new_post", embed_data, BRAND_COLOR)


def notify_new_comment_discord(username: str, post_author: str, comment: str, post_url: str):
    """POST a Discord embed via webhook when any user replies to a QuestLog post."""
    try:
        import requests as _req
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type='new_post', is_enabled=True
            ).first()
            if not cfg or not cfg.discord_webhook_url:
                return
            webhook_url = read_webhook_secret(cfg.discord_webhook_url)
            if not webhook_url:
                return

        preview = comment[:200] + "..." if len(comment) > 200 else comment
        embed = {
            "title": f"\U0001f4ac {username} replied to {post_author}'s post",
            "description": preview,
            "url": post_url,
            "color": BRAND_COLOR,
            "footer": {"text": "QuestLog - questlog.casual-heroes.com/"},
        }
        _req.post(webhook_url, json={"embeds": [embed]}, timeout=5)
    except Exception as e:
        logger.error(f"Failed to send Discord new_comment webhook: {e}")


def notify_giveaway_start(title: str, prize: str, giveaway_url: str):
    """Queue an embed when a giveaway is launched."""
    embed_data = {
        "title": f"Giveaway Started: {title}",
        "description": (
            f"**Prize:** {prize}\n\n"
            f"[Enter the Giveaway]({giveaway_url})"
        ),
        "url": giveaway_url,
        "footer": "Good luck! | questlog.casual-heroes.com/giveaways/",
    }
    _queue_notification("giveaway_start", embed_data, PINK_COLOR)


def notify_go_live(username: str, platform: str, title: str, stream_url: str, profile_url: str):
    """Queue an embed when a QuestLog user goes live on Twitch or YouTube."""
    platform_label = 'Twitch' if platform == 'twitch' else 'YouTube'
    icon = '\U0001f534' if platform == 'twitch' else '\U0001f4fa'   # red circle / TV
    embed_data = {
        'title': f'{icon} {username} is live on {platform_label}!',
        'description': (
            f'**{title}**\n\n'
            f'[Watch Stream]({stream_url}) | [QuestLog Profile]({profile_url})'
        ),
        'url': stream_url,
        'footer': 'QuestLog Live - questlog.casual-heroes.com/',
    }
    _queue_notification('go_live', embed_data, LIVE_COLOR)


def notify_giveaway_winner(title: str, winner_names: list[str], giveaway_url: str):
    """Queue an embed when a giveaway winner is picked."""
    if len(winner_names) == 1:
        winner_text = f"Congratulations to **{winner_names[0]}**!"
    else:
        winners_str = ", ".join(f"**{w}**" for w in winner_names)
        winner_text = f"Winners: {winners_str}"

    embed_data = {
        "title": f"Giveaway Ended: {title}",
        "description": (
            f"{winner_text}\n\n"
            f"[View Giveaway]({giveaway_url})"
        ),
        "url": giveaway_url,
        "footer": "QuestLog Giveaways | questlog.casual-heroes.com/giveaways/",
    }
    _queue_notification("giveaway_winner", embed_data, GOLD_COLOR)


# ---------------------------------------------------------------------------
# Job Guide notifications - driven by web_fluxer_webhook_configs event_type='ffxiv_guide'
# ---------------------------------------------------------------------------

_GUIDE_COLOR = 0x7B68EE   # medium slate blue


def notify_new_job_guide(job_name: str, author: str, title: str, guide_url: str):
    """Queue Fluxer + Discord broadcasts when a new job guide is published.

    Reads channel/webhook config from web_fluxer_webhook_configs (event_type='ffxiv_guide')
    so admins can control destinations from the admin panel without code changes.
    """
    desc = (
        f"**{author}** just published a new **{job_name}** guide!\n\n"
        f"**{title}**\n\n"
        f"[Read the guide]({guide_url})"
    )
    embed_data = {
        "title": f"\U0001f4d6 New {job_name} Guide",
        "description": desc,
        "url": guide_url,
        "color": _GUIDE_COLOR,
        "footer": "QuestLog Job Guides | questlog.casual-heroes.com/ffxiv/tools/job-guides/",
    }

    try:
        with get_db_session() as db:
            cfg = db.query(WebFluxerWebhookConfig).filter_by(
                event_type='ffxiv_guide', is_enabled=True
            ).first()
            if not cfg:
                return

            embed_data['color'] = _hex_to_int(cfg.embed_color, _GUIDE_COLOR)

            now = int(time.time())

            # Fluxer channel
            if cfg.channel_id:
                payload = dict(embed_data)
                if cfg.mention_role_id:
                    payload['content'] = f'<@&{cfg.mention_role_id}>'
                db.execute(text(
                    "INSERT INTO fluxer_pending_broadcasts (guild_id, channel_id, payload, created_at) "
                    "VALUES (:g, :c, :p, :t)"
                ), {
                    'g': int(cfg.guild_id) if cfg.guild_id else 0,
                    'c': int(cfg.channel_id),
                    'p': json.dumps(payload),
                    't': now,
                })

            # Discord - WardenBot picks up discord_pending_broadcasts
            # action=direct posts straight to channel without creating a thread
            webhook_url = read_webhook_secret(cfg.discord_webhook_url)
            if webhook_url:
                _fire_discord_guide_webhook(webhook_url, embed_data)

            db.commit()
    except Exception as e:
        logger.error(f"notify_new_job_guide: failed to queue broadcasts: {e}")


def _fire_discord_guide_webhook(webhook_url: str, embed_data: dict):
    """POST a job guide embed to a Discord webhook URL."""
    try:
        import urllib.request as _req
        discord_embed = dict(embed_data)
        # Convert footer string to Discord object format
        if isinstance(discord_embed.get('footer'), str):
            discord_embed['footer'] = {'text': discord_embed['footer']}
        data = json.dumps({'embeds': [discord_embed]}).encode()
        req = _req.Request(
            webhook_url, data=data,
            headers={'Content-Type': 'application/json', 'User-Agent': 'QuestLog/1.0'},
        )
        with _req.urlopen(req, timeout=10):
            pass
    except Exception as e:
        logger.warning(f"notify_new_job_guide: Discord webhook failed: {e}")
