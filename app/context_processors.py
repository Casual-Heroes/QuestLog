"""
Custom context processors for adding data to all templates
"""
import json
import os
import time
from django.conf import settings

_emoji_cache = None
_emoji_cache_at = 0
_EMOJI_TTL = 300  # 5 minutes

def _get_emoji_map_json():
    global _emoji_cache, _emoji_cache_at
    now = time.time()
    if _emoji_cache is not None and now - _emoji_cache_at < _EMOJI_TTL:
        return _emoji_cache
    try:
        from .db import get_db_session
        from .questlog_web.models import WebCustomEmoji
        with get_db_session() as db:
            rows = db.query(WebCustomEmoji).all()
            m = {e.shortcode: e.image_url for e in rows}
        _emoji_cache = json.dumps(m)
        _emoji_cache_at = now
    except Exception:
        _emoji_cache = '{}'
    return _emoji_cache


def subscription_info(request):
    """Add subscription tier information to all template contexts."""
    # Extract guild_id from the current path if it exists
    path_parts = request.path.split('/')
    guild_id = None

    # Check if path contains a guild ID (format: /questlog/guild/<guild_id>/...)
    if 'guild' in path_parts:
        try:
            guild_idx = path_parts.index('guild')
            if guild_idx + 1 < len(path_parts):
                guild_id = path_parts[guild_idx + 1]
        except (ValueError, IndexError):
            pass

    owner_id = os.getenv('BOT_OWNER_ID')
    discord_user = getattr(request, 'session', {}).get('discord_user') or {}

    # Default values
    context = {
        'is_legacy_bot_owner': bool(owner_id and str(discord_user.get('id')) == owner_id),
        'is_vip': False,
        'subscription_tier': 'free',
        'user_network_status': None,
        'custom_emoji_map_json': _get_emoji_map_json(),
    }

    # Discord dashboard pages use the shared QuestLog shell. Resolve the
    # linked QuestLog identity only for that route family so public QuestLog
    # pages and unrelated site views retain their existing context behavior.
    if request.path.startswith('/dashboard/discord/'):
        context['is_discord_dashboard'] = True
        context['questlog_origin'] = f'https://{settings.QUESTLOG_DOMAIN}'
        try:
            from .questlog_web.helpers import get_web_user
            context['web_user'] = get_web_user(request)
        except Exception:
            context['web_user'] = None

    # If we have a guild_id, fetch the subscription info and network status
    if guild_id:
        try:
            from .db import get_db_session
            from .models import Guild as GuildModel, DiscoveryNetworkApplication

            with get_db_session() as db:
                guild_record = db.query(GuildModel).filter_by(guild_id=int(guild_id)).first()
                if guild_record:
                    context['is_vip'] = guild_record.is_vip
                    context['subscription_tier'] = guild_record.subscription_tier if guild_record.subscription_tier else 'free'

                # Check Discovery Network status for this guild
                application = db.query(DiscoveryNetworkApplication).filter_by(
                    guild_id=int(guild_id)
                ).order_by(DiscoveryNetworkApplication.applied_at.desc()).first()

                if application:
                    context['user_network_status'] = application.status
        except Exception:
            # If there's any error, just use defaults
            pass

    return context
