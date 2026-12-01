"""Destination adapters for community-scoped QuestLog LFG announcements.

The LFG record remains authoritative in QuestLog.  This module only turns an
existing record into a platform delivery.  A saved community webhook is an
explicit local-delivery override; otherwise the installed QuestLog bot is
used when that community has an LFG channel configured.
"""

import hashlib
import json
import logging
import re
import socket
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from sqlalchemy import bindparam, text

from app.db import get_db_session
from app.utils.encryption import decrypt_token, encrypt_token

from .models import WebCommunity, WebCommunityBotConfig, WebLFGGroup, WebUser


logger = logging.getLogger(__name__)

_ENCRYPTED_PREFIX = "fernet:"
_QUESTLOG_ORIGIN = "https://questlog.casual-heroes.com"
_WEBHOOK_HOSTS = {
    "discord": {"discord.com", "discordapp.com"},
    "fluxer": {"fluxer.app", "fluxer.gg", "fluxer.com"},
}


def validate_community_webhook_url(value, platform=None):
    """Return a strict Discord/Fluxer webhook URL, or ``None``."""
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    # Fernet expands ciphertext; keep the encrypted value inside the existing
    # VARCHAR(1000) community columns without ever truncating a webhook token.
    if len(value) > 600:
        return None
    try:
        parsed = urlparse(value)
        hostname = parsed.hostname
        username = parsed.username
        password = parsed.password
    except (TypeError, ValueError):
        return None
    if (
        parsed.scheme.lower() != "https"
        or not hostname
        or username
        or password
        or parsed.fragment
    ):
        return None
    host = hostname.lower().lstrip("www.")
    allowed = _WEBHOOK_HOSTS.get(platform) if platform else set().union(*_WEBHOOK_HOSTS.values())
    if host not in allowed:
        return None
    if host == "fluxer.com":
        try:
            canonical = hostname.lower() == host and parsed.port in (None, 443)
        except ValueError:
            return None
        if (canonical and not parsed.query and not parsed.params
                and parsed.username is None and parsed.password is None
                and re.fullmatch(r"/api/(?:v1/)?webhooks/[0-9]+/[A-Za-z0-9_-]+", parsed.path)
                and not any(ord(char) < 33 for char in value)):
            return value
        return None
    path_parts = [part for part in parsed.path.split("/") if part]
    if len(path_parts) < 4 or path_parts[-3] != "webhooks":
        # Expected forms end in /webhooks/{id}/{token}; an optional /api or
        # /api/v10 prefix is allowed, but arbitrary same-host URLs are not.
        return None
    if not path_parts[-2].isdigit() or not path_parts[-1]:
        return None
    return value


def request_community_webhook(send, url, **kwargs):
    """Keep requests to the hosted Fluxer API on its validated origin."""
    if urlparse(url).hostname == "fluxer.com":
        response = send(url, allow_redirects=False, **kwargs)
        if 300 <= response.status_code < 400:
            raise requests.HTTPError("Unexpected Fluxer webhook redirect", response=response)
        return response
    return send(url, **kwargs)


def _webhook_failure_message(error):
    status = getattr(getattr(error, "response", None), "status_code", None)
    return f"Webhook returned HTTP {status}" if status else "Webhook request failed"


def store_webhook_secret(url):
    """Encrypt a validated webhook URL for storage in the legacy columns."""
    if not url:
        return None
    return _ENCRYPTED_PREFIX + encrypt_token(url)


def read_webhook_secret(value):
    """Read encrypted URLs while remaining compatible with existing plaintext rows."""
    if not value:
        return None
    if not value.startswith(_ENCRYPTED_PREFIX):
        return value
    try:
        return decrypt_token(value[len(_ENCRYPTED_PREFIX):])
    except Exception:
        logger.warning("Could not decrypt a saved community webhook")
        return None


def masked_webhook_url(value):
    url = read_webhook_secret(value)
    if not url:
        return ""
    parsed = urlparse(url)
    parts = [part for part in parsed.path.split("/") if part]
    webhook_id = parts[-2] if len(parts) >= 2 else "saved"
    return f"https://{parsed.netloc}/api/webhooks/{webhook_id}/••••••••"


def _home_destination_keys(db, group, community, *, include_previous=False):
    platform = community.platform.value if hasattr(community.platform, "value") else str(community.platform)
    keys = {(platform, str(community.platform_id))} if community.platform_id else set()
    if include_previous:
        # Older creates routed to linked platforms. Keep their existing cards
        # editable and exclude those destinations from a duplicate network send.
        previous = db.execute(text(
            "SELECT b.platform,b.guild_id FROM web_lfg_delivery_jobs j "
            "JOIN web_community_bot_configs b ON b.id=j.config_id AND b.platform=j.platform "
            "WHERE j.group_id=:group AND j.community_id=:community "
            "AND j.action='create' AND j.status IN ('delivered','queued') "
            "AND j.idempotency_key LIKE 'lfg:%'"
        ), {"group": group.id, "community": community.id}).fetchall()
        keys.update((str(row[0]), str(row[1])) for row in previous)
    return keys


def _platform_thumbnail(value):
    """External embeds need an absolute image URL even for QuestLog artwork."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or "\\" in value or any(char.isspace() or ord(char) < 32 for char in value):
        return None
    if value.startswith("/") and not value.startswith("//"):
        value = _QUESTLOG_ORIGIN + value
    try:
        parsed = urlparse(value)
        if (len(value) <= 2048 and parsed.scheme in {"http", "https"}
                and parsed.hostname and parsed.username is None and parsed.password is None):
            return value
    except ValueError:
        pass
    return None


def _query_url(url, **updates):
    parsed = urlparse(url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query.update({key: str(value) for key, value in updates.items() if value is not None})
    return urlunparse(parsed._replace(query=urlencode(query)))


def _discord_embed(embed_data):
    embed = {
        key: embed_data[key]
        for key in ("title", "description", "url", "color", "fields")
        if embed_data.get(key) not in (None, "")
    }
    thumbnail = embed_data.get("thumbnail")
    if thumbnail:
        embed["thumbnail"] = thumbnail if isinstance(thumbnail, dict) else {"url": thumbnail}
    footer = embed_data.get("footer")
    if footer:
        embed["footer"] = footer if isinstance(footer, dict) else {"text": footer}
    return embed


def _build_group_embed(db, group):
    from app.fluxer_guild.webhooks import build_lfg_embed_data
    from app.questlog_web.views_discovery import _parse_role_schema

    creator = db.query(WebUser).filter_by(id=group.creator_id).first()
    creator_name = (
        (creator.display_name or creator.username) if creator else "QuestLog player"
    )
    lfg_url = f"https://questlog.casual-heroes.com/lfg/{group.share_token or group.id}/"
    embed = build_lfg_embed_data(
        creator=creator_name,
        game_name=group.game_name,
        title=group.title,
        description=group.description or "",
        group_size=group.group_size,
        current_size=group.current_size,
        scheduled_time=group.scheduled_time,
        lfg_url=lfg_url,
        game_image_url=_platform_thumbnail(group.game_image_url),
        tanks_needed=group.tanks_needed or 0,
        healers_needed=group.healers_needed or 0,
        dps_needed=group.dps_needed or 0,
        support_needed=group.support_needed or 0,
        use_roles=bool(group.use_roles),
        role_schema=_parse_role_schema(group.role_schema),
        duration_hours=group.duration_hours,
        group_id=group.id,
        voice_link=group.voice_link,
        group_platform="web",
        is_full=group.status == "full",
        server_invite_link=group.server_invite_link,
        status=group.status,
    )
    embed["color"] = 0x6366F1
    embed["footer"] = "QuestLog LFG"
    embed["thread_name"] = f"{group.game_name} - {group.title}"[:100]
    return embed


def _bot_is_installed(db, platform, guild_id):
    """Return the provider's current bot-presence signal for a community."""
    try:
        if platform == "discord":
            row = db.execute(text(
                "SELECT bot_present FROM guilds WHERE guild_id=:guild "
                "AND left_at IS NULL LIMIT 1"
            ), {"guild": int(guild_id)}).fetchone()
        elif platform == "fluxer":
            row = db.execute(text(
                "SELECT bot_present FROM web_fluxer_guild_settings "
                "WHERE guild_id=:guild AND left_at IS NULL LIMIT 1"
            ), {"guild": str(guild_id)}).fetchone()
        else:
            return False
    except (TypeError, ValueError):
        return False
    return bool(row and row[0])


def _write_webhook_message(db, group_id, platform, metadata, message):
    if not isinstance(message, dict) or not message.get("id"):
        return
    parent_channel = str((metadata or {}).get("channel_id") or message.get("channel_id") or "")
    message_channel = str(message.get("channel_id") or parent_channel)
    thread_id = message_channel if message_channel and message_channel != parent_channel else None
    guild_id = str((metadata or {}).get("guild_id") or "0")
    db.execute(text(
        "DELETE FROM web_lfg_channel_messages "
        "WHERE group_id=:gid AND group_platform='web' AND platform=:platform "
        "AND guild_id=:guild"
    ), {"gid": group_id, "platform": f"{platform}_webhook", "guild": guild_id})
    db.execute(text(
        "INSERT INTO web_lfg_channel_messages "
        "(group_id, group_platform, platform, guild_id, channel_id, message_id, thread_id, created_at) "
        "VALUES (:gid, 'web', :platform, :guild, :channel, :message, :thread, :now)"
    ), {
        "gid": group_id,
        "platform": f"{platform}_webhook",
        "guild": guild_id,
        "channel": parent_channel or message_channel or "0",
        "message": str(message["id"]),
        "thread": thread_id,
        "now": int(time.time()),
    })


def _record_webhook_message(group_id, platform, metadata, message, db=None):
    if db is not None:
        _write_webhook_message(db, group_id, platform, metadata, message)
        return
    try:
        with get_db_session() as db:
            _write_webhook_message(db, group_id, platform, metadata, message)
            db.commit()
    except Exception as error:
        logger.warning("Could not track community LFG webhook message: %s", error)


def _post_webhook(platform, url, group_id, embed_data):
    return _post_webhook_result(platform, url, group_id, embed_data)["ok"]


def _post_webhook_result(platform, url, group_id, embed_data, db=None):
    metadata = None
    try:
        response = request_community_webhook(requests.get, url, timeout=5)
        if response.ok:
            metadata = response.json()
    except (requests.RequestException, ValueError):
        metadata = None

    payload = {
        "username": "QuestLog",
        "embeds": [_discord_embed(embed_data)],
        "allowed_mentions": {"parse": []},
        "thread_name": embed_data["thread_name"],
    }
    endpoint = _query_url(url, wait="true")
    try:
        response = request_community_webhook(requests.post, endpoint, json=payload, timeout=8)
        if response.status_code >= 400:
            # Incoming webhooks can create a thread themselves only when they
            # target a Discord Forum/Media channel.  Standard text-channel
            # webhooks still receive the same embed without a thread.
            payload.pop("thread_name", None)
            response = request_community_webhook(requests.post, endpoint, json=payload, timeout=8)
        response.raise_for_status()
        try:
            message = response.json()
        except ValueError:
            message = None
        _record_webhook_message(group_id, platform, metadata, message, db=db)
        return {"ok": True}
    except requests.RequestException as error:
        logger.warning("Community %s LFG webhook delivery failed: %s", platform, _webhook_failure_message(error))
        status = getattr(getattr(error, "response", None), "status_code", None)
        if status in (401, 403):
            code = "permission_missing"
            permanent = True
        elif status == 404:
            code = "destination_missing"
            permanent = True
        elif status == 429:
            code = "rate_limited"
            permanent = False
        elif status:
            code = f"http_{status}"
            permanent = 400 <= status < 500
        else:
            code = "network_error"
            permanent = False
        return {
            "ok": False,
            "code": code,
            "message": _webhook_failure_message(error),
            "permanent": permanent,
        }


def _queue_bot_delivery(db, row, embed_data):
    platform = row.platform.value if hasattr(row.platform, "value") else str(row.platform)
    guild_id = str(row.platform_id or "")
    if platform not in ("discord", "fluxer") or not guild_id:
        return False
    config = db.query(WebCommunityBotConfig).filter_by(
        platform=platform,
        guild_id=guild_id,
        event_type="lfg_announce",
        is_enabled=True,
    ).first()
    if not config or not config.channel_id:
        return False
    payload = json.dumps(embed_data)
    table = "discord_pending_broadcasts" if platform == "discord" else "fluxer_pending_broadcasts"
    db.execute(text(
        f"INSERT INTO {table} (guild_id, channel_id, payload, created_at) "
        "VALUES (:guild, :channel, :payload, :now)"
    ), {
        "guild": int(guild_id) if platform == "discord" else guild_id,
        "channel": int(config.channel_id) if platform == "discord" else config.channel_id,
        "payload": payload,
        "now": int(time.time()),
    })
    return True


def _delivery_configs(db, group, *, action="create"):
    """Resolve delivery destinations without copying webhook secrets to jobs."""
    if not group.community_id:
        return []
    community = db.query(WebCommunity).filter_by(id=group.community_id, is_active=True).first()
    if not community:
        return []
    keys = _home_destination_keys(db, group, community, include_previous=action != "create")
    destinations = []
    for platform in ("discord", "fluxer"):
        guild_ids = {guild_id for site, guild_id in keys if site == platform}
        if not guild_ids:
            continue
        configs = db.query(WebCommunityBotConfig).filter(
            WebCommunityBotConfig.platform == platform,
            WebCommunityBotConfig.guild_id.in_(guild_ids),
            WebCommunityBotConfig.event_type == "lfg_announce",
            WebCommunityBotConfig.is_enabled == True,
        ).all()
        for config in configs:
            url = read_webhook_secret(config.webhook_url)
            # The installed bot is the full-featured path: visible channel
            # card, thread lifecycle, edits, attendance, and deletion. A
            # saved webhook is the fallback when no bot channel is available.
            if config.channel_id and _bot_is_installed(db, platform, config.guild_id):
                destinations.append((platform, "bot", config))
            elif validate_community_webhook_url(url, platform):
                destinations.append((platform, "webhook", config))
    return destinations


def enqueue_webhook_fallback(db, bot_job_id, *, reason=None):
    """Create one idempotent webhook fallback for a failed bot delivery."""
    job = db.execute(text(
        "SELECT id,group_id,community_id,platform,config_id,action "
        "FROM web_lfg_delivery_jobs WHERE id=:id AND transport='bot' LIMIT 1"
    ), {"id": int(bot_job_id)}).mappings().first()
    if not job or not job["config_id"]:
        return False
    config = db.query(WebCommunityBotConfig).filter_by(id=job["config_id"]).first()
    if not config or not config.is_enabled:
        return False
    url = read_webhook_secret(config.webhook_url)
    if not validate_community_webhook_url(url, job["platform"]):
        return False
    now = int(time.time())
    key = f"lfg-fallback:{job['id']}:{job['action']}:{job['platform']}"
    result = db.execute(text(
        "INSERT IGNORE INTO web_lfg_delivery_jobs "
        "(group_id,community_id,platform,transport,config_id,action,status,attempts,"
        "max_attempts,next_attempt_at,idempotency_key,last_error_code,last_error_message,"
        "created_at,updated_at) VALUES "
        "(:group_id,:community_id,:platform,'webhook',:config_id,:action,'pending',0,"
        "5,:now,:key,'bot_fallback',:reason,:now,:now)"
    ), {
        "group_id": job["group_id"],
        "community_id": job["community_id"],
        "platform": job["platform"],
        "config_id": job["config_id"],
        "action": job["action"],
        "now": now,
        "key": key,
        "reason": str(reason or "Bot delivery failed; using the saved LFG webhook")[:500],
    })
    return bool(result.rowcount)


def enqueue_lfg_delivery(group_id, *, action="create"):
    """Write durable delivery work for a canonical LFG."""
    if action not in {"create", "update", "delete"}:
        raise ValueError("Unsupported LFG delivery action")
    now = int(time.time())
    queued = 0
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group or not group.community_id:
            return 0
        if action == "create":
            revision = str(group.created_at)
        else:
            snapshot = json.dumps({
                "title": group.title,
                "description": group.description,
                "size": [group.current_size, group.group_size],
                "schedule": group.scheduled_time,
                "status": group.status,
                "roles": [
                    group.tanks_needed,
                    group.healers_needed,
                    group.dps_needed,
                    group.support_needed,
                    group.role_schema,
                ],
            }, sort_keys=True, separators=(",", ":"), default=str)
            revision = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()[:20]
        for platform, transport, config in _delivery_configs(db, group, action=action):
            key = f"lfg:{group.id}:{action}:{platform}:{transport}:{config.id}:{revision}"
            result = db.execute(text(
                "INSERT IGNORE INTO web_lfg_delivery_jobs "
                "(group_id,community_id,platform,transport,config_id,action,status,attempts,"
                "max_attempts,next_attempt_at,idempotency_key,created_at,updated_at) VALUES "
                "(:group_id,:community_id,:platform,:transport,:config_id,:action,'pending',0,"
                "5,:now,:key,:now,:now)"
            ), {
                "group_id": group.id,
                "community_id": group.community_id,
                "platform": platform,
                "transport": transport,
                "config_id": config.id,
                "action": action,
                "key": key,
                "now": now,
            })
            queued += int(result.rowcount or 0)
        db.commit()
    return queued


def _community_for_delivery_config(db, config):
    """Resolve a bot/webhook config back to its active QuestLog community."""
    if config.community_id:
        community = db.query(WebCommunity).filter_by(
            id=config.community_id,
            is_active=True,
            is_banned=False,
        ).first()
        if community:
            return community
    return db.query(WebCommunity).filter(
        WebCommunity.platform == str(config.platform),
        WebCommunity.platform_id == str(config.guild_id),
        WebCommunity.is_active == True,
        WebCommunity.is_banned == False,
    ).first()


def _network_game_route(db, config, game_name):
    """Return ``(subscribed, bot_channel)`` for a network game route."""
    normalized_game = (game_name or "").strip().lower()
    if not normalized_game:
        return False, None
    if str(config.platform) == "discord":
        row = db.execute(text(
            "SELECT lfg_channel_id FROM lfg_games WHERE guild_id=:guild "
            "AND LOWER(game_name)=:game AND receive_network_lfg=1 "
            "AND enabled=1 LIMIT 1"
        ), {"guild": int(config.guild_id), "game": normalized_game}).fetchone()
    elif str(config.platform) == "fluxer":
        row = db.execute(text(
            "SELECT channel_id FROM web_fluxer_lfg_games WHERE guild_id=:guild "
            "AND LOWER(name)=:game AND receive_network_lfg=1 "
            "AND enabled=1 AND is_active=1 LIMIT 1"
        ), {"guild": str(config.guild_id), "game": normalized_game}).fetchone()
    else:
        return False, None
    if not row:
        return False, None
    return True, (str(row[0]).strip() if row[0] else None)


def enqueue_lfg_network_delivery(group_id, *, action="create"):
    """Queue one bot-first job per eligible QuestLog Network community."""
    if action not in {"create", "update", "delete"}:
        raise ValueError("Unsupported LFG network delivery action")
    now = int(time.time())
    queued = 0
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group or not group.allow_network_discovery:
            return 0

        home_keys = set()
        if group.community_id:
            home = db.query(WebCommunity).filter_by(
                id=group.community_id,
                is_active=True,
            ).first()
            if home:
                home_keys = _home_destination_keys(db, group, home, include_previous=True)

        if action == "create":
            revision = str(group.created_at)
        else:
            snapshot = json.dumps({
                "title": group.title,
                "description": group.description,
                "size": [group.current_size, group.group_size],
                "schedule": group.scheduled_time,
                "status": group.status,
            }, sort_keys=True, separators=(",", ":"), default=str)
            revision = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()[:20]

        configs = db.query(WebCommunityBotConfig).filter_by(
            event_type="lfg_announce",
            is_enabled=True,
        ).all()
        delivered_communities = set()
        for config in configs:
            platform = str(config.platform)
            destination_key = (platform, str(config.guild_id))
            if destination_key in home_keys:
                continue
            community = _community_for_delivery_config(db, config)
            if not community or not community.network_member or community.network_status != "approved":
                continue
            logical_id = community.community_group_id or community.id
            logical_key = (logical_id, platform)
            if logical_key in delivered_communities:
                continue

            game_subscribed, game_channel = _network_game_route(
                db,
                config,
                group.game_name,
            )
            if not game_subscribed:
                continue
            webhook_url = read_webhook_secret(config.webhook_url)
            webhook_ready = validate_community_webhook_url(webhook_url, platform)
            if game_channel and _bot_is_installed(db, platform, config.guild_id):
                transport = "bot"
            elif webhook_ready:
                transport = "webhook"
            else:
                continue

            key = (
                f"lfg-network:{group.id}:{action}:{platform}:{transport}:"
                f"{config.id}:{revision}"
            )
            result = db.execute(text(
                "INSERT IGNORE INTO web_lfg_delivery_jobs "
                "(group_id,community_id,platform,transport,config_id,action,status,attempts,"
                "max_attempts,next_attempt_at,idempotency_key,created_at,updated_at) VALUES "
                "(:group_id,:community_id,:platform,:transport,:config_id,:action,'pending',0,"
                "5,:now,:key,:now,:now)"
            ), {
                "group_id": group.id,
                "community_id": community.id,
                "platform": platform,
                "transport": transport,
                "config_id": config.id,
                "action": action,
                "now": now,
                "key": key,
            })
            if result.rowcount:
                delivered_communities.add(logical_key)
                queued += 1
        db.commit()
    return queued


def _queue_bot_delivery_config(db, config, embed_data, job, *, channel_id=None):
    platform = str(config.platform)
    destination_channel = channel_id or config.channel_id
    if platform not in ("discord", "fluxer") or not destination_channel:
        return {"ok": False, "code": "destination_missing", "message": "No bot channel is configured", "permanent": True}
    table = "discord_pending_broadcasts" if platform == "discord" else "fluxer_pending_broadcasts"
    try:
        payload = dict(embed_data)
        payload["action"] = {
            "create": "post",
            "update": "edit",
            "delete": "delete",
        }.get(job["action"], job["action"])
        payload["delivery_job_id"] = int(job["id"])
        payload["delivery_callback_url"] = (
            f"https://questlog.casual-heroes.com/api/v1/lfg/deliveries/{job['id']}/"
        )
        db.execute(text(
            f"INSERT INTO {table} (guild_id, channel_id, payload, created_at) "
            "VALUES (:guild,:channel,:payload,:now)"
        ), {
            "guild": int(config.guild_id) if platform == "discord" else config.guild_id,
            "channel": int(destination_channel) if platform == "discord" else destination_channel,
            "payload": json.dumps(payload),
            "now": int(time.time()),
        })
        return {"ok": True, "queued": True}
    except (TypeError, ValueError) as error:
        return {"ok": False, "code": "invalid_destination", "message": str(error), "permanent": True}


def _patch_webhook_result(db, config, group, embed_data):
    platform = str(config.platform)
    url = read_webhook_secret(config.webhook_url)
    if not validate_community_webhook_url(url, platform):
        return {"ok": False, "code": "destination_missing", "message": "The webhook is missing or invalid", "permanent": True}
    tracked = db.execute(text(
        "SELECT message_id,thread_id FROM web_lfg_channel_messages "
        "WHERE group_id=:group_id AND group_platform='web' AND platform=:platform "
        "AND guild_id=:guild_id ORDER BY created_at DESC LIMIT 1"
    ), {
        "group_id": group.id,
        "platform": f"{platform}_webhook",
        "guild_id": str(config.guild_id or "0"),
    }).fetchone()
    if not tracked:
        # A previous create may have failed before its message could be tracked.
        return _post_webhook_result(platform, url, group.id, embed_data, db=db)
    endpoint = f"{url.rstrip('/')}/messages/{tracked[0]}"
    if tracked[1]:
        endpoint = _query_url(endpoint, thread_id=tracked[1])
    payload = {"embeds": [_discord_embed(embed_data)], "allowed_mentions": {"parse": []}}
    try:
        request_community_webhook(requests.patch, endpoint, json=payload, timeout=8).raise_for_status()
        return {"ok": True}
    except requests.RequestException as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        return {
            "ok": False,
            "code": "permission_missing" if status in (401, 403) else (
                "destination_missing" if status == 404 else (
                    "rate_limited" if status == 429 else "network_error"
                )
            ),
            "message": _webhook_failure_message(error),
            "permanent": status in (401, 403, 404),
        }


def _delete_webhook_result(db, config, group):
    """Delete a tracked webhook message; an already-missing message is success."""
    platform = str(config.platform)
    url = read_webhook_secret(config.webhook_url)
    if not validate_community_webhook_url(url, platform):
        return {"ok": False, "code": "destination_missing", "message": "The webhook is missing or invalid", "permanent": True}
    tracked = db.execute(text(
        "SELECT message_id,thread_id FROM web_lfg_channel_messages "
        "WHERE group_id=:group_id AND group_platform='web' AND platform=:platform "
        "AND guild_id=:guild_id ORDER BY created_at DESC LIMIT 1"
    ), {
        "group_id": group.id,
        "platform": f"{platform}_webhook",
        "guild_id": str(config.guild_id or "0"),
    }).fetchone()
    if not tracked:
        return {"ok": True}
    endpoint = f"{url.rstrip('/')}/messages/{tracked[0]}"
    if tracked[1]:
        endpoint = _query_url(endpoint, thread_id=tracked[1])
    try:
        response = request_community_webhook(requests.delete, endpoint, timeout=8)
        if response.status_code != 404:
            response.raise_for_status()
        db.execute(text(
            "DELETE FROM web_lfg_channel_messages "
            "WHERE group_id=:group_id AND group_platform='web' "
            "AND platform=:platform AND guild_id=:guild_id"
        ), {
            "group_id": group.id,
            "platform": f"{platform}_webhook",
            "guild_id": str(config.guild_id or "0"),
        })
        return {"ok": True}
    except requests.RequestException as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        return {
            "ok": False,
            "code": "permission_missing" if status in (401, 403) else (
                "rate_limited" if status == 429 else "network_error"
            ),
            "message": _webhook_failure_message(error),
            "permanent": status in (401, 403),
        }


def _perform_delivery_job(job):
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=job["group_id"]).first()
        config = db.query(WebCommunityBotConfig).filter_by(id=job["config_id"]).first()
        if not group:
            return {"ok": False, "code": "lfg_not_found", "message": "LFG no longer exists", "permanent": True}
        if not config or not config.is_enabled:
            return {"ok": False, "code": "destination_missing", "message": "Delivery destination is disabled", "permanent": True}
        embed_data = _build_group_embed(db, group)
        if job["transport"] == "bot":
            channel_id = None
            if str(job.get("idempotency_key") or "").startswith("lfg-network:"):
                subscribed, channel_id = _network_game_route(
                    db,
                    config,
                    group.game_name,
                )
                if not subscribed or not channel_id:
                    return {
                        "ok": False,
                        "code": "destination_missing",
                        "message": "The network game channel is no longer configured",
                        "permanent": True,
                    }
            return _queue_bot_delivery_config(
                db,
                config,
                embed_data,
                job,
                channel_id=channel_id,
            )
        if job["action"] == "delete":
            return _delete_webhook_result(db, config, group)
        if job["action"] == "update":
            return _patch_webhook_result(db, config, group, embed_data)
        url = read_webhook_secret(config.webhook_url)
        if not validate_community_webhook_url(url, job["platform"]):
            return {"ok": False, "code": "destination_missing", "message": "The webhook is missing or invalid", "permanent": True}
        return _post_webhook_result(job["platform"], url, group.id, embed_data, db=db)


def process_lfg_delivery_jobs(*, limit=25, group_id=None, worker=None):
    """Claim and process pending outbox jobs with retry and dead-letter states."""
    now = int(time.time())
    worker = worker or f"{socket.gethostname()}:{int(time.time())}"
    with get_db_session() as db:
        # A process can exit after claiming a job. Return stale claims to the
        # queue so a later worker can safely continue the delivery.
        db.execute(text(
            "UPDATE web_lfg_delivery_jobs SET status='retrying',locked_at=NULL,locked_by=NULL,"
            "next_attempt_at=:now,updated_at=:now,last_error_code='worker_interrupted',"
            "last_error_message='The previous delivery worker stopped before finishing.' "
            "WHERE status='processing' AND locked_at<:stale"
        ), {"now": now, "stale": now - 600})
        exhausted_bot_jobs = db.execute(text(
            "SELECT id FROM web_lfg_delivery_jobs WHERE status='queued' "
            "AND transport='bot' AND last_attempt_at<:stale "
            "AND attempts>=max_attempts"
        ), {"stale": now - 600}).fetchall()
        for exhausted in exhausted_bot_jobs:
            fallback_queued = enqueue_webhook_fallback(
                db,
                exhausted[0],
                reason="The bot did not acknowledge delivery after repeated attempts",
            )
            db.execute(text(
                "UPDATE web_lfg_delivery_jobs SET status='dead_letter',next_attempt_at=:now,"
                "updated_at=:now,last_error_code='bot_ack_timeout',"
                "last_error_message=:message WHERE id=:id"
            ), {
                "now": now,
                "id": exhausted[0],
                "message": (
                    "Bot acknowledgement timed out; webhook fallback queued."
                    if fallback_queued else
                    "The bot did not acknowledge delivery after repeated attempts."
                ),
            })
            if fallback_queued:
                db.execute(text(
                    "UPDATE web_lfg_delivery_jobs SET status='fallback',"
                    "last_error_code='bot_fallback' WHERE id=:id"
                ), {"id": exhausted[0]})
        db.execute(text(
            "UPDATE web_lfg_delivery_jobs SET status='retrying',next_attempt_at=:now,"
            "updated_at=:now,last_error_code='bot_ack_timeout',"
            "last_error_message='The bot did not acknowledge this delivery in time.' "
            "WHERE status='queued' AND last_attempt_at<:stale AND attempts<max_attempts"
        ), {"now": now, "stale": now - 600})
        filters = ["status IN ('pending','retrying')", "next_attempt_at<=:now"]
        params = {"now": now, "limit": max(1, min(int(limit), 100))}
        if group_id:
            filters.append("group_id=:group_id")
            params["group_id"] = int(group_id)
        rows = db.execute(text(
            "SELECT id,group_id,community_id,platform,transport,config_id,action,status,"
            "attempts,max_attempts,idempotency_key FROM web_lfg_delivery_jobs WHERE "
            + " AND ".join(filters)
            + " ORDER BY created_at ASC LIMIT :limit FOR UPDATE"
        ), params).mappings().all()
        job_ids = [row["id"] for row in rows]
        if job_ids:
            db.execute(text(
                "UPDATE web_lfg_delivery_jobs SET status='processing',locked_at=:now,"
                "locked_by=:worker,updated_at=:now WHERE id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)), {
                "now": now,
                "worker": worker[:80],
                "ids": job_ids,
            })
        db.commit()

    processed = {"queued": 0, "delivered": 0, "retrying": 0, "dead_letter": 0}
    for row in rows:
        job = dict(row)
        try:
            outcome = _perform_delivery_job(job)
        except Exception as error:
            logger.exception("Unexpected LFG delivery job failure for %s", job["id"])
            outcome = {"ok": False, "code": "internal_error", "message": _webhook_failure_message(error), "permanent": False}
        attempt = int(job["attempts"] or 0) + 1
        if outcome.get("ok"):
            status = "queued" if outcome.get("queued") else "delivered"
            next_attempt = now
            processed[status] += 1
        else:
            exhausted = attempt >= int(job["max_attempts"] or 5)
            status = "dead_letter" if outcome.get("permanent") or exhausted else "retrying"
            next_attempt = now + min(3600, 60 * (2 ** max(0, attempt - 1)))
            processed[status] += 1
        with get_db_session() as db:
            fallback_queued = False
            if job["transport"] == "bot" and status == "dead_letter":
                fallback_queued = enqueue_webhook_fallback(
                    db,
                    job["id"],
                    reason=outcome.get("message") or "Bot delivery failed",
                )
            stored_status = "fallback" if fallback_queued else status
            db.execute(text(
                "UPDATE web_lfg_delivery_jobs SET status=:status,attempts=:attempts,"
                "next_attempt_at=:next_attempt,last_attempt_at=:now,"
                "delivered_at=:delivered,last_error_code=:code,last_error_message=:message,"
                "locked_at=NULL,locked_by=NULL,updated_at=:now WHERE id=:id"
            ), {
                "status": stored_status,
                "attempts": attempt,
                "next_attempt": next_attempt,
                "now": int(time.time()),
                "delivered": int(time.time()) if status == "delivered" else None,
                "code": (
                    "bot_fallback" if fallback_queued else
                    (None if status in {"queued", "delivered"} else outcome.get("code", "delivery_failed")[:80])
                ),
                "message": (
                    "Bot delivery failed; webhook fallback queued."
                    if fallback_queued else
                    (None if status in {"queued", "delivered"} else outcome.get("message", "Delivery failed")[:500])
                ),
                "id": job["id"],
            })
            if fallback_queued:
                logger.info(
                    "Queued webhook fallback for failed bot LFG delivery %s",
                    job["id"],
                )
    return processed


def lfg_delivery_summary(*, group_id=None, community_id=None, limit=25):
    filters = []
    params = {"limit": max(1, min(int(limit), 100))}
    if group_id:
        filters.append("j.group_id=:group_id")
        params["group_id"] = int(group_id)
    if community_id:
        filters.append("j.community_id=:community_id")
        params["community_id"] = int(community_id)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT j.id,j.group_id,j.platform,j.transport,j.action,j.status,j.attempts,j.max_attempts,j.idempotency_key,"
            "j.next_attempt_at,j.last_attempt_at,j.delivered_at,j.last_error_code,j.last_error_message,"
            "j.created_at,j.updated_at,g.title AS group_title,g.game_name "
            "FROM web_lfg_delivery_jobs j LEFT JOIN web_lfg_groups g ON g.id=j.group_id" + where
            + " ORDER BY j.created_at DESC LIMIT :limit"
        ), params).mappings().all()
    jobs = [dict(row) for row in rows]
    counts = {}
    for job in jobs:
        counts[job["status"]] = counts.get(job["status"], 0) + 1
    return {"counts": counts, "jobs": jobs}


def deliver_community_lfg(group_id):
    """Enqueue and immediately attempt local delivery without losing failures."""
    enqueue_lfg_delivery(group_id, action="create")
    process_lfg_delivery_jobs(group_id=group_id)
    summary = lfg_delivery_summary(group_id=group_id)
    return {
        "webhooks": sum(1 for job in summary["jobs"] if job["transport"] == "webhook" and job["status"] == "delivered"),
        "bots": sum(1 for job in summary["jobs"] if job["transport"] == "bot" and job["status"] in {"queued", "delivered"}),
        "pending": summary["counts"].get("pending", 0) + summary["counts"].get("queued", 0) + summary["counts"].get("retrying", 0),
        "failed": summary["counts"].get("dead_letter", 0),
    }


def deliver_network_lfg(group_id):
    """Queue and start bot-first delivery to every eligible network community."""
    queued = enqueue_lfg_network_delivery(group_id, action="create")
    processed = process_lfg_delivery_jobs(group_id=group_id)
    summary = lfg_delivery_summary(group_id=group_id, limit=100)
    network_jobs = [
        job for job in summary["jobs"]
        if str(job.get("idempotency_key") or "").startswith("lfg-network:")
    ]
    return {
        "success": True,
        "queued": queued,
        "bots": sum(
            1 for job in network_jobs
            if job["transport"] == "bot" and job["status"] in {"queued", "delivered"}
        ),
        "webhooks": sum(
            1 for job in network_jobs
            if job["transport"] == "webhook" and job["status"] == "delivered"
        ),
        "pending": sum(
            1 for job in network_jobs
            if job["status"] in {"pending", "queued", "retrying", "processing"}
        ),
        "failed": sum(1 for job in network_jobs if job["status"] == "dead_letter"),
    }


def refresh_community_webhook_lfg(group_id, embed_data, *, action="update"):
    """Durably refresh tracked webhook embeds after roster/status changes."""
    enqueue_lfg_delivery(group_id, action=action)
    return process_lfg_delivery_jobs(group_id=group_id)
