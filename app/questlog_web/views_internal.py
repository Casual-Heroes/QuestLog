# views_internal.py - Internal API for bot <-> web platform communication
#
# These endpoints are called by the QuestLog bots (Discord + Fluxer).
# Authenticated via X-Bot-Secret header (shared secret in secrets.env).
# NOT public-facing - only called from localhost or trusted bot servers.

import json
import asyncio
import re
import time
import logging

from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings

from sqlalchemy import text as sa_text
from app.db import get_db_session
from .models import WebCommunityBotConfig, WebLFGGroup, WebBridgeConfig, WebBridgeRelayQueue, WebBridgeMessageMap, WebBridgePendingReaction, WebBridgePendingDeletion, WebBridgePendingEdit, WebFluxerGuildRole, WebFluxerGuildSettings, WebFluxerGuildAction, WebBridgeThreadMap, WebFluxerReactionRole
from .lfg_delivery import read_webhook_secret, store_webhook_secret, validate_community_webhook_url

logger = logging.getLogger(__name__)

# Matches raw platform mention tokens we pass through from bots
# Discord/Fluxer: <@123456789> or <@!123456789>
_DISCORD_MENTION_RE = re.compile(r'<@!?(\d+)>')


def _resolve_mentions(content: str, mentions: list, source_platform: str, target_platform: str, db) -> str:
    """Translate linked Discord and Fluxer user mentions."""
    if (
        not content
        or source_platform not in {"discord", "fluxer"}
        or target_platform not in {"discord", "fluxer"}
        or source_platform == target_platform
        or not mentions
    ):
        return content
    id_map = {str(item["id"]): item for item in mentions if item.get("id")}
    if not id_map:
        return content
    ids = list(id_map)
    placeholders = ",".join(f":id{index}" for index in range(len(ids)))
    params = {f"id{index}": value for index, value in enumerate(ids)}
    if source_platform == "discord":
        sql = sa_text(
            f"SELECT discord_id, fluxer_id FROM web_users "
            f"WHERE discord_id IN ({placeholders})"
        )
    else:
        sql = sa_text(
            f"SELECT fluxer_id, discord_id FROM web_users "
            f"WHERE fluxer_id IN ({placeholders})"
        )
    swap_map = {
        str(row[0]): str(row[1]) if row[1] else None
        for row in db.execute(sql, params).fetchall()
    }

    def replace_mention(match):
        source_id = match.group(1)
        target_id = swap_map.get(source_id)
        if target_id:
            return f"<@{target_id}>"
        display = id_map.get(source_id, {}).get("display_name", source_id)
        return f"@{display}"

    return _DISCORD_MENTION_RE.sub(replace_mention, content)


_INTERNAL_ALLOWED_IPS = {'127.0.0.1', '::1', ''}  # '' = Unix socket (always local)

def _check_bot_auth(request) -> bool:
    """Verify the request comes from the bot: local connection + shared secret (constant-time comparison).
    REMOTE_ADDR is '' for Unix socket connections (nginx -> gunicorn via socket) and '127.0.0.1' for TCP.
    Both are local-only - no external IP can arrive with an empty REMOTE_ADDR via a Unix socket.
    """
    import hmac
    # Restrict to localhost connections only
    remote_ip = request.META.get('REMOTE_ADDR', '')
    if remote_ip not in _INTERNAL_ALLOWED_IPS:
        logger.warning(f"Internal API rejected non-local IP: {remote_ip}")
        return False
    secret = getattr(settings, 'BOT_INTERNAL_SECRET', '')
    if not secret:
        logger.warning("BOT_INTERNAL_SECRET not configured - internal API disabled")
        return False
    provided = request.META.get('HTTP_X_BOT_SECRET', '')
    return hmac.compare_digest(provided, secret)


def _quest_control_bot_platform(request) -> str | None:
    """Return the platform bound to this Quest Control credential.

    Quest Control exposes server passwords and lifecycle actions, so it must
    not use the generic secret shared by unrelated internal bot APIs.
    """
    import hmac

    remote_ip = request.META.get('REMOTE_ADDR', '')
    if remote_ip not in _INTERNAL_ALLOWED_IPS:
        logger.warning("Quest Control rejected non-local IP: %s", remote_ip)
        return None
    discord_secret = getattr(settings, 'QUEST_CONTROL_DISCORD_SECRET', '')
    fluxer_secret = getattr(settings, 'QUEST_CONTROL_FLUXER_SECRET', '')
    generic_secret = getattr(settings, 'BOT_INTERNAL_SECRET', '')
    if (
        not discord_secret
        or not fluxer_secret
        or hmac.compare_digest(discord_secret, fluxer_secret)
        or (
            generic_secret
            and (
                hmac.compare_digest(discord_secret, generic_secret)
                or hmac.compare_digest(fluxer_secret, generic_secret)
            )
        )
    ):
        logger.error(
            "Quest Control credentials are missing or not independently distinct"
        )
        return None
    provided = request.META.get('HTTP_X_BOT_SECRET', '')
    if hmac.compare_digest(provided, discord_secret):
        return 'discord'
    if hmac.compare_digest(provided, fluxer_secret):
        return 'fluxer'
    return None


_QUEST_CONTROL_INSTANCE_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


def _quest_control_instance_for_guild(
    instance_name: str,
    guild_id: str,
    platform: str,
) -> dict | None:
    """Return a configured instance only when it belongs to this platform guild."""
    if (
        not _QUEST_CONTROL_INSTANCE_RE.fullmatch(instance_name or '')
        or not str(guild_id or '').isdigit()
    ):
        return None
    guild_column = {
        'discord': 'discord_guild_id',
        'fluxer': 'fluxer_guild_id',
    }.get(platform)
    if not guild_column:
        return None
    with get_db_session() as db:
        row = db.execute(sa_text(
            "SELECT instance_name, public_ip, show_password, server_password, backups_enabled "
            "FROM gamebot_configs "
            f"WHERE instance_name=:instance AND {guild_column}=:guild "
            "AND configured=1 LIMIT 1"
        ), {
            'instance': instance_name,
            'guild': str(guild_id),
        }).fetchone()
    return dict(row._mapping) if row else None


def _fluxer_quest_control_instance(instance_name: str, guild_id: str) -> dict | None:
    """Compatibility wrapper for existing Fluxer callers and tests."""
    return _quest_control_instance_for_guild(instance_name, guild_id, 'fluxer')


async def _fetch_quest_control_status(instance_name: str, public_ip: str | None) -> dict:
    """Read one AMP instance through Quest Control's server-side credentials."""
    from .quest_control_mods import _connect_amp_instance

    result = {
        'state': 'Unknown', 'is_running': False, 'uptime': None,
        'cpu': None, 'ram_mb': None, 'ram_max_mb': None,
        'player_count': 0, 'player_max': 0, 'ip': None, 'port': None,
    }
    instance = await _connect_amp_instance(instance_name)
    state_name = getattr(
        getattr(instance, 'app_state', None),
        'name',
        str(getattr(instance, 'app_state', 'unknown')),
    )
    state_labels = {
        'ready': 'Running', 'stopped': 'Stopped', 'pre_start': 'Pre-Start',
        'configuring': 'Configuring', 'starting': 'Starting',
        'restarting': 'Restarting', 'stopping': 'Stopping',
        'sleeping': 'Sleeping', 'failed': 'Failed', 'suspended': 'Suspended',
    }
    result['state'] = state_labels.get(
        state_name,
        state_name.replace('_', ' ').title(),
    )
    result['is_running'] = state_name == 'ready'

    if result['is_running']:
        status = await instance.get_status(format_data=False)
        status = status if isinstance(status, dict) else {}
        metrics = status.get('metrics') or status.get('Metrics') or {}
        result['uptime'] = status.get('uptime') or status.get('Uptime')

        def metric(*names):
            return next((metrics[name] for name in names if name in metrics), {})

        def value(item, *names):
            return next((item[name] for name in names if item.get(name) is not None), 0)

        cpu = metric('cpu_usage', 'CPU Usage', 'CPUUsage')
        memory = metric('memory_usage', 'Memory Usage', 'MemoryUsage')
        users = metric('active_users', 'Active Users', 'ActiveUsers')
        result['cpu'] = value(cpu, 'percent', 'Percent') if cpu else None
        result['ram_mb'] = value(memory, 'raw_value', 'RawValue') if memory else None
        result['ram_max_mb'] = value(memory, 'max_value', 'MaxValue') if memory else None
        result['player_count'] = int(value(users, 'raw_value', 'RawValue')) if users else 0
        result['player_max'] = int(value(users, 'max_value', 'MaxValue')) if users else 0
        try:
            summary = await instance.get_analytics_summary(period_days=30)
            result['top_players'] = [
                {
                    'username': str(getattr(player, 'username', '')).strip(),
                    'session_time': str(getattr(player, 'display_session_time', '')).strip(),
                }
                for player in (getattr(summary, 'top_players', []) or [])[:10]
                if str(getattr(player, 'username', '')).strip()
            ]
        except Exception:
            result['top_players'] = []

    try:
        ports = await instance.get_port_summaries(format_data=False)
    except Exception:
        ports = []
    excluded = ('sftp', 'control panel', 'telnet', 'allocs', 'webserver', 'metrics')
    visible = [
        port for port in (ports or [])
        if not port.get('internalonly', False)
        and port.get('port') is not None
        and not any(term in str(port.get('name', '')).lower() for term in excluded)
    ]
    preferred = ('server and steam port', 'game and mods port', 'game port', 'server port', 'query port')
    selected = next(
        (port for name in preferred for port in visible if name in str(port.get('name', '')).lower()),
        visible[0] if visible else None,
    )
    if selected:
        result['ip'] = public_ip or selected.get('ip') or selected.get('hostname') or selected.get('address')
        result['port'] = str(selected.get('port') or '')
    return result


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def api_internal_quest_control_server(request):
    """Tenant-bound bot gateway for Quest Control status and actions."""
    authenticated_platform = _quest_control_bot_platform(request)
    if authenticated_platform is None:
        return JsonResponse({'ok': False, 'error': 'Unauthorized'}, status=401)

    if request.method == 'GET':
        instance_name = request.GET.get('instance', '').strip()
        guild_id = request.GET.get('guild_id', '').strip()
        platform = request.GET.get('platform', 'fluxer').strip().lower()
        if platform not in ('discord', 'fluxer'):
            return JsonResponse({'ok': False, 'error': 'Invalid platform'}, status=400)
        if platform != authenticated_platform:
            return JsonResponse({'ok': False, 'error': 'Unauthorized platform'}, status=403)
        config = (
            _fluxer_quest_control_instance(instance_name, guild_id)
            if platform == 'fluxer'
            else _quest_control_instance_for_guild(instance_name, guild_id, platform)
        )
        if not config:
            return JsonResponse({'ok': False, 'error': 'Instance not available for this guild'}, status=404)
        try:
            status = asyncio.run(asyncio.wait_for(
                _fetch_quest_control_status(instance_name, config.get('public_ip')),
                timeout=15,
            ))
        except Exception:
            logger.exception('Quest Control internal status failed for %s', instance_name)
            return JsonResponse({'ok': False, 'error': 'Server status unavailable'}, status=502)
        if config.get('show_password') and config.get('server_password'):
            status['server_password'] = str(config['server_password'])
        return JsonResponse({'ok': True, 'status': status})

    if request.content_type != 'application/json':
        return JsonResponse({'ok': False, 'error': 'JSON content type required'}, status=415)
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({'ok': False, 'error': 'A JSON object is required'}, status=400)

    instance_name = str(body.get('instance') or '').strip()
    guild_id = str(body.get('guild_id') or '').strip()
    platform = str(body.get('platform') or 'fluxer').strip().lower()
    action = str(body.get('action') or '').strip().lower()
    if platform not in ('discord', 'fluxer'):
        return JsonResponse({'ok': False, 'error': 'Invalid platform'}, status=400)
    if platform != authenticated_platform:
        return JsonResponse({'ok': False, 'error': 'Unauthorized platform'}, status=403)
    if action not in {'start', 'stop', 'restart', 'backup'}:
        return JsonResponse({'ok': False, 'error': 'Unsupported action'}, status=400)
    config = (
        _fluxer_quest_control_instance(instance_name, guild_id)
        if platform == 'fluxer'
        else _quest_control_instance_for_guild(instance_name, guild_id, platform)
    )
    if not config:
        return JsonResponse({'ok': False, 'error': 'Instance not available for this guild'}, status=404)
    if action == 'backup' and not config.get('backups_enabled'):
        return JsonResponse({'ok': False, 'error': 'Backups are not enabled for this instance'}, status=409)

    try:
        if action == 'backup':
            with get_db_session() as db:
                db.execute(sa_text(
                    "INSERT INTO gamebot_backup_run_requests (instance_name, requested_at) "
                    "VALUES (:instance, :requested_at)"
                ), {'instance': instance_name, 'requested_at': int(time.time())})
            result = {'action': action, 'instance': instance_name, 'queued': True}
        else:
            from .quest_control_mods import perform_server_action
            result = perform_server_action(instance_name, action)
    except Exception:
        logger.exception(
            'Quest Control internal action failed for %s action=%s',
            instance_name,
            action,
        )
        return JsonResponse({'ok': False, 'error': 'Server action failed'}, status=502)
    return JsonResponse({'ok': True, **result})


def _config_dict(cfg: WebCommunityBotConfig) -> dict:
    return {
        'id': cfg.id,
        'community_id': cfg.community_id,
        'platform': cfg.platform,
        'guild_id': cfg.guild_id,
        'guild_name': cfg.guild_name,
        'channel_id': cfg.channel_id,
        'channel_name': cfg.channel_name,
        'event_type': cfg.event_type,
        'is_enabled': cfg.is_enabled,
    }


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def api_internal_bot_config(request):
    """
    GET  ?platform=fluxer&guild_id=123 - fetch configs for a guild
    POST - register or update a channel subscription (called by !setup command)
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    if request.method == 'GET':
        platform = request.GET.get('platform', '').strip()
        guild_id = request.GET.get('guild_id', '').strip()
        if not platform or not guild_id:
            return JsonResponse({'error': 'platform and guild_id required'}, status=400)

        with get_db_session() as db:
            configs = db.query(WebCommunityBotConfig).filter_by(
                platform=platform, guild_id=guild_id
            ).all()
            return JsonResponse({'configs': [_config_dict(c) for c in configs]})

    # POST - register/update subscription
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    platform = data.get('platform', '').strip()
    guild_id = data.get('guild_id', '').strip()
    event_type = data.get('event_type', '').strip()

    if not all([platform, guild_id, event_type]):
        return JsonResponse({'error': 'platform, guild_id, event_type required'}, status=400)

    # Only allow known platforms and event types
    if platform not in ('discord', 'fluxer'):
        return JsonResponse({'error': 'Invalid platform'}, status=400)
    if event_type not in ('lfg_announce',):
        return JsonResponse({'error': 'Invalid event_type'}, status=400)

    # Validate webhook_url if provided against the platform allowlist.
    webhook_url = data.get('webhook_url') or ''
    if webhook_url and not validate_community_webhook_url(webhook_url, platform):
        return JsonResponse({'error': 'Invalid webhook_url'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        cfg = db.query(WebCommunityBotConfig).filter_by(
            platform=platform, guild_id=guild_id, event_type=event_type
        ).first()

        if cfg:
            cfg.channel_id = data.get('channel_id') or cfg.channel_id
            cfg.channel_name = data.get('channel_name') or cfg.channel_name
            if webhook_url:
                cfg.webhook_url = store_webhook_secret(webhook_url)
            cfg.guild_name = data.get('guild_name') or cfg.guild_name
            cfg.is_enabled = True
            cfg.updated_at = now
        else:
            cfg = WebCommunityBotConfig(
                platform=platform,
                guild_id=guild_id,
                guild_name=data.get('guild_name'),
                channel_id=data.get('channel_id'),
                channel_name=data.get('channel_name'),
                webhook_url=store_webhook_secret(webhook_url) if webhook_url else None,
                event_type=event_type,
                is_enabled=True,
                created_at=now,
                updated_at=now,
            )
            db.add(cfg)
        db.commit()
        db.refresh(cfg)
        return JsonResponse({'success': True, 'config': _config_dict(cfg)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_broadcast_lfg(request, lfg_id):
    """
    POST /api/internal/lfg/<id>/broadcast/
    Called by the web platform when user clicks "Broadcast to Network".
    Fires the LFG embed to all opted-in communities.
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    import requests as _req

    with get_db_session() as db:
        lfg = db.query(WebLFGGroup).filter_by(id=lfg_id).first()
        if not lfg:
            return JsonResponse({'error': 'LFG not found'}, status=404)

        # Get all enabled lfg_announce webhook URLs
        configs = db.query(WebCommunityBotConfig).filter_by(
            event_type='lfg_announce', is_enabled=True
        ).filter(WebCommunityBotConfig.webhook_url.isnot(None)).all()

        webhook_urls = [read_webhook_secret(c.webhook_url) for c in configs]
        webhook_urls = [url for url in webhook_urls if url]
        lfg_data = {
            'title': lfg.title,
            'game': lfg.game_name,
            'description': lfg.description or '',
            'group_size': lfg.group_size,
            'current_size': lfg.current_size,
            'voice_platform': lfg.voice_platform or '',
            'game_image_url': lfg.game_image_url or '',
        }

    if not webhook_urls:
        return JsonResponse({'success': True, 'sent': 0, 'message': 'No subscribed communities'})

    # Build the embed
    desc_parts = []
    if lfg_data['description']:
        desc_parts.append(lfg_data['description'])
    desc_parts.append(f"\n[Join on QuestLog](https://questlog.casual-heroes.com/lfg/)")

    embed = {
        "title": f"LFG - {lfg_data['game']}: {lfg_data['title']}",
        "description": "\n".join(desc_parts),
        "url": "https://questlog.casual-heroes.com/lfg/",
        "color": 0xFEE75C,
        "fields": [
            {"name": "Game", "value": lfg_data['game'], "inline": True},
            {"name": "Group Size", "value": f"{lfg_data['current_size']}/{lfg_data['group_size']}", "inline": True},
        ],
        "footer": {"text": "QuestLog Network | questlog.casual-heroes.com/lfg/"},
    }
    if lfg_data['voice_platform']:
        embed["fields"].append({"name": "Voice", "value": lfg_data['voice_platform'].title(), "inline": True})
    if lfg_data['game_image_url']:
        embed["thumbnail"] = {"url": lfg_data['game_image_url']}

    payload = {"username": "QuestLog Network", "embeds": [embed]}

    sent = 0
    import threading

    def fire(url):
        nonlocal sent
        try:
            r = _req.post(url, json=payload, timeout=6)
            if r.status_code in (200, 204):
                sent += 1
        except Exception as e:
            logger.warning(f"Network LFG broadcast failed for {url[:50]}: {e}")

    threads = [threading.Thread(target=fire, args=(url,), daemon=True) for url in webhook_urls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=8)

    return JsonResponse({'success': True, 'sent': sent, 'total': len(webhook_urls)})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_guild_names(request):
    """
    POST /ql/internal/guild-names/
    Called by the Fluxer bot on startup (on_ready) with the list of guilds it is in.
    Updates guild_name in web_fluxer_guild_channels so the admin UI can show names.

    Body: {"guilds": [{"id": "123456", "name": "Casual Heroes"}, ...]}
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    guilds = data.get('guilds', [])
    if not isinstance(guilds, list):
        return JsonResponse({'error': 'guilds must be a list'}, status=400)

    updated = 0
    with get_db_session() as db:
        for g in guilds:
            guild_id = str(g.get('id', '')).strip()
            guild_name = str(g.get('name', '')).strip()
            if not guild_id or not guild_name:
                continue
            # Update channel table
            result = db.execute(sa_text(
                "UPDATE web_fluxer_guild_channels "
                "SET guild_name = :name "
                "WHERE guild_id = :gid AND (guild_name = '' OR guild_name IS NULL OR guild_name != :name)"
            ), {'name': guild_name, 'gid': guild_id})
            updated += result.rowcount
            # Also update settings table if a row exists (bot owns the guild_name field)
            db.execute(sa_text(
                "UPDATE web_fluxer_guild_settings "
                "SET guild_name = :name "
                "WHERE guild_id = :gid AND (guild_name = '' OR guild_name IS NULL OR guild_name != :name)"
            ), {'name': guild_name, 'gid': guild_id})
        db.commit()

    logger.info(f'api_internal_guild_names: updated {updated} rows for {len(guilds)} guilds')
    return JsonResponse({'success': True, 'updated': updated})


# =============================================================================
# BRIDGE RELAY (chat message relay between Discord and Fluxer)
# =============================================================================

@csrf_exempt
@require_http_methods(['POST'])
def api_internal_bridge_relay(request):
    """
    POST /ql/internal/bridge/relay/
    Called by either bot when a bridged channel receives a message.

    Body: {
        "discord_channel_id": "...",   // OR "fluxer_channel_id"
        "source_platform": "discord",  // or "fluxer"
        "author_name": "Username",
        "author_avatar": "https://...",  // optional
        "content": "Message text"
    }

    Anti-loop: bots must NOT call this for messages they sent themselves
    (check author.id != bot.user.id before calling).
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    source_platform = data.get('source_platform', '').strip()
    author_name = str(data.get('author_name', 'Unknown'))[:80]
    author_avatar = data.get('author_avatar') or None
    if author_avatar:
        _allowed_avatar_prefixes = (
            'https://cdn.discordapp.com/',
            'https://fluxerusercontent.com/',
            'https://avatars.githubusercontent.com/',
            'https://media.discordapp.net/',
        )
        if not any(author_avatar.startswith(p) for p in _allowed_avatar_prefixes):
            author_avatar = None
    content = str(data.get('content', '')).strip()
    source_message_id = str(data.get('source_message_id', '') or '')[:255] or None
    reply_quote = str(data.get('reply_quote', '') or '')[:200] or None
    reply_to_message_id = str(data.get('reply_to_message_id', '') or '')[:255] or None

    # Mentions: list of {id, display_name} with source-platform native user IDs
    raw_mentions = data.get('mentions') or []
    mentions = []
    if isinstance(raw_mentions, list):
        for m in raw_mentions[:50]:
            if isinstance(m, dict) and m.get('id'):
                mentions.append({
                    'id': str(m['id'])[:64],
                    'display_name': str(m.get('display_name', '') or '')[:80],
                })
    mentions_json_str = json.dumps(mentions) if mentions else None

    # Attachments: list of {url, filename, content_type} - URLs must be https
    raw_attachments = data.get('attachments') or []
    attachments = []
    if isinstance(raw_attachments, list):
        for att in raw_attachments[:10]:
            if not isinstance(att, dict):
                continue
            url = str(att.get('url', '') or '').strip()[:500]
            if not url.startswith('https://'):
                continue
            discord_url = str(att.get('discord_url', '') or '').strip()[:500]
            entry = {
                'url': url,
                'filename': str(att.get('filename', '') or '')[:200],
                'content_type': str(att.get('content_type', '') or '')[:50],
            }
            if discord_url.startswith('https://'):
                entry['discord_url'] = discord_url
            attachments.append(entry)

    if source_platform not in ('discord', 'fluxer'):
        return JsonResponse({'error': 'source_platform must be discord or fluxer'}, status=400)
    if not content and not attachments:
        return JsonResponse({'error': 'content or attachments required'}, status=400)

    attachments_json_str = json.dumps(attachments) if attachments else None

    # Thread ID is the source platform's native thread/channel ID.
    thread_id = str(data.get('thread_id', '') or '')[:255] or None

    now = int(time.time())

    # Find bridge config by source channel, then queue to all other platforms in the bridge
    if source_platform == 'discord':
        channel_id = str(data.get('discord_channel_id', '')).strip()
        if not channel_id:
            return JsonResponse({'error': 'discord_channel_id required'}, status=400)
        with get_db_session() as db:
            bridge = db.query(WebBridgeConfig).filter_by(
                discord_channel_id=channel_id, enabled=1
            ).first()
            if not bridge or not bridge.relay_discord_to_fluxer:
                return JsonResponse({'queued': 0, 'reason': 'No active bridge for this channel'})

            max_len = bridge.max_msg_len
            if len(content) > max_len:
                content = content[:max_len - 3] + '...'

            queued = 0
            relay_row_ids = []
            # -> Fluxer
            if bridge.fluxer_channel_id and bridge.relay_discord_to_fluxer:
                row = WebBridgeRelayQueue(
                    bridge_id=bridge.id, source_platform='discord',
                    source_message_id=source_message_id,
                    author_name=author_name, author_avatar=author_avatar,
                    content=content, reply_quote=reply_quote,
                    reply_to_source_message_id=reply_to_message_id,
                    attachments_json=attachments_json_str,
                    mentions_json=mentions_json_str,
                    thread_id=thread_id,
                    target_platform='fluxer', target_channel_id=bridge.fluxer_channel_id,
                    created_at=now,
                )
                db.add(row)
                db.flush()
                relay_row_ids.append(row.id)
                queued += 1
            # Record source message in map for every relay row so cross-platform reply
            # lookup works regardless of which row the target bot stores its delivery under
            if source_message_id:
                for rid in relay_row_ids:
                    db.add(WebBridgeMessageMap(
                        relay_queue_id=rid, platform='discord',
                        message_id=source_message_id, channel_id=channel_id, created_at=now,
                    ))
            db.commit()
        return JsonResponse({'queued': queued})

    elif source_platform == 'fluxer':
        channel_id = str(data.get('fluxer_channel_id', '')).strip()
        if not channel_id:
            return JsonResponse({'error': 'fluxer_channel_id required'}, status=400)
        with get_db_session() as db:
            bridge = db.query(WebBridgeConfig).filter_by(
                fluxer_channel_id=channel_id, enabled=1
            ).first()
            if not bridge or not bridge.relay_fluxer_to_discord:
                return JsonResponse({'queued': 0, 'reason': 'No active bridge for this channel'})

            max_len = bridge.max_msg_len
            if len(content) > max_len:
                content = content[:max_len - 3] + '...'

            queued = 0
            relay_row_ids = []
            # -> Discord
            if bridge.discord_channel_id and bridge.relay_fluxer_to_discord:
                row = WebBridgeRelayQueue(
                    bridge_id=bridge.id, source_platform='fluxer',
                    source_message_id=source_message_id,
                    author_name=author_name, author_avatar=author_avatar,
                    content=content, reply_quote=reply_quote,
                    reply_to_source_message_id=reply_to_message_id,
                    attachments_json=attachments_json_str,
                    mentions_json=mentions_json_str,
                    thread_id=thread_id,
                    target_platform='discord', target_channel_id=bridge.discord_channel_id,
                    created_at=now,
                )
                db.add(row)
                db.flush()
                relay_row_ids.append(row.id)
                queued += 1
            if source_message_id:
                for rid in relay_row_ids:
                    db.add(WebBridgeMessageMap(
                        relay_queue_id=rid, platform='fluxer',
                        message_id=source_message_id, channel_id=channel_id, created_at=now,
                    ))
            db.commit()
        return JsonResponse({'queued': queued})

@csrf_exempt
@require_http_methods(['GET'])
def api_internal_bridge_pending(request, platform):
    """
    GET /ql/internal/bridge/pending/<platform>/
    Called by bots every 3s to pick up messages to relay to their platform.
    Returns up to 20 undelivered messages and marks them delivered.

    platform = 'discord' or 'fluxer'
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    if platform not in ('discord', 'fluxer'):
        return JsonResponse({'error': 'Invalid platform'}, status=400)

    now = int(time.time())
    # Only return messages created in the last 5 minutes (avoid stale replay)
    cutoff = now - 300

    with get_db_session() as db:
        rows = (
            db.query(WebBridgeRelayQueue)
            .filter(
                WebBridgeRelayQueue.target_platform == platform,
                WebBridgeRelayQueue.delivered_at == None,
                WebBridgeRelayQueue.created_at >= cutoff,
            )
            .order_by(WebBridgeRelayQueue.created_at)
            .limit(20)
            .all()
        )

        if not rows:
            return JsonResponse({'messages': []})

        ids = [r.id for r in rows]

        # For each row that is a reply, look up the target-platform event ID
        # so the receiving bot can create a proper threaded reply.
        #
        # The reply_to_source_message_id is the message ID on the ORIGINATING platform
        # (for example, a Discord message ID if it came from Discord).
        #
        # Strategy:
        # 1. Direct: find a map entry where message_id=reply_to AND platform=target_platform
        #    (works when the target platform was also the source of the original message)
        # 2. Via source map entry: find ANY map entry for that message_id, get its
        #    relay_queue_id, find the sibling relay queue row that targeted our platform,
        #    then look up that row's delivery in the map.
        reply_event_ids = {}
        reply_rows = [r for r in rows if r.reply_to_source_message_id]
        if reply_rows:
            for r in reply_rows:
                # Step 1: direct lookup (e.g. replying to a message that originated on target platform)
                tgt_map = db.query(WebBridgeMessageMap).filter_by(
                    platform=platform,
                    message_id=r.reply_to_source_message_id,
                ).first()
                if tgt_map:
                    reply_event_ids[r.id] = tgt_map.message_id
                    continue

                # Step 2: find any map entry for the replied-to message ID
                any_map = db.query(WebBridgeMessageMap).filter(
                    WebBridgeMessageMap.message_id == r.reply_to_source_message_id,
                ).first()
                if not any_map:
                    continue

                # Find the relay queue row that corresponds to that map entry
                origin_row = db.query(WebBridgeRelayQueue).filter_by(
                    id=any_map.relay_queue_id,
                ).first()
                if not origin_row:
                    continue

                # If the original message came FROM our target platform, its
                # source_message_id IS the native message ID we need - no sibling lookup required
                if origin_row.source_platform == platform and origin_row.source_message_id:
                    reply_event_ids[r.id] = origin_row.source_message_id
                    continue

                # Find the sibling relay row that targeted our platform
                # (same bridge, same source_message_id, same source_platform)
                sibling = db.query(WebBridgeRelayQueue).filter_by(
                    bridge_id=origin_row.bridge_id,
                    source_platform=origin_row.source_platform,
                    source_message_id=origin_row.source_message_id,
                    target_platform=platform,
                ).first()
                if not sibling:
                    continue

                # Find the delivery record for that sibling row
                sibling_map = db.query(WebBridgeMessageMap).filter_by(
                    relay_queue_id=sibling.id,
                    platform=platform,
                ).first()
                if sibling_map:
                    reply_event_ids[r.id] = sibling_map.message_id

        # Pre-resolve thread root event IDs to target-platform message IDs
        # (same logic as reply_event_ids but for thread_id field)
        thread_root_event_ids = {}
        thread_rows = [r for r in rows if r.thread_id]
        for r in thread_rows:
            # Find the delivery of the thread root on the target platform
            tgt_map = db.query(WebBridgeMessageMap).filter_by(
                platform=platform,
                message_id=r.thread_id,
            ).first()
            if tgt_map:
                thread_root_event_ids[r.id] = tgt_map.message_id
                continue
            # Via relay row lookup
            any_map = db.query(WebBridgeMessageMap).filter_by(
                message_id=r.thread_id,
            ).first()
            if not any_map:
                continue
            origin_row = db.query(WebBridgeRelayQueue).filter_by(id=any_map.relay_queue_id).first()
            if not origin_row:
                continue
            if origin_row.source_platform == platform and origin_row.source_message_id:
                thread_root_event_ids[r.id] = origin_row.source_message_id
                continue
            sibling = db.query(WebBridgeRelayQueue).filter_by(
                bridge_id=origin_row.bridge_id,
                source_platform=origin_row.source_platform,
                source_message_id=origin_row.source_message_id,
                target_platform=platform,
            ).first()
            if sibling:
                sibling_map = db.query(WebBridgeMessageMap).filter_by(
                    relay_queue_id=sibling.id, platform=platform,
                ).first()
                if sibling_map:
                    thread_root_event_ids[r.id] = sibling_map.message_id

        messages = []
        for r in rows:
            mentions = json.loads(r.mentions_json) if r.mentions_json else []
            content = _resolve_mentions(r.content, mentions, r.source_platform, platform, db)

            source_thread_id = r.thread_id
            target_thread_id = None

            messages.append({
                'id': r.id,
                'bridge_id': r.bridge_id,
                'source_platform': r.source_platform,
                'author_name': r.author_name,
                'author_avatar': r.author_avatar,
                'content': content,
                'reply_quote': r.reply_quote,
                'reply_to_event_id': reply_event_ids.get(r.id),
                'thread_root_event_id': thread_root_event_ids.get(r.id),  # target-platform ID of the thread root
                'attachments': json.loads(r.attachments_json) if r.attachments_json else [],
                'target_channel_id': r.target_channel_id,
                'source_thread_id': source_thread_id,  # source platform thread ID (for creating new map)
                'target_thread_id': target_thread_id,  # target platform thread ID if already mapped
            })

        # Mark delivered
        db.query(WebBridgeRelayQueue).filter(
            WebBridgeRelayQueue.id.in_(ids)
        ).update({'delivered_at': now}, synchronize_session=False)
        db.commit()

    return JsonResponse({'messages': messages})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_bridge_message_map(request):
    """
    POST /ql/internal/bridge/message-map/
    Called by a bot after it successfully delivers a relayed message.
    Records the sent message ID so reactions can be mapped cross-platform.

    Body: {
        "relay_queue_id": 123,
        "platform": "discord",    // platform the message was delivered TO
        "message_id": "987654",   // ID of the sent message on that platform
        "channel_id": "111222"    // channel it was sent to
    }
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    relay_queue_id = data.get('relay_queue_id')
    platform = (data.get('platform') or '').strip()
    message_id = str(data.get('message_id', '') or '')[:255]
    channel_id = str(data.get('channel_id', '') or '')[:255]

    if not relay_queue_id or platform not in ('discord', 'fluxer') or not message_id or not channel_id:
        return JsonResponse({'error': 'relay_queue_id, platform, message_id, channel_id required'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        # Avoid duplicates
        existing = db.query(WebBridgeMessageMap).filter_by(
            relay_queue_id=relay_queue_id, platform=platform
        ).first()
        if not existing:
            db.add(WebBridgeMessageMap(
                relay_queue_id=relay_queue_id,
                platform=platform,
                message_id=message_id,
                channel_id=channel_id,
                created_at=now,
            ))
            db.commit()

    return JsonResponse({'ok': True})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_bridge_thread_map(request):
    """Record a Discord thread and its parent message for bridge replies."""
    if not _check_bot_auth(request):
        return JsonResponse({"error": "Unauthorized"}, status=401)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    bridge_id = data.get("bridge_id")
    thread_id = str(data.get("discord_thread_id") or "")[:255] or None
    parent_id = str(data.get("discord_parent_message_id") or "")[:255] or None
    if not bridge_id or not thread_id:
        return JsonResponse({"error": "bridge_id and discord_thread_id required"}, status=400)
    now = int(time.time())
    with get_db_session() as db:
        existing = db.query(WebBridgeThreadMap).filter_by(
            bridge_id=bridge_id, discord_thread_id=thread_id,
        ).first()
        if existing:
            existing.discord_parent_message_id = parent_id or existing.discord_parent_message_id
        else:
            db.add(WebBridgeThreadMap(
                bridge_id=bridge_id,
                discord_thread_id=thread_id,
                discord_parent_message_id=parent_id,
                created_at=now,
            ))
        db.commit()
    return JsonResponse({"ok": True})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_bridge_reaction(request):
    """
    POST /ql/internal/bridge/reaction/
    Called by a bot when a unicode emoji reaction is added to a bridged message.
    Looks up the cross-platform message mapping and queues a pending reaction.
    Only unicode emojis are relayed (bots should pre-filter custom emojis).

    Body: {
        "platform": "discord",        // platform where reaction was added
        "message_id": "456789",       // message that was reacted to
        "channel_id": "111222",
        "emoji": "U+1F44D"            // unicode emoji string
    }
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    platform = (data.get('platform') or '').strip()
    message_id = str(data.get('message_id', '') or '')[:255]
    emoji = str(data.get('emoji', '') or '')[:100]

    if platform not in ('discord', 'fluxer') or not message_id or not emoji:
        return JsonResponse({'error': 'platform, message_id, emoji required'}, status=400)

    now = int(time.time())
    # Queue reaction to all other platforms that have a mapping for this relay
    with get_db_session() as db:
        # Find ALL relay queue IDs for this source message (one per target platform)
        src_maps = db.query(WebBridgeMessageMap).filter_by(
            platform=platform, message_id=message_id
        ).all()
        if not src_maps:
            return JsonResponse({'queued': 0, 'reason': 'Message not in any bridge'})

        relay_ids = [m.relay_queue_id for m in src_maps]

        # Expand to sibling relay rows: same bridge + source_message_id but different
        # target platform. Multiple target relay rows are handled independently,
        # so reactions on the Discord delivery can still reach Fluxer.
        sibling_rows = db.query(WebBridgeRelayQueue).filter(
            WebBridgeRelayQueue.id.in_(relay_ids)
        ).all()
        if sibling_rows:
            # For each unique (bridge_id, source_message_id) combo, find all sibling rows
            for row in sibling_rows:
                if not row.source_message_id:
                    continue
                siblings = db.query(WebBridgeRelayQueue).filter_by(
                    bridge_id=row.bridge_id,
                    source_message_id=row.source_message_id,
                ).all()
                for s in siblings:
                    if s.id not in relay_ids:
                        relay_ids.append(s.id)

        # Find all other platform mappings across all relay rows for this message
        all_maps = db.query(WebBridgeMessageMap).filter(
            WebBridgeMessageMap.relay_queue_id.in_(relay_ids),
            WebBridgeMessageMap.platform != platform,
        ).all()
        if not all_maps:
            return JsonResponse({'queued': 0, 'reason': 'Target message not yet delivered'})

        queued = 0
        for tgt_map in all_maps:
            # Dedup: skip if same emoji already pending for this target message
            existing = db.query(WebBridgePendingReaction).filter_by(
                target_platform=tgt_map.platform,
                target_message_id=tgt_map.message_id,
                emoji=emoji,
                delivered_at=None,
            ).first()
            if existing:
                continue
            db.add(WebBridgePendingReaction(
                source_platform=platform,
                emoji=emoji,
                target_platform=tgt_map.platform,
                target_message_id=tgt_map.message_id,
                target_channel_id=tgt_map.channel_id,
                created_at=now,
            ))
            queued += 1
        db.commit()

    return JsonResponse({'queued': queued})


@csrf_exempt
@require_http_methods(['GET'])
def api_internal_bridge_pending_reactions(request, platform):
    """
    GET /ql/internal/bridge/pending-reactions/<platform>/
    Called by bots every 6s to pick up emoji reactions to add to messages.
    Returns up to 10 undelivered reactions and marks them delivered.

    platform = 'discord' or 'fluxer'
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    if platform not in ('discord', 'fluxer'):
        return JsonResponse({'error': 'Invalid platform'}, status=400)

    now = int(time.time())
    cutoff = now - 300  # ignore reactions older than 5 minutes

    with get_db_session() as db:
        rows = (
            db.query(WebBridgePendingReaction)
            .filter(
                WebBridgePendingReaction.target_platform == platform,
                WebBridgePendingReaction.delivered_at == None,
                WebBridgePendingReaction.created_at >= cutoff,
            )
            .order_by(WebBridgePendingReaction.created_at)
            .limit(10)
            .all()
        )

        if not rows:
            return JsonResponse({'reactions': []})

        ids = [r.id for r in rows]
        reactions = [
            {
                'id': r.id,
                'emoji': r.emoji,
                'target_message_id': r.target_message_id,
                'target_channel_id': r.target_channel_id,
            }
            for r in rows
        ]

        db.query(WebBridgePendingReaction).filter(
            WebBridgePendingReaction.id.in_(ids)
        ).update({'delivered_at': now}, synchronize_session=False)
        db.commit()

    return JsonResponse({'reactions': reactions})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_bridge_delete(request):
    """
    POST /ql/internal/bridge/delete/
    Called by a bot when a message is deleted in a bridged channel.
    Looks up the cross-platform message map and queues a pending deletion.
    Deduped by target_message_id to prevent echo loops (bot deletes message
    on Platform B -> delete event fires -> would re-queue deletion of Platform A).

    Body: {
        "platform": "discord",
        "message_id": "456789",
        "channel_id": "111222"
    }
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    platform = (data.get('platform') or '').strip()
    message_id = str(data.get('message_id', '') or '')[:255]

    if platform not in ('discord', 'fluxer') or not message_id:
        return JsonResponse({'error': 'platform and message_id required'}, status=400)

    now = int(time.time())

    with get_db_session() as db:
        # Find relay_queue_id from this platform's message
        src_map = db.query(WebBridgeMessageMap).filter_by(
            platform=platform, message_id=message_id
        ).first()
        if not src_map:
            return JsonResponse({'queued': 0, 'reason': 'Message not in any bridge'})

        # Find all other platform mappings for this relay
        all_maps = db.query(WebBridgeMessageMap).filter(
            WebBridgeMessageMap.relay_queue_id == src_map.relay_queue_id,
            WebBridgeMessageMap.platform != platform,
        ).all()
        if not all_maps:
            return JsonResponse({'queued': 0, 'reason': 'Target message not yet delivered'})

        queued = 0
        for tgt_map in all_maps:
            # Dedup: skip if deletion already queued for this target message
            existing = db.query(WebBridgePendingDeletion).filter_by(
                target_platform=tgt_map.platform,
                target_message_id=tgt_map.message_id,
            ).first()
            if existing:
                continue
            db.add(WebBridgePendingDeletion(
                source_platform=platform,
                target_platform=tgt_map.platform,
                target_message_id=tgt_map.message_id,
                target_channel_id=tgt_map.channel_id,
                created_at=now,
            ))
            queued += 1
        db.commit()

    return JsonResponse({'queued': queued})


@csrf_exempt
@require_http_methods(['GET'])
def api_internal_bridge_pending_deletions(request, platform):
    """
    GET /ql/internal/bridge/pending-deletions/<platform>/
    Called by bots every 3s to pick up messages to delete on their platform.
    Returns up to 10 undelivered deletions and marks them delivered.

    platform = 'discord' or 'fluxer'
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    if platform not in ('discord', 'fluxer'):
        return JsonResponse({'error': 'Invalid platform'}, status=400)

    now = int(time.time())
    cutoff = now - 300  # ignore deletions older than 5 minutes

    with get_db_session() as db:
        rows = (
            db.query(WebBridgePendingDeletion)
            .filter(
                WebBridgePendingDeletion.target_platform == platform,
                WebBridgePendingDeletion.delivered_at == None,
                WebBridgePendingDeletion.created_at >= cutoff,
            )
            .order_by(WebBridgePendingDeletion.created_at)
            .limit(10)
            .all()
        )

        if not rows:
            return JsonResponse({'deletions': []})

        ids = [r.id for r in rows]
        deletions = [
            {
                'id': r.id,
                'target_message_id': r.target_message_id,
                'target_channel_id': r.target_channel_id,
            }
            for r in rows
        ]

        db.query(WebBridgePendingDeletion).filter(
            WebBridgePendingDeletion.id.in_(ids)
        ).update({'delivered_at': now}, synchronize_session=False)
        db.commit()

    return JsonResponse({'deletions': deletions})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_bridge_edit(request):
    """
    POST /ql/internal/bridge/edit/
    Called by a bot when a message is edited in a bridged channel.
    Looks up the cross-platform message map and queues a pending edit.
    Deduped: if an edit is already pending for a target message, the new content
    replaces it (last-writer wins - only the most recent edit matters).

    Body: {
        "platform": "discord",
        "message_id": "456789",
        "channel_id": "111222",
        "new_content": "edited text here"
    }
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    platform = (data.get('platform') or '').strip()
    message_id = str(data.get('message_id', '') or '')[:255]
    new_content = (data.get('new_content') or '').strip()

    if platform not in ('discord', 'fluxer') or not message_id or not new_content:
        return JsonResponse({'error': 'platform, message_id, and new_content required'}, status=400)

    now = int(time.time())

    with get_db_session() as db:
        src_map = db.query(WebBridgeMessageMap).filter_by(
            platform=platform, message_id=message_id
        ).first()
        if not src_map:
            return JsonResponse({'queued': 0, 'reason': 'Message not in any bridge'})

        all_maps = db.query(WebBridgeMessageMap).filter(
            WebBridgeMessageMap.relay_queue_id == src_map.relay_queue_id,
            WebBridgeMessageMap.platform != platform,
        ).all()
        if not all_maps:
            return JsonResponse({'queued': 0, 'reason': 'Target message not yet delivered'})

        # Get author prefix from the original relay row so the edit preserves formatting
        relay_row = db.query(WebBridgeRelayQueue).filter_by(id=src_map.relay_queue_id).first()
        _TAG_MAP = {'discord': 'D', 'fluxer': 'F'}
        tag = _TAG_MAP.get(platform, 'D')
        author = relay_row.author_name if relay_row else 'Unknown'
        # Keep the [D]/[F] prefix so recipients know who wrote it; no extra flair -
        # Discord and Fluxer each show their own native "edited" indicator automatically.
        formatted_content = f"**[{tag}] {author}:** {new_content}"

        queued = 0
        for tgt_map in all_maps:
            # Dedup: if already pending, update the content instead of inserting
            existing = db.query(WebBridgePendingEdit).filter_by(
                target_platform=tgt_map.platform,
                target_message_id=tgt_map.message_id,
                delivered_at=None,
            ).first()
            if existing:
                existing.new_content = formatted_content
                existing.created_at = now
            else:
                db.add(WebBridgePendingEdit(
                    source_platform=platform,
                    target_platform=tgt_map.platform,
                    target_message_id=tgt_map.message_id,
                    target_channel_id=tgt_map.channel_id,
                    new_content=formatted_content,
                    created_at=now,
                ))
            queued += 1
        db.commit()

    return JsonResponse({'queued': queued})


@csrf_exempt
@require_http_methods(['GET'])
def api_internal_bridge_pending_edits(request, platform):
    """
    GET /ql/internal/bridge/pending-edits/<platform>/
    Called by bots every 6s to pick up message edits to apply on their platform.
    Returns up to 10 undelivered edits and marks them delivered.
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    if platform not in ('discord', 'fluxer'):
        return JsonResponse({'error': 'Invalid platform'}, status=400)

    now = int(time.time())
    cutoff = now - 300  # ignore edits older than 5 minutes

    with get_db_session() as db:
        rows = (
            db.query(WebBridgePendingEdit)
            .filter(
                WebBridgePendingEdit.target_platform == platform,
                WebBridgePendingEdit.delivered_at == None,
                WebBridgePendingEdit.created_at >= cutoff,
            )
            .order_by(WebBridgePendingEdit.created_at)
            .limit(10)
            .all()
        )

        if not rows:
            return JsonResponse({'edits': []})

        ids = [r.id for r in rows]
        edits = [
            {
                'id': r.id,
                'target_message_id': r.target_message_id,
                'target_channel_id': r.target_channel_id,
                'new_content': r.new_content,
            }
            for r in rows
        ]

        db.query(WebBridgePendingEdit).filter(
            WebBridgePendingEdit.id.in_(ids)
        ).update({'delivered_at': now}, synchronize_session=False)
        db.commit()

    return JsonResponse({'edits': edits})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_bridge_typing(request):
    """
    POST /ql/api/internal/bridge/typing/
    Called by a bot when a user starts typing in a bridged channel.
    Returns the target channel ID(s) so the calling bot can fire the typing indicator there.

    Body: {"platform": "discord"|"fluxer", "channel_id": "..."}
    Response: {"targets": [{"platform": "...", "channel_id": "..."}]}
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    platform = str(data.get('platform', '')).strip()
    channel_id = str(data.get('channel_id', '')).strip()
    if not platform or not channel_id:
        return JsonResponse({'error': 'platform and channel_id required'}, status=400)

    targets = []
    with get_db_session() as db:
        if platform == 'discord':
            bridge = db.query(WebBridgeConfig).filter_by(
                discord_channel_id=channel_id, enabled=1
            ).first()
            if bridge and bridge.relay_discord_to_fluxer and bridge.fluxer_channel_id:
                targets.append({'platform': 'fluxer', 'channel_id': bridge.fluxer_channel_id})
        elif platform == 'fluxer':
            bridge = db.query(WebBridgeConfig).filter_by(
                fluxer_channel_id=channel_id, enabled=1
            ).first()
            if bridge and bridge.relay_fluxer_to_discord and bridge.discord_channel_id:
                targets.append({'platform': 'discord', 'channel_id': bridge.discord_channel_id})

    return JsonResponse({'targets': targets})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_guild_roles(request):
    """
    POST {"guild_id": "...", "roles": [{"id": "...", "name": "...", "color": 0, "position": 0, "managed": false}]}
    Bot syncs guild roles so the dashboard can show role pickers.
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    guild_id = str(data.get('guild_id', '')).strip()
    if not guild_id:
        return JsonResponse({'error': 'guild_id required'}, status=400)

    roles = data.get('roles', [])
    if not isinstance(roles, list):
        return JsonResponse({'error': 'roles must be a list'}, status=400)

    now = int(time.time())
    upserted = 0
    with get_db_session() as db:
        for role in roles:
            role_id = str(role.get('id', '')).strip()
            role_name = str(role.get('name', '')).strip()[:200]
            if not role_id or not role_name:
                continue
            # Skip @everyone
            if role_name == '@everyone':
                continue
            existing = db.query(WebFluxerGuildRole).filter_by(
                guild_id=guild_id, role_id=role_id
            ).first()
            if existing:
                existing.role_name = role_name
                existing.role_color = int(role.get('color', 0) or 0)
                existing.position = int(role.get('position', 0) or 0)
                existing.is_managed = 1 if role.get('managed') else 0
                existing.synced_at = now
            else:
                db.add(WebFluxerGuildRole(
                    guild_id=guild_id,
                    role_id=role_id,
                    role_name=role_name,
                    role_color=int(role.get('color', 0) or 0),
                    position=int(role.get('position', 0) or 0),
                    is_managed=1 if role.get('managed') else 0,
                    synced_at=now,
                ))
            upserted += 1
        db.commit()

    return JsonResponse({'success': True, 'upserted': upserted})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_guild_sync(request):
    """
    POST /ql/internal/guild-sync/
    Called by the Fluxer bot on on_ready (all guilds) and on_guild_join (single guild).
    Upserts the guild row with fresh metadata and cached resources.

    Body: {
        "guild_id": "123",
        "guild_name": "My Server",
        "owner_id": "456",          // optional
        "guild_icon_hash": "abc",   // optional
        "member_count": 100,        // optional
        "online_count": 50,         // optional
        "joined_at": 1700000000,    // only sent on first join (not during startup refresh)
        "channels": [{"id":"...", "name":"...", "type":0, "category_name":"..."}],
        "emojis": [{"id":"...", "name":"...", "animated":false}],
        "members": [{"id":"...", "username":"...", "display_name":"...", "avatar":"...", "roles":[...]}]
    }
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    guild_id = str(data.get('guild_id', '')).strip()
    if not guild_id:
        return JsonResponse({'error': 'guild_id required'}, status=400)

    guild_name = str(data.get('guild_name', '') or '').strip()[:100] or None
    owner_id = str(data.get('owner_id', '') or '').strip()[:25] or None
    guild_icon_hash = str(data.get('guild_icon_hash', '') or '').strip()[:255] or None
    member_count = int(data.get('member_count', 0) or 0)
    online_count = int(data.get('online_count', 0) or 0)
    joined_at_new = data.get('joined_at')  # Only set when bot is actually joining fresh

    channels = data.get('channels')
    emojis = data.get('emojis')
    members = data.get('members')

    now = int(time.time())

    with get_db_session() as db:
        settings = db.query(WebFluxerGuildSettings).filter_by(guild_id=guild_id).first()

        if settings:
            # Reactivate if bot had left
            settings.bot_present = 1
            settings.left_at = None
            if guild_name:
                settings.guild_name = guild_name
            if owner_id:
                settings.owner_id = owner_id
            if guild_icon_hash is not None:
                settings.guild_icon_hash = guild_icon_hash
            if member_count:
                settings.member_count = member_count
            if online_count is not None:
                settings.online_count = online_count
            if channels is not None:
                settings.cached_channels = json.dumps(channels)
            if emojis is not None:
                settings.cached_emojis = json.dumps(emojis)
            if members is not None:
                settings.cached_members = json.dumps(members)
            settings.updated_at = now
            created = False
        else:
            settings = WebFluxerGuildSettings(
                guild_id=guild_id,
                guild_name=guild_name,
                owner_id=owner_id,
                guild_icon_hash=guild_icon_hash,
                member_count=member_count,
                online_count=online_count,
                cached_channels=json.dumps(channels) if channels is not None else None,
                cached_emojis=json.dumps(emojis) if emojis is not None else None,
                cached_members=json.dumps(members) if members is not None else None,
                bot_present=1,
                joined_at=int(joined_at_new) if joined_at_new else now,
                created_at=now,
                updated_at=now,
            )
            db.add(settings)
            created = True

        # joined_at: only update when bot is re-joining (was previously left)
        if joined_at_new and not created and settings.left_at:
            settings.joined_at = int(joined_at_new)

        db.commit()

    logger.info(f"api_internal_guild_sync: {'created' if created else 'updated'} guild {guild_id} ({guild_name})")
    return JsonResponse({'success': True, 'created': created})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_guild_remove(request):
    """
    POST /ql/internal/guild-remove/
    Called by the Fluxer bot on on_guild_remove.
    Marks the guild as inactive (bot_present=False, left_at=now).
    All settings and cached data are preserved for potential rejoin.

    Body: {"guild_id": "123"}
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    guild_id = str(data.get('guild_id', '')).strip()
    if not guild_id:
        return JsonResponse({'error': 'guild_id required'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        settings = db.query(WebFluxerGuildSettings).filter_by(guild_id=guild_id).first()
        if settings:
            settings.bot_present = 0
            settings.left_at = now
            settings.updated_at = now
            db.commit()
            logger.info(f"api_internal_guild_remove: guild {guild_id} marked inactive")
            return JsonResponse({'success': True})

    return JsonResponse({'success': True, 'note': 'guild not found in DB'})


# =============================================================================
# GUILD ACTIONS (dashboard-initiated bot tasks: role creation, etc.)
# =============================================================================

@csrf_exempt
@require_http_methods(['GET'])
def api_internal_guild_actions_pending(request):
    """
    GET /ql/internal/guild-actions/?guild_id=X
    Called by the bot every 15s to pick up pending actions to execute.
    Returns up to 10 pending actions for this guild and marks them as 'processing'.
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    guild_id = request.GET.get('guild_id', '').strip()
    if not guild_id:
        return JsonResponse({'error': 'guild_id required'}, status=400)

    now = int(time.time())
    cutoff = now - 300  # ignore stale actions older than 5 min

    with get_db_session() as db:
        rows = (
            db.query(WebFluxerGuildAction)
            .filter(
                WebFluxerGuildAction.guild_id == guild_id,
                WebFluxerGuildAction.status == 'pending',
                WebFluxerGuildAction.created_at >= cutoff,
            )
            .order_by(WebFluxerGuildAction.created_at)
            .limit(10)
            .all()
        )

        if not rows:
            return JsonResponse({'actions': []})

        ids = [r.id for r in rows]
        actions = [
            {
                'id': r.id,
                'action_type': r.action_type,
                'payload': json.loads(r.payload_json),
            }
            for r in rows
        ]

        # Mark as processing to prevent duplicate execution
        db.query(WebFluxerGuildAction).filter(
            WebFluxerGuildAction.id.in_(ids)
        ).update({'status': 'processing'}, synchronize_session=False)
        db.commit()

    return JsonResponse({'actions': actions})


@csrf_exempt
@require_http_methods(['POST'])
def api_internal_guild_action_done(request, action_id):
    """
    POST /ql/internal/guild-actions/<id>/done/
    Called by the bot after executing an action to report the result.

    Body: {"success": true, "result": {...}}  OR  {"success": false, "error": "..."}
    """
    if not _check_bot_auth(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        action = db.query(WebFluxerGuildAction).filter_by(id=action_id).first()
        if not action:
            return JsonResponse({'error': 'Action not found'}, status=404)

        if data.get('success'):
            action.status = 'done'
            result = data.get('result') or {}
            action.result_json = json.dumps(result)
            # For deploy_reaction_role: store the posted message_id back on the record
            if action.action_type == 'deploy_reaction_role' and result.get('message_id'):
                try:
                    payload = json.loads(action.payload_json or '{}')
                    rr_id = int(payload.get('rr_id', 0) or 0)
                    if rr_id:
                        rr = db.query(WebFluxerReactionRole).filter_by(id=rr_id).first()
                        if rr:
                            rr.message_id = str(result['message_id'])
                except Exception:
                    pass
        else:
            action.status = 'failed'
            action.result_json = json.dumps({'error': str(data.get('error', 'Unknown error'))})
        action.processed_at = now
        db.commit()
