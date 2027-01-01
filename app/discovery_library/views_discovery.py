# QuestLog Web - public browse APIs

import json
import os
import posixpath
import re
import time
import asyncio
import logging
from types import SimpleNamespace
from urllib.parse import urlsplit

from app.public_errors import PublicInputError, public_validation_message
from app.utils.steam_links import canonical_steam_store_url
from app.security_logging import safe_exception_summary
from app.questlog_web.content_moderation import reject_executable_markup


def _community_slug(name):
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


# This is the existing Casual Heroes group shared by its platform rows.
# A similar name or a self-declared FFXIV guild does not claim this affiliation.
CASUAL_HEROES_COMMUNITY_GROUP = 7


def _community_guild_games(community):
    raw = community.guild_game
    games = json.loads(raw) if raw and raw.startswith('[') else ([raw] if raw else [])
    return [game for game in games if str(game).lower() != 'eso']


def _community_fc_page(community, guild_games):
    if ((community.community_group_id or community.id) == CASUAL_HEROES_COMMUNITY_GROUP
            and 'ffxiv' in guild_games):
        from django.urls import reverse
        return reverse('ffxiv_fc')
    return None


def _normalized_discovery_game_name(value):
    return re.sub(r'\s+', ' ', (value or '').strip()).casefold()


def _discovery_rating(
    review_score=None, review_count=0, *, playing_count=0,
    play_together_count=0, member_count=0, lfg_count=0,
    community_count=0, hosted_server_count=0, is_featured=False,
    is_fresh_find=False,
):
    """Return an honest, always-present rating and identify its source.

    External review percentages take priority. Until one is available, the
    card receives a QuestLog activity score. That fallback is deliberately
    labeled as QuestLog, not presented as player reviews, and is based only on
    observable catalog and community signals.
    """
    try:
        external_score = int(round(float(review_score)))
    except (TypeError, ValueError):
        external_score = None
    if external_score is not None and 0 <= external_score <= 100:
        count = max(0, int(review_count or 0))
        return {
            'rating_score': external_score,
            # Legacy catalog rows did not persist provider provenance. Keep
            # that label neutral until the lazy Steam summary confirms it.
            'rating_source': 'External rating',
            'rating_count': count,
            'rating_method': 'external',
        }

    activity_points = (
        min(max(0, int(member_count or 0)), 10)
        + min(max(0, int(playing_count or 0)) * 2, 10)
        + min(max(0, int(play_together_count or 0)) * 3, 12)
        + min(max(0, int(lfg_count or 0)) * 5, 10)
        + min(max(0, int(community_count or 0)) * 4, 8)
        + min(max(0, int(hosted_server_count or 0)) * 5, 5)
        + (3 if is_featured else 0)
        + (2 if is_fresh_find else 0)
    )
    return {
        'rating_score': min(95, 50 + activity_points),
        'rating_source': 'QuestLog activity',
        'rating_count': 0,
        'rating_method': 'questlog',
    }


_DISCOVERY_EXPANSION_SEPARATORS = (':', ' - ', ' – ', '  -  ', ' (')


def _discovery_game_name_matches(requested_game, candidate_game):
    """Return whether a candidate is the requested game or one of its editions."""
    requested = _normalized_discovery_game_name(requested_game)
    candidate = _normalized_discovery_game_name(candidate_game)
    if not requested or not candidate:
        return False
    if requested == candidate:
        return True
    if not candidate.startswith(requested):
        return False
    suffix = candidate[len(requested):]
    return any(
        suffix.startswith(separator)
        for separator in _DISCOVERY_EXPANSION_SEPARATORS
    )


def _discovery_lfg_catalog_key(game_name, game_id, igdb_keys, name_keys):
    """Resolve an LFG selection to the game card that should own it.

    IGDB models expansions and editions as distinct games. QuestLog keeps the
    specific selection on the group, but an expansion can roll up to an
    existing base-game card (for example, World of Warcraft: Midnight).
    """
    try:
        igdb_id = int(game_id) if game_id not in (None, '') else None
    except (TypeError, ValueError):
        igdb_id = None

    if igdb_id and igdb_id in igdb_keys:
        return igdb_keys[igdb_id]

    normalized_group_name = _normalized_discovery_game_name(game_name)
    if normalized_group_name in name_keys:
        return name_keys[normalized_group_name]

    # Prefer the longest base title so overlapping franchises resolve to the
    # most specific existing card. Punctuation is required to avoid treating
    # unrelated games with a shared word prefix as expansions.
    base_matches = []
    for catalog_name, catalog_key in name_keys.items():
        if _discovery_game_name_matches(catalog_name, normalized_group_name):
            base_matches.append((len(catalog_name), catalog_key))
    if base_matches:
        return max(base_matches, key=lambda match: match[0])[1]

    return None

from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import and_, bindparam, case, func, or_, text

from app.questlog_web.models import (
    WebLFGGroup, WebLFGMember, WebCommunity, WebCreatorProfile,
    WebFoundGame, WebRSSArticle, WebUser, PlatformType,
    WebCommunityBotConfig, WebLFGGameConfig,
    WebFluxerLfgGroup, WebFluxerLfgConfig, WebFluxerGuildChannel,
    WebFluxerLfgMember, WebFluxerGuildSettings, WebFluxerLfgGame,
    WebPost, WebFollow, WebCommunityPost, WebCommunityPostImage, WebCommunityPostLike,
    WebCommunityMember, WebCommunityEvent, WebCommunityEventRSVP,
    WebCommunityConnection, WebUnifiedLeaderboard, WebUserGame,
    WebSteamAppTag,
)
from app.db import get_db_session
from app.questlog_web.helpers import (
    EXCLUDED_USER_IDS, add_web_user_context, community_creation_access,
    create_notification, generate_post_public_id, invalidate_web_user_navigation,
    public_game_label, safe_int, web_login_required, web_verified_required,
)
from app.questlog_web.fluxer_webhooks import build_lfg_embed_data as _build_lfg_embed_data
from app.questlog_web.lfg_delivery import (
    deliver_community_lfg,
    deliver_network_lfg,
    lfg_delivery_summary,
    process_lfg_delivery_jobs,
    read_webhook_secret,
    store_webhook_secret,
    validate_community_webhook_url,
    request_community_webhook,
)
from app.questlog_web.lfg_service import (
    LFGError,
    can_create_community_group,
    create_group as create_canonical_lfg,
    build_group_post_payload_map,
    group_experience,
    group_experience_map,
    join_group as join_canonical_lfg,
    leave_group as leave_canonical_lfg,
    lfg_feed_expires_at,
    lfg_feed_is_active,
    repost_group_to_feed,
    transition_group as transition_canonical_lfg,
)
from app.questlog_web.play_together_requests import PlayTogetherError, attach_request_to_lfg
from app.questlog_web.lfg_schema import (
    LFGSchemaError,
    canonical_json as canonical_lfg_schema_json,
    normalize_game_key,
    schema_checksum as lfg_schema_checksum,
    validate_schema as validate_lfg_schema,
    resolve_lfg_schema,
    load_group_schema_snapshot,
)
from app.questlog_web.game_artwork import (
    is_legacy_steam_header_url,
    normalize_game_artwork_url,
    steam_portrait_url,
)
from app.questlog_web.soulslike_games import get_discovery_soulslike_games
from app.questlog_web.legacy_rewards import community_slot_limit, next_community_slot_reward
from app.questlog_web.community_identity import (
    dedupe_community_rows,
    group_community_rows as group_logical_communities,
    logical_community_count,
    logical_community_key,
    representative_community,
)

logger = logging.getLogger(__name__)


def _community_group_rows(db, community):
    """Return every active platform row representing the same community."""
    group_id = community.community_group_id
    if not group_id:
        return [community]
    rows = db.query(WebCommunity).filter(
        WebCommunity.community_group_id == group_id,
        WebCommunity.is_active == True,
    ).all()
    return rows or [community]


def _community_group_ids(db, community):
    return [row.id for row in _community_group_rows(db, community)]


def _community_primary_row(db, community):
    rows = _community_group_rows(db, community)
    return next((row for row in rows if row.is_primary), None) or rows[0]


STEAM_ARTWORK_REFRESH_SECONDS = 7 * 24 * 60 * 60


def _discovery_soulslike_profiles(steam_app_id, game_name):
    """Serialize registry-owned SoulsLike tools for a Discover game card."""
    return [
        {
            'key': profile.key,
            'name': profile.name,
            'status': profile.status,
            'capabilities': list(profile.capabilities),
            'hub_url': reverse(profile.route_name),
            'tools': [
                {
                    'label': tool.label,
                    'url': f'{reverse(tool.route_name)}{tool.query}',
                    'icon': tool.icon,
                }
                for tool in profile.tools
            ],
        }
        for profile in get_discovery_soulslike_games(steam_app_id, game_name)
    ]


_QUESTLOG_SUPPORTED_GAME_FALLBACK = (
    'Elden Ring',
    'Elden Ring Nightreign',
    'Dark Souls III',
    'Lies of P',
    'Lords of the Fallen',
    'Final Fantasy XIV Online',
    'Palworld',
    'Enshrouded',
    'Minecraft',
    'Valheim',
    '7 Days to Die',
    'Voyagers of Nera',
)


def _local_game_search(query, limit):
    """Search durable QuestLog catalogs when the optional IGDB service is unavailable."""
    from app.models import SiteActivityGame

    normalized = (query or '').strip().lower()
    if len(normalized) < 2:
        return []

    results = []
    seen = set()

    def add_game(name, *, igdb_id=None, steam_id=None, cover_url=None, platforms=''):
        clean_name = (name or '').strip()
        key = clean_name.lower()
        if not clean_name or key in seen or normalized not in key or len(results) >= limit:
            return
        seen.add(key)
        normalized_cover = normalize_game_artwork_url(
            cover_url, steam_id, name=clean_name,
        )
        results.append({
            'id': igdb_id,
            'name': clean_name,
            'cover_url': normalized_cover,
            'banner_url': (
                'https://shared.cloudflare.steamstatic.com/store_item_assets/'
                f'steam/apps/{steam_id}/library_hero.jpg'
                if steam_id else normalized_cover
            ),
            'platforms': platforms or '',
            'release_year': None,
            'steam_id': steam_id,
            'game_modes': [],
        })

    try:
        with get_db_session() as db:
            try:
                found_games = db.query(WebFoundGame).filter(
                    WebFoundGame.is_hidden == False,
                    WebFoundGame.name.ilike(f'%{normalized}%'),
                ).order_by(WebFoundGame.is_featured.desc(), WebFoundGame.name).limit(limit).all()
                for game in found_games:
                    try:
                        platform_values = json.loads(game.platforms or '[]')
                    except (TypeError, ValueError):
                        platform_values = []
                    add_game(
                        game.name,
                        igdb_id=game.igdb_id,
                        steam_id=game.steam_app_id,
                        cover_url=game.cover_url,
                        platforms=', '.join(platform_values[:3]),
                    )
            except Exception:
                pass

            try:
                lfg_games = db.query(WebLFGGameConfig).filter(
                    WebLFGGameConfig.enabled == True,
                    WebLFGGameConfig.game_name.ilike(f'%{normalized}%'),
                ).order_by(WebLFGGameConfig.sort_order, WebLFGGameConfig.game_name).limit(limit).all()
                for game in lfg_games:
                    add_game(
                        game.game_name,
                        steam_id=game.steam_app_id,
                        cover_url=game.cover_url,
                    )
            except Exception:
                pass

            try:
                user_games = db.query(WebUserGame).filter(
                    WebUserGame.name.ilike(f'%{normalized}%'),
                ).order_by(WebUserGame.updated_at.desc()).limit(limit).all()
                for game in user_games:
                    add_game(
                        game.name,
                        igdb_id=game.igdb_id,
                        steam_id=game.steam_app_id,
                        cover_url=game.cover_url,
                        platforms=game.platform or '',
                    )
            except Exception:
                pass

            try:
                hosted_games = db.query(SiteActivityGame).filter(
                    SiteActivityGame.is_active == True,
                    SiteActivityGame.display_name.ilike(f'%{normalized}%'),
                ).order_by(SiteActivityGame.sort_order, SiteActivityGame.display_name).limit(limit).all()
                for game in hosted_games:
                    add_game(
                        game.display_name,
                        steam_id=safe_int(game.steam_appid, None),
                        cover_url=game.steam_header_url or game.custom_img,
                    )
            except Exception:
                pass
    except Exception as exc:
        logger.debug('Local game search database fallback unavailable: %s', exc)

    for game_name in _QUESTLOG_SUPPORTED_GAME_FALLBACK:
        add_game(game_name)
    return results[:limit]


_VOICE_LINK_SCHEMES = ('https://',)
_VOICE_LINK_MAX = 500

# Allowlist for platform invite URLs (invite_url field only - must be a known platform)
_INVITE_URL_DOMAINS = {
    'discord.gg', 'discord.com',
    'fluxer.gg',
    'stt.gg', 'stoat.gg', 'stoat.chat',
    'root.gg', 'rootapp.gg',
    'revolt.chat',
    'teamspeak.com',
    'mumble.info',
}

# Allowlist for social link fields
_SOCIAL_URL_DOMAINS = {
    'twitch.tv', 'www.twitch.tv',
    'youtube.com', 'www.youtube.com', 'youtu.be',
    'twitter.com', 'x.com', 'www.twitter.com', 'www.x.com',
    'bsky.app', 'bsky.social',
    'tiktok.com', 'www.tiktok.com',
    'instagram.com', 'www.instagram.com',
    'bluesky.social',
}

# Valid in-game guild slugs - single source of truth
VALID_GUILD_GAMES = frozenset({
    'ffxiv', 'wow', 'gw2', 'lost_ark', 'bdo', 'swtor',
    'division2', 'helldivers2', 'destiny2', 'warframe', 'dayz',
    'rust', 'ark', 'sevendays', 'palworld', 'valheim',
    'other',
})

# ── Survival game sub-choices (mirrors lfg_browse.html GAME_TEMPLATES) ───────
_SURVIVAL_SUB_CHOICES = {
    'palworld':   [
        ('Tank/Defender',  'tank'), ('Support/Healer', 'healer'),
        ('Combat (Melee)', 'dps'),  ('Combat (Ranged)', 'dps'), ('Scout/Explorer', 'dps'),
        ('Builder', 'support'), ('Gatherer', 'support'), ('Tamer/Breeder', 'support'), ('Crafter', 'support'),
    ],
    'enshrouded': [
        ('Tank', 'tank'), ('Healer', 'healer'),
        ('Ranger (DPS)', 'dps'), ('Mage (DPS)', 'dps'), ('Fighter (DPS)', 'dps'),
        ('Builder', 'support'), ('Crafter', 'support'),
    ],
    'valheim': [
        ('Berserker (Tank)', 'tank'), ('Healer/Support', 'healer'),
        ('Archer (DPS)', 'dps'), ('Warrior (DPS)', 'dps'),
        ('Builder', 'support'), ('Gatherer', 'support'),
    ],
    'rust': [
        ('Raider', 'tank'), ('Medic/Support', 'healer'),
        ('Gunner (DPS)', 'dps'), ('Scout', 'dps'),
        ('Builder', 'support'), ('Farmer/Gatherer', 'support'),
    ],
}

_SURVIVAL_GAME_NAMES = {
    'palworld': ['palworld'], 'enshrouded': ['enshrouded'],
    'valheim': ['valheim'], 'rust': ['rust'],
}

def _detect_survival_game_type(game_name):
    """Return survival game key if game_name matches, else None."""
    if not game_name:
        return None
    nl = game_name.lower()
    for key, aliases in _SURVIVAL_GAME_NAMES.items():
        if any(a in nl for a in aliases):
            return key
    return None

def _is_survival_schema(role_schema_raw):
    """Return True if the stored role_schema is the survival variant."""
    import json as _json
    if not role_schema_raw:
        return False
    try:
        schema = _json.loads(role_schema_raw)
    except (ValueError, TypeError):
        return False
    if not isinstance(schema, list):
        return False
    return any(
        r.get('slot') == 'tank' and (r.get('label') == 'Combat' or r.get('color') == 'orange')
        for r in schema
    )

# ── Role schema helpers ───────────────────────────────────────────────────────

_DEFAULT_ROLE_SCHEMA = [
    {'slot': 'tank',    'label': 'Tank',    'color': 'blue',   'icon': 'shield-alt'},
    {'slot': 'healer',  'label': 'Healer',  'color': 'green',  'icon': 'heart'},
    {'slot': 'dps',     'label': 'DPS',     'color': 'red',    'icon': 'bolt'},
    {'slot': 'support', 'label': 'Support', 'color': 'yellow', 'icon': 'music'},
]
_VALID_SLOTS = {'tank', 'healer', 'dps', 'support'}
_VALID_COLORS = {'blue', 'green', 'red', 'yellow', 'orange', 'cyan', 'pink', 'purple', 'gray'}


def _parse_role_schema(raw_json):
    """Parse role_schema Text column. Returns list of 4 dicts with slot/label/color/icon.
    Falls back to default if null, invalid JSON, wrong structure, or bad slot keys."""
    if not raw_json:
        return _DEFAULT_ROLE_SCHEMA
    try:
        schema = json.loads(raw_json)
    except (ValueError, TypeError):
        return _DEFAULT_ROLE_SCHEMA
    if not isinstance(schema, list) or len(schema) != 4:
        return _DEFAULT_ROLE_SCHEMA
    seen_slots = set()
    result = []
    for entry in schema:
        if not isinstance(entry, dict):
            return _DEFAULT_ROLE_SCHEMA
        slot = entry.get('slot', '')
        if slot not in _VALID_SLOTS or slot in seen_slots:
            return _DEFAULT_ROLE_SCHEMA
        seen_slots.add(slot)
        label = str(entry.get('label', slot))[:30]
        color = str(entry.get('color', 'gray'))[:20]
        if color not in _VALID_COLORS:
            color = 'gray'
        icon = str(entry.get('icon', 'circle'))[:40]
        result.append({'slot': slot, 'label': label, 'color': color, 'icon': icon})
    return result


def _validate_role_schema(raw):
    """Validate incoming role_schema from client (list or JSON string).
    Returns JSON string to store, or None if default/invalid."""
    if not raw:
        return None
    if isinstance(raw, list):
        raw_json = json.dumps(raw)
    elif isinstance(raw, str):
        raw_json = raw
    else:
        return None
    parsed = _parse_role_schema(raw_json)
    # Store None if it matches the default (keeps DB clean)
    if all(
        parsed[i]['slot'] == _DEFAULT_ROLE_SCHEMA[i]['slot'] and
        parsed[i]['label'] == _DEFAULT_ROLE_SCHEMA[i]['label']
        for i in range(4)
    ):
        return None
    return json.dumps(parsed)


def _notify_lfg_game_owners(group_id, game_name, creator_id, now):
    """Notify all members who own `game_name` (via Steam library cache) that a new LFG was created."""
    from django.core.cache import cache
    from app.db import get_db_session
    from app.questlog_web.models import WebUser, WebNotification

    game_lower = game_name.lower()

    with get_db_session() as db:
        candidates = db.query(WebUser.id, WebUser.steam_id).filter(
            WebUser.steam_id.isnot(None),
            WebUser.steam_id != '',
            WebUser.share_steam_library == True,
            WebUser.notify_lfg_game_owned == True,
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.id != creator_id,
        ).all()

        notified = []
        for user_id, steam_id in candidates:
            lib_key = f'steamquest_library_{steam_id}'
            library = cache.get(lib_key) or []
            owns = any(
                g.get('name', '').lower() == game_lower
                for g in library
            )
            if not owns:
                continue
            db.add(WebNotification(
                user_id=user_id,
                actor_id=creator_id,
                notification_type='lfg_game_owned',
                target_type='lfg',
                target_id=str(group_id),
                message=f'A new LFG group was created for {game_name}',
                created_at=now,
                is_read=False,
            ))
            notified.append(user_id)

        if notified:
            db.commit()


def _validate_voice_link(url):
    """Only allow https:// URLs. Prevents javascript:/file: URI injection."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip()[:_VOICE_LINK_MAX]
    if not url.startswith('https://'):
        return None
    return url or None


_VOICE_LINK_SCHEMES = ('https://',)
_VOICE_LINK_MAX = 500

# Allowlist for platform invite URLs (invite_url field only - must be a known platform)
_INVITE_URL_DOMAINS = {
    'discord.gg', 'discord.com',
    'fluxer.gg',
    'stt.gg', 'stoat.gg', 'stoat.chat',
    'root.gg', 'rootapp.gg',
    'revolt.chat',
    'teamspeak.com',
    'mumble.info',
}

# Allowlist for social link fields
_SOCIAL_URL_DOMAINS = {
    'twitch.tv', 'www.twitch.tv',
    'youtube.com', 'www.youtube.com', 'youtu.be',
    'twitter.com', 'x.com', 'www.twitter.com', 'www.x.com',
    'bsky.app', 'bsky.social',
    'tiktok.com', 'www.tiktok.com',
    'instagram.com', 'www.instagram.com',
    'bluesky.social',
}

# Valid in-game guild slugs - single source of truth
VALID_GUILD_GAMES = frozenset({
    'ffxiv', 'wow', 'gw2', 'lost_ark', 'bdo', 'swtor',
    'division2', 'helldivers2', 'destiny2', 'warframe', 'dayz',
    'rust', 'ark', 'sevendays', 'palworld', 'valheim',
    'other',
})

# ── Survival game sub-choices (mirrors lfg_browse.html GAME_TEMPLATES) ───────
_SURVIVAL_SUB_CHOICES = {
    'palworld':   [
        ('Tank/Defender',  'tank'), ('Support/Healer', 'healer'),
        ('Combat (Melee)', 'dps'),  ('Combat (Ranged)', 'dps'), ('Scout/Explorer', 'dps'),
        ('Builder', 'support'), ('Gatherer', 'support'), ('Tamer/Breeder', 'support'), ('Crafter', 'support'),
    ],
    'enshrouded': [
        ('Tank', 'tank'), ('Healer', 'healer'),
        ('Ranger (DPS)', 'dps'), ('Mage (DPS)', 'dps'), ('Fighter (DPS)', 'dps'),
        ('Builder', 'support'), ('Crafter', 'support'),
    ],
    'valheim': [
        ('Berserker (Tank)', 'tank'), ('Healer/Support', 'healer'),
        ('Archer (DPS)', 'dps'), ('Warrior (DPS)', 'dps'),
        ('Builder', 'support'), ('Gatherer', 'support'),
    ],
    'rust': [
        ('Raider', 'tank'), ('Medic/Support', 'healer'),
        ('Gunner (DPS)', 'dps'), ('Scout', 'dps'),
        ('Builder', 'support'), ('Farmer/Gatherer', 'support'),
    ],
}

_SURVIVAL_GAME_NAMES = {
    'palworld': ['palworld'], 'enshrouded': ['enshrouded'],
    'valheim': ['valheim'], 'rust': ['rust'],
}

def _detect_survival_game_type(game_name):
    """Return survival game key if game_name matches, else None."""
    if not game_name:
        return None
    nl = game_name.lower()
    for key, aliases in _SURVIVAL_GAME_NAMES.items():
        if any(a in nl for a in aliases):
            return key
    return None

def _is_survival_schema(role_schema_raw):
    """Return True if the stored role_schema is the survival variant."""
    import json as _json
    if not role_schema_raw:
        return False
    try:
        schema = _json.loads(role_schema_raw)
    except (ValueError, TypeError):
        return False
    if not isinstance(schema, list):
        return False
    return any(
        r.get('slot') == 'tank' and (r.get('label') == 'Combat' or r.get('color') == 'orange')
        for r in schema
    )

# ── Role schema helpers ───────────────────────────────────────────────────────

_DEFAULT_ROLE_SCHEMA = [
    {'slot': 'tank',    'label': 'Tank',    'color': 'blue',   'icon': 'shield-alt'},
    {'slot': 'healer',  'label': 'Healer',  'color': 'green',  'icon': 'heart'},
    {'slot': 'dps',     'label': 'DPS',     'color': 'red',    'icon': 'bolt'},
    {'slot': 'support', 'label': 'Support', 'color': 'yellow', 'icon': 'music'},
]
_VALID_SLOTS = {'tank', 'healer', 'dps', 'support'}
_VALID_COLORS = {'blue', 'green', 'red', 'yellow', 'orange', 'cyan', 'pink', 'purple', 'gray'}


def _parse_role_schema(raw_json):
    """Parse role_schema Text column. Returns list of 4 dicts with slot/label/color/icon.
    Falls back to default if null, invalid JSON, wrong structure, or bad slot keys."""
    if not raw_json:
        return _DEFAULT_ROLE_SCHEMA
    try:
        schema = json.loads(raw_json)
    except (ValueError, TypeError):
        return _DEFAULT_ROLE_SCHEMA
    if not isinstance(schema, list) or len(schema) != 4:
        return _DEFAULT_ROLE_SCHEMA
    seen_slots = set()
    result = []
    for entry in schema:
        if not isinstance(entry, dict):
            return _DEFAULT_ROLE_SCHEMA
        slot = entry.get('slot', '')
        if slot not in _VALID_SLOTS or slot in seen_slots:
            return _DEFAULT_ROLE_SCHEMA
        seen_slots.add(slot)
        label = str(entry.get('label', slot))[:30]
        color = str(entry.get('color', 'gray'))[:20]
        if color not in _VALID_COLORS:
            color = 'gray'
        icon = str(entry.get('icon', 'circle'))[:40]
        result.append({'slot': slot, 'label': label, 'color': color, 'icon': icon})
    return result


def _validate_role_schema(raw):
    """Validate incoming role_schema from client (list or JSON string).
    Returns JSON string to store, or None if default/invalid."""
    if not raw:
        return None
    if isinstance(raw, list):
        raw_json = json.dumps(raw)
    elif isinstance(raw, str):
        raw_json = raw
    else:
        return None
    parsed = _parse_role_schema(raw_json)
    # Store None if it matches the default (keeps DB clean)
    if all(
        parsed[i]['slot'] == _DEFAULT_ROLE_SCHEMA[i]['slot'] and
        parsed[i]['label'] == _DEFAULT_ROLE_SCHEMA[i]['label']
        for i in range(4)
    ):
        return None
    return json.dumps(parsed)


def _notify_lfg_game_owners(group_id, game_name, creator_id, now):
    """Notify all members who own `game_name` (via Steam library cache) that a new LFG was created."""
    from django.core.cache import cache
    from app.db import get_db_session
    from app.questlog_web.models import WebUser, WebNotification

    game_lower = game_name.lower()

    with get_db_session() as db:
        candidates = db.query(WebUser.id, WebUser.steam_id).filter(
            WebUser.steam_id.isnot(None),
            WebUser.steam_id != '',
            WebUser.share_steam_library == True,
            WebUser.notify_lfg_game_owned == True,
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.id != creator_id,
        ).all()

        notified = []
        for user_id, steam_id in candidates:
            lib_key = f'steamquest_library_{steam_id}'
            library = cache.get(lib_key) or []
            owns = any(
                g.get('name', '').lower() == game_lower
                for g in library
            )
            if not owns:
                continue
            db.add(WebNotification(
                user_id=user_id,
                actor_id=creator_id,
                notification_type='lfg_game_owned',
                target_type='lfg',
                target_id=str(group_id),
                message=f'A new LFG group was created for {game_name}',
                created_at=now,
                is_read=False,
            ))
            notified.append(user_id)

        if notified:
            db.commit()


def _validate_voice_link(url):
    """Only allow https:// URLs. Prevents javascript:/file: URI injection."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip()[:_VOICE_LINK_MAX]
    if not url.startswith('https://'):
        return None
    return url or None


def _community_add_platform(request, db, community, data):
    """Add a new platform row to an existing community group. Called from api_community_detail PUT."""
    ptype_str = (data.get('platform') or '').lower()
    pid = (data.get('platform_id') or '').strip()[:500]
    if not ptype_str or not pid:
        return JsonResponse({'error': 'Platform and platform_id required'}, status=400)
    try:
        ptype = PlatformType(ptype_str)
    except ValueError:
        return JsonResponse({'error': 'Invalid platform'}, status=400)

    discord_id = str(getattr(request.web_user, 'discord_id', '') or '')
    fluxer_id_str = str(getattr(request.web_user, 'fluxer_id', '') or '')

    # Verify ownership
    if ptype == PlatformType.FLUXER:
        if not pid.startswith('http'):
            if not fluxer_id_str:
                return JsonResponse({'error': 'Connect your Fluxer account first'}, status=403)
            linked = [i for i in [discord_id, fluxer_id_str] if i]
            owner_query = text(
                "SELECT guild_id FROM web_fluxer_guild_settings "
                "WHERE guild_id=:gid AND owner_id IN :owner_ids LIMIT 1"
            ).bindparams(bindparam('owner_ids', expanding=True))
            row = db.execute(
                owner_query,
                {'gid': pid, 'owner_ids': linked},
            ).fetchone()
            if not row:
                # If guild is known in our DB but user isn't owner - hard block
                known = db.execute(text("SELECT 1 FROM web_fluxer_guild_settings WHERE guild_id=:gid LIMIT 1"), {'gid': pid}).fetchone()
                if known:
                    return JsonResponse({'error': 'You are not the owner of that Fluxer server'}, status=403)
                # Guild not synced yet - trust linked Fluxer account
    elif ptype == PlatformType.DISCORD:
        try:
            discord_guild_id = int(pid)
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Discord platform_id must be a numeric guild ID'}, status=400)
        if not discord_id:
            return JsonResponse({'error': 'Connect your Discord account first'}, status=403)
        row = db.execute(text("SELECT guild_id FROM guilds WHERE guild_id=:gid AND owner_id=:oid AND bot_present=1 LIMIT 1"),
                         {'gid': discord_guild_id, 'oid': int(discord_id)}).fetchone()
        if not row:
            return JsonResponse({'error': 'You are not the owner of that Discord server (or bot not installed)'}, status=403)

    # Check if this platform row already exists
    dup = db.query(WebCommunity).filter_by(platform=ptype, platform_id=pid).first()
    if dup:
        # If it's owned by someone else, block it
        if dup.owner_id != community.owner_id:
            return JsonResponse({'error': f'That {ptype.value} server is already registered by another community'}, status=400)
        # It's the same owner's row - just link it into this group
        group_id = community.community_group_id or community.id
        dup.community_group_id = group_id
        dup.is_primary = False
        dup.is_active = True
        dup.updated_at = int(time.time())
        if not community.community_group_id:
            community.community_group_id = group_id
        db.commit()
        return JsonResponse({'success': True, 'new_id': dup.id})

    # Auto-populate icon
    p_icon_url = None
    if ptype == PlatformType.FLUXER:
        icon_row = db.execute(text("SELECT guild_icon_hash FROM web_fluxer_guild_settings WHERE guild_id=:g LIMIT 1"), {'g': pid}).fetchone()
        if icon_row and icon_row[0]:
            p_icon_url = f'https://cdn.discordapp.com/icons/{pid}/{icon_row[0]}.png?size=256'
    elif ptype == PlatformType.DISCORD:
        try:
            icon_row = db.execute(text("SELECT guild_icon_hash FROM guilds WHERE guild_id=:g LIMIT 1"), {'g': int(pid)}).fetchone()
            if icon_row and icon_row[0]:
                p_icon_url = f'https://cdn.discordapp.com/icons/{pid}/{icon_row[0]}.png?size=256'
        except (ValueError, TypeError):
            pass

    now = int(time.time())
    group_id = community.community_group_id or community.id
    new_row = WebCommunity(
        platform=ptype, platform_id=pid,
        invite_url=_validate_invite_url(data.get('invite_url')),
        member_count=0,
        icon_url=p_icon_url or community.icon_url,
        name=community.name,
        short_description=community.short_description,
        description=community.description,
        website_url=community.website_url,
        twitch_url=community.twitch_url,
        youtube_url=community.youtube_url,
        twitter_url=community.twitter_url,
        tags=community.tags,
        games=community.games,
        allow_discovery=community.allow_discovery,
        allow_joins=bool(data.get('invite_url')),
        site_xp_to_guild=False,
        guild_game=community.guild_game,
        guild_game_name=community.guild_game_name,
        owner_id=community.owner_id,
        network_status=community.network_status,
        is_active=True,
        is_banned=False,
        is_primary=False,
        community_group_id=group_id,
        created_at=now,
        updated_at=now,
    )
    db.add(new_row)
    db.flush()
    # Ensure primary row also has the group_id set
    if not community.community_group_id:
        community.community_group_id = group_id
    from app.questlog_web.legacy_history import record_legacy_history

    record_legacy_history(
        db,
        user_id=new_row.owner_id,
        record_type='community',
        source_type='community',
        source_id=str(group_id),
        title=f'Created {new_row.name}',
        summary=new_row.short_description or new_row.description,
        image_url=new_row.icon_url,
        record_url=f'/communities/{group_id}/',
        occurred_at=new_row.created_at,
        is_public=bool(new_row.allow_discovery),
    )
    db.commit()
    return JsonResponse({'success': True, 'new_id': new_row.id})


def _validate_invite_url(url):
    """Invite URLs must be https:// AND from a known platform domain."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip()[:_VOICE_LINK_MAX]
    if not url.startswith('https://'):
        return None
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower().lstrip('www.')
        if not any(host == d or host.endswith('.' + d) for d in _INVITE_URL_DOMAINS):
            return None
    except Exception:
        return None
    return url


def _discord_invite_code(url):
    """Return a validated Discord invite code without accepting arbitrary URLs."""
    validated = _validate_invite_url(url)
    if not validated:
        return None

    from urllib.parse import urlparse

    parsed = urlparse(validated)
    host = parsed.netloc.lower().split(':', 1)[0].lstrip('www.')
    parts = [part for part in parsed.path.split('/') if part]
    if host == 'discord.gg' and len(parts) == 1:
        code = parts[0]
    elif host == 'discord.com' and len(parts) == 2 and parts[0].lower() == 'invite':
        code = parts[1]
    else:
        return None

    if not re.fullmatch(r'[A-Za-z0-9_-]{2,64}', code):
        return None
    return code


def _resolve_discord_invite(url, *, http_get=None):
    """Resolve a public Discord invite to its canonical guild identity.

    Manual community listings do not require Warden to be installed, but the
    platform identity must still be a Discord snowflake rather than a URL.
    """
    code = _discord_invite_code(url)
    if not code:
        raise PublicInputError('Enter a valid Discord invite URL.')

    if http_get is None:
        import requests as _requests
        http_get = _requests.get

    response = http_get(
        f'https://discord.com/api/v10/invites/{code}',
        params={'with_counts': 'true', 'with_expiration': 'true'},
        timeout=8,
    )
    if response.status_code in (404, 410):
        raise PublicInputError('That Discord invite is invalid or expired.')
    response.raise_for_status()
    payload = response.json()
    guild = payload.get('guild') or {}
    guild_id = str(guild.get('id') or payload.get('guild_id') or '')
    if not re.fullmatch(r'\d{15,22}', guild_id):
        raise PublicInputError('Discord did not return a valid server for that invite.')

    return {
        'guild_id': guild_id,
        'guild_name': str(guild.get('name') or '').strip()[:200],
        'invite_url': f'https://discord.gg/{code}',
        'member_count': safe_int(
            payload.get('approximate_member_count'),
            default=0,
            min_val=0,
        ),
        'online_count': safe_int(
            payload.get('approximate_presence_count'),
            default=0,
            min_val=0,
        ),
        'icon_hash': str(guild.get('icon') or '').strip(),
    }


def _validate_social_url(url):
    """Social links must be https:// AND from a known social platform domain."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip()[:_VOICE_LINK_MAX]
    if not url.startswith('https://'):
        return None
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower()
        if not any(host == d or host.endswith('.' + d) for d in _SOCIAL_URL_DOMAINS):
            return None
    except Exception:
        return None
    return url


def _validate_creator_url(value, allowed_domains=None, allow_media=False):
    """Validate a public creator link before it is stored or returned."""
    if not value or not isinstance(value, str):
        return None
    value = value.strip()[:500]
    if allow_media and value.startswith('/media/'):
        lowered = value.casefold()
        if (
            '\\' in value
            or '//' in value
            or '?' in value
            or '#' in value
            or '%2e' in lowered
            or '%2f' in lowered
            or '%5c' in lowered
            or any(
                character.isspace()
                or ord(character) < 32
                or ord(character) == 127
                for character in value
            )
            or any(segment in {'.', '..'} for segment in value.split('/'))
            or posixpath.normpath(value) != value
        ):
            return None
        return value
    if (
        '\\' in value
        or any(
            character.isspace()
            or ord(character) < 32
            or ord(character) == 127
            for character in value
        )
    ):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() != 'https' or not parsed.netloc or parsed.username or parsed.password:
            return None
        host = (parsed.hostname or '').lower().rstrip('.').removeprefix('www.')
        if allowed_domains and not any(
            host == domain or host.endswith('.' + domain)
            for domain in allowed_domains
        ):
            return None
    except (TypeError, ValueError):
        return None
    return value


def _lfg_personal_context(db, web_user):
    if not web_user:
        return [], []
    game_rows = db.query(WebUserGame.name).filter(
        WebUserGame.web_user_id == web_user.id,
        WebUserGame.status.in_(['favorite', 'play_together']),
    ).order_by(WebUserGame.updated_at.desc()).limit(50).all()
    games = [row[0] for row in game_rows if row[0]]
    current_game = getattr(web_user, 'current_game', '')
    if current_game:
        games.insert(0, current_game)
    communities = [
        row[0] for row in db.query(WebCommunityMember.community_id).filter_by(
            user_id=web_user.id,
        ).all()
    ]
    return list(dict.fromkeys(games)), communities


def _lfg_game_condition(game_names):
    from app.lfg.lfg_schema import FFXIV_GAME_NAMES

    conditions = []
    normalized_group_name = func.lower(WebLFGGroup.game_name)
    normalized_names = dict.fromkeys(_normalized_discovery_game_name(name) for name in game_names)
    if any(name in normalized_names for name in FFXIV_GAME_NAMES):
        normalized_names.update(dict.fromkeys(FFXIV_GAME_NAMES))
    for normalized in normalized_names:
        if not normalized:
            continue
        escaped = normalized.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        conditions.extend((
            normalized_group_name == normalized,
            normalized_group_name.like(f'{escaped}:%', escape='\\'),
            normalized_group_name.like(f'{escaped} - %', escape='\\'),
            normalized_group_name.like(f'{escaped} – %', escape='\\'),
            normalized_group_name.like(f'{escaped} (%', escape='\\'),
        ))
    return or_(*conditions) if conditions else None


def _lfg_attention_reasons(group, now):
    """Return concrete creator actions, never ownership alone."""
    if group.status not in {'open', 'full', 'started'}:
        return []
    reasons = []
    scheduled = int(group.scheduled_time or 0)
    duration = max(1, int(group.duration_hours or 2)) * 3600
    openings = max(0, int(group.group_size or 0) - int(group.current_size or 0))
    if scheduled and scheduled + duration < now:
        reasons.append('Mark this group complete or cancel it')
    elif scheduled and scheduled <= now + 7200:
        reasons.append('Group starts within two hours')
    if group.status == 'full' and not group.started_at:
        reasons.append('Roster is full and ready to start')
    elif openings and scheduled and scheduled <= now + 86400:
        reasons.append(
            f'{openings} open seat' + ('' if openings == 1 else 's') + ' before start'
        )
    return reasons


def _canonical_lfg_browse_response(request, db):
    """Server-filtered, relevance-ranked, paginated canonical discovery."""
    now = int(time.time())
    page = safe_int(request.GET.get('page'), default=1, min_val=1, max_val=500)
    page_size = safe_int(
        request.GET.get('page_size'), default=24, min_val=6, max_val=48,
    )
    game_filter = re.sub(
        r'\s+', ' ', (request.GET.get('game') or '').strip(),
    )[:200]
    status_filter = request.GET.get('status', '').strip().casefold()
    time_filter = request.GET.get('time', '').strip().casefold()
    sort_filter = request.GET.get('sort', 'relevance').strip().casefold()
    community_filter = safe_int(
        request.GET.get('community_id'), default=None, min_val=1,
    )
    personal_games, member_community_ids = _lfg_personal_context(
        db, request.web_user,
    )

    query = db.query(WebLFGGroup).filter(
        WebLFGGroup.status.in_(['open', 'full']),
    )
    if game_filter:
        condition = _lfg_game_condition([game_filter])
        if condition is not None:
            query = query.filter(condition)
    if status_filter in {'open', 'full'}:
        query = query.filter(WebLFGGroup.status == status_filter)
    if community_filter:
        query = query.filter(WebLFGGroup.community_id == community_filter)
    if time_filter == 'now':
        query = query.filter(or_(
            WebLFGGroup.scheduled_time.is_(None),
            and_(
                WebLFGGroup.scheduled_time <= now,
                WebLFGGroup.scheduled_time
                + (func.coalesce(WebLFGGroup.duration_hours, 4) * 3600) >= now,
            ),
        ))
    elif time_filter == 'today':
        end_of_day = now + 86400
        query = query.filter(
            WebLFGGroup.scheduled_time.between(now, end_of_day),
        )
    elif time_filter == 'week':
        query = query.filter(
            WebLFGGroup.scheduled_time.between(now, now + (7 * 86400)),
        )

    total = int(query.count())
    community_rows = query.join(
        WebCommunity, WebLFGGroup.community_id == WebCommunity.id,
    ).with_entities(
        WebCommunity.id, WebCommunity.name,
    ).order_by(None).distinct().limit(100).all()
    personal_condition = _lfg_game_condition(personal_games)
    starting_condition = and_(
        WebLFGGroup.scheduled_time > now,
        WebLFGGroup.scheduled_time <= now + (7 * 86400),
    )
    active_condition = or_(
        WebLFGGroup.scheduled_time.is_(None),
        and_(
            WebLFGGroup.scheduled_time <= now,
            WebLFGGroup.scheduled_time
            + (func.coalesce(WebLFGGroup.duration_hours, 4) * 3600) >= now,
        ),
    )
    community_condition = (
        WebLFGGroup.community_id.in_(member_community_ids)
        if member_community_ids else None
    )
    lane_cases = []
    if personal_condition is not None:
        lane_cases.append((personal_condition, 0))
    lane_cases.extend(((starting_condition, 1), (active_condition, 2)))
    if community_condition is not None:
        lane_cases.append((community_condition, 3))
    relevance = case(*lane_cases, else_=4)
    if sort_filter == 'scheduled':
        ordering = (
            WebLFGGroup.scheduled_time.is_(None),
            WebLFGGroup.scheduled_time.asc(),
            WebLFGGroup.id.desc(),
        )
    elif sort_filter == 'slots':
        ordering = (
            (WebLFGGroup.group_size - WebLFGGroup.current_size).desc(),
            WebLFGGroup.created_at.desc(),
            WebLFGGroup.id.desc(),
        )
    elif sort_filter == 'created':
        ordering = (WebLFGGroup.created_at.desc(), WebLFGGroup.id.desc())
    else:
        ordering = (
            relevance.asc(),
            WebLFGGroup.created_at.desc(),
            WebLFGGroup.id.desc(),
        )
    groups = query.order_by(*ordering).offset(
        (page - 1) * page_size,
    ).limit(page_size).all()

    experiences = group_experience_map(db, groups)

    group_ids = [group.id for group in groups]
    member_rows = db.query(WebLFGMember, WebUser).join(
        WebUser, WebLFGMember.user_id == WebUser.id,
    ).filter(
        WebLFGMember.group_id.in_(group_ids),
        WebLFGMember.status == 'joined',
    ).all() if group_ids else []
    from collections import defaultdict
    members_by_group = defaultdict(list)
    creator_names = {}
    for member, user in member_rows:
        serialized = {
            'user_id': member.user_id,
            'username': user.username,
            'display_name': user.display_name or user.username,
            'role': member.role,
            'selections': json.loads(member.selections) if member.selections else {},
            'is_creator': bool(member.is_creator),
            'is_co_leader': bool(member.is_co_leader),
        }
        members_by_group[member.group_id].append(serialized)
        if member.is_creator:
            creator_names[member.group_id] = serialized['display_name']

    personal_normalized = {
        _normalized_discovery_game_name(name) for name in personal_games
    }
    member_communities = set(member_community_ids)
    community_names = {row[0]: row[1] for row in community_rows}
    viewer_id = request.web_user.id if request.web_user else None
    card_map = build_group_post_payload_map(
        db,
        groups,
        viewer=request.web_user,
        now=now,
    )
    data = []
    for group in groups:
        normalized_game = _normalized_discovery_game_name(group.game_name)
        if any(
            _discovery_game_name_matches(name, normalized_game)
            for name in personal_normalized
        ):
            lane = 'for_your_games'
        elif group.scheduled_time and now < group.scheduled_time <= now + (7 * 86400):
            lane = 'starting_soon'
        elif (
            not group.scheduled_time
            or group.scheduled_time <= now <= group.scheduled_time
            + max(1, int(group.duration_hours or 4)) * 3600
        ):
            lane = 'active_now'
        elif group.community_id in member_communities:
            lane = 'your_communities'
        else:
            lane = 'all_groups'
        experience = experiences[group.id]
        data.append({
            'id': group.id,
            'share_token': group.share_token,
            'title': group.title,
            'description': group.description,
            'game_name': group.game_name,
            'game_id': group.game_id,
            'game_image_url': normalize_game_artwork_url(
                group.game_image_url, name=group.game_name,
            ) or None,
            'group_size': group.group_size,
            'current_size': group.current_size,
            'scheduled_time': group.scheduled_time,
            'duration_hours': group.duration_hours,
            'timezone': group.timezone,
            'status': group.status,
            'created_at': group.created_at,
            'gaming_platform': experience['gaming_platform'],
            'gaming_platform_label': experience['gaming_platform_label'],
            'voice_service': experience['voice_service'],
            'communication_preference': experience['communication_preference'],
            'communication_label': experience['communication_label'],
            'voice_platform': group.voice_platform,
            'voice_link': group.voice_link,
            'creator_id': group.creator_id,
            'creator_name': creator_names.get(group.id),
            'community_id': group.community_id,
            'community_name': community_names.get(group.community_id, ''),
            'is_creator': group.creator_id == viewer_id,
            'has_role_composition': bool(group.use_roles),
            'tanks_needed': group.tanks_needed or 0,
            'healers_needed': group.healers_needed or 0,
            'dps_needed': group.dps_needed or 0,
            'support_needed': group.support_needed or 0,
            'role_schema': _parse_role_schema(group.role_schema),
            'members': members_by_group[group.id],
            'platform': 'web',
            'origin_platform': group.origin_platform,
            'origin_group_id': group.origin_group_id,
            'origin_guild_id': group.origin_guild_id,
            'origin_guild_name': group.origin_guild_name,
            'discovery_lane': lane,
            'feed_expires_at': lfg_feed_expires_at(group),
            'feed_is_active': lfg_feed_is_active(group, now=now),
            'can_repost_to_feed': bool(
                group.creator_id == viewer_id
                and not lfg_feed_is_active(group, now=now)
            ),
            # The same canonical presentation contract powers Play Together,
            # community LFG, wall posts, and feed posts. Do not reconstruct
            # tags independently in a list surface.
            'card': card_map[group.id],
        })
    communities = sorted(
        {(row[0], row[1]) for row in community_rows if row[0] and row[1]},
        key=lambda item: item[1].casefold(),
    )
    return JsonResponse({
        'groups': data,
        'pagination': {
            'page': page,
            'page_size': page_size,
            'total': total,
            'has_next': page * page_size < total,
        },
        'facets': {
            'communities': [
                {'id': community_id, 'name': name}
                for community_id, name in communities
            ],
        },
    })


@ratelimit(key='user_or_ip', rate='20/h', method='POST', block=True)
@add_web_user_context
@require_http_methods(["GET", "POST"])
def api_lfg_list(request):
    """API: List LFG groups (GET) or create a new one (POST)."""

    if request.method == "POST":
        if not request.web_user:
            return JsonResponse({'error': 'Login required'}, status=401)

        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        rejected = reject_executable_markup(
            request,
            '\n'.join(str(data.get(field) or '') for field in ('game_name', 'title', 'description')),
            surface='Play Together group',
        )
        if rejected:
            return rejected

        # Keep the two destinations independent. A selected community is the
        # LFG's home; network broadcast is an additional explicit destination.
        # Handle both in this request so a failed follow-up browser request
        # cannot silently discard the user's network choice.
        network_requested = bool(data.pop('broadcast_network', False))
        play_request_token = str(data.pop('play_together_request', '') or '')[:48]
        # The canonical row starts local. After it commits, the explicit
        # network opt-in is queued independently from home-community delivery.
        data['allow_network_discovery'] = False
        try:
            with get_db_session() as db:
                group = create_canonical_lfg(
                    db,
                    request.web_user,
                    data,
                    publish_activity=True,
                )
                if play_request_token:
                    attach_request_to_lfg(
                        db, play_request_token, request.web_user, group,
                    )
                db.commit()
        except LFGError as error:
            return JsonResponse({
                'error': error.message,
                'code': error.code,
                'details': error.details,
            }, status=error.status)
        except PlayTogetherError as error:
            return JsonResponse({
                'error': error.message,
                'code': error.code,
            }, status=error.status)

        game_name = group.game_name
        now = group.created_at

        # Notify members who own this game (fire-and-forget)
        try:
            _notify_lfg_game_owners(group.id, game_name, request.web_user.id, now)
        except Exception:
            pass

        # Community delivery is local. The wider QuestLog Network remains an
        # explicit opt-in and is processed separately below.
        local_delivery = {'webhooks': 0, 'bots': 0}
        try:
            local_delivery = deliver_community_lfg(group.id)
        except Exception as error:
            logger.warning('Local community LFG delivery failed for %s: %s', group.id, error)

        network_delivery = {'requested': network_requested, 'success': True, 'queued': 0}
        if network_requested:
            try:
                network_delivery = _broadcast_lfg_to_network(
                    group.id,
                    request.web_user.id,
                )
                network_delivery['requested'] = True
            except LFGError as error:
                logger.warning('QuestLog Network LFG delivery failed for %s: %s', group.id, error.message)
                network_delivery = {
                    'requested': True,
                    'success': False,
                    'queued': 0,
                    'error': error.message,
                }
            except Exception as error:
                logger.error('QuestLog Network LFG delivery failed for %s: %s', group.id, error, exc_info=True)
                network_delivery = {
                    'requested': True,
                    'success': False,
                    'queued': 0,
                    'error': 'Network broadcast could not be queued',
                }

        return JsonResponse({
            'success': True,
            'id': group.id,
            'share_token': group.share_token,
            'local_delivery': local_delivery,
            'network_delivery': network_delivery,
        })

    # GET - list groups; ?mine=true returns groups the user created or joined;
    # ?community_id=X and ?game=NAME narrow the public results.
    mine = request.GET.get('mine') == 'true'
    community_id_filter = safe_int(request.GET.get('community_id'), None)
    game_filter = re.sub(r'\s+', ' ', (request.GET.get('game') or '').strip())[:200]
    limit = safe_int(request.GET.get('limit'), default=50, min_val=1, max_val=100)
    with get_db_session() as db:
        if request.GET.get('browse') == 'true' and not mine:
            return _canonical_lfg_browse_response(request, db)
        if community_id_filter:
            # Phase 4 groups carry an explicit community association. Keep the
            # creator-membership lookup as a compatibility bridge for older rows.
            member_ids = [
                row[0] for row in db.execute(
                    text("SELECT user_id FROM web_community_members WHERE community_id=:cid"),
                    {'cid': community_id_filter}
                ).fetchall()
            ]
            # Also include groups from sibling community rows in the same group
            grp_row = db.execute(
                text("SELECT community_group_id FROM web_communities WHERE id=:cid LIMIT 1"),
                {'cid': community_id_filter}
            ).fetchone()
            if grp_row and grp_row[0]:
                extra_ids = [
                    row[0] for row in db.execute(
                        text("SELECT user_id FROM web_community_members cm JOIN web_communities wc ON wc.id=cm.community_id WHERE wc.community_group_id=:gid"),
                        {'gid': grp_row[0]}
                    ).fetchall()
                ]
                member_ids = list(set(member_ids + extra_ids))
            community_ids = [community_id_filter]
            if grp_row and grp_row[0]:
                community_ids = [
                    row[0] for row in db.execute(
                        text("SELECT id FROM web_communities WHERE community_group_id=:gid"),
                        {'gid': grp_row[0]},
                    ).fetchall()
                ] or community_ids
            from sqlalchemy import or_
            groups = db.query(WebLFGGroup).filter(
                or_(
                    WebLFGGroup.community_id.in_(community_ids),
                    WebLFGGroup.creator_id.in_(member_ids),
                ),
                WebLFGGroup.status.in_(['open', 'full']),
            ).order_by(WebLFGGroup.created_at.desc()).limit(limit).all()
        elif mine and request.web_user:
            # Groups where user is creator OR active member
            member_group_ids = [
                m.group_id for m in db.query(WebLFGMember).filter_by(
                    user_id=request.web_user.id, status='joined'
                ).all()
            ]
            groups = db.query(WebLFGGroup).filter(
                WebLFGGroup.id.in_(member_group_ids)
            ).order_by(WebLFGGroup.created_at.desc()).limit(100).all()
        else:
            groups_query = db.query(WebLFGGroup).filter(
                WebLFGGroup.status.in_(['open', 'full'])
            )
            if game_filter:
                from sqlalchemy import func, or_
                normalized_filter = _normalized_discovery_game_name(game_filter)
                escaped_filter = (
                    normalized_filter
                    .replace('\\', '\\\\')
                    .replace('%', '\\%')
                    .replace('_', '\\_')
                )
                normalized_group_name = func.lower(WebLFGGroup.game_name)
                groups_query = groups_query.filter(
                    or_(
                        normalized_group_name == normalized_filter,
                        normalized_group_name.like(f'{escaped_filter}:%', escape='\\'),
                        normalized_group_name.like(f'{escaped_filter} - %', escape='\\'),
                        normalized_group_name.like(f'{escaped_filter} – %', escape='\\'),
                        normalized_group_name.like(f'{escaped_filter}  -  %', escape='\\'),
                        normalized_group_name.like(f'{escaped_filter} (%', escape='\\'),
                    ),
                )
            groups = groups_query.order_by(
                WebLFGGroup.created_at.desc()
            ).limit(limit).all()

        viewer_id = request.web_user.id if request.web_user else None

        # Fetch all members for the listed groups in one query
        group_ids = [g.id for g in groups]
        members_raw = db.query(WebLFGMember, WebUser).join(
            WebUser, WebLFGMember.user_id == WebUser.id
        ).filter(
            WebLFGMember.group_id.in_(group_ids),
            WebLFGMember.status == 'joined',
        ).all() if group_ids else []

        from collections import defaultdict
        members_by_group = defaultdict(list)
        for m, u in members_raw:
            members_by_group[m.group_id].append({
                'user_id': m.user_id,
                'username': u.username,
                'display_name': u.display_name or u.username,
                'role': m.role,
                'selections': json.loads(m.selections) if m.selections else {},
                'is_creator': m.is_creator,
                'is_co_leader': m.is_co_leader,
            })

        # Build creator name + platform lookup from members (is_creator=True)
        creator_name_by_group = {}
        creator_platform_by_group = {}
        for m, u in members_raw:
            if m.is_creator:
                creator_name_by_group[m.group_id] = u.display_name or u.username
                # Determine creator's primary linked platform (for badge display)
                if u.discord_id:
                    creator_platform_by_group[m.group_id] = 'discord'
                elif u.fluxer_id:
                    creator_platform_by_group[m.group_id] = 'fluxer'
                else:
                    creator_platform_by_group[m.group_id] = 'web'

        data = [{
            'id': g.id,
            'share_token': g.share_token,
            'title': g.title,
            'description': g.description,
            'game_name': g.game_name,
            'game_id': g.game_id,
            'game_image_url': normalize_game_artwork_url(
                g.game_image_url, name=g.game_name,
            ) or None,
            'group_size': g.group_size,
            'current_size': g.current_size,
            'scheduled_time': g.scheduled_time,
            'duration_hours': g.duration_hours,
            'timezone': g.timezone,
            'status': g.status,
            'created_at': g.created_at,
            'voice_platform': g.voice_platform,
            'voice_link': g.voice_link,
            'creator_id': g.creator_id,
            'creator_name': creator_name_by_group.get(g.id),
            'creator_platform': creator_platform_by_group.get(g.id, 'web'),
            'community_id': g.community_id,
            'community_name': g.community.name if g.community else '',
            'is_creator': g.creator_id == viewer_id,
            'has_role_composition': bool(g.use_roles),
            'tanks_needed': g.tanks_needed or 0,
            'healers_needed': g.healers_needed or 0,
            'dps_needed': g.dps_needed or 0,
            'support_needed': g.support_needed or 0,
            'role_schema': _parse_role_schema(g.role_schema),
            'members': members_by_group[g.id],
            'platform': 'web',
            'origin_platform': g.origin_platform,
            'origin_group_id': g.origin_group_id,
            'origin_guild_id': g.origin_guild_id,
            'origin_guild_name': g.origin_guild_name,
        } for g in groups]
        experiences = group_experience_map(db, groups)
        card_map = build_group_post_payload_map(
            db, groups, viewer=request.web_user,
        )
        for group, item in zip(groups, data):
            experience = experiences[group.id]
            item.update({
                'gaming_platform': experience['gaming_platform'],
                'gaming_platform_label': experience['gaming_platform_label'],
                'voice_service': experience['voice_service'],
                'communication_preference': experience['communication_preference'],
                'communication_label': experience['communication_label'],
                'attention_reasons': (
                    _lfg_attention_reasons(group, int(time.time()))
                    if mine and group.creator_id == viewer_id else []
                ),
                'card': card_map[group.id],
            })

        # Merge active Fluxer LFG posts (bot-created) when not in ?mine mode
        if not mine:
            try:
                has_fluxer_posts = bool(db.execute(text("""
                    SELECT 1
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA=DATABASE()
                      AND TABLE_NAME='fluxer_lfg_posts'
                    LIMIT 1
                """)).fetchone())
                fluxer_rows = []
                if has_fluxer_posts:
                    now_ts = int(time.time())
                    fluxer_rows = db.execute(
                        text(
                            "SELECT id, user_id, username, game, game_cover_url, description, "
                            "group_size, scheduled_time, created_at, expires_at, guild_id "
                            "FROM fluxer_lfg_posts "
                            "WHERE is_active = 1 AND expires_at > :now "
                            "ORDER BY created_at DESC LIMIT 25"
                        ),
                        {"now": now_ts},
                    ).fetchall()

                # Determine the current user's fluxer_id for can_manage check
                my_fluxer_id = None
                if request.web_user:
                    my_fluxer_id = getattr(request.web_user, 'fluxer_id', None)

                for row in fluxer_rows:
                    fid, fuid, funame, fgame, fcover, fdesc, fsize, fsched, fcreated, fexpires, fguild = row
                    can_manage = bool(my_fluxer_id and str(fuid) == str(my_fluxer_id))
                    data.append({
                        'id': f'fluxer_{fid}',
                        'title': fgame,
                        'description': fdesc,
                        'game_name': fgame,
                        'game_id': None,
                        'game_image_url': normalize_game_artwork_url(
                            fcover, name=fgame,
                        ) or None,
                        'group_size': fsize or 4,
                        'current_size': 1,
                        'scheduled_time': fsched,
                        'status': 'open',
                        'created_at': fcreated,
                        'voice_platform': None,
                        'voice_link': None,
                        'creator_id': None,
                        'is_creator': can_manage,
                        'can_manage': can_manage,
                        'has_role_composition': False,
                        'tanks_needed': 0,
                        'healers_needed': 0,
                        'dps_needed': 0,
                        'support_needed': 0,
                        'role_schema': _DEFAULT_ROLE_SCHEMA,
                        'members': [],
                        'platform': 'fluxer',
                        'fluxer_username': funame,
                        'fluxer_post_id': fid,
                        'fluxer_guild_id': str(fguild),
                        'expires_at': fexpires,
                    })
            except Exception as e:
                logger.warning(f"Could not fetch Fluxer LFG posts: {e}")

        # Merge guild LFG groups from guilds that opted into the network
        try:
            published_configs = db.query(WebFluxerLfgConfig).filter_by(publish_to_network=1).all()
            published_guild_ids = [c.guild_id for c in published_configs]
            if published_guild_ids:
                # Guild name: try channels table first (skip empty strings), fall back to settings
                guild_name_rows = db.query(
                    WebFluxerGuildChannel.guild_id,
                    WebFluxerGuildChannel.guild_name,
                ).filter(
                    WebFluxerGuildChannel.guild_id.in_(published_guild_ids),
                    WebFluxerGuildChannel.guild_name.isnot(None),
                    WebFluxerGuildChannel.guild_name != '',
                ).all()
                guild_names = {}
                for r in guild_name_rows:
                    if r.guild_id not in guild_names:
                        guild_names[r.guild_id] = r.guild_name

                settings_rows = db.query(
                    WebFluxerGuildSettings.guild_id,
                    WebFluxerGuildSettings.guild_name,
                ).filter(
                    WebFluxerGuildSettings.guild_id.in_(published_guild_ids),
                    WebFluxerGuildSettings.guild_name.isnot(None),
                    WebFluxerGuildSettings.guild_name != '',
                ).all()
                for r in settings_rows:
                    if r.guild_id not in guild_names:
                        guild_names[r.guild_id] = r.guild_name

                now_ts = int(time.time())
                guild_groups = db.query(WebFluxerLfgGroup).filter(
                    WebFluxerLfgGroup.guild_id.in_(published_guild_ids),
                    WebFluxerLfgGroup.status.in_(['open', 'full']),
                    WebFluxerLfgGroup.created_at > now_ts - 86400 * 7,
                ).order_by(WebFluxerLfgGroup.created_at.desc()).limit(50).all()

                if guild_groups:
                    canonical_origin_ids = {
                        row[0] for row in db.query(WebLFGGroup.origin_group_id).filter(
                            WebLFGGroup.origin_platform == 'fluxer_guild',
                            WebLFGGroup.origin_group_id.in_([g.id for g in guild_groups]),
                        ).all()
                    }
                    guild_groups = [
                        group for group in guild_groups
                        if group.id not in canonical_origin_ids
                    ]
                if guild_groups:
                    guild_group_ids = [g.id for g in guild_groups]

                    # Game cover URLs from WebFluxerLfgGame keyed by game id
                    game_ids = list({g.game_id for g in guild_groups if g.game_id})
                    game_cover_map = {}
                    game_meta_map = {}  # id -> {cover_url, options, has_roles, tank_slots, ...}
                    if game_ids:
                        game_rows = db.query(WebFluxerLfgGame).filter(
                            WebFluxerLfgGame.id.in_(game_ids),
                        ).all()
                        for gr in game_rows:
                            if gr.id not in game_cover_map and gr.cover_url:
                                game_cover_map[gr.id] = gr.cover_url
                            if gr.id not in game_meta_map:
                                game_meta_map[gr.id] = {
                                    'has_roles': bool(gr.has_roles),
                                    'tank_slots': gr.tank_slots or 0,
                                    'healer_slots': gr.healer_slots or 0,
                                    'dps_slots': gr.dps_slots or 0,
                                    'support_slots': gr.support_slots or 0,
                                    'options': json.loads(gr.options_json) if gr.options_json else [],
                                }

                    guild_members_raw = db.query(WebFluxerLfgMember).filter(
                        WebFluxerLfgMember.group_id.in_(guild_group_ids),
                        WebFluxerLfgMember.left_at.is_(None),
                    ).all()
                    from collections import defaultdict as _dd
                    guild_members_by_group = _dd(list)
                    for m in guild_members_raw:
                        guild_members_by_group[m.group_id].append({
                            'user_id': m.fluxer_user_id or m.web_user_id,
                            'username': m.username or 'Unknown',
                            'display_name': m.username or 'Unknown',
                            'role': m.role,
                            'selections': json.loads(m.selections_json) if m.selections_json else {},
                            'is_creator': bool(m.is_creator),
                            'is_co_leader': False,
                            'fluxer_user_id': m.fluxer_user_id,
                            'web_user_id': m.web_user_id,
                            'member_id': m.id,
                        })

                    _my_fid = None
                    if request.web_user:
                        _fid = getattr(request.web_user, 'fluxer_id', None)
                        _my_fid = str(_fid) if _fid else None

                    for g in guild_groups:
                        group_members = guild_members_by_group[g.id]
                        is_creator = bool(
                            (_my_fid and g.creator_fluxer_id and _my_fid == str(g.creator_fluxer_id)) or
                            (viewer_id and g.creator_web_user_id == viewer_id)
                        )
                        is_member = is_creator or any(
                            (_my_fid and m['fluxer_user_id'] and _my_fid == str(m['fluxer_user_id'])) or
                            (viewer_id and m['web_user_id'] == viewer_id)
                            for m in group_members
                        )
                        # When fetching "mine", skip groups the user has no membership in
                        if mine and not is_member:
                            continue
                        gmeta = game_meta_map.get(g.game_id, {}) if g.game_id else {}
                        data.append({
                            'id': f'guild_lfg_{g.id}',
                            'title': g.title or g.game_name,
                            'description': g.description,
                            'game_name': g.game_name,
                            'game_id': g.game_id,
                            'game_image_url': normalize_game_artwork_url(
                                game_cover_map.get(g.game_id)
                                if g.game_id else None,
                                name=g.game_name,
                            ) or None,
                            'group_size': g.max_size,
                            'current_size': g.current_size,
                            'scheduled_time': g.scheduled_time,
                            'status': g.status,
                            'created_at': g.created_at,
                            'voice_platform': None,
                            'voice_link': None,
                            'creator_id': None,
                            'is_creator': is_creator,
                            'is_member': is_member,
                            'has_role_composition': gmeta.get('has_roles', False),
                            'tanks_needed': gmeta.get('tank_slots', 0),
                            'healers_needed': gmeta.get('healer_slots', 0),
                            'dps_needed': gmeta.get('dps_slots', 0),
                            'support_needed': gmeta.get('support_slots', 0),
                            'role_schema': _DEFAULT_ROLE_SCHEMA,
                            'game_options': gmeta.get('options', []),
                            'members': group_members,
                            'platform': 'fluxer_guild',
                            'guild_id': g.guild_id,
                            'guild_name': guild_names.get(g.guild_id, 'Unknown Server'),
                            'creator_name': g.creator_name,
                            'guild_lfg_id': g.id,
                        })
        except Exception as e:
            logger.warning(f"Could not fetch guild LFG groups for network: {e}")

    # Platform-backed groups are merged after the web query, so apply the
    # selected-game constraint once more across the complete result set.
    if game_filter and not mine:
        data = [
            group for group in data
            if _discovery_game_name_matches(
                game_filter,
                group.get('game_name'),
            )
        ]

    # Sort merged results by created_at descending
    data.sort(key=lambda x: x['created_at'], reverse=True)

    return JsonResponse({'groups': data})


@add_web_user_context
def api_lfg_detail(request, group_id):
    """API: Get LFG group details including full member list."""
    with get_db_session() as db:
        group = db.query(WebLFGGroup).join(
            WebUser, WebUser.id == WebLFGGroup.creator_id,
        ).filter(
            WebLFGGroup.id == group_id,
            WebUser.is_banned.is_(False),
            WebUser.is_hidden.is_(False),
        ).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        members_raw = db.query(WebLFGMember, WebUser).join(
            WebUser, WebLFGMember.user_id == WebUser.id
        ).filter(
            WebLFGMember.group_id == group_id,
            WebLFGMember.status == 'joined',
        ).all()

        viewer_id = request.web_user.id if request.web_user else None
        viewer_is_site_admin = bool(viewer_id and request.web_user and
                                    (getattr(request.web_user, 'is_admin', False) or
                                     getattr(request.web_user, 'is_mod', False)))
        viewer_is_member = False
        viewer_is_creator = group.creator_id == viewer_id or viewer_is_site_admin
        viewer_is_co_leader = False

        members = []
        for m, u in members_raw:
            if viewer_id and m.user_id == viewer_id:
                viewer_is_member = True
                viewer_is_co_leader = m.is_co_leader
            members.append({
                'user_id': m.user_id,
                'username': u.username,
                'display_name': u.display_name or u.username,
                'avatar_url': u.avatar_url,
                'role': m.role,
                'selections': json.loads(m.selections) if m.selections else {},
                'is_creator': m.is_creator,
                'is_co_leader': m.is_co_leader,
                'joined_at': m.joined_at,
            })

        experience = group_experience(
            group, load_group_schema_snapshot(db, group.id),
        )
        data = {
            'id': group.id,
            'share_token': group.share_token,
            'title': group.title,
            'description': group.description,
            'game_name': group.game_name,
            'game_id': group.game_id,
            'game_image_url': normalize_game_artwork_url(
                group.game_image_url, name=group.game_name,
            ) or None,
            'group_size': group.group_size,
            'current_size': group.current_size,
            'scheduled_time': group.scheduled_time,
            'duration_hours': group.duration_hours,
            'timezone': group.timezone,
            'status': group.status,
            'use_roles': group.use_roles,
            'tanks_needed': group.tanks_needed,
            'healers_needed': group.healers_needed,
            'dps_needed': group.dps_needed,
            'support_needed': group.support_needed,
            'role_schema': _parse_role_schema(group.role_schema),
            'voice_platform': group.voice_platform,
            'gaming_platform': experience['gaming_platform'],
            'gaming_platform_label': experience['gaming_platform_label'],
            'voice_service': experience['voice_service'],
            'communication_preference': experience['communication_preference'],
            'communication_label': experience['communication_label'],
            'voice_link': group.voice_link,
            'created_at': group.created_at,
            'creator_id': group.creator_id,
            'creator_name': next((
                member['display_name'] for member in members
                if member['is_creator']
            ), ''),
            'community_id': group.community_id,
            'community_name': group.community.name if group.community else '',
            'members': members,
            'viewer_is_member': viewer_is_member,
            'viewer_is_creator': viewer_is_creator,
            'viewer_is_co_leader': viewer_is_co_leader,
        }

    return JsonResponse(data)


@ratelimit(key='user_or_ip', rate='30/h', method='POST', block=True)
@web_verified_required
@require_http_methods(["POST"])
def api_lfg_status(request, group_id):
    """Apply an explicit lifecycle transition to a canonical web LFG."""
    try:
        data = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    target = (data.get('status') or '').strip().lower()
    try:
        with get_db_session() as db:
            result = transition_canonical_lfg(db, request.web_user, group_id, target)
            group = result.group
            creator_id = group.creator_id
            db.commit()
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)

    if result.unchanged:
        return JsonResponse({'success': True, 'status': group.status, 'unchanged': True})

    award_completion = result.completion_reward_eligible

    try:
        from app.questlog_web.fluxer_webhooks import queue_lfg_embed_edit_for_group
        queue_lfg_embed_edit_for_group(
            group_id,
            'web',
            pin_state='unpin' if target in {'completed', 'cancelled'} else None,
        )
    except Exception as error:
        logger.warning('Could not refresh LFG %s after status change: %s', group_id, error)

    if award_completion:
        try:
            from app.questlog_web.helpers import award_legacy
            award_legacy(
                creator_id,
                'lfg_completed',
                source='web',
                ref_id=f'lfg_done_{group_id}',
            )
        except Exception as error:
            logger.warning('Could not award LFG completion Legacy for %s: %s', group_id, error)

    return JsonResponse({
        'success': True,
        'status': target,
        'completion_reward_eligible': award_completion,
    })


@ratelimit(key='user_or_ip', rate='10/h', method='POST', block=True)
@web_verified_required
@require_http_methods(["POST"])
def api_lfg_repost_feed(request, group_id):
    """Restart an expired active group's seven-day feed promotion window."""
    try:
        with get_db_session() as db:
            group = repost_group_to_feed(db, request.web_user, group_id)
            expires_at = lfg_feed_expires_at(group)
            db.commit()
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)
    return JsonResponse({
        'success': True,
        'feed_expires_at': expires_at,
    })


@ratelimit(key='user_or_ip', rate='5/h', method='POST', block=True)
@add_web_user_context
@require_http_methods(["GET", "POST"])
def api_communities(request):
    """API: List communities (GET) or register a new one (POST)."""

    if request.method == 'POST':
        if not request.web_user:
            return JsonResponse({'error': 'Login required'}, status=401)

        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        existing_community_id = safe_int(
            data.get('existing_community_id'), None, min_val=1
        )
        existing_community = None
        if existing_community_id:
            with get_db_session() as db:
                row = db.query(WebCommunity).filter(
                    WebCommunity.id == existing_community_id,
                    WebCommunity.owner_id == request.web_user.id,
                    WebCommunity.is_active == True,
                ).first()
                from app.communities_social.gamer_hubs import hub_for
                if row and not hub_for(db, row):
                    existing_community = {
                        column.name: getattr(row, column.name)
                        for column in WebCommunity.__table__.columns
                    }
            if not existing_community:
                return JsonResponse({
                    'error': 'That community is not available to manage.'
                }, status=404)

        creation_access = community_creation_access(request.web_user)
        if not existing_community and not creation_access['allowed']:
            if not creation_access['verified']:
                return JsonResponse({
                    'error': 'Please verify your email before creating a community.',
                    'code': 'verify_email',
                }, status=403)
            return JsonResponse({
                'error': (
                    f"Community creation unlocks at {creation_access['required']} Legacy. "
                    f"You need {creation_access['needed']} more."
                ),
                'code': 'legacy_required',
                'legacy_score': creation_access['score'],
                'legacy_required': creation_access['required'],
                'legacy_needed': creation_access['needed'],
            }, status=403)

        if not existing_community:
            slots = community_slot_limit(request.web_user)
            with get_db_session() as db:
                owned_rows = db.query(WebCommunity).filter(
                    WebCommunity.owner_id == request.web_user.id,
                    WebCommunity.is_active == True,
                    WebCommunity.network_status.in_(['pending', 'approved']),
                ).all()
                owned_count = logical_community_count(owned_rows)
            if owned_count >= slots:
                next_slot = next_community_slot_reward(
                    creation_access['score'], slots
                )
                error = f'Your current Legacy unlocks {slots} community slot'
                if slots != 1:
                    error += 's'
                error += ', and all of them are in use.'
                if next_slot:
                    error += (
                        f" The next slot unlocks at {next_slot['threshold']} Legacy."
                    )
                return JsonResponse({
                    'error': error,
                    'code': 'community_slots_full',
                    'community_count': owned_count,
                    'community_limit': slots,
                    'next_legacy_required': (
                        next_slot['threshold'] if next_slot else None
                    ),
                    'legacy_needed': next_slot['needed'] if next_slot else 0,
                }, status=403)

        name = (
            existing_community['name']
            if existing_community
            else (data.get('name') or '').strip()
        )
        if not name or len(name) > 200:
            return JsonResponse({'error': 'Community name is required (max 200 chars)'}, status=400)

        # platforms is a list of {platform, platform_id} dicts - one per bot being linked
        raw_platforms = data.get('platforms') or []
        if not isinstance(raw_platforms, list):
            raw_platforms = []

        # Validate and resolve each platform entry
        discord_id = str(getattr(request.web_user, 'discord_id', '') or '')
        fluxer_id_str = str(getattr(request.web_user, 'fluxer_id', '') or '')

        resolved_platforms = []  # list of (PlatformType, platform_id_str, invite_url, member_count)
        for entry in raw_platforms[:4]:  # discord + fluxer + stoat + root
            ptype_str = (entry.get('platform') or '').lower()
            pid = (entry.get('platform_id') or '').strip()[:500]
            if not ptype_str or not pid:
                continue
            try:
                ptype = PlatformType(ptype_str)
            except ValueError:
                continue

            p_invite_url = (entry.get('invite_url') or '')[:500] or None
            p_member_count = safe_int(entry.get('member_count') or 0, default=0, min_val=0)

            # Invite-link-only platforms: Stoat and Root have no bot, no ownership check
            if ptype in (PlatformType.STOAT, PlatformType.ROOT):
                # For these platforms the invite URL IS the platform_id
                resolved_platforms.append((ptype, pid, p_invite_url, p_member_count))
                continue

            # Verify ownership per platform
            if ptype == PlatformType.FLUXER:
                # If pid looks like a URL it's a manual invite link - skip ownership check
                if pid.startswith('http://') or pid.startswith('https://'):
                    resolved_platforms.append((ptype, pid, p_invite_url, p_member_count))
                    continue
                # Must have a linked Fluxer account to link a Fluxer server
                if not fluxer_id_str:
                    return JsonResponse({'error': 'Connect your Fluxer account to link a Fluxer server'}, status=403)
                with get_db_session() as db:
                    linked = [i for i in [discord_id, fluxer_id_str] if i]
                    owner_query = text(
                        "SELECT guild_id FROM web_fluxer_guild_settings "
                        "WHERE guild_id=:gid AND owner_id IN :owner_ids LIMIT 1"
                    ).bindparams(bindparam('owner_ids', expanding=True))
                    row = db.execute(
                        owner_query,
                        {'gid': pid, 'owner_ids': linked},
                    ).fetchone()
                # If not in our DB yet (bot not joined), trust the linked Fluxer account -
                # the user can only know their own guild ID, and ownership is verified when bot joins.
                # This allows listing without requiring bot installation first.
                if not row:
                    # Verify the guild exists at all in any of our Fluxer tables
                    with get_db_session() as db:
                        known = db.execute(
                            text("SELECT 1 FROM web_fluxer_guild_settings WHERE guild_id=:gid LIMIT 1"),
                            {'gid': pid},
                        ).fetchone()
                    if known:
                        # Guild is in our DB but user isn't the owner
                        return JsonResponse({'error': 'You are not the owner of that Fluxer server'}, status=403)
                    # Guild not in our DB yet - trust linked Fluxer account, allow listing

                # Fetch live member count using the user's own Fluxer OAuth token (auto-refreshes)
                try:
                    import requests as _req
                    from app.questlog_web.management.commands.update_steam_now_playing import _get_fluxer_access_token
                    with get_db_session() as _tdb:
                        _tuser = _tdb.query(WebUser).filter_by(id=request.web_user.id).first()
                        _tok = _get_fluxer_access_token(_tuser, _tdb) if _tuser else None
                    if _tok:
                        _gr = _req.get(
                            f'https://api.fluxer.app/v1/guilds/{pid}',
                            headers={'Authorization': f'Bearer {_tok}'},
                            timeout=5,
                        )
                        if _gr.ok:
                            _gdata = _gr.json()
                            _live = _gdata.get('member_count') or _gdata.get('approximate_member_count')
                            if _live:
                                p_member_count = int(_live)
                except Exception as _e:
                    logger.debug(f'community_register: Fluxer member count fetch failed: {_e}')

            elif ptype == PlatformType.DISCORD:
                manual_invite = not re.fullmatch(r'\d{15,22}', pid)
                if manual_invite:
                    # Invite-only listings are permitted without Warden, but
                    # Discord's API must resolve the URL to a canonical guild.
                    try:
                        invite = _resolve_discord_invite(pid)
                    except ValueError as exc:
                        return JsonResponse({'error': public_validation_message(exc, 'Invalid request details.')}, status=400)
                    except Exception as exc:
                        logger.warning(
                            'community_register: Discord invite resolution failed: %s',
                            safe_exception_summary(exc),
                        )
                        return JsonResponse({
                            'error': 'Discord could not verify that invite. Please try again.'
                        }, status=502)
                    pid = invite['guild_id']
                    p_invite_url = invite['invite_url']
                    p_member_count = invite['member_count']
                else:
                    discord_guild_id = int(pid)
                    if not discord_id:
                        return JsonResponse({'error': 'Connect your Discord account to link a Discord server'}, status=403)
                    with get_db_session() as db:
                        row = db.execute(
                            text("SELECT guild_id FROM guilds WHERE guild_id=:gid AND owner_id=:oid AND bot_present=1 LIMIT 1"),
                            {'gid': discord_guild_id, 'oid': int(discord_id)},
                        ).fetchone()
                    if not row:
                        return JsonResponse({'error': 'You are not the owner of that Discord server'}, status=403)

                    # A bot-linked Discord entry may include a join link, but
                    # never persist a cross-platform or malformed URL.
                    invite_code = _discord_invite_code(p_invite_url) if p_invite_url else None
                    if p_invite_url and not invite_code:
                        return JsonResponse({'error': 'Enter a valid Discord invite URL.'}, status=400)
                    if invite_code:
                        p_invite_url = f'https://discord.gg/{invite_code}'

                    # Use live member count from guilds table (WardenBot keeps this current)
                    try:
                        with get_db_session() as db:
                            _gc = db.execute(
                                text("SELECT member_count FROM guilds WHERE guild_id=:gid LIMIT 1"),
                                {'gid': discord_guild_id},
                            ).fetchone()
                            if _gc and _gc[0]:
                                p_member_count = int(_gc[0])
                    except Exception:
                        pass

            resolved_platforms.append((ptype, pid, p_invite_url, p_member_count))

        # If no valid platforms selected, fall through as platform-less community
        # (allowed - community just won't be linked to a bot)

        now = int(time.time())
        raw_tags = data.get('tags') or []
        tags_json = json.dumps([t for t in raw_tags if isinstance(t, str)][:8])

        raw_guild_games = data.get('guild_game') or []
        if isinstance(raw_guild_games, str):
            raw_guild_games = [raw_guild_games] if raw_guild_games else []
        guild_games_clean = [g.strip().lower() for g in raw_guild_games if isinstance(g, str) and g.strip().lower() in VALID_GUILD_GAMES]
        raw_games = data.get('games') or []
        games_json = json.dumps([g.strip() for g in raw_games if isinstance(g, str) and g.strip()][:20])
        if existing_community:
            if not resolved_platforms:
                return JsonResponse({
                    'error': 'Select a platform to link to this community.'
                }, status=400)
            # A linked platform is another doorway into the same community,
            # not a new blank application. Preserve the authoritative profile.
            shared_fields = dict(
                name=existing_community['name'],
                short_description=existing_community['short_description'],
                description=existing_community['description'],
                banner_url=existing_community['banner_url'],
                website_url=existing_community['website_url'],
                twitch_url=existing_community['twitch_url'],
                youtube_url=existing_community['youtube_url'],
                twitter_url=existing_community['twitter_url'],
                bluesky_url=existing_community['bluesky_url'],
                tiktok_url=existing_community['tiktok_url'],
                instagram_url=existing_community['instagram_url'],
                tags=existing_community['tags'],
                games=existing_community['games'],
                allow_discovery=existing_community['allow_discovery'],
                allow_joins=existing_community['allow_joins'],
                site_xp_to_guild=existing_community['site_xp_to_guild'],
                guild_game=existing_community['guild_game'],
                guild_game_name=existing_community['guild_game_name'],
                owner_id=request.web_user.id,
                network_member=existing_community['network_member'],
                network_status=existing_community['network_status'],
                network_approved_at=existing_community['network_approved_at'],
                is_active=True,
                is_banned=False,
                is_primary=False,
                created_at=now,
                updated_at=now,
            )
        else:
            shared_fields = dict(
                name=name,
                short_description=(data.get('short_description') or '')[:500] or None,
                description=(data.get('description') or '') or None,
                website_url=_validate_voice_link(data.get('website_url')),
                twitch_url=_validate_social_url(data.get('twitch_url')),
                youtube_url=_validate_social_url(data.get('youtube_url')),
                twitter_url=_validate_social_url(data.get('twitter_url')),
                bluesky_url=_validate_social_url(data.get('bluesky_url')),
                tiktok_url=_validate_social_url(data.get('tiktok_url')),
                instagram_url=_validate_social_url(data.get('instagram_url')),
                tags=tags_json,
                games=games_json,
                allow_discovery=bool(data.get('allow_discovery', False)),
                allow_joins=bool(data.get('allow_joins', False)),
                site_xp_to_guild=bool(data.get('site_xp_to_guild', False)),
                guild_game=json.dumps(guild_games_clean) if guild_games_clean else None,
                guild_game_name=(data.get('guild_game_name') or '')[:200].strip() or None,
                owner_id=request.web_user.id,
                network_status='pending',
                is_active=True,
                is_banned=False,
                created_at=now,
                updated_at=now,
            )

        first_id = None
        with get_db_session() as db:
            if resolved_platforms:
                # Pre-flight duplicate checks
                for ptype, pid, p_invite_url, p_member_count in resolved_platforms:
                    dup = db.query(WebCommunity).filter_by(platform=ptype, platform_id=pid).first()
                    if dup:
                        return JsonResponse(
                            {'error': f'That {ptype.value} server is already registered in the directory'},
                            status=400,
                        )

                # Create all rows; if more than one platform, share a community_group_id
                created_ids = []
                for ptype, pid, p_invite_url, p_member_count in resolved_platforms:
                    # Auto-populate icon_url from cached guild icon hash
                    p_icon_url = None
                    if ptype == PlatformType.FLUXER:
                        icon_row = db.execute(
                            text("SELECT guild_icon_hash FROM web_fluxer_guild_settings WHERE guild_id=:gid LIMIT 1"),
                            {'gid': pid},
                        ).fetchone()
                        if icon_row and icon_row[0]:
                            p_icon_url = f'https://cdn.discordapp.com/icons/{pid}/{icon_row[0]}.png?size=256'
                    elif ptype == PlatformType.DISCORD:
                        try:
                            discord_gid = int(pid)
                        except (ValueError, TypeError):
                            discord_gid = None
                        if discord_gid:
                            icon_row = db.execute(
                                text("SELECT guild_icon_hash FROM guilds WHERE guild_id=:gid LIMIT 1"),
                                {'gid': discord_gid},
                            ).fetchone()
                            if icon_row and icon_row[0]:
                                p_icon_url = f'https://cdn.discordapp.com/icons/{pid}/{icon_row[0]}.png?size=256'
                    community = WebCommunity(
                        platform=ptype, platform_id=pid,
                        invite_url=p_invite_url, member_count=p_member_count,
                        icon_url=p_icon_url,
                        **shared_fields
                    )
                    db.add(community)
                    db.flush()
                    created_ids.append(community.id)

                # Link rows as one logical community. Adding a platform never
                # consumes another Legacy-earned community slot.
                if existing_community:
                    group_id = (
                        existing_community['community_group_id']
                        or existing_community['id']
                    )
                    sibling_filter = (
                        (WebCommunity.id == existing_community['id'])
                        | (WebCommunity.community_group_id == group_id)
                    )
                    db.query(WebCommunity).filter(
                        WebCommunity.owner_id == request.web_user.id,
                        sibling_filter,
                    ).update(
                        {'community_group_id': group_id},
                        synchronize_session=False,
                    )
                    db.query(WebCommunity).filter(
                        WebCommunity.id.in_(created_ids)
                    ).update(
                        {'community_group_id': group_id},
                        synchronize_session=False,
                    )
                elif len(created_ids) > 1:
                    group_id = created_ids[0]
                    db.query(WebCommunity).filter(
                        WebCommunity.id.in_(created_ids)
                    ).update(
                        {'community_group_id': group_id},
                        synchronize_session=False,
                    )

                first_id = created_ids[0]
            else:
                # No bot linked - single row with no platform_id
                community = WebCommunity(
                    platform=PlatformType.OTHER, platform_id=None,
                    invite_url=None, member_count=0,
                    **shared_fields
                )
                db.add(community)
                db.flush()
                first_id = community.id
            created_community = db.query(WebCommunity).filter_by(id=first_id).first()
            if created_community:
                from app.questlog_web.legacy_history import record_legacy_history
                evidence_id = created_community.community_group_id or created_community.id
                record_legacy_history(
                    db,
                    user_id=created_community.owner_id,
                    record_type='community',
                    source_type='community',
                    source_id=str(evidence_id),
                    title=f'Created {created_community.name}',
                    summary=(created_community.short_description or created_community.description),
                    image_url=created_community.icon_url,
                    record_url=f'/communities/{evidence_id}/',
                    occurred_at=created_community.created_at,
                    is_public=bool(created_community.allow_discovery),
                )
            db.commit()

        return JsonResponse({'success': True, 'id': first_id})

    # GET: list logical communities (one result across all platform records)
    with get_db_session() as db:
        from sqlalchemy import text as sa_text
        communities = db.query(WebCommunity).filter(
            WebCommunity.network_status == 'approved',
            WebCommunity.allow_discovery == True,
            WebCommunity.is_active == True,
            WebCommunity.is_banned == False,
        ).order_by(
            WebCommunity.is_primary.desc(),
            WebCommunity.member_count.desc(),
        ).all()
        from app.communities_social.gamer_hubs import GamerHub, hub_table_available
        if hub_table_available(db):
            hub_ids = {row[0] for row in db.query(GamerHub.community_id)}
            communities = [row for row in communities if row.id not in hub_ids]
        communities = dedupe_community_rows(communities)[:50]

        # Resolve live member counts from bot tables
        fluxer_counts = {str(r[0]): int(r[1]) for r in db.execute(sa_text(
            "SELECT guild_id, member_count FROM web_fluxer_guild_settings WHERE member_count > 0"
        )).fetchall()}
        discord_counts = {str(r[0]): int(r[1]) for r in db.execute(sa_text(
            "SELECT guild_id, member_count FROM guilds WHERE member_count > 0"
        )).fetchall()}

        # Build group_id -> sibling rows map for multi-platform badges
        group_ids = list(set(c.community_group_id for c in communities if c.community_group_id))
        siblings_map = {}  # group_id -> list of {platform, platform_id, invite_url}
        if group_ids:
            sibling_query = sa_text("""
                SELECT community_group_id, platform, platform_id, invite_url, allow_joins
                FROM web_communities
                WHERE community_group_id IN :group_ids AND is_active=1
            """).bindparams(bindparam('group_ids', expanding=True))
            sib_rows = db.execute(
                sibling_query,
                {'group_ids': group_ids},
            ).fetchall()
            for row in sib_rows:
                gid = row[0]
                if gid not in siblings_map:
                    siblings_map[gid] = []
                siblings_map[gid].append({
                    'platform': row[1] if isinstance(row[1], str) else row[1].value,
                    'platform_id': str(row[2] or ''),
                    'invite_url': row[3] if row[4] else None,
                })

        data = []
        for c in communities:
            platform = c.platform.value if hasattr(c.platform, 'value') else str(c.platform)
            pid = str(c.platform_id or '')
            # Use only the primary row's live member count - no summing across platforms (that's double-dipping)
            if platform == 'fluxer' and pid in fluxer_counts:
                live_count = fluxer_counts[pid]
            elif platform == 'discord' and pid in discord_counts:
                live_count = discord_counts[pid]
            else:
                live_count = c.member_count
            group_id = c.community_group_id
            sibs = siblings_map.get(group_id, []) if group_id else []
            # Keep stored count in sync so ordering stays accurate
            if live_count != c.member_count:
                c.member_count = live_count
            guild_games = _community_guild_games(c)
            data.append({
                'id': c.id,
                'slug': _community_slug(c.name),
                'name': c.name,
                'short_description': c.short_description,
                'description': c.description,
                'platform': platform,
                'platforms': sibs if sibs else [{'platform': platform, 'platform_id': pid, 'invite_url': c.invite_url if c.allow_joins else None}],
                'icon_url': c.icon_url,
                'banner_url': c.banner_url,
                'member_count': live_count,
                'activity_level': c.activity_level or 'unknown',
                'allow_joins': c.allow_joins,
                'invite_url': c.invite_url if c.allow_joins else None,
                'tags': json.loads(c.tags or '[]'),
                'owner_id': c.owner_id,
                'guild_game': guild_games,
                'guild_game_name': c.guild_game_name or None,
                'fc_page': _community_fc_page(c, guild_games),
                'games': json.loads(c.games or '[]'),
            })
        db.commit()

    return JsonResponse({'communities': data})


def _enrich_community_games(db, game_names):
    """Return list of {name, cover_url, steam_app_id, multiplayer} dicts for community games."""
    if not game_names:
        return []
    from sqlalchemy import text as _t
    result = []
    for name in game_names:
        row = db.execute(_t(
            "SELECT cover_url, steam_app_id FROM web_user_games "
            "WHERE name=:n LIMIT 1"
        ), {'n': name}).fetchone()
        cover = row[0] if row else None
        app_id = row[1] if row else None

        # Fall back to IGDB if no cover stored
        if not cover:
            cover = _igdb_cover_for_game(name)

        is_mp = name in _MULTIPLAYER_OVERRIDES
        if not is_mp:
            tag_rows = db.execute(_t(
                "SELECT DISTINCT t.tag_name FROM web_steam_app_tags t "
                "JOIN web_user_games g ON g.steam_app_id = t.app_id "
                "WHERE g.name = :name LIMIT 30"
            ), {'name': name}).fetchall()
            tags = {r[0].lower() for r in tag_rows}
            is_mp = bool(tags & _MULTIPLAYER_TAGS) or not tag_rows
        result.append({'name': name, 'cover_url': cover, 'steam_app_id': app_id, 'multiplayer': is_mp})
    return result


def _igdb_cover_for_game(name):
    """Look up a cover URL from IGDB by game name. Returns URL string or None."""
    try:
        import asyncio as _asyncio
        from app.utils.igdb import search_games as _igdb_search
        loop = _asyncio.new_event_loop()
        try:
            games = loop.run_until_complete(_igdb_search(name, limit=1))
        finally:
            loop.close()
        if games and games[0].cover_url:
            return games[0].cover_url
    except Exception:
        pass
    return None


_MULTIPLAYER_TAGS = {
    'multi-player', 'multiplayer', 'co-op', 'online co-op', 'co-op campaign',
    'local co-op', 'lan co-op', 'local multiplayer', 'massively multiplayer',
    'cross-platform multiplayer', 'online pvp', 'pvp', 'asynchronous multiplayer',
    'shared/split screen co-op',
}
# Games confirmed multiplayer but whose SteamSpy tags haven't caught up yet
_MULTIPLAYER_OVERRIDES = {
    'No Rest for the Wicked',
}



@add_web_user_context
@require_http_methods(["GET", "PUT", "DELETE"])
def api_community_detail(request, community_id):
    """Get, update, or remove a QuestLog community listing."""
    with get_db_session() as db:
        query = db.query(WebCommunity).filter_by(id=community_id)
        if request.method == 'PUT':
            query = query.with_for_update()
        community = query.first()
        if not community or not community.is_active:
            return JsonResponse({'error': 'Not found'}, status=404)

        if request.method == 'DELETE':
            if not request.web_user or community.owner_id != request.web_user.id:
                return JsonResponse({'error': 'Not your community'}, status=403)

            # A WebCommunity row is the QuestLog listing, not the underlying
            # Discord/Fluxer connection. Soft-remove every platform row
            # in this logical community so OAuth links, installed bots, guild
            # settings, and platform membership data remain untouched.
            community_rows = _community_group_rows(db, community)
            community_ids = [row.id for row in community_rows]
            community_evidence_id = getattr(community, 'community_group_id', None) or community.id
            now = int(time.time())
            for row in community_rows:
                row.is_active = False
                row.is_primary = False
                row.allow_discovery = False
                row.allow_joins = False
                row.network_member = False
                row.network_status = 'none'
                row.network_approved_at = None
                row.network_left_at = None
                row.site_xp_to_guild = False
                row.updated_at = now

            # Do not leave a member profile pointing at an inactive listing.
            db.query(WebUser).filter(
                WebUser.primary_community_id.in_(community_ids),
            ).update(
                {'primary_community_id': None},
                synchronize_session=False,
            )
            from app.questlog_web.legacy_history import archive_legacy_history_source
            archive_legacy_history_source(
                db,
                user_id=community.owner_id,
                source_type='community',
                source_id=str(community_evidence_id),
            )
            db.commit()
            return JsonResponse({
                'success': True,
                'removed_ids': community_ids,
                'platform_connections_preserved': True,
            })

        if request.method == 'PUT':
            if not request.web_user or community.owner_id != request.web_user.id:
                return JsonResponse({'error': 'Not your community'}, status=403)

            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)

            if not isinstance(data, dict):
                return JsonResponse({'error': 'Invalid JSON object'}, status=400)

            from app.communities_social.gamer_hubs import HUB_LISTING_BLOCKED, hub_for
            hub = hub_for(db, community)
            if hub and data.get('action'):
                return JsonResponse({'error': 'Manage platform connections from a Community.'}, status=400)
            if hub and 'invite_url' in data:
                from app.communities_social.views_gamer_hubs import _invite
                value = data['invite_url']
                if value is not None and not isinstance(value, str):
                    return JsonResponse({'error': 'Invalid chat invite link.'}, status=400)
                try:
                    data['invite_url'] = _invite((value or '').strip())
                except ValueError as exc:
                    return JsonResponse({'error': public_validation_message(exc, 'Invalid request details.')}, status=400)
            if hub and 'hub_kind' in data:
                from app.communities_social.gamer_hubs import KINDS
                kind = data['hub_kind']
                if not isinstance(kind, str) or kind not in KINDS:
                    return JsonResponse({'error': 'Unknown hub type.'}, status=400)
            if hub and data.get('allow_discovery') and (
                community.is_banned or community.network_status in HUB_LISTING_BLOCKED
            ):
                return JsonResponse({'error': 'A moderator has hidden this Player Hub.'}, status=403)

            # Dispatch action-based requests before name validation (these don't need name)
            if data.get('action') == 'add_platform':
                return _community_add_platform(request, db, community, data)

            # Toggle XP on a specific platform row (owner can disable; enabling requires bot present)
            if data.get('action') == 'toggle_xp':
                target_id = safe_int(data.get('community_id'), None)
                enable = bool(data.get('enable'))
                if not target_id:
                    return JsonResponse({'error': 'community_id required'}, status=400)
                target = db.query(WebCommunity).filter_by(id=target_id).first()
                if not target or target.owner_id != request.web_user.id:
                    return JsonResponse({'error': 'Not your community'}, status=403)
                if enable:
                    # Check bot is present
                    pval = target.platform.value if hasattr(target.platform, 'value') else str(target.platform)
                    pid = str(target.platform_id or '')
                    bot_ok = False
                    if pval == 'fluxer' and pid:
                        bot_ok = bool(db.execute(text("SELECT 1 FROM web_fluxer_guild_settings WHERE guild_id=:g LIMIT 1"), {'g': pid}).fetchone())
                    elif pval == 'discord' and pid:
                        try:
                            bot_ok = bool(db.execute(text("SELECT 1 FROM guilds WHERE guild_id=:g AND bot_present=1 LIMIT 1"), {'g': int(pid)}).fetchone())
                        except (ValueError, TypeError):
                            pass
                    if not bot_ok:
                        return JsonResponse({'error': 'Bot not installed in that server - install the bot first'}, status=400)
                    # Only allow if admin previously approved (site_xp_to_guild was True at some point)
                    # We allow owner to re-enable if they've been approved before
                    if not target.site_xp_to_guild and target.network_status != 'approved':
                        return JsonResponse({'error': 'Unified XP requires admin approval first'}, status=403)
                target.site_xp_to_guild = enable
                target.updated_at = int(time.time())
                db.commit()
                return JsonResponse({'success': True})

            # Set a platform row as primary (controls which badge shows on directory card)
            if data.get('action') == 'set_primary':
                target_id = safe_int(data.get('community_id'), None)
                if not target_id:
                    return JsonResponse({'error': 'community_id required'}, status=400)
                target = db.query(WebCommunity).filter_by(id=target_id).first()
                if not target or target.owner_id != request.web_user.id:
                    return JsonResponse({'error': 'Not your community'}, status=403)
                group_id = target.community_group_id or target.id
                # Copy platform-agnostic fields from old primary to new primary so nothing is lost
                old_primary = db.query(WebCommunity).filter(
                    WebCommunity.community_group_id == group_id,
                    WebCommunity.is_primary == True,
                    WebCommunity.id != target_id,
                ).first()
                if old_primary:
                    for field in ('name', 'short_description', 'description', 'website_url',
                                  'twitch_url', 'youtube_url', 'twitter_url', 'tags', 'games',
                                  'icon_url', 'banner_url', 'allow_discovery', 'allow_joins',
                                  'guild_game', 'guild_game_name'):
                        # invite_url is intentionally excluded - each platform keeps its own
                        if getattr(old_primary, field, None) is not None:
                            setattr(target, field, getattr(old_primary, field))
                # Clear primary on all siblings, set on target
                db.query(WebCommunity).filter(
                    WebCommunity.community_group_id == group_id
                ).update({'is_primary': False}, synchronize_session=False)
                target.is_primary = True
                # Update member count to the new primary's live count
                pval = target.platform.value if hasattr(target.platform, 'value') else str(target.platform)
                pid = str(target.platform_id or '')
                if pval == 'fluxer' and pid:
                    live = db.execute(text("SELECT member_count FROM web_fluxer_guild_settings WHERE guild_id=:g LIMIT 1"), {'g': pid}).fetchone()
                    if live and live[0]:
                        target.member_count = live[0]
                elif pval == 'discord' and pid:
                    try:
                        live = db.execute(text("SELECT member_count FROM guilds WHERE guild_id=:g LIMIT 1"), {'g': int(pid)}).fetchone()
                        if live and live[0]:
                            target.member_count = live[0]
                    except (ValueError, TypeError):
                        pass
                target.updated_at = int(time.time())
                db.commit()
                return JsonResponse({'success': True, 'new_primary_id': target.id})

            # Remove a platform row from this community group
            if data.get('action') == 'remove_platform':
                target_id = safe_int(data.get('community_id'), None)
                if not target_id:
                    return JsonResponse({'error': 'community_id required'}, status=400)
                target = db.query(WebCommunity).filter_by(id=target_id).first()
                if not target or target.owner_id != request.web_user.id:
                    return JsonResponse({'error': 'Not your community'}, status=403)
                group_id = target.community_group_id
                sibling_count = db.query(WebCommunity).filter(
                    WebCommunity.community_group_id == group_id,
                    WebCommunity.is_active == True,
                ).count() if group_id else 1
                if sibling_count <= 1:
                    return JsonResponse({'error': 'Cannot remove the last platform - delete the community instead'}, status=400)
                # If removing the primary, promote another sibling
                if target.is_primary and group_id:
                    new_primary = db.query(WebCommunity).filter(
                        WebCommunity.community_group_id == group_id,
                        WebCommunity.id != target_id,
                        WebCommunity.is_active == True,
                    ).first()
                    if new_primary:
                        new_primary.is_primary = True
                target.is_active = False
                target.updated_at = int(time.time())
                db.commit()
                return JsonResponse({'success': True})

            name = (data.get('name') or '').strip()
            if not name or len(name) > 200:
                return JsonResponse({'error': 'Name is required (max 200 chars)'}, status=400)

            games = None
            if 'games' in data:
                if hub:
                    from app.communities_social.gamer_hubs import hub_games_for_save

                    try:
                        games = hub_games_for_save(community, data['games'])
                    except ValueError as exc:
                        return JsonResponse({'error': public_validation_message(exc, 'Invalid request details.')}, status=400)
                else:
                    games = [game.strip() for game in (data['games'] or [])
                             if isinstance(game, str) and game.strip()][:20]

            if hub and 'hub_kind' in data:
                hub.kind = data['hub_kind']
            community.name = name
            community.short_description = (data.get('short_description') or '')[:500] or None
            community.description = data.get('description') or None
            for field, validate in (
                ('invite_url', _validate_invite_url), ('website_url', _validate_voice_link),
                ('twitch_url', _validate_social_url), ('youtube_url', _validate_social_url),
                ('twitter_url', _validate_social_url),
            ):
                if field in data:
                    setattr(community, field, data[field] if hub and field == 'invite_url' else validate(data[field]))
            if 'tags' in data:
                community.tags = json.dumps([tag for tag in (data['tags'] or []) if isinstance(tag, str)][:8])
            if games is not None:
                community.games = json.dumps(games)
            community.member_count = safe_int(data.get('member_count') or community.member_count, default=community.member_count, min_val=0)
            community.allow_discovery = bool(data.get('allow_discovery', community.allow_discovery))
            if hub and community.allow_discovery and community.network_status == 'pending':
                community.network_status = 'none'
            community.allow_joins = bool(data.get('allow_joins', community.allow_joins))
            # In-game guild fields
            if 'guild_game' in data:
                raw_guild_games = data['guild_game'] or []
                if isinstance(raw_guild_games, str):
                    raw_guild_games = [raw_guild_games]
                guild_games_clean = [g.strip().lower() for g in raw_guild_games
                    if isinstance(g, str) and g.strip().lower() in VALID_GUILD_GAMES]
                community.guild_game = json.dumps(guild_games_clean) if guild_games_clean else None
            if 'guild_game_name' in data:
                community.guild_game_name = (data['guild_game_name'] or '')[:200].strip() or None
            # Owner can disable unified XP but cannot enable it - that requires admin approval
            if 'site_xp_to_guild' in data and not data['site_xp_to_guild']:
                community.site_xp_to_guild = False
            community.updated_at = int(time.time())
            # Sync platform-agnostic fields to all sibling rows so data survives primary swaps
            if community.community_group_id:
                siblings = db.query(WebCommunity).filter(
                    WebCommunity.community_group_id == community.community_group_id,
                    WebCommunity.id != community.id,
                    WebCommunity.is_active == True,
                ).all()
                for sib in siblings:
                    for field in ('name', 'short_description', 'description', 'website_url',
                                  'twitch_url', 'youtube_url', 'twitter_url', 'tags', 'games',
                                  'allow_discovery', 'allow_joins', 'guild_game', 'guild_game_name',
                                  'icon_url', 'banner_url'):
                        # invite_url intentionally excluded - each platform keeps its own
                        setattr(sib, field, getattr(community, field))
                    sib.updated_at = community.updated_at
            from app.questlog_web.legacy_history import record_legacy_history
            community_evidence_id = getattr(community, 'community_group_id', None) or community.id
            record_legacy_history(
                db,
                user_id=community.owner_id,
                record_type='community',
                source_type='community',
                source_id=str(community_evidence_id),
                title=f'Created {community.name}',
                summary=community.short_description or community.description,
                image_url=community.icon_url,
                record_url=f'/communities/{community.id}/',
                occurred_at=community.created_at,
                is_public=bool(community.allow_discovery and community.is_active),
            )
            db.commit()
            return JsonResponse({'success': True})

        # GET
        primary_community = _community_primary_row(db, community)
        is_owner = bool(request.web_user and primary_community.owner_id == request.web_user.id)

        # Auto-sync from platform API when owner loads - pull live member count and icon
        if is_owner:
            try:
                updated = False
                if community.platform == PlatformType.DISCORD and community.platform_id:
                    enc_token = getattr(request.web_user, 'discord_access_token_enc', None)
                    if enc_token:
                        import requests as _req
                        from app.utils.encryption import decrypt_token as _dec
                        token = _dec(enc_token)
                        resp = _req.get(
                            'https://discord.com/api/v10/users/@me/guilds',
                            headers={'Authorization': f'Bearer {token}'},
                            timeout=8,
                        )
                        if resp.status_code == 200:
                            for g in resp.json():
                                if g['id'] == str(community.platform_id):
                                    # member_count not in /guilds list - need /guilds/{id} (requires bot)
                                    # but we can update icon
                                    if g.get('icon') and not community.icon_url:
                                        community.icon_url = f"https://cdn.discordapp.com/icons/{g['id']}/{g['icon']}.png?size=256"
                                        updated = True
                                    break
                elif community.platform == PlatformType.FLUXER and community.platform_id:
                    fluxer_settings = db.query(WebFluxerGuildSettings).filter_by(guild_id=community.platform_id).first()
                    if fluxer_settings:
                        if fluxer_settings.member_count and fluxer_settings.member_count != community.member_count:
                            community.member_count = fluxer_settings.member_count
                            updated = True
                        if fluxer_settings.guild_icon_hash and not community.icon_url:
                            community.icon_url = f"https://cdn.fluxer.app/icons/{community.platform_id}/{fluxer_settings.guild_icon_hash}.png"
                            updated = True
                if updated:
                    community.updated_at = int(time.time())
                    db.commit()
            except Exception:
                pass

        from app.communities_social.gamer_hubs import hub_for, primary_hub_game
        hub = hub_for(db, community)
        # Native hubs use the QuestLog roster. Linked communities use platform counts.
        member_count = community.member_count
        if hub:
            member_count = db.query(WebCommunityMember).filter_by(community_id=community.id).count()
        elif community.platform == PlatformType.FLUXER and community.platform_id:
            fluxer_settings = db.query(WebFluxerGuildSettings).filter_by(guild_id=community.platform_id).first()
            if fluxer_settings and fluxer_settings.member_count:
                member_count = fluxer_settings.member_count

        # Build platforms list - all rows in the same group (or just this row)
        siblings = _community_group_rows(db, community)

        platforms_data = []
        for sib in siblings:
            pval = sib.platform.value if hasattr(sib.platform, 'value') else str(sib.platform)
            pid = str(sib.platform_id or '')
            bot_present = False
            guild_name = None
            if pval == 'fluxer' and pid:
                row = db.execute(
                    text("SELECT guild_name, bot_present FROM web_fluxer_guild_settings WHERE guild_id=:g LIMIT 1"),
                    {'g': pid}
                ).fetchone()
                if row:
                    guild_name = row[0]
                    bot_present = bool(row[1])
            elif pval == 'discord' and pid:
                try:
                    row = db.execute(
                        text("SELECT guild_name, bot_present FROM guilds WHERE guild_id=:g LIMIT 1"),
                        {'g': int(pid)}
                    ).fetchone()
                    if row:
                        guild_name = row[0]
                        bot_present = bool(row[1])
                except (ValueError, TypeError):
                    pass
            platforms_data.append({
                'id': sib.id,
                'platform': pval,
                'platform_id': pid,
                'guild_name': guild_name or sib.name,
                'invite_url': sib.invite_url if (sib.allow_joins or is_owner) else None,
                'member_count': sib.member_count,
                'site_xp_to_guild': bool(sib.site_xp_to_guild),
                'bot_present': bot_present,
                'is_primary': bool(sib.is_primary),
            })

        # Build list of owner's servers not yet linked - for one-click add
        available_platforms = []
        if is_owner and not hub:
            linked_pids = {(p['platform'], p['platform_id']) for p in platforms_data}
            fluxer_id_str = str(getattr(request.web_user, 'fluxer_id', '') or '')
            discord_id_str = str(getattr(request.web_user, 'discord_id', '') or '')
            if fluxer_id_str:
                f_rows = db.execute(text(
                    "SELECT guild_id, guild_name, member_count FROM web_fluxer_guild_settings WHERE owner_id=:oid"
                ), {'oid': fluxer_id_str}).fetchall()
                for r in f_rows:
                    if ('fluxer', str(r[0])) not in linked_pids:
                        available_platforms.append({'platform': 'fluxer', 'platform_id': str(r[0]), 'guild_name': r[1] or str(r[0]), 'member_count': r[2] or 0})
            if discord_id_str:
                try:
                    d_rows = db.execute(text(
                        "SELECT guild_id, guild_name, member_count FROM guilds WHERE owner_id=:oid AND bot_present=1"
                    ), {'oid': int(discord_id_str)}).fetchall()
                    for r in d_rows:
                        if ('discord', str(r[0])) not in linked_pids:
                            available_platforms.append({'platform': 'discord', 'platform_id': str(r[0]), 'guild_name': r[1] or str(r[0]), 'member_count': r[2] or 0})
                except (ValueError, TypeError):
                    pass

        event_webhooks_configured = {
            'discord': any(row.discord_webhook_url for row in siblings),
            'fluxer': any(row.fluxer_webhook_url for row in siblings),
        }
        lfg_webhooks_configured = {'discord': False, 'fluxer': False}
        for platform in ('discord', 'fluxer'):
            guild_ids = {
                str(row.platform_id)
                for row in siblings
                if (row.platform.value if hasattr(row.platform, 'value') else str(row.platform)) == platform
                and row.platform_id
            }
            config = db.query(WebCommunityBotConfig).filter(
                WebCommunityBotConfig.platform == platform,
                WebCommunityBotConfig.guild_id.in_(guild_ids),
                WebCommunityBotConfig.event_type == 'lfg_announce',
            ).first() if guild_ids else None
            lfg_webhooks_configured[platform] = bool(config and config.webhook_url)
        discord_native_events_available = any(
            platform['platform'] == 'discord' and platform['bot_present']
            for platform in platforms_data
        )

        guild_games = _community_guild_games(community)
        return JsonResponse({
            'id': community.id,
            'slug': _community_slug(community.name),
            'name': community.name,
            'short_description': community.short_description,
            'description': community.description,
            'platform': community.platform.value,
            'platforms': platforms_data,
            'available_platforms': available_platforms,
            'icon_url': community.icon_url,
            'banner_url': community.banner_url,
            'invite_url': community.invite_url if (community.allow_joins or is_owner) else None,
            'website_url': community.website_url,
            'twitch_url': community.twitch_url,
            'youtube_url': community.youtube_url,
            'twitter_url': community.twitter_url,
            'tags': json.loads(community.tags or '[]'),
            'member_count': member_count,
            'activity_level': community.activity_level or 'unknown',
            'allow_discovery': community.allow_discovery,
            'allow_joins': community.allow_joins,
            'site_xp_to_guild': bool(community.site_xp_to_guild),
            'guild_game': guild_games,
            'guild_game_name': community.guild_game_name or None,
            'fc_page': _community_fc_page(community, guild_games),
            **({'main_game': primary_hub_game(community)} if hub else {}),
            'games': _enrich_community_games(db, json.loads(community.games or '[]')),
            'is_owner': is_owner,
            # Legacy aliases remain event-announcement destinations.
            # Webhook tokens are write-only. Owners can see whether a
            # destination exists without receiving the reusable credential.
            'discord_webhook_url': '' if is_owner else None,
            'fluxer_webhook_url': '' if is_owner else None,
            'event_discord_webhook_url': '' if is_owner else None,
            'event_fluxer_webhook_url': '' if is_owner else None,
            'lfg_discord_webhook_url': '' if is_owner else None,
            'lfg_fluxer_webhook_url': '' if is_owner else None,
            'event_discord_webhook_configured': event_webhooks_configured['discord'] if is_owner else False,
            'event_fluxer_webhook_configured': event_webhooks_configured['fluxer'] if is_owner else False,
            'lfg_discord_webhook_configured': lfg_webhooks_configured['discord'] if is_owner else False,
            'lfg_fluxer_webhook_configured': lfg_webhooks_configured['fluxer'] if is_owner else False,
            'discord_native_events_available': discord_native_events_available if is_owner else False,
        })


@add_web_user_context
@require_http_methods(['GET', 'POST'])
def api_community_wall(request, community_id):
    """GET wall posts for a community. POST to create a new post (members + owner only)."""
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True, is_banned=False).first()
        if not community:
            return JsonResponse({'error': 'Not found'}, status=404)

        community_ids = _community_group_ids(db, community)
        primary_community = _community_primary_row(db, community)
        user_id = request.web_user.id if request.web_user else None
        is_owner = bool(user_id and primary_community.owner_id == user_id)
        is_member = bool(user_id and db.query(WebCommunityMember).filter(
            WebCommunityMember.community_id.in_(community_ids),
            WebCommunityMember.user_id == user_id,
        ).first())
        is_site_admin = bool(user_id and request.web_user and
                             (getattr(request.web_user, 'is_admin', False) or
                              getattr(request.web_user, 'is_mod', False)))
        from app.communities_social.group_access import officer

        can_moderate = is_owner or officer(db, primary_community, _community_group_rows(db, community), request.web_user)
        can_post = is_owner or is_member or is_site_admin

        if request.method == 'POST':
            if not user_id:
                return JsonResponse({'error': 'Login required'}, status=401)
            if not can_post:
                return JsonResponse({'error': 'Community membership required'}, status=403)
            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)
            rejected = reject_executable_markup(
                request, data.get('content', ''), surface='community wall post',
            )
            if rejected:
                return rejected
            from app.questlog_web.helpers import _is_valid_giphy_url
            content = (data.get('content') or '').strip()[:1000] or None
            gif_url = (data.get('gif_url') or '').strip()[:500]
            image_url = (data.get('image_url') or '').strip()[:500]
            media_urls = data.get('media_urls') or []
            if not isinstance(media_urls, list):
                media_urls = []
            parent_id = safe_int(data.get('parent_id'), None)

            # Validate parent post exists and belongs to this community
            if parent_id:
                parent = db.query(WebCommunityPost).filter_by(
                    id=parent_id, is_deleted=False
                ).filter(
                    WebCommunityPost.community_id.in_(community_ids),
                ).first()
                if not parent:
                    parent_id = None
                    parent = None
            else:
                parent = None

            media_url = None
            media_type = None
            valid_images = []
            if gif_url and _is_valid_giphy_url(gif_url):
                media_url = gif_url
                media_type = 'gif'
                media_urls = []
            else:
                for item in media_urls[:4]:
                    if not isinstance(item, dict):
                        continue
                    candidate = (item.get('image_url') or '').strip()[:500]
                    if candidate.startswith('/media/uploads/'):
                        valid_images.append({
                            'image_url': candidate,
                            'thumbnail_url': (item.get('thumbnail_url') or candidate).strip()[:500],
                            'file_size': safe_int(item.get('file_size'), 0, 0),
                            'width': safe_int(item.get('width'), None, 1),
                            'height': safe_int(item.get('height'), None, 1),
                        })
                if not valid_images and image_url.startswith('/media/uploads/'):
                    valid_images.append({'image_url': image_url, 'thumbnail_url': image_url})
                if valid_images:
                    media_url = valid_images[0]['image_url']
                    media_type = 'image'

            if not content and not media_url:
                return JsonResponse({'error': 'Post must have content or media'}, status=400)

            game_tag_name = (data.get('game_tag_name') or '')[:200] or None
            if not game_tag_name:
                from app.communities_social.gamer_hubs import hub_for
                if hub_for(db, community):
                    game_tag_name = (json.loads(community.games or '[]') or [None])[0]
            game_tag_steam_id = safe_int(data.get('game_tag_steam_id'), None)

            now = int(time.time())
            post = WebCommunityPost(
                community_id=primary_community.id,
                author_id=user_id,
                content=content,
                media_url=media_url,
                media_type=media_type,
                game_tag_name=game_tag_name,
                game_tag_steam_id=game_tag_steam_id,
                parent_id=parent_id,
                is_pinned=False,
                is_deleted=False,
                like_count=0,
                reply_count=0,
                created_at=now,
                updated_at=now,
            )
            db.add(post)
            db.flush()
            if media_type == 'image':
                for index, item in enumerate(valid_images):
                    db.add(WebCommunityPostImage(
                        post_id=post.id,
                        image_url=item['image_url'],
                        thumbnail_url=item.get('thumbnail_url') or item['image_url'],
                        sort_order=index,
                        file_size=item.get('file_size') or 0,
                        width=item.get('width'),
                        height=item.get('height'),
                        created_at=now,
                    ))
            if parent:
                parent.reply_count = (parent.reply_count or 0) + 1
            db.commit()
            author = db.query(WebUser).filter_by(id=user_id).first()
            return JsonResponse({'ok': True, 'post': {
                'id': post.id,
                'parent_id': parent_id,
                'content': post.content or '',
                'media_url': post.media_url or '',
                'media_urls': valid_images if media_type == 'image' else [],
                'media_type': post.media_type or '',
                'game_tag_name': public_game_label(post.game_tag_name),
                'game_tag_steam_id': post.game_tag_steam_id or 0,
                'game_tag_igdb_url': '',
                'is_pinned': False,
                'reply_count': 0,
                'like_count': 0,
                'liked': False,
                'created_at': now,
                'author_id': user_id,
                'author_username': author.username if author else '',
                'author_display_name': (author.display_name or author.username) if author else '',
                'author_avatar': author.avatar_url or '' if author else '',
                'is_mine': True,
                'can_delete': True,
                'can_pin': False,
            }})

        # GET - return paginated top-level posts with replies embedded
        page = safe_int(request.GET.get('page', 1), 1, 1, 100)
        limit = 20
        offset = (page - 1) * limit

        pinned = db.query(WebCommunityPost).filter(
            WebCommunityPost.community_id.in_(community_ids),
            WebCommunityPost.is_deleted == False,
            WebCommunityPost.is_pinned == True,
            WebCommunityPost.parent_id == None,
        ).order_by(WebCommunityPost.created_at.desc()).all()

        regular = db.query(WebCommunityPost).filter(
            WebCommunityPost.community_id.in_(community_ids),
            WebCommunityPost.is_deleted == False,
            WebCommunityPost.is_pinned == False,
            WebCommunityPost.parent_id == None,
        ).order_by(WebCommunityPost.created_at.desc()).offset(offset).limit(limit).all()

        all_top = pinned + regular
        if page == 1 and request.GET.get('focus'):
            from app.communities_social.share_paths import include_focus
            include_focus(db, community, 'posts', request, all_top)
        top_ids = [p.id for p in all_top]

        # Fetch ALL descendants (any depth) for these top-level posts
        # Walk down iteratively until no new children found
        all_descendants = []
        parent_ids = top_ids[:]
        seen_ids = set(top_ids)
        while parent_ids:
            children = db.query(WebCommunityPost).filter(
                WebCommunityPost.parent_id.in_(parent_ids),
                WebCommunityPost.is_deleted == False,
            ).order_by(WebCommunityPost.created_at.asc()).all()
            new_children = [c for c in children if c.id not in seen_ids]
            all_descendants.extend(new_children)
            seen_ids.update(c.id for c in new_children)
            parent_ids = [c.id for c in new_children]

        all_post_ids = top_ids + [post.id for post in all_descendants]
        media_by_post = {}
        if all_post_ids:
            image_rows = db.query(WebCommunityPostImage).filter(
                WebCommunityPostImage.post_id.in_(all_post_ids),
            ).order_by(WebCommunityPostImage.post_id, WebCommunityPostImage.sort_order).all()
            for image in image_rows:
                media_by_post.setdefault(image.post_id, []).append({
                    'image_url': image.image_url,
                    'thumbnail_url': image.thumbnail_url or image.image_url,
                    'width': image.width,
                    'height': image.height,
                })

        liked_ids = set()
        if user_id:
            all_ids = top_ids + [r.id for r in all_descendants]
            likes = db.query(WebCommunityPostLike.post_id).filter(
                WebCommunityPostLike.user_id == user_id,
                WebCommunityPostLike.post_id.in_(all_ids),
            ).all()
            liked_ids = {r[0] for r in likes}

        # Fetch event data for any event-linked posts
        event_ids = [p.event_id for p in all_top if p.event_id]
        event_map = {}
        if event_ids:
            events = db.query(WebCommunityEvent).filter(
                WebCommunityEvent.id.in_(event_ids)
            ).all()
            event_map = {e.id: e for e in events}

        lfg_group_ids = [p.lfg_group_id for p in all_top if p.lfg_group_id]
        lfg_group_map = {}
        if lfg_group_ids:
            groups = db.query(WebLFGGroup).filter(
                WebLFGGroup.id.in_(lfg_group_ids),
            ).all()
            lfg_group_map = build_group_post_payload_map(
                db, groups, viewer=request.web_user,
            )

        # Fetch user RSVPs for those events
        rsvp_map = {}
        if user_id and event_ids:
            rsvp_rows = db.query(WebCommunityEventRSVP).filter(
                WebCommunityEventRSVP.user_id == user_id,
                WebCommunityEventRSVP.event_id.in_(event_ids),
            ).all()
            rsvp_map = {r.event_id: r.status for r in rsvp_rows}

        def serialize(p, is_reply=False):
            a = p.author
            ev = event_map.get(p.event_id) if p.event_id else None
            event_data = None
            if ev:
                from datetime import datetime, timezone
                dt = datetime.fromtimestamp(ev.starts_at, tz=timezone.utc)
                event_data = {
                    'id': ev.id,
                    'title': ev.title,
                    'game_tag_name': ev.game_tag_name or '',
                    'game_cover_url': ev.game_cover_url or '',
                    'starts_at': ev.starts_at,
                    'starts_fmt': dt.strftime('%a, %b %-d at %-I:%M %p UTC'),
                    'duration_mins': ev.duration_mins,
                    'rsvp_going': ev.rsvp_going,
                    'rsvp_maybe': ev.rsvp_maybe,
                    'my_rsvp': rsvp_map.get(ev.id),
                    'is_cancelled': ev.is_cancelled,
                    'recurrence': ev.recurrence or 'none',
                }
            return {
                'id': p.id,
                'parent_id': p.parent_id,
                'event_id': p.event_id,
                'event': event_data,
                'lfg_group_id': p.lfg_group_id,
                'lfg_group': lfg_group_map.get(p.lfg_group_id),
                'content': p.content or '',
                'media_url': p.media_url or '',
                'media_urls': media_by_post.get(p.id) or (
                    [{'image_url': p.media_url, 'thumbnail_url': p.media_url}]
                    if p.media_url and p.media_type == 'image' else []
                ),
                'media_type': p.media_type or '',
                'game_tag_name': p.game_tag_name or '',
                'game_tag_steam_id': p.game_tag_steam_id or 0,
                'game_tag_igdb_url': '',
                'is_pinned': p.is_pinned,
                'reply_count': p.reply_count or 0,
                'like_count': p.like_count,
                'liked': p.id in liked_ids,
                'created_at': p.created_at,
                'author_id': p.author_id,
                'author_username': a.username if a else '',
                'author_display_name': (a.display_name or a.username) if a else '',
                'author_avatar': a.avatar_url or '' if a else '',
                'is_mine': p.author_id == user_id,
                'can_delete': p.author_id == user_id or can_moderate or is_site_admin,
                'can_pin': can_moderate and not is_reply,
                'replies': [],
            }

        # Build recursive tree
        children_by_parent = {}
        for r in all_descendants:
            children_by_parent.setdefault(r.parent_id, []).append(r)

        def serialize_tree(p, depth=0):
            s = serialize(p, is_reply=depth > 0)
            s['replies'] = [serialize_tree(c, depth + 1) for c in children_by_parent.get(p.id, [])]
            return s

        return JsonResponse({
            'posts': [serialize_tree(p) for p in all_top],
            'has_more': len(regular) == limit,
            'can_post': can_post,
            'is_owner': is_owner,
        })


@web_login_required
@add_web_user_context
@require_http_methods(['POST'])
def api_community_post_action(request, community_id, post_id):
    """Pin/unpin, delete, or like a community wall post."""
    user_id = request.web_user.id
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    action = data.get('action')
    if action not in ('delete', 'pin', 'unpin', 'like', 'unlike'):
        return JsonResponse({'error': 'Invalid action'}, status=400)

    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True, is_banned=False).first()
        if not community:
            return JsonResponse({'error': 'Not found'}, status=404)
        community_ids = _community_group_ids(db, community)
        post = db.query(WebCommunityPost).filter(
            WebCommunityPost.id == post_id,
            WebCommunityPost.community_id.in_(community_ids),
            WebCommunityPost.is_deleted == False,
        ).first()
        if not post:
            return JsonResponse({'error': 'Not found'}, status=404)
        from app.communities_social.group_access import officer

        group = _community_primary_row(db, community)
        can_moderate = group.owner_id == user_id or officer(
            db, group, _community_group_rows(db, community), request.web_user,
        )

        if action == 'delete':
            if post.author_id != user_id and not can_moderate:
                return JsonResponse({'error': 'Forbidden'}, status=403)
            post.is_deleted = True
            # Decrement parent reply_count if this is a reply
            if post.parent_id:
                parent = db.query(WebCommunityPost).filter_by(id=post.parent_id).first()
                if parent:
                    parent.reply_count = max(0, (parent.reply_count or 1) - 1)
            db.commit()
            return JsonResponse({'ok': True, 'parent_id': post.parent_id})

        if action in ('pin', 'unpin'):
            if not can_moderate:
                return JsonResponse({'error': 'Forbidden'}, status=403)
            post.is_pinned = (action == 'pin')
            db.commit()
            return JsonResponse({'ok': True, 'is_pinned': post.is_pinned})

        if action == 'like':
            existing = db.query(WebCommunityPostLike).filter_by(post_id=post_id, user_id=user_id).first()
            if not existing:
                db.add(WebCommunityPostLike(post_id=post_id, user_id=user_id, created_at=int(time.time())))
                post.like_count = max(0, post.like_count + 1)
                db.commit()
            return JsonResponse({'ok': True, 'like_count': post.like_count})

        if action == 'unlike':
            existing = db.query(WebCommunityPostLike).filter_by(post_id=post_id, user_id=user_id).first()
            if existing:
                db.delete(existing)
                post.like_count = max(0, post.like_count - 1)
                db.commit()
            return JsonResponse({'ok': True, 'like_count': post.like_count})


@add_web_user_context
@require_http_methods(['GET', 'POST'])
def api_lfg_group_wall(request, group_id):
    """GET discussion posts for an LFG group. POST to create a new post (members + creator only).
    Reuses WebCommunityPost with lfg_group_id set and community_id=None.
    """
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group or group.status == 'cancelled':
            return JsonResponse({'error': 'Not found'}, status=404)

        user_id = request.web_user.id if request.web_user else None
        is_creator = bool(user_id and group.creator_id == user_id)
        is_member = bool(user_id and db.query(WebLFGMember).filter_by(
            group_id=group_id, user_id=user_id, status='joined').first())
        is_site_admin = bool(user_id and request.web_user and
                             (getattr(request.web_user, 'is_admin', False) or
                              getattr(request.web_user, 'is_mod', False)))
        can_post = bool(user_id)  # any logged-in user can post in group discussions
        can_manage = is_creator or is_site_admin

        if request.method == 'POST':
            if not user_id:
                return JsonResponse({'error': 'Login required'}, status=401)
            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)

            rejected = reject_executable_markup(
                request, data.get('content', ''), surface='Play Together discussion',
            )
            if rejected:
                return rejected
            from app.questlog_web.helpers import _is_valid_giphy_url
            content = (data.get('content') or '').strip()[:1000] or None
            gif_url = (data.get('gif_url') or '').strip()[:500]
            image_url = (data.get('image_url') or '').strip()[:500]
            parent_id = safe_int(data.get('parent_id'), None)

            if parent_id:
                parent = db.query(WebCommunityPost).filter_by(
                    id=parent_id, lfg_group_id=group_id, is_deleted=False
                ).first()
                if not parent:
                    parent_id = None
                    parent = None
            else:
                parent = None

            media_url = None
            media_type = None
            if gif_url and _is_valid_giphy_url(gif_url):
                media_url = gif_url
                media_type = 'gif'
            elif image_url and image_url.startswith('/media/uploads/'):
                media_url = image_url
                media_type = 'image'

            if not content and not media_url:
                return JsonResponse({'error': 'Post must have content or media'}, status=400)

            game_tag_name = (data.get('game_tag_name') or '')[:200] or None
            game_tag_steam_id = safe_int(data.get('game_tag_steam_id'), None)

            now = int(time.time())
            post = WebCommunityPost(
                community_id=None,
                lfg_group_id=group_id,
                author_id=user_id,
                content=content,
                media_url=media_url,
                media_type=media_type,
                game_tag_name=game_tag_name,
                game_tag_steam_id=game_tag_steam_id,
                parent_id=parent_id,
                is_pinned=False,
                is_deleted=False,
                like_count=0,
                reply_count=0,
                created_at=now,
                updated_at=now,
            )
            db.add(post)
            if parent:
                parent.reply_count = (parent.reply_count or 0) + 1
            db.commit()
            author = db.query(WebUser).filter_by(id=user_id).first()
            return JsonResponse({'ok': True, 'post': {
                'id': post.id,
                'parent_id': parent_id,
                'content': post.content or '',
                'media_url': post.media_url or '',
                'media_type': post.media_type or '',
                'game_tag_name': public_game_label(post.game_tag_name),
                'game_tag_steam_id': post.game_tag_steam_id or 0,
                'game_tag_igdb_url': '',
                'is_pinned': False,
                'reply_count': 0,
                'like_count': 0,
                'liked': False,
                'created_at': now,
                'author_id': user_id,
                'author_username': author.username if author else '',
                'author_display_name': (author.display_name or author.username) if author else '',
                'author_avatar': author.avatar_url or '' if author else '',
                'is_mine': True,
                'can_delete': True,
                'can_pin': False,
            }})

        # GET - paginated posts
        page = safe_int(request.GET.get('page', 1), 1, 1, 100)
        limit = 20
        offset = (page - 1) * limit

        top_posts = db.query(WebCommunityPost).filter(
            WebCommunityPost.lfg_group_id == group_id,
            WebCommunityPost.is_deleted == False,
            WebCommunityPost.parent_id == None,
        ).order_by(WebCommunityPost.created_at.desc()).offset(offset).limit(limit).all()

        top_ids = [p.id for p in top_posts]

        # Load ALL descendants in one query (flat list, any depth)
        all_descendants = db.query(WebCommunityPost).filter(
            WebCommunityPost.lfg_group_id == group_id,
            WebCommunityPost.is_deleted == False,
            WebCommunityPost.parent_id != None,
        ).order_by(WebCommunityPost.created_at.asc()).all() if top_ids else []

        liked_ids = set()
        if user_id:
            all_ids = top_ids + [r.id for r in all_descendants]
            likes = db.query(WebCommunityPostLike.post_id).filter(
                WebCommunityPostLike.user_id == user_id,
                WebCommunityPostLike.post_id.in_(all_ids),
            ).all()
            liked_ids = {r[0] for r in likes}

        def serialize(p):
            a = p.author
            return {
                'id': p.id,
                'parent_id': p.parent_id,
                'content': p.content or '',
                'media_url': p.media_url or '',
                'media_type': p.media_type or '',
                'game_tag_name': p.game_tag_name or '',
                'game_tag_steam_id': p.game_tag_steam_id or 0,
                'game_tag_igdb_url': '',
                'is_pinned': p.is_pinned,
                'reply_count': p.reply_count or 0,
                'like_count': p.like_count,
                'liked': p.id in liked_ids,
                'created_at': p.created_at,
                'author_id': p.author_id,
                'author_username': a.username if a else '',
                'author_display_name': (a.display_name or a.username) if a else '',
                'author_avatar': a.avatar_url or '' if a else '',
                'is_mine': p.author_id == user_id,
                'can_delete': p.author_id == user_id or can_manage or is_site_admin,
                'can_pin': False,
                'replies': [],
            }

        # Build tree: group all descendants by parent_id
        children_by_parent = {}
        for r in all_descendants:
            children_by_parent.setdefault(r.parent_id, []).append(r)

        def serialize_tree(p):
            s = serialize(p)
            s['replies'] = [serialize_tree(c) for c in children_by_parent.get(p.id, [])]
            return s

        return JsonResponse({
            'posts': [serialize_tree(p) for p in top_posts],
            'has_more': len(top_posts) == limit,
            'can_post': can_post,
            'is_creator': is_creator,
        })


@web_login_required
@add_web_user_context
@require_http_methods(['POST'])
def api_lfg_group_post_action(request, group_id, post_id):
    """Delete or like an LFG group discussion post."""
    user_id = request.web_user.id
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    action = data.get('action')
    if action not in ('delete', 'like', 'unlike'):
        return JsonResponse({'error': 'Invalid action'}, status=400)

    with get_db_session() as db:
        post = db.query(WebCommunityPost).filter_by(
            id=post_id, lfg_group_id=group_id, is_deleted=False
        ).first()
        if not post:
            return JsonResponse({'error': 'Not found'}, status=404)
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        is_creator = group and group.creator_id == user_id

        is_site_admin = bool(request.web_user and (getattr(request.web_user, 'is_admin', False) or getattr(request.web_user, 'is_mod', False)))
        if action == 'delete':
            if post.author_id != user_id and not is_creator and not is_site_admin:
                return JsonResponse({'error': 'Forbidden'}, status=403)
            post.is_deleted = True
            if post.parent_id:
                parent = db.query(WebCommunityPost).filter_by(id=post.parent_id).first()
                if parent:
                    parent.reply_count = max(0, (parent.reply_count or 1) - 1)
            db.commit()
            return JsonResponse({'ok': True, 'parent_id': post.parent_id})

        if action == 'like':
            existing = db.query(WebCommunityPostLike).filter_by(post_id=post_id, user_id=user_id).first()
            if not existing:
                db.add(WebCommunityPostLike(post_id=post_id, user_id=user_id, created_at=int(time.time())))
                post.like_count = max(0, post.like_count + 1)
                db.commit()
            return JsonResponse({'ok': True, 'like_count': post.like_count})

        if action == 'unlike':
            existing = db.query(WebCommunityPostLike).filter_by(post_id=post_id, user_id=user_id).first()
            if existing:
                db.delete(existing)
                post.like_count = max(0, post.like_count - 1)
                db.commit()
            return JsonResponse({'ok': True, 'like_count': post.like_count})


@add_web_user_context
@require_http_methods(['GET'])
def api_mention_search(request):
    """Search users by username prefix for @mention autocomplete. Public read."""
    q = (request.GET.get('q') or '').strip()[:50]
    if len(q) < 1:
        return JsonResponse({'users': []})
    with get_db_session() as db:
        pattern = q + '%'
        rows = db.query(WebUser.username, WebUser.display_name, WebUser.avatar_url).filter(
            or_(WebUser.username.like(pattern), WebUser.display_name.like(pattern)),
            WebUser.is_banned.is_(False),
            WebUser.is_disabled.is_(False),
            WebUser.email_verified.is_(True),
        ).order_by(WebUser.username.asc()).limit(8).all()
    return JsonResponse({'users': [
        {'username': r[0], 'display_name': r[1] or r[0], 'avatar_url': r[2] or ''}
        for r in rows
    ]})


@add_web_user_context
def api_community_members_list(request, community_id):
    """GET QuestLog members of a community.
    Queries across all platform rows in the same community_group_id so members
    who joined via Discord OR Fluxer all appear. Deduplicated by user_id so
    someone who joined on both platforms is only counted once.
    Use the highest group role when platform memberships overlap.
    """
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True).first()
        if not community:
            return JsonResponse({'error': 'Not found'}, status=404)

        siblings = _community_group_rows(db, community)
        sibling_ids = [row.id for row in siblings]

        page = safe_int(request.GET.get('page', 1), 1, 1, 100)
        limit = 48
        offset = (page - 1) * limit

        member_map = {}
        role_rank = {'member': 1, 'moderator': 2, 'admin': 3, 'recruiter': 4, 'officer': 5, 'owner': 6}
        from app.communities_social import group_access as access

        group_id = community.community_group_id or community.id
        has_policy = access.schema_ready(db)
        policy = db.get(access.GroupPolicy, group_id) if has_policy else None
        removed = {user_id for (user_id,) in db.query(access.GroupUserPolicy.user_id).filter_by(
            group_id=group_id, removed=True,
        )} if has_policy else set()
        labels = {role: getattr(policy, f'{role}_label', None) or default
                  for role, default in access.ROLE_LABELS.items()}

        def add_member(user, role='member', joined_at=None):
            if not user or user.id in removed or user.is_banned or user.is_disabled or user.is_hidden:
                return
            current = member_map.get(user.id)
            rank = role_rank.get(role, 1)
            joined = int(joined_at or user.created_at or time.time())
            if not current:
                member_map[user.id] = {'user': user, 'role': role, 'rank': rank, 'joined_at': joined}
                return
            if rank > current['rank']:
                current['role'] = role
                current['rank'] = rank
            current['joined_at'] = min(current['joined_at'], joined)

        explicit = db.query(WebCommunityMember).filter(
            WebCommunityMember.community_id.in_(sibling_ids),
        ).all()
        explicit_user_ids = {membership.user_id for membership in explicit}
        explicit_users = {
            user.id: user for user in db.query(WebUser).filter(WebUser.id.in_(explicit_user_ids)).all()
        } if explicit_user_ids else {}
        for membership in explicit:
            add_member(explicit_users.get(membership.user_id), membership.role or 'member', membership.joined_at)

        owner_ids = {row.owner_id for row in siblings}
        for owner in db.query(WebUser).filter(WebUser.id.in_(owner_ids)).all():
            add_member(owner, 'owner', owner.created_at)

        # Recover linked QuestLog accounts even when the one-time OAuth membership
        # sync was missed. This keeps the Members tab aligned with both platforms.
        for sibling in siblings:
            platform = sibling.platform.value if hasattr(sibling.platform, 'value') else str(sibling.platform)
            platform_id = str(sibling.platform_id or '')
            if not platform_id.isdigit():
                continue
            if platform == 'discord':
                rows = db.execute(text("""
                    SELECT u.id, COALESCE(gm.first_seen, u.created_at)
                    FROM web_users u
                    JOIN guild_members gm ON gm.user_id = CAST(u.discord_id AS UNSIGNED)
                    WHERE gm.guild_id = :guild_id AND gm.left_at IS NULL
                      AND u.discord_id IS NOT NULL
                """), {'guild_id': int(platform_id)}).fetchall()
            elif platform == 'fluxer':
                rows = db.execute(text("""
                    SELECT u.id, COALESCE(fm.joined_at, u.created_at)
                    FROM web_users u
                    JOIN web_fluxer_members fm ON fm.user_id = CAST(u.fluxer_id AS UNSIGNED)
                    WHERE fm.guild_id = :guild_id AND fm.left_at IS NULL
                      AND u.fluxer_id IS NOT NULL
                """), {'guild_id': platform_id}).fetchall()
            else:
                rows = []
            platform_user_ids = {row[0] for row in rows}
            platform_users = {
                user.id: user for user in db.query(WebUser).filter(WebUser.id.in_(platform_user_ids)).all()
            } if platform_user_ids else {}
            for row in rows:
                add_member(platform_users.get(row[0]), 'member', row[1])

        ordered = sorted(member_map.values(), key=lambda item: (-item['rank'], item['joined_at'], item['user'].username.lower()))
        total = len(ordered)
        selected = ordered[offset:offset + limit]
        members = [{
            'id': item['user'].id,
            'username': item['user'].username,
            'display_name': item['user'].display_name or item['user'].username,
            'avatar_url': item['user'].avatar_url or '',
            'role': item['role'],
            'role_label': labels.get(item['role'], item['role']),
            'linked': True,
        } for item in selected]

        return JsonResponse({'members': members, 'total': total, 'has_more': offset + limit < total})


@add_web_user_context
@require_http_methods(['GET', 'POST'])
def api_community_membership(request, community_id):
    """POST to join/leave a community on QuestLog."""
    if not request.web_user:
        return JsonResponse({'error': 'Login required'}, status=401)
    user_id = request.web_user.id

    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True, is_banned=False).first()
        if not community:
            return JsonResponse({'error': 'Not found'}, status=404)

        from app.communities_social import group_access as access

        has_policy = access.schema_ready(db)
        if has_policy:
            try:
                group_id, primary, rows = access.group_rows(db, community, lock=request.method == 'POST')
            except access.AccessError as exc:
                return JsonResponse({'error': exc.public_message}, status=exc.status)
            community_ids = [row.id for row in rows]
            policy = db.get(access.GroupPolicy, group_id, with_for_update=request.method == 'POST')
            restriction = access.user_policy(db, group_id, user_id, lock=request.method == 'POST')
        else:
            community_ids = _community_group_ids(db, community)
            policy = restriction = None
        memberships = db.query(WebCommunityMember).filter(
            WebCommunityMember.community_id.in_(community_ids),
            WebCommunityMember.user_id == user_id,
        ).all()
        existing = memberships[0] if memberships else None

        if request.method == 'GET':
            role = access.group_role(db, primary, rows, user_id) if has_policy else (existing.role if existing else None)
            return JsonResponse({'is_member': bool(role), 'role': role,
                                 'can_create_group': can_create_community_group(db, request.web_user, community),
                                 'can_invite': has_policy and access.eligible(request.web_user)
                                     and access.can_invite(role, policy, restriction)})

        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        action = data.get('action') if isinstance(data, dict) else None
        if action == 'join':
            from app.communities_social.gamer_hubs import hub_for
            from sqlalchemy.exc import IntegrityError

            if hub_for(db, community) is None:
                return JsonResponse({'error': 'Join via Discord or Fluxer - membership is synced from your server'}, status=403)
            if not request.web_user.email_verified or not community.allow_joins:
                return JsonResponse({'error': 'Verified account and open hub membership required'}, status=403)
            if restriction and restriction.removed:
                return JsonResponse({'error': 'Group membership is unavailable'}, status=403)
            if policy and policy.approval_required and existing is None:
                return JsonResponse({'error': 'This group requires an invitation and approval.'}, status=403)
            if existing is None:
                db.add(WebCommunityMember(community_id=community.id, user_id=user_id,
                                          role='member', joined_at=int(time.time())))
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    if not db.query(WebCommunityMember).filter_by(community_id=community.id, user_id=user_id).first():
                        raise
            return JsonResponse({'ok': True, 'is_member': True})

        if action == 'leave':
            if _community_primary_row(db, community).owner_id == user_id:
                return JsonResponse({'error': 'Owner cannot leave'}, status=400)
            for membership in memberships:
                db.delete(membership)
            if memberships:
                db.commit()
            return JsonResponse({'ok': True, 'is_member': False})

        return JsonResponse({'error': 'Invalid action'}, status=400)


def _validate_webhook_url(url):
    """Webhook URLs must be https:// from Discord or Fluxer only."""
    return validate_community_webhook_url(url)


COMMUNITY_ACTIVITY_TYPES = {
    'game_night': 'Game Night',
    'movie_night': 'Movie Night',
    'watch_party': 'Watch Party',
    'raid': 'Raid / Tournament',
    'community_meetup': 'Community Meetup',
    'workshop': 'Workshop / Help Session',
    'other': 'Community Event',
}


def _event_activity_label(event):
    return COMMUNITY_ACTIVITY_TYPES.get(
        getattr(event, 'activity_type', None) or 'game_night',
        'Community Event',
    )


def _record_community_event_legacy(db, community, event):
    """Create or refresh the scheduled event's hidden-until-start receipt."""
    from app.questlog_web.legacy_history import record_legacy_history
    from app.questlog_web.views_pages import _community_public_url

    record_legacy_history(
        db,
        user_id=event.created_by,
        record_type='event',
        source_type='community_event',
        source_id=str(event.id),
        title=f'Hosted {event.title}',
        summary=event.description,
        game_name=event.game_tag_name,
        image_url=event.game_cover_url,
        record_url=(
            f'{_community_public_url(db, community)}events/{event.id}/'
            if community.is_active else None
        ),
        occurred_at=event.starts_at,
        is_public=bool(community.allow_discovery and community.is_active),
    )


def _discord_event_iso(timestamp):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat().replace('+00:00', 'Z')


def _discord_event_recurrence_rule(event):
    """Build the Discord rule only when it matches QuestLog's recurrence."""
    if event.recurrence not in ('weekly', 'biweekly'):
        # QuestLog's monthly series repeats by calendar date. Discord currently
        # supports monthly recurrence by Nth weekday, so monthly instances are
        # created individually to keep the two calendars accurate.
        return None
    from datetime import datetime, timezone
    weekday = datetime.fromtimestamp(event.starts_at, tz=timezone.utc).weekday()
    return {
        'start': _discord_event_iso(event.starts_at),
        'frequency': 1,  # WEEKLY
        'interval': 2 if event.recurrence == 'biweekly' else 1,
        'by_weekday': [weekday],
    }


def _community_event_has_ended(event, now=None):
    now = int(now or time.time())
    duration_seconds = max(15, int(event.duration_mins or 120)) * 60
    return int(event.starts_at or 0) + duration_seconds <= now


def _discord_api_error(response):
    """Give actionable error categories without relaying upstream response bodies."""
    status = response.status_code
    if status == 400:
        return 'Discord rejected the event details. Check its start time and required fields.'
    if status in (401, 403):
        return 'Missing Access: check that the QuestLog bot can manage Discord events.'
    if status == 404:
        return 'Discord could not find the server or event.'
    if status == 429:
        return 'Discord is rate limiting event updates. Try again shortly.'
    return 'Discord could not complete the scheduled event request.'


def _discord_event_failure(event, message):
    event.discord_sync_status = 'failed'
    event.discord_sync_error = message
    return {'ok': False, 'status': 'failed', 'error': message}


def _discord_event_metadata(community, event, base=None):
    base = base or f'/communities/{_community_slug(community.name)}/'
    location = (event.location or community.name or 'QuestLog Community')[:100]
    description_parts = [f'Activity: {_event_activity_label(event)}']
    if event.game_tag_name:
        description_parts.append(f'Game: {event.game_tag_name}')
    if event.description:
        description_parts.append(event.description)
    rsvp = f'\n\nRSVP on QuestLog: https://questlog.casual-heroes.com{base}events/{event.id}/'
    details = '\n\n'.join(description_parts)[:1000 - len(rsvp)]
    return {
        'entity_metadata': {'location': location},
        'name': event.title[:100],
        'description': details + rsvp,
    }


def _discord_event_payload(community, event, base=None):
    payload = {
        **_discord_event_metadata(community, event, base),
        'channel_id': None,
        'privacy_level': 2,  # GUILD_ONLY
        'scheduled_start_time': _discord_event_iso(event.starts_at),
        'scheduled_end_time': _discord_event_iso(
            event.starts_at + (event.duration_mins or 120) * 60
        ),
        'entity_type': 3,  # EXTERNAL
    }
    recurrence_rule = _discord_event_recurrence_rule(event)
    if recurrence_rule:
        payload['recurrence_rule'] = recurrence_rule
    return payload


def _discord_event_target(db, community):
    for row in _community_group_rows(db, community):
        platform = row.platform.value if hasattr(row.platform, 'value') else str(row.platform)
        if platform != 'discord' or not row.platform_id:
            continue
        try:
            bot_row = db.execute(text(
                'SELECT bot_present FROM guilds WHERE guild_id=:guild LIMIT 1'
            ), {'guild': int(row.platform_id)}).fetchone()
        except (TypeError, ValueError):
            bot_row = None
        if bot_row and bot_row[0]:
            return str(row.platform_id)
    return None


def _recover_discord_event_binding(response, event):
    """Recover a missing Discord ID from one unambiguous title/time match."""
    from datetime import datetime

    try:
        rows = response.json()
    except (ValueError, AttributeError):
        return None
    if not isinstance(rows, list):
        return None

    matches = []
    for row in rows:
        if not isinstance(row, dict) or row.get('name') != event.title[:100]:
            continue
        raw_start = row.get('scheduled_start_time')
        try:
            scheduled = int(datetime.fromisoformat(raw_start.replace('Z', '+00:00')).timestamp())
        except (AttributeError, TypeError, ValueError):
            continue
        if abs(scheduled - int(event.starts_at)) <= 1 and row.get('id'):
            matches.append(str(row['id']))
    return matches[0] if len(matches) == 1 else None


def _sync_native_discord_event(db, community, event, action='upsert', *, series_details=None):
    """Create, update, or delete the actual Discord server event."""
    import requests as _requests

    if series_details is not None and not event.discord_scheduled_event_id:
        return _discord_event_failure(event, 'The existing Discord series binding is unavailable.')

    guild_id = event.discord_guild_id or _discord_event_target(db, community)
    token = os.getenv('DISCORD_BOT_TOKEN', '').strip()
    if not guild_id:
        event.discord_sync_status = 'unavailable'
        event.discord_sync_error = 'Connect the QuestLog bot to a Discord server first.'
        return {'ok': False, 'status': 'unavailable', 'error': event.discord_sync_error}
    if not token or token == 'your_bot_token_here':
        event.discord_sync_status = 'unavailable'
        event.discord_sync_error = 'QuestLog bot token is not configured.'
        return {'ok': False, 'status': 'unavailable', 'error': event.discord_sync_error}

    event.discord_guild_id = guild_id
    base_url = f'https://discord.com/api/v10/guilds/{guild_id}/scheduled-events'
    headers = {
        'Authorization': f'Bot {token}',
        'Content-Type': 'application/json',
        'X-Audit-Log-Reason': 'QuestLog community scheduled event',
    }
    try:
        if action == 'delete':
            if not event.discord_scheduled_event_id:
                # Older creates could lose their binding when webhook delivery
                # closed the scoped SQLAlchemy session. Recover only an exact,
                # unambiguous title + start-time match before deleting.
                lookup = _requests.get(base_url, headers=headers, timeout=10)
                if lookup.status_code == 200:
                    event.discord_scheduled_event_id = _recover_discord_event_binding(
                        lookup, event
                    )
                else:
                    return _discord_event_failure(event, _discord_api_error(lookup))
                if not event.discord_scheduled_event_id:
                    event.discord_sync_status = 'cancelled'
                    event.discord_sync_error = None
                    return {'ok': True, 'status': 'not_found'}
            response = _requests.delete(
                f'{base_url}/{event.discord_scheduled_event_id}',
                headers=headers,
                timeout=10,
            )
            if response.status_code not in (204, 404):
                return _discord_event_failure(event, _discord_api_error(response))
            event.discord_sync_status = 'cancelled'
            event.discord_sync_error = None
            return {'ok': True, 'status': 'cancelled'}

        from app.questlog_web.views_pages import _community_public_url
        base = _community_public_url(db, community)
        if series_details is not None and event.starts_at <= int(time.time()):
            # Edit the live Discord series without resubmitting its elapsed start or recurrence rule.
            payload = _discord_event_metadata(community, SimpleNamespace(id=event.id, **series_details), base)
        else:
            payload = _discord_event_payload(community, event, base)
        if event.discord_scheduled_event_id:
            response = _requests.patch(
                f'{base_url}/{event.discord_scheduled_event_id}',
                headers=headers,
                json=payload,
                timeout=10,
            )
        else:
            response = _requests.post(
                base_url,
                headers=headers,
                json=payload,
                timeout=10,
            )
        if response.status_code not in (200, 201):
            return _discord_event_failure(event, _discord_api_error(response))
        result = response.json()
        event.discord_scheduled_event_id = str(result.get('id') or event.discord_scheduled_event_id or '') or None
        event.discord_sync_status = 'synced'
        event.discord_sync_error = None
        return {
            'ok': True,
            'status': 'synced',
            'guild_id': guild_id,
            'event_id': event.discord_scheduled_event_id,
        }
    except Exception as error:
        logger.warning('Discord scheduled event sync failed (%s)', type(error).__name__)
        return _discord_event_failure(event, 'Discord event sync failed. Try again shortly.')


def _fire_event_webhook(db, community, event):
    """Post the event announcement to every configured platform webhook."""
    import requests as _req
    from datetime import datetime, timezone
    dt = datetime.fromtimestamp(event.starts_at, tz=timezone.utc)
    date_str = dt.strftime('%A, %B %-d at %-I:%M %p UTC')
    h, m = divmod(event.duration_mins or 120, 60)
    dur = (f'{h}h ' if h else '') + (f'{m}m' if m else '')
    fields = [{'name': 'When', 'value': f'{date_str}  •  {dur.strip()}', 'inline': False}]
    if event.game_tag_name:
        fields.append({'name': 'Game', 'value': event.game_tag_name, 'inline': False})
    if event.description:
        fields.append({'name': 'Details', 'value': event.description[:500], 'inline': False})
    from app.questlog_web.views_pages import _community_public_url

    wall_url = f'https://questlog.casual-heroes.com{_community_public_url(db, community)}events/{event.id}/'
    calendar_url = wall_url
    fields.append({'name': 'RSVP & Sign Up', 'value': f'[View event]({calendar_url})', 'inline': False})
    embed = {
        'title': f'{_event_activity_label(event)}: {event.title}',
        'url': wall_url,
        'color': 0x6366f1,
        'fields': fields,
        'footer': {'text': f'{community.name} - QuestLog Community Spaces'},
    }
    if event.game_cover_url:
        embed['thumbnail'] = {'url': event.game_cover_url}
    sent = 0
    seen = set()
    current = db.query(WebCommunity).filter_by(id=community.id).first() or community
    rows = _community_group_rows(db, current)
    destinations = []
    for platform, field in (
        ('discord', 'discord_webhook_url'),
        ('fluxer', 'fluxer_webhook_url'),
    ):
        stored = next((getattr(row, field) for row in rows if getattr(row, field)), None)
        url = read_webhook_secret(stored)
        if url and url not in seen and validate_community_webhook_url(url, platform):
            destinations.append(url)
            seen.add(url)
    for webhook_url in destinations:
        try:
            response = request_community_webhook(_req.post, webhook_url, json={'embeds': [embed]}, timeout=8)
            if response.status_code < 400:
                sent += 1
        except Exception:
            logger.warning('Community event webhook delivery failed')
    return sent


def _spawn_recurrence(db, parent_event, community, now):
    """Create future occurrences for a recurring event up to 3 months out."""
    import datetime as _dt
    DELTAS = {
        'weekly':   _dt.timedelta(weeks=1),
        'biweekly': _dt.timedelta(weeks=2),
        'monthly':  None,  # handled separately
    }
    horizon = now + 90 * 86400  # 3 months
    starts = parent_event.starts_at
    recurrence = parent_event.recurrence
    created = []
    while True:
        if recurrence == 'monthly':
            d = _dt.datetime.utcfromtimestamp(starts)
            month = d.month + 1
            year = d.year + (month - 1) // 12
            month = ((month - 1) % 12) + 1
            try:
                next_dt = d.replace(year=year, month=month)
            except ValueError:
                # e.g. Jan 31 + 1 month = Feb 28
                import calendar as _cal
                last_day = _cal.monthrange(year, month)[1]
                next_dt = d.replace(year=year, month=month, day=last_day)
            starts = int(next_dt.timestamp())
        else:
            starts = starts + int(DELTAS[recurrence].total_seconds())

        if starts > horizon:
            break

        instance = WebCommunityEvent(
            community_id=parent_event.community_id,
            created_by=parent_event.created_by,
            title=parent_event.title,
            description=parent_event.description,
            game_tag_name=parent_event.game_tag_name,
            game_tag_steam_id=parent_event.game_tag_steam_id,
            game_cover_url=parent_event.game_cover_url,
            activity_type=parent_event.activity_type,
            location=parent_event.location,
            starts_at=starts,
            duration_mins=parent_event.duration_mins,
            max_attendees=parent_event.max_attendees,
            recurrence=recurrence,
            recurrence_parent_id=parent_event.id,
            rsvp_going=0, rsvp_maybe=0,
            is_cancelled=False, webhook_sent=False,
            create_discord_event=parent_event.create_discord_event,
            created_at=now, updated_at=now,
        )
        db.add(instance)
        created.append(instance)

    if created:
        db.flush()
        for instance in created:
            _record_community_event_legacy(db, community, instance)
        db.commit()
    return created



def _external_group_event(event):
    return bool(event.webhook_sent or event.create_discord_event or event.discord_scheduled_event_id)


@add_web_user_context
@require_http_methods(['GET', 'POST', 'PUT', 'DELETE'])
def api_community_events(request, community_id, event_id=None):
    """
    GET  /api/communities/<id>/events/          - list upcoming events
    POST /api/communities/<id>/events/          - create event (owner only)
    PUT  /api/communities/<id>/events/<eid>/    - edit event (owner only)
    DELETE /api/communities/<id>/events/<eid>/  - cancel event (owner only)
    """
    from app.communities_social import event_series, group_access, group_alerts

    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True, is_banned=False).first()
        if not community:
            return JsonResponse({'error': 'Not found'}, status=404)

        user_id = request.web_user.id if request.web_user else None
        source_rows = _community_group_rows(db, community)
        source_ids = [row.id for row in source_rows]
        source_primary = _community_primary_row(db, community)
        is_owner = bool(user_id and source_primary.owner_id == user_id)
        can_manage = is_owner or group_access.officer(db, source_primary, source_rows, request.web_user)
        now = int(time.time())

        series_ready = event_series.schema_ready(db)

        if request.method == 'GET':
            # Return upcoming + recent past events
            cutoff = now - 7200  # include events up to 2h after they ended
            events = db.query(WebCommunityEvent).filter(
                WebCommunityEvent.community_id == community_id,
                WebCommunityEvent.is_cancelled == False,
                or_(
                    WebCommunityEvent.starts_at >= cutoff,
                    (
                        WebCommunityEvent.starts_at
                        + func.coalesce(WebCommunityEvent.duration_mins, 120) * 60
                    ) >= cutoff,
                ),
            ).order_by(WebCommunityEvent.starts_at.asc()).limit(10).all()

            if request.GET.get('focus'):
                from app.communities_social.share_paths import include_focus
                include_focus(db, community, 'events', request, events)
            my_rsvps = {}
            if user_id:
                rows = db.query(WebCommunityEventRSVP).filter(
                    WebCommunityEventRSVP.user_id == user_id,
                    WebCommunityEventRSVP.event_id.in_([e.id for e in events])
                ).all()
                my_rsvps = {r.event_id: r.status for r in rows}

            series_ids = {e.recurrence_parent_id or e.id for e in events if e.recurrence in event_series.CADENCES}
            policies = {}
            if series_ready and series_ids:
                policies = {row.root_id: row for row in db.query(event_series.EventSeries).filter(
                    event_series.EventSeries.root_id.in_(series_ids),
                ).all()}

            def serialize_event(e):
                policy = policies.get(e.recurrence_parent_id or e.id)
                return {
                    'id': e.id,
                    'title': e.title,
                    'description': e.description or '',
                    'game_tag_name': e.game_tag_name or '',
                    'game_cover_url': e.game_cover_url or '',
                    'activity_type': e.activity_type or 'game_night',
                    'activity_label': _event_activity_label(e),
                    'location': e.location or '',
                    'starts_at': e.starts_at,
                    'duration_mins': e.duration_mins,
                    'max_attendees': e.max_attendees,
                    'rsvp_going': e.rsvp_going,
                    'rsvp_maybe': e.rsvp_maybe,
                    'my_rsvp': my_rsvps.get(e.id),
                    'can_manage': is_owner or (can_manage and not _external_group_event(e)),
                    'is_past': _community_event_has_ended(e, now),
                    'recurrence': e.recurrence or 'none',
                    'recurrence_parent_id': e.recurrence_parent_id,
                    **({'series_timezone': policy.zone if policy else 'UTC'} if can_manage else {}),
                    'never_ends': bool(policy and policy.ends_at is None and not policy.cancelled),
                    'create_discord_event': bool(e.create_discord_event),
                    'discord_sync_status': e.discord_sync_status or '',
                    'discord_sync_error': e.discord_sync_error or '',
                    'discord_scheduled_event_id': e.discord_scheduled_event_id or '',
                }

            return JsonResponse({'events': [serialize_event(e) for e in events], 'can_manage': can_manage,
                                 'series_ready': series_ready})

        if not can_manage:
            return JsonResponse({'error': 'Group event permission required'}, status=403)
        alerts_ready = group_access.schema_ready(db)

        if request.method == 'POST':
            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)

            if not isinstance(data, dict):
                return JsonResponse({'error': 'Invalid event details.'}, status=400)
            title = (data.get('title') or '').strip()
            if not title or len(title) > 200:
                return JsonResponse({'error': 'Title required (max 200 chars)'}, status=400)
            starts_at = safe_int(data.get('starts_at'), 0, 1)
            create_discord_event = is_owner and bool(data.get('create_discord_event', False))
            if not starts_at or starts_at < now:
                return JsonResponse({'error': 'starts_at must be a future Unix timestamp'}, status=400)
            if create_discord_event and starts_at < now + 60:
                return JsonResponse({
                    'error': 'Discord events must start at least one minute from now.'
                }, status=400)

            recurrence = data.get('recurrence', 'none')
            if recurrence not in ('none', 'weekly', 'biweekly', 'monthly'):
                recurrence = 'none'

            never_ends = data.get('never_ends', False)
            if type(never_ends) is not bool or (never_ends and recurrence not in event_series.CADENCES):
                return JsonResponse({'error': 'Choose a repeat schedule for a series with no end.'}, status=400)
            if never_ends and not series_ready:
                return JsonResponse({'error': 'Open-ended schedules are temporarily unavailable.'}, status=503)
            try:
                series_timezone = event_series.parse_zone(data.get('series_timezone', 'UTC')) if never_ends else None
            except event_series.SeriesError as exc:
                return JsonResponse({'error': public_validation_message(exc, 'Invalid time zone.')}, status=400)

            duration_mins = safe_int(data.get('duration_mins'), 120, 15, 1440)
            max_attendees = safe_int(data.get('max_attendees'), None, 1, 9999) or None
            description = (data.get('description') or '')[:1000] or None
            game_tag_name = (data.get('game_tag_name') or '')[:200] or None
            game_tag_steam_id = safe_int(data.get('game_tag_steam_id'), None)
            send_webhook = is_owner and data.get('send_webhook', True)
            activity_type = (data.get('activity_type') or 'game_night').strip()
            if activity_type not in COMMUNITY_ACTIVITY_TYPES:
                return JsonResponse({'error': 'Invalid activity type'}, status=400)
            location = (data.get('location') or community.name or 'QuestLog Community').strip()[:100]
            event = WebCommunityEvent(
                community_id=community_id,
                created_by=user_id,
                title=title,
                description=description,
                game_tag_name=game_tag_name,
                game_tag_steam_id=game_tag_steam_id,
                game_cover_url=_validate_voice_link(data.get('game_cover_url')),
                activity_type=activity_type,
                location=location,
                starts_at=starts_at,
                duration_mins=duration_mins,
                max_attendees=max_attendees,
                recurrence=recurrence,
                recurrence_parent_id=None,
                rsvp_going=0, rsvp_maybe=0,
                is_cancelled=False, webhook_sent=False,
                create_discord_event=create_discord_event,
                created_at=now, updated_at=now,
            )
            db.add(event)
            db.flush()
            _record_community_event_legacy(db, community, event)
            if alerts_ready:
                group_alerts.schedule_notice(db, source_primary, source_rows, event, user_id, now)
            if not never_ends:
                db.commit()

            # Auto-create a pinned wall post as the event's discussion thread
            from datetime import datetime, timezone
            dt = datetime.fromtimestamp(event.starts_at, tz=timezone.utc)
            date_str = dt.strftime('%A, %B %-d at %-I:%M %p UTC')
            dur_h, dur_m = divmod(event.duration_mins or 120, 60)
            dur_str = (f'{dur_h}h ' if dur_h else '') + (f'{dur_m}m' if dur_m else '')
            post_content = f"{_event_activity_label(event)}: {event.title}"
            if event.game_tag_name:
                post_content += f" - {event.game_tag_name}"
            post_content += f"\n{date_str} ({dur_str.strip()})"
            if event.description:
                post_content += f"\n\n{event.description}"
            event_post = WebCommunityPost(
                community_id=community_id,
                author_id=user_id,
                content=post_content,
                event_id=event.id,
                is_pinned=True,
                is_deleted=False,
                like_count=0,
                reply_count=0,
                created_at=now,
                updated_at=now,
            )
            db.add(event_post)
            db.flush()
            if not never_ends:
                db.commit()
            event_post_id = event_post.id

            # Create only one discussion and one announcement for the series.
            recurring_instances = []
            if never_ends:
                policy = event_series.new_policy(db, event, series_timezone)
                recurring_instances = event_series.replenish(db, event, policy, now)
                for instance in recurring_instances:
                    _record_community_event_legacy(db, community, instance)
                db.commit()
            elif recurrence != 'none':
                recurring_instances = _spawn_recurrence(db, event, community, now)

            # Fire webhook for first occurrence only
            if send_webhook:
                _fire_event_webhook(db, community, event)
                event.webhook_sent = True
            native_results = []
            if create_discord_event:
                native_targets = [event]
                if recurrence == 'monthly':
                    native_targets.extend(recurring_instances)
                for native_event in native_targets:
                    native_results.append(
                        _sync_native_discord_event(db, community, native_event)
                    )
            db.commit()

            return JsonResponse({
                'ok': True,
                'event_id': event.id,
                'event_post_id': event_post_id,
                'announcement_sent': bool(event.webhook_sent),
                'discord_events': native_results,
            })

        if request.method == 'PUT':
            if not event_id:
                return JsonResponse({'error': 'event_id required'}, status=400)
            event = db.query(WebCommunityEvent).filter_by(id=event_id, community_id=community_id).first()
            if not event:
                return JsonResponse({'error': 'Not found'}, status=404)
            if not is_owner and _external_group_event(event):
                return JsonResponse({'error': 'Only the owner can change a linked event.'}, status=403)
            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)

            if not isinstance(data, dict):
                return JsonResponse({'error': 'Invalid event details.'}, status=400)
            edit_scope = data.get('edit_scope', 'legacy')
            if edit_scope not in ('legacy', 'occurrence', 'series'):
                return JsonResponse({'error': 'Choose an edit scope.'}, status=400)
            root = event_series.lock_root(db, event)
            if root is None:
                return JsonResponse({'error': 'Event series unavailable.'}, status=409)
            db.refresh(event)
            if event.is_cancelled:
                return JsonResponse({'error': 'This occurrence was cancelled.'}, status=409)
            retry_discord = is_owner and bool(data.get('retry_discord', False))

            new_title = data['title'].strip()[:200] if data.get('title') else None
            new_desc = (data['description'] or '')[:1000] or None if 'description' in data else None
            new_game = (data['game_tag_name'] or '')[:200] or None if 'game_tag_name' in data else None
            new_steam_id = safe_int(data.get('game_tag_steam_id'), None) if 'game_tag_steam_id' in data else None
            new_dur = safe_int(data['duration_mins'], 120, 15, 1440) if data.get('duration_mins') else None
            new_max = safe_int(data.get('max_attendees'), None, 1, 9999) or None if 'max_attendees' in data else None
            new_starts = safe_int(data['starts_at'], event.starts_at, 1) if data.get('starts_at') else None
            effective_starts = new_starts or event.starts_at
            if new_starts and new_starts < now:
                return JsonResponse({'error': 'Date must be in the future.'}, status=400)
            if (event.create_discord_event or retry_discord) and not event.discord_scheduled_event_id and effective_starts < now + 60:
                return JsonResponse({
                    'error': 'Choose a time at least one minute from now before retrying Discord.'
                }, status=400)
            new_activity_type = (data.get('activity_type') or '').strip() if 'activity_type' in data else None
            if new_activity_type is not None and new_activity_type not in COMMUNITY_ACTIVITY_TYPES:
                return JsonResponse({'error': 'Invalid activity type'}, status=400)
            new_location = (data.get('location') or '').strip()[:100] if 'location' in data else None

            # Resolve cover URL from IGDB if a new game was selected
            new_cover = None
            if new_game is not None and new_steam_id:
                from app.utils.igdb import search_games
                import asyncio
                try:
                    loop = asyncio.new_event_loop()
                    results = loop.run_until_complete(search_games(new_game))
                    loop.close()
                    match = next((g for g in results if g.get('name', '').lower() == new_game.lower()), results[0] if results else None)
                    if match:
                        new_cover = match.get('cover_url') or None
                except Exception:
                    pass

            if edit_scope == 'series':
                if not series_ready:
                    return JsonResponse({'error': 'Series editing is temporarily unavailable.'}, status=503)
                if root.recurrence not in event_series.CADENCES:
                    return JsonResponse({'error': 'This event is not a recurring series.'}, status=400)
                rows = event_series.members(db, root).all()
                if not is_owner and any(_external_group_event(row) for row in rows):
                    return JsonResponse({'error': 'Only the owner can change a linked series.'}, status=403)
                prior_details = {row.id: (row.starts_at, row.title, row.location) for row in rows}
                policy = event_series.locked_policy(db, root.id)
                cadence = data.get('recurrence', policy.cadence if policy else root.recurrence)
                forever = data.get('never_ends', bool(policy and policy.ends_at is None))
                if cadence not in event_series.CADENCES or type(forever) is not bool:
                    return JsonResponse({'error': 'Choose a valid repeat schedule.'}, status=400)

                details = json.loads(policy.details) if policy else event_series.details_from(root)
                changes = {
                    'title': new_title, 'description': new_desc, 'game_tag_name': new_game,
                    'game_tag_steam_id': new_steam_id, 'game_cover_url': new_cover,
                    'duration_mins': new_dur, 'max_attendees': new_max,
                    'activity_type': new_activity_type,
                    'location': (new_location or community.name) if new_location is not None else None,
                }
                details.update({key: value for key, value in changes.items() if value is not None})
                if 'description' in data and not data['description']:
                    details['description'] = None
                if 'game_tag_name' in data and not new_game:
                    details.update(game_tag_name=None, game_tag_steam_id=None, game_cover_url=None)
                try:
                    zone = event_series.parse_zone(data.get('series_timezone', policy.zone if policy else 'UTC'))
                    changed, created, removed = event_series.edit(
                        db, root, event, policy, cadence=cadence, zone=zone, starts=new_starts,
                        forever=forever, details=details, now=now,
                        confirmation=data.get('series_confirmation'),
                    )
                except event_series.SeriesError as exc:
                    return JsonResponse({
                        'error': public_validation_message(exc, 'Could not edit the series.'),
                        'series_confirmation': exc.confirmation,
                    }, status=exc.status)
                from app.questlog_web.legacy_history import remove_legacy_history_source
                for row in removed:
                    remove_legacy_history_source(db, user_id=row.created_by,
                                                 source_type='community_event', source_id=str(row.id))
                    if alerts_ready:
                        group_alerts.rsvp_notice(db, row, user_id, now, cancelled=True)
                updated = changed + created
                for row in updated:
                    _record_community_event_legacy(db, community, row)
                native_results = []
                if is_owner and cadence in ('weekly', 'biweekly'):
                    if root.discord_scheduled_event_id or root.create_discord_event:
                        native_results.append(_sync_native_discord_event(db, community, root, series_details=details))
                elif is_owner:
                    for row in updated:
                        if row.discord_scheduled_event_id or row.create_discord_event:
                            native_results.append(_sync_native_discord_event(db, community, row))
                if alerts_ready:
                    for row in changed:
                        if prior_details[row.id] != (row.starts_at, row.title, row.location):
                            group_alerts.rsvp_notice(db, row, user_id, now)
                db.commit()
                return JsonResponse({'ok': True, 'discord_events': native_results})

            if new_starts and new_starts != event.starts_at and root.recurrence in event_series.CADENCES:
                collision = event_series.members(db, root).filter(
                    WebCommunityEvent.id != event.id, WebCommunityEvent.starts_at == new_starts,
                    WebCommunityEvent.is_cancelled.is_(False),
                ).first()
                if collision:
                    return JsonResponse({'error': 'Another date in this series already starts then.'}, status=409)

            schedule_changed = bool(new_starts and new_starts != event.starts_at)
            details_changed = bool(new_title and new_title != event.title or
                                   new_location is not None and new_location != event.location)
            if new_title: event.title = new_title
            if new_desc is not None: event.description = new_desc
            if new_game is not None:
                event.game_tag_name = new_game
                if new_steam_id: event.game_tag_steam_id = new_steam_id
                if new_cover: event.game_cover_url = new_cover
            if new_dur: event.duration_mins = new_dur
            if new_max is not None: event.max_attendees = new_max
            if new_starts: event.starts_at = new_starts
            if new_activity_type is not None: event.activity_type = new_activity_type
            if new_location is not None: event.location = new_location or community.name
            if retry_discord:
                event.create_discord_event = True
            event.updated_at = now

            # Propagate title/desc/game changes to all future instances in series
            series_root = event.recurrence_parent_id or (event.id if event.recurrence != 'none' else None)
            legacy_sync_rows = [event]
            if edit_scope == 'legacy' and series_root and (
                new_title or new_desc is not None or new_game is not None or new_activity_type is not None or new_location is not None
            ):
                siblings = db.query(WebCommunityEvent).filter(
                    WebCommunityEvent.recurrence_parent_id == series_root,
                    WebCommunityEvent.starts_at > now,
                    WebCommunityEvent.is_cancelled == False,
                ).all()
                if not is_owner:
                    siblings = [sibling for sibling in siblings if not _external_group_event(sibling)]
                for s in siblings:
                    if new_title: s.title = new_title
                    if new_desc is not None: s.description = new_desc
                    if new_game is not None:
                        s.game_tag_name = new_game
                        if new_steam_id: s.game_tag_steam_id = new_steam_id
                        if new_cover: s.game_cover_url = new_cover
                    if new_dur: s.duration_mins = new_dur
                    if new_activity_type is not None: s.activity_type = new_activity_type
                    if new_location is not None: s.location = new_location or community.name
                    s.updated_at = now
                legacy_sync_rows.extend(siblings)

            for legacy_event in legacy_sync_rows:
                _record_community_event_legacy(db, community, legacy_event)

            if alerts_ready and (schedule_changed or details_changed):
                for changed in legacy_sync_rows:
                    group_alerts.rsvp_notice(db, changed, user_id, now)
            native_results = []
            projected_occurrence = edit_scope == 'occurrence' and root.recurrence in ('weekly', 'biweekly')
            native_sync_rows = [] if projected_occurrence else [event]
            if edit_scope == 'legacy' and is_owner and series_root:
                native_sync_rows.extend(db.query(WebCommunityEvent).filter(
                    WebCommunityEvent.recurrence_parent_id == series_root,
                    WebCommunityEvent.discord_scheduled_event_id.isnot(None),
                    WebCommunityEvent.is_cancelled == False,
                ).all())
            seen_native_ids = set()
            for native_event in native_sync_rows:
                if native_event.id in seen_native_ids:
                    continue
                if not native_event.discord_scheduled_event_id and not native_event.create_discord_event:
                    continue
                seen_native_ids.add(native_event.id)
                native_results.append(_sync_native_discord_event(db, community, native_event))
            db.commit()
            return JsonResponse({'ok': True, 'discord_events': native_results})

        if request.method == 'DELETE':
            if not event_id:
                return JsonResponse({'error': 'event_id required'}, status=400)
            event = db.query(WebCommunityEvent).filter_by(id=event_id, community_id=community_id).first()
            if not event:
                return JsonResponse({'error': 'Not found'}, status=404)
            if not is_owner and _external_group_event(event):
                return JsonResponse({'error': 'Only the owner can change a linked event.'}, status=403)

            try:
                body = json.loads(request.body) if request.body else {}
            except (json.JSONDecodeError, ValueError):
                body = {}
            root = event_series.lock_root(db, event)
            if root is None:
                return JsonResponse({'error': 'Event series unavailable.'}, status=409)
            db.refresh(event)
            if not isinstance(body, dict):
                return JsonResponse({'error': 'Invalid cancellation details.'}, status=400)
            cancel_series = body.get('cancel_series', False)
            if type(cancel_series) is not bool:
                return JsonResponse({'error': 'Invalid cancellation scope.'}, status=400)
            if event.is_cancelled and not cancel_series:
                return JsonResponse({'ok': True, 'cancelled_series': False})
            if not is_owner and _external_group_event(event):
                return JsonResponse({'error': 'Only the owner can change a linked event.'}, status=403)

            if cancel_series and (event.recurrence != 'none' or event.recurrence_parent_id):
                # Cancel this event + all future siblings in the series
                series_root = event.recurrence_parent_id or event.id
                series_rows = db.query(WebCommunityEvent).filter(
                    (WebCommunityEvent.id == series_root) |
                    (WebCommunityEvent.recurrence_parent_id == series_root),
                    WebCommunityEvent.is_cancelled == False,
                    WebCommunityEvent.starts_at >= now,
                    WebCommunityEvent.community_id == community_id,
                ).all()
                native_rows = db.query(WebCommunityEvent).filter(
                    (WebCommunityEvent.id == series_root) |
                    (WebCommunityEvent.recurrence_parent_id == series_root),
                    WebCommunityEvent.create_discord_event == True,
                    WebCommunityEvent.is_cancelled == False,
                    WebCommunityEvent.community_id == community_id,
                ).all()
                if not is_owner and any(_external_group_event(item) for item in event_series.members(db, root)):
                    return JsonResponse({'error': 'Only the owner can cancel a linked event series.'}, status=403)
                native_failures = []
                for native_event in native_rows:
                    result = _sync_native_discord_event(db, community, native_event, action='delete')
                    if not result.get('ok'):
                        native_failures.append(result)
                if native_failures:
                    db.commit()
                    return JsonResponse({
                        'error': native_failures[0].get('error') or 'Discord cancellation failed.',
                        'discord_events': native_failures,
                    }, status=502)
                from app.questlog_web.legacy_history import remove_legacy_history_source
                for series_event in series_rows:
                    if alerts_ready and series_event.starts_at >= now:
                        group_alerts.rsvp_notice(db, series_event, user_id, now, cancelled=True)
                    remove_legacy_history_source(
                        db,
                        user_id=series_event.created_by,
                        source_type='community_event',
                        source_id=str(series_event.id),
                    )
                if series_ready:
                    policy = event_series.locked_policy(db, series_root)
                    if policy:
                        policy.cancelled = True
                if root.starts_at >= now and not root.is_cancelled:
                    root.is_cancelled = True
                    root.updated_at = now
                # Cancel all children with starts_at >= now
                db.query(WebCommunityEvent).filter(
                    WebCommunityEvent.recurrence_parent_id == series_root,
                    WebCommunityEvent.community_id == community_id,
                    WebCommunityEvent.starts_at >= now,
                    WebCommunityEvent.is_cancelled == False,
                ).update({'is_cancelled': True, 'updated_at': now})
                db.commit()
                return JsonResponse({'ok': True, 'cancelled_series': True})

            discord_result = None
            if event.discord_scheduled_event_id or event.create_discord_event:
                discord_result = _sync_native_discord_event(db, community, event, action='delete')
                if not discord_result.get('ok'):
                    db.commit()
                    return JsonResponse({
                        'error': discord_result.get('error') or 'Discord cancellation failed.',
                        'discord_event': discord_result,
                    }, status=502)
            from app.questlog_web.legacy_history import remove_legacy_history_source
            remove_legacy_history_source(
                db,
                user_id=event.created_by,
                source_type='community_event',
                source_id=str(event.id),
            )
            if alerts_ready:
                group_alerts.rsvp_notice(db, event, user_id, now, cancelled=True)
            event.is_cancelled = True
            event.updated_at = now
            db.commit()
            return JsonResponse({
                'ok': True,
                'cancelled_series': False,
                'discord_event': discord_result,
            })


@web_login_required
@add_web_user_context
@require_http_methods(['POST'])
def api_community_event_rsvp(request, community_id, event_id):
    """RSVP to a community event. status: going | maybe | not_going | remove"""
    user_id = request.web_user.id
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    status = data.get('status')
    if status not in ('going', 'maybe', 'not_going', 'remove'):
        return JsonResponse({'error': 'Invalid status'}, status=400)

    with get_db_session() as db:
        event = db.query(WebCommunityEvent).filter_by(
            id=event_id, community_id=community_id, is_cancelled=False
        ).with_for_update().first()
        if not event:
            return JsonResponse({'error': 'Not found'}, status=404)

        existing = db.query(WebCommunityEventRSVP).filter_by(event_id=event_id, user_id=user_id).first()
        old_status = existing.status if existing else None

        def _adjust(field, delta):
            setattr(event, field, max(0, getattr(event, field) + delta))

        if status == 'remove':
            if existing:
                if old_status == 'going': _adjust('rsvp_going', -1)
                if old_status == 'maybe': _adjust('rsvp_maybe', -1)
                db.delete(existing)
        else:
            if existing:
                if old_status == 'going': _adjust('rsvp_going', -1)
                if old_status == 'maybe': _adjust('rsvp_maybe', -1)
                existing.status = status
            else:
                db.add(WebCommunityEventRSVP(event_id=event_id, user_id=user_id, status=status, created_at=int(time.time())))
            if status == 'going': _adjust('rsvp_going', 1)
            if status == 'maybe': _adjust('rsvp_maybe', 1)

        db.commit()
        return JsonResponse({'ok': True, 'rsvp_going': event.rsvp_going, 'rsvp_maybe': event.rsvp_maybe, 'my_rsvp': None if status == 'remove' else status})


@web_login_required
@add_web_user_context
@require_http_methods(['POST'])
def api_community_integrations(request, community_id):
    """Save or test independent LFG and event destinations (owner only)."""
    user_id = request.web_user.id
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True).first()
        if not community or _community_primary_row(db, community).owner_id != user_id:
            return JsonResponse({'error': 'Forbidden'}, status=403)

        action = data.get('action', 'save')

        if action == 'test':
            url = validate_community_webhook_url(
                data.get('url', ''),
                data.get('platform') if data.get('platform') in ('discord', 'fluxer') else None,
            )
            if not url:
                return JsonResponse({'error': 'Invalid webhook URL'}, status=400)
            import requests as _req
            try:
                resp = request_community_webhook(_req.post, url, json={
                    'embeds': [{
                        'title': 'QuestLog Webhook Test',
                        'description': f'Webhook from **{community.name}** is working correctly.',
                        'color': 0x6366f1,
                        'footer': {'text': 'QuestLog Community Spaces'},
                    }]
                }, timeout=8)
                if resp.status_code in (200, 204):
                    return JsonResponse({'ok': True})
                return JsonResponse({'error': f'Webhook returned {resp.status_code}'}, status=400)
            except Exception as e:
                return JsonResponse({'error': 'Webhook request failed'}, status=400)

        # Existing community webhook columns remain scheduled-event
        # announcement destinations. LFG gets its own lfg_announce config.
        raw_event_discord = (
            data.get('event_discord_webhook_url', data.get('discord_webhook_url', '')) or ''
        ).strip()
        raw_event_fluxer = (
            data.get('event_fluxer_webhook_url', data.get('fluxer_webhook_url', '')) or ''
        ).strip()
        raw_lfg_discord = (data.get('lfg_discord_webhook_url') or '').strip()
        raw_lfg_fluxer = (data.get('lfg_fluxer_webhook_url') or '').strip()
        event_discord_url = validate_community_webhook_url(raw_event_discord, 'discord')
        event_fluxer_url = validate_community_webhook_url(raw_event_fluxer, 'fluxer')
        lfg_discord_url = validate_community_webhook_url(raw_lfg_discord, 'discord')
        lfg_fluxer_url = validate_community_webhook_url(raw_lfg_fluxer, 'fluxer')
        for raw, validated, label in (
            (raw_event_discord, event_discord_url, 'event Discord'),
            (raw_event_fluxer, event_fluxer_url, 'event Fluxer'),
            (raw_lfg_discord, lfg_discord_url, 'LFG Discord'),
            (raw_lfg_fluxer, lfg_fluxer_url, 'LFG Fluxer'),
        ):
            if raw and not validated:
                return JsonResponse({'error': f'Invalid {label} webhook URL'}, status=400)

        now = int(time.time())
        siblings = _community_group_rows(db, community)
        stored_event_discord = store_webhook_secret(event_discord_url) if event_discord_url else None
        stored_event_fluxer = store_webhook_secret(event_fluxer_url) if event_fluxer_url else None
        clear_event_discord = data.get('clear_event_discord_webhook_url') is True
        clear_event_fluxer = data.get('clear_event_fluxer_webhook_url') is True
        for sibling in siblings:
            if stored_event_discord:
                sibling.discord_webhook_url = stored_event_discord
            elif clear_event_discord:
                sibling.discord_webhook_url = None
            if stored_event_fluxer:
                sibling.fluxer_webhook_url = stored_event_fluxer
            elif clear_event_fluxer:
                sibling.fluxer_webhook_url = None
            sibling.updated_at = now

        lfg_urls = {'discord': lfg_discord_url, 'fluxer': lfg_fluxer_url}
        for platform, url in lfg_urls.items():
            platform_rows = [
                row for row in siblings
                if (row.platform.value if hasattr(row.platform, 'value') else str(row.platform)) == platform
                and row.platform_id
            ]
            if url and not platform_rows:
                return JsonResponse({
                    'error': f'Connect this community to {platform.title()} before saving its LFG webhook.'
                }, status=400)
            for row in platform_rows:
                guild_id = str(row.platform_id)
                config = db.query(WebCommunityBotConfig).filter_by(
                    platform=platform,
                    guild_id=guild_id,
                    event_type='lfg_announce',
                ).first()
                stored_lfg_url = store_webhook_secret(url) if url else None
                clear_lfg_url = data.get(f'clear_lfg_{platform}_webhook_url') is True
                if config:
                    if config.community_id not in (None, row.id) and config.community_id not in [s.id for s in siblings]:
                        return JsonResponse({'error': 'That LFG destination belongs to another community.'}, status=403)
                    config.community_id = row.id
                    if stored_lfg_url:
                        config.webhook_url = stored_lfg_url
                    elif clear_lfg_url:
                        config.webhook_url = None
                    config.is_enabled = bool(config.channel_id or config.webhook_url)
                    config.updated_at = now
                elif stored_lfg_url:
                    db.add(WebCommunityBotConfig(
                        community_id=row.id,
                        platform=platform,
                        guild_id=guild_id,
                        guild_name=row.name,
                        channel_id=None,
                        channel_name=None,
                        webhook_url=stored_lfg_url,
                        event_type='lfg_announce',
                        is_enabled=True,
                        created_at=now,
                        updated_at=now,
                    ))
        db.commit()
        return JsonResponse({
            'ok': True,
            'event_discord_webhook_url': '',
            'event_fluxer_webhook_url': '',
            'lfg_discord_webhook_url': '',
            'lfg_fluxer_webhook_url': '',
        })


@web_verified_required
@require_http_methods(['GET', 'POST'])
def api_community_lfg_delivery_status(request, community_id):
    """Owner-visible delivery health and manual retry for community LFGs."""
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True).first()
        if not community or _community_primary_row(db, community).owner_id != request.web_user.id:
            return JsonResponse({'error': 'Forbidden'}, status=403)
        community_ids = [row.id for row in _community_group_rows(db, community)]

        if request.method == 'POST':
            try:
                data = json.loads(request.body or b'{}')
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)
            job_id = safe_int(data.get('job_id'), default=None, min_val=1)
            if not job_id:
                return JsonResponse({'error': 'Delivery job is required'}, status=400)
            row = db.execute(text(
                "SELECT id,group_id,status FROM web_lfg_delivery_jobs "
                "WHERE id=:job_id AND community_id IN :community_ids LIMIT 1"
            ).bindparams(bindparam('community_ids', expanding=True)), {
                'job_id': job_id,
                'community_ids': community_ids,
            }).fetchone()
            if not row:
                return JsonResponse({'error': 'Delivery job not found'}, status=404)
            if row[2] == 'delivered':
                return JsonResponse({'ok': True, 'status': 'delivered', 'unchanged': True})
            db.execute(text(
                "UPDATE web_lfg_delivery_jobs SET status='pending',next_attempt_at=:now,"
                "last_error_code=NULL,last_error_message=NULL,locked_at=NULL,locked_by=NULL,"
                "updated_at=:now WHERE id=:job_id"
            ), {'now': int(time.time()), 'job_id': job_id})
            group_id = row[1]
            db.commit()
        else:
            group_id = None

    if request.method == 'POST':
        process_lfg_delivery_jobs(group_id=group_id)

    jobs = []
    for cid in community_ids:
        jobs.extend(lfg_delivery_summary(community_id=cid, limit=25)['jobs'])
    jobs.sort(key=lambda job: job.get('created_at') or 0, reverse=True)
    jobs = jobs[:25]
    counts = {}
    for job in jobs:
        counts[job['status']] = counts.get(job['status'], 0) + 1
    return JsonResponse({'ok': True, 'counts': counts, 'jobs': jobs})


@web_verified_required
@require_http_methods(['GET', 'PUT'])
def api_community_lfg_schemas(request, community_id):
    """Manage game-specific LFG questions without requiring a bot."""
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True).first()
        if not community or _community_primary_row(db, community).owner_id != request.web_user.id:
            return JsonResponse({'error': 'Forbidden'}, status=403)
        community_ids = [row.id for row in _community_group_rows(db, community)]

        if request.method == 'GET':
            rows = db.execute(text(
                "SELECT id,community_id,game_key,game_name,schema_version,schema_json,"
                "schema_checksum,source_type,source_ref,updated_at FROM web_lfg_community_game_schemas "
                "WHERE community_id IN :ids AND is_active=1 ORDER BY game_name"
            ).bindparams(bindparam('ids', expanding=True)), {'ids': community_ids}).fetchall()
            games = [{
                'id': row[0], 'community_id': row[1], 'game_key': row[2],
                'game_name': row[3], 'version': row[4],
                'schema': json.loads(row[5]), 'checksum': row[6],
                'source': row[7], 'source_ref': row[8], 'updated_at': row[9],
            } for row in rows]
            configured_keys = {game['game_key'] for game in games}
            defaults = db.execute(text(
                "SELECT id,game_key,game_name,schema_version,schema_json,schema_checksum,"
                "source_type,source_ref,updated_at FROM web_lfg_game_schemas "
                "WHERE is_active=1 ORDER BY game_name"
            )).fetchall()
            games.extend({
                'id': None, 'community_id': None, 'game_key': row[1],
                'game_name': row[2], 'version': row[3], 'schema': json.loads(row[4]),
                'checksum': row[5], 'source': 'questlog_default',
                'source_ref': row[7], 'updated_at': row[8],
            } for row in defaults if row[1] not in configured_keys)
            games.sort(key=lambda game: game['game_name'].casefold())
            return JsonResponse({'ok': True, 'definitions': {
                'member_fields': 'Questions each player answers about their own setup.',
                'group_fields': 'Details that describe the whole LFG once.',
                'roster_slots': 'Optional capacity buckets such as Tank or Breeder.',
            }, 'games': games})

        try:
            payload = json.loads(request.body or b'{}')
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)
        game_name = str(payload.get('game_name') or '').strip()[:200]
        if not game_name:
            return JsonResponse({'error': 'Game name is required'}, status=400)
        game_key = normalize_game_key(payload.get('game_key') or game_name)
        existing = db.execute(text(
            "SELECT id,schema_version,schema_json,schema_checksum FROM web_lfg_community_game_schemas "
            "WHERE community_id IN :ids AND game_key=:key LIMIT 1"
        ).bindparams(bindparam('ids', expanding=True)), {'ids': community_ids, 'key': game_key}).fetchone()
        requested_schema_id = safe_int(payload.get('schema_id'), default=None, min_val=1)
        base_checksum = str(payload.get('base_checksum') or '').strip()
        if existing and requested_schema_id != int(existing[0]):
            return JsonResponse({
                'error': (
                    f'{game_name} already has a community setup. Reload it before '
                    'saving or resetting so another game cannot be overwritten.'
                ),
                'code': 'lfg_schema_selection_changed',
            }, status=409)
        if not existing and requested_schema_id:
            return JsonResponse({
                'error': 'That game setup changed or was removed. Reload before continuing.',
                'code': 'lfg_schema_selection_changed',
            }, status=409)
        if existing and base_checksum and base_checksum != str(existing[3]):
            return JsonResponse({
                'error': (
                    f'{game_name} changed after you opened it. Reload the setup before '
                    'saving so newer changes are not lost.'
                ),
                'code': 'lfg_schema_version_changed',
            }, status=409)
        now = int(time.time())

        if payload.get('action') == 'reset':
            if existing:
                db.execute(text(
                    "INSERT INTO web_lfg_schema_revisions "
                    "(schema_scope,source_schema_id,schema_version,schema_json,schema_checksum,change_reason,archived_at) "
                    "VALUES ('community',:id,:version,:schema,:checksum,'Reset to QuestLog default',:now)"
                ), {'id': existing[0], 'version': existing[1], 'schema': existing[2], 'checksum': existing[3], 'now': now})
                db.execute(text(
                    "UPDATE web_lfg_community_game_schemas SET is_active=0,updated_at=:now WHERE id=:id"
                ), {'id': existing[0], 'now': now})
                db.commit()
            return JsonResponse({'ok': True, 'reset': bool(existing)})

        try:
            schema = validate_lfg_schema(payload.get('schema') or {})
        except (LFGSchemaError, TypeError, ValueError) as error:
            return JsonResponse({'error': public_validation_message(error, 'Invalid request details.')}, status=400)
        version = int(existing[1] + 1) if existing else 1
        schema['version'] = version
        schema_json = canonical_lfg_schema_json(schema)
        checksum = lfg_schema_checksum(schema)
        if existing:
            db.execute(text(
                "INSERT INTO web_lfg_schema_revisions "
                "(schema_scope,source_schema_id,schema_version,schema_json,schema_checksum,change_reason,archived_at) "
                "VALUES ('community',:id,:version,:schema,:checksum,'Community owner updated LFG setup',:now)"
            ), {'id': existing[0], 'version': existing[1], 'schema': existing[2], 'checksum': existing[3], 'now': now})
            db.execute(text(
                "UPDATE web_lfg_community_game_schemas SET game_name=:name,schema_version=:version,"
                "schema_json=:schema,schema_checksum=:checksum,source_type='community_owner',"
                "migration_notes=NULL,is_active=1,updated_at=:now WHERE id=:id"
            ), {'id': existing[0], 'name': game_name, 'version': version,
                'schema': schema_json, 'checksum': checksum, 'now': now})
            schema_id = existing[0]
        else:
            result = db.execute(text(
                "INSERT INTO web_lfg_community_game_schemas "
                "(community_id,game_key,game_name,schema_version,schema_json,schema_checksum,"
                "source_type,source_ref,is_active,created_at,updated_at) VALUES "
                "(:community,:key,:name,:version,:schema,:checksum,'community_owner','QuestLog community settings',1,:now,:now)"
            ), {'community': community.id, 'key': game_key, 'name': game_name,
                'version': version, 'schema': schema_json, 'checksum': checksum, 'now': now})
            schema_id = result.lastrowid
        db.commit()
        return JsonResponse({'ok': True, 'id': schema_id, 'game_key': game_key,
                             'version': version, 'checksum': checksum, 'schema': schema})


@add_web_user_context
@require_http_methods(['GET'])
def api_lfg_resolved_schema(request):
    """Return the same resolved LFG setup used by website and platform clients."""
    game_name = str(request.GET.get('game_name') or '').strip()[:200]
    if not game_name:
        return JsonResponse({'error': 'game_name is required'}, status=400)
    community_id = safe_int(request.GET.get('community_id'), default=None, min_val=1)
    with get_db_session() as db:
        resolved = resolve_lfg_schema(db, game_name, community_id)
    return JsonResponse({
        'ok': True, 'game_key': resolved.game_key, 'schema': resolved.schema,
        'checksum': resolved.checksum, 'resolved_from': resolved.resolved_from,
        'source_schema_id': resolved.source_schema_id,
    })


@add_web_user_context
@require_http_methods(['GET', 'POST'])
def api_community_connections(request, community_id):
    """
    GET  - list active connections + pending requests for this community
    POST - send a connection request (action='request', target_id=X)
           or respond to a request (action='accept'|'decline', connection_id=X)
           or disconnect (action='disconnect', connection_id=X)
    """
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True, is_banned=False).first()
        if not community:
            return JsonResponse({'error': 'Not found'}, status=404)

        source_rows = _community_group_rows(db, community)
        source_ids = [row.id for row in source_rows]
        source_primary = _community_primary_row(db, community)
        user_id = request.web_user.id if request.web_user else None
        is_owner = bool(user_id and source_primary.owner_id == user_id)
        now = int(time.time())

        if request.method == 'GET':
            from sqlalchemy import or_
            rows = db.query(WebCommunityConnection).filter(
                or_(
                    WebCommunityConnection.requester_id.in_(source_ids),
                    WebCommunityConnection.recipient_id.in_(source_ids),
                ),
                WebCommunityConnection.status.in_(['active', 'pending']),
            ).all()

            def _community_summary(c):
                return {
                    'id': c.id,
                    'name': c.name,
                    'slug': _community_slug(c.name),
                    'icon_url': c.icon_url or '',
                    'platform': c.platform.value,
                    'member_count': c.member_count or 0,
                    'short_description': c.short_description or '',
                    'activity_level': c.activity_level or 'unknown',
                }

            active, pending_in, pending_out = [], [], []
            seen = set()
            for row in rows:
                is_requester = row.requester_id in source_ids
                partner_id = row.recipient_id if is_requester else row.requester_id
                partner = db.query(WebCommunity).filter_by(id=partner_id).first()
                if not partner:
                    continue
                partner = _community_primary_row(db, partner)
                partner_key = partner.community_group_id or partner.id
                dedupe_key = (row.status, partner_key, is_requester)
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                entry = {
                    'connection_id': row.id,
                    'community': _community_summary(partner),
                    'connected_since': row.updated_at,
                }
                if row.status == 'active':
                    active.append(entry)
                elif row.status == 'pending':
                    if is_requester:
                        pending_out.append(entry)
                    else:
                        pending_in.append({**entry, 'requested_by': row.requested_by})

            return JsonResponse({
                'active': active,
                'pending_in': pending_in if is_owner else [],
                'pending_out': pending_out if is_owner else [],
                'is_owner': is_owner,
            })

        # Write actions - owner only
        if not is_owner:
            return JsonResponse({'error': 'Owner only'}, status=403)

        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        action = data.get('action')

        if action == 'request':
            target_id = safe_int(data.get('target_id'), 0, 1)
            if not target_id:
                return JsonResponse({'error': 'Invalid target'}, status=400)
            target = db.query(WebCommunity).filter_by(id=target_id, is_active=True, is_banned=False).first()
            if not target:
                return JsonResponse({'error': 'Community not found'}, status=404)
            target_rows = _community_group_rows(db, target)
            target_ids = [row.id for row in target_rows]
            if set(source_ids) & set(target_ids):
                return JsonResponse({'error': 'Cannot connect a community to itself'}, status=400)
            target_primary = _community_primary_row(db, target)
            from sqlalchemy import or_
            existing = db.query(WebCommunityConnection).filter(
                or_(
                    (WebCommunityConnection.requester_id.in_(source_ids)) & (WebCommunityConnection.recipient_id.in_(target_ids)),
                    (WebCommunityConnection.requester_id.in_(target_ids)) & (WebCommunityConnection.recipient_id.in_(source_ids)),
                )
            ).first()
            if existing:
                if existing.status == 'active':
                    return JsonResponse({'error': 'Already connected'}, status=400)
                if existing.status == 'pending':
                    return JsonResponse({'error': 'Request already pending'}, status=400)
                # declined - allow re-request by resetting
                existing.status = 'pending'
                existing.requester_id = source_primary.id
                existing.recipient_id = target_primary.id
                existing.requested_by = user_id
                existing.updated_at = now
                db.commit()
                return JsonResponse({'ok': True, 'connection_id': existing.id})

            conn = WebCommunityConnection(
                requester_id=source_primary.id,
                recipient_id=target_primary.id,
                status='pending',
                requested_by=user_id,
                created_at=now,
                updated_at=now,
            )
            db.add(conn)
            db.commit()
            return JsonResponse({'ok': True, 'connection_id': conn.id})

        if action in ('accept', 'decline', 'disconnect'):
            connection_id = safe_int(data.get('connection_id'), 0, 1)
            conn = db.query(WebCommunityConnection).filter_by(id=connection_id).first()
            if not conn:
                return JsonResponse({'error': 'Not found'}, status=404)
            # Must be a party to this connection
            if conn.requester_id not in source_ids and conn.recipient_id not in source_ids:
                return JsonResponse({'error': 'Forbidden'}, status=403)

            if action == 'accept':
                if conn.recipient_id not in source_ids:
                    return JsonResponse({'error': 'Only the recipient can accept'}, status=403)
                conn.status = 'active'
                conn.updated_at = now
            elif action == 'decline':
                conn.status = 'declined'
                conn.updated_at = now
            elif action == 'disconnect':
                db.delete(conn)

            db.commit()
            return JsonResponse({'ok': True})

        return JsonResponse({'error': 'Unknown action'}, status=400)


@add_web_user_context
@require_http_methods(['GET'])
def api_community_network_feed(request, community_id):
    """Return recent wall posts, upcoming events, and open LFGs from connected communities."""
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id, is_active=True, is_banned=False).first()
        if not community:
            return JsonResponse({'error': 'Not found'}, status=404)

        source_ids = _community_group_ids(db, community)
        from sqlalchemy import or_
        connections = db.query(WebCommunityConnection).filter(
            or_(
                WebCommunityConnection.requester_id.in_(source_ids),
                WebCommunityConnection.recipient_id.in_(source_ids),
            ),
            WebCommunityConnection.status == 'active',
        ).all()

        if not connections:
            return JsonResponse({'partners': []})

        partner_rows = []
        seen_partner_groups = set()
        for connection in connections:
            partner_id = connection.recipient_id if connection.requester_id in source_ids else connection.requester_id
            partner = db.query(WebCommunity).filter_by(id=partner_id, is_active=True).first()
            if not partner:
                continue
            partner = _community_primary_row(db, partner)
            partner_key = partner.community_group_id or partner.id
            if partner_key in seen_partner_groups:
                continue
            seen_partner_groups.add(partner_key)
            partner_rows.append(partner)

        user_id = request.web_user.id if request.web_user else None
        now = int(time.time())
        cutoff_posts = now - 7 * 86400  # last 7 days of posts
        cutoff_events = now - 7200       # events up to 2h past

        result = []
        for partner in partner_rows:
            pid = partner.id
            partner_ids = _community_group_ids(db, partner)

            # Last 5 wall posts
            posts = db.query(WebCommunityPost).filter(
                WebCommunityPost.community_id.in_(partner_ids),
                WebCommunityPost.is_deleted == False,
                WebCommunityPost.created_at >= cutoff_posts,
            ).order_by(WebCommunityPost.created_at.desc()).limit(5).all()

            def _post_dict(p):
                a = p.author
                return {
                    'id': p.id,
                    'content': p.content or '',
                    'media_url': p.media_url or '',
                    'media_type': p.media_type or '',
                    'game_tag_name': p.game_tag_name or '',
                    'created_at': p.created_at,
                    'author_username': a.username if a else '',
                    'author_display_name': (a.display_name or a.username) if a else '',
                    'author_avatar': a.avatar_url or '' if a else '',
                    'like_count': p.like_count,
                }

            # Upcoming events
            events = db.query(WebCommunityEvent).filter(
                WebCommunityEvent.community_id.in_(partner_ids),
                WebCommunityEvent.is_cancelled == False,
                WebCommunityEvent.starts_at >= cutoff_events,
            ).order_by(WebCommunityEvent.starts_at.asc()).limit(3).all()

            def _event_dict(e):
                return {
                    'id': e.id,
                    'title': e.title,
                    'game_tag_name': e.game_tag_name or '',
                    'starts_at': e.starts_at,
                    'duration_mins': e.duration_mins,
                    'rsvp_going': e.rsvp_going,
                    'rsvp_maybe': e.rsvp_maybe,
                }

            # Open LFG groups
            lfgs = db.query(WebLFGGroup).filter(
                WebLFGGroup.community_id.in_(partner_ids),
                WebLFGGroup.is_closed == False,
            ).order_by(WebLFGGroup.created_at.desc()).limit(3).all()

            def _lfg_dict(g):
                return {
                    'public_id': g.public_id,
                    'game_name': g.game_name or '',
                    'description': (g.description or '')[:120],
                    'current_size': g.current_size,
                    'max_size': g.max_size,
                }

            result.append({
                'community': {
                    'id': partner.id,
                    'name': partner.name,
                    'slug': _community_slug(partner.name),
                    'icon_url': partner.icon_url or '',
                    'platform': partner.platform.value,
                },
                'posts': [_post_dict(p) for p in posts],
                'events': [_event_dict(e) for e in events],
                'lfgs': [_lfg_dict(g) for g in lfgs],
            })

        return JsonResponse({'partners': result})


@add_web_user_context
@require_http_methods(['GET'])
def api_community_search(request):
    """Search communities by name for connection requests."""
    q = (request.GET.get('q') or '').strip()
    exclude_id = safe_int(request.GET.get('exclude'), 0)
    if len(q) < 2:
        return JsonResponse({'communities': []})
    with get_db_session() as db:
        excluded = db.query(WebCommunity).filter_by(id=exclude_id).first() if exclude_id else None
        excluded_ids = set(_community_group_ids(db, excluded)) if excluded else set()
        candidates = db.query(WebCommunity).filter(
            WebCommunity.name.ilike(f'%{q}%'),
            WebCommunity.is_active == True,
            WebCommunity.is_banned == False,
            WebCommunity.allow_discovery == True,
        ).order_by(WebCommunity.member_count.desc()).limit(32).all()

        results = []
        seen_groups = set()
        for candidate in candidates:
            if candidate.id in excluded_ids:
                continue
            primary = _community_primary_row(db, candidate)
            group_key = primary.community_group_id or f'name:{_community_slug(primary.name)}'
            if group_key in seen_groups:
                continue
            seen_groups.add(group_key)
            results.append(primary)
            if len(results) >= 8:
                break
        return JsonResponse({'communities': [
            {
                'id': c.id,
                'name': c.name,
                'slug': _community_slug(c.name),
                'icon_url': c.icon_url or '',
                'platform': c.platform.value,
                'member_count': c.member_count or 0,
                'short_description': c.short_description or '',
            }
            for c in results
        ]})


@ratelimit(key='user_or_ip', rate='30/h', method='POST', block=True)
@add_web_user_context
def api_creators(request):
    """API: List creators (GET) or save creator profile (POST).
    GET is intentionally public (no login required) - discovery is open browsing.
    POST requires login (enforced below via request.web_user check)."""
    if request.method == 'POST':
        if not request.web_user:
            return JsonResponse({'error': 'Login required'}, status=401)
        if not request.web_user.email_verified:
            return JsonResponse({
                'error': 'Please verify your email before managing a creator page.',
                'code': 'verify_email',
            }, status=403)

        try:
            data = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        display_name = (data.get('display_name') or '').strip()
        if not display_name or len(display_name) > 100:
            return JsonResponse({'error': 'Display name is required (max 100 chars)'}, status=400)

        allowed_categories = {
            'Streamer', 'Video Creator', 'Guide Maker', 'Build Creator',
            'Mod Creator', 'Community Host', 'Variety Creator',
        }
        categories = data.get('categories') or []
        if not isinstance(categories, list):
            return JsonResponse({'error': 'Creator types must be a list'}, status=400)
        categories = [
            str(value).strip() for value in categories
            if str(value).strip() in allowed_categories
        ][:7]

        games = data.get('games') or []
        if not isinstance(games, list):
            return JsonResponse({'error': 'Games must be a list'}, status=400)
        clean_games = []
        seen_games = set()
        for value in games:
            game = public_game_label(value)[:100]
            key = game.casefold()
            if game and key not in seen_games:
                clean_games.append(game)
                seen_games.add(key)
            if len(clean_games) >= 12:
                break

        now = int(time.time())
        with get_db_session() as db:
            profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
            if not profile:
                profile = WebCreatorProfile(
                    user_id=request.web_user.id,
                    display_name=display_name,
                    allow_discovery=bool(data.get('allow_discovery', False)),
                    created_at=now,
                    updated_at=now,
                )
                db.add(profile)
            else:
                profile.display_name = display_name
                profile.updated_at = now

            profile.bio = (data.get('bio') or '')[:2000]
            profile.avatar_url = _validate_creator_url(data.get('avatar_url'), allow_media=True)
            profile.banner_url = _validate_creator_url(data.get('banner_url'), allow_media=True)
            profile.categories = json.dumps(categories)
            profile.games = json.dumps(clean_games)
            # Only update social URLs if not OAuth-connected (OAuth sets these automatically)
            if not profile.twitch_user_id:
                if 'twitch_url' in data:
                    twitch_url_val = _validate_creator_url(data.get('twitch_url'), ('twitch.tv',))
                    profile.twitch_url = twitch_url_val
                    # Keep web_users.twitch_username in sync so live detection works
                    if twitch_url_val:
                        extracted = twitch_url_val.rstrip('/').split('/')[-1]
                        db.query(WebUser).filter_by(id=profile.user_id).update({'twitch_username': extracted})
                    else:
                        db.query(WebUser).filter_by(id=profile.user_id).update({'twitch_username': None})
                elif not profile.twitch_url:
                    inherited_twitch = (request.web_user.twitch_username or '').strip()
                    if re.fullmatch(r'[A-Za-z0-9_]{1,25}', inherited_twitch):
                        profile.twitch_url = f'https://twitch.tv/{inherited_twitch}'
            if not profile.youtube_channel_id:
                if 'youtube_url' in data:
                    profile.youtube_url = _validate_creator_url(data.get('youtube_url'), ('youtube.com', 'youtu.be'))
                elif not profile.youtube_url:
                    inherited_youtube = (request.web_user.youtube_channel_name or '').strip().lstrip('@')
                    if re.fullmatch(r'[A-Za-z0-9._-]{1,100}', inherited_youtube):
                        profile.youtube_url = f'https://youtube.com/@{inherited_youtube}'
            profile.kick_url = _validate_creator_url(data.get('kick_url'), ('kick.com',))
            profile.twitter_url = _validate_creator_url(data.get('twitter_url'), ('twitter.com', 'x.com'))
            profile.bluesky_url = _validate_creator_url(data.get('bluesky_url'), ('bsky.app', 'bsky.social', 'bluesky.social'))
            profile.tiktok_url = _validate_creator_url(data.get('tiktok_url'), ('tiktok.com',))
            profile.instagram_url = _validate_creator_url(data.get('instagram_url'), ('instagram.com',))
            profile.facebook_url = _validate_creator_url(data.get('facebook_url'), ('facebook.com',))
            profile.website_url = _validate_creator_url(data.get('website_url'))
            profile.discord_url = _validate_creator_url(data.get('discord_url'), ('discord.gg', 'discord.com'))
            profile.valor_url = _validate_creator_url(
                data.get('valor_url') or data.get('valour_url'),
                ('valour.gg', 'valor.gg'),
            )
            profile.fluxer_url = _validate_creator_url(data.get('fluxer_url'), ('fluxer.gg',))
            profile.kloak_url = _validate_creator_url(data.get('kloak_url'), ('kloak.app',))
            profile.teamspeak_url = _validate_creator_url(data.get('teamspeak_url'), ('teamspeak.com',))
            profile.revolt_url = _validate_creator_url(data.get('revolt_url'), ('stoat.chat', 'stoat.gg', 'revolt.chat'))
            profile.root_url = _validate_creator_url(data.get('root_url'), ('rootapp.gg', 'root.gg'))
            # Extract kick slug from URL for live status checks
            kick_url = profile.kick_url or ''
            profile.kick_slug = (
                urlsplit(kick_url).path.rstrip('/').rsplit('/', 1)[-1] or None
                if kick_url else None
            )
            profile.allow_discovery = bool(data.get('allow_discovery', True))
            profile.show_steam_on_profile = bool(data.get('show_steam_on_profile', False))

            # Stream schedule
            raw_schedule = data.get('stream_schedule')
            if raw_schedule is not None:
                if isinstance(raw_schedule, list):
                    # Validate each slot: {day: 0-6, start: "HH:MM", end: "HH:MM"}
                    import re as _re
                    TIME_RE = _re.compile(r'^\d{2}:\d{2}$')
                    clean = []
                    for slot in raw_schedule[:14]:
                        if not isinstance(slot, dict):
                            continue
                        day = safe_int(slot.get('day'), None)
                        start = (slot.get('start') or '').strip()
                        end = (slot.get('end') or '').strip()
                        valid_times = False
                        if TIME_RE.match(start) and TIME_RE.match(end):
                            start_hour, start_minute = map(int, start.split(':'))
                            end_hour, end_minute = map(int, end.split(':'))
                            valid_times = (
                                0 <= start_hour <= 23
                                and 0 <= start_minute <= 59
                                and 0 <= end_hour <= 23
                                and 0 <= end_minute <= 59
                            )
                        if day is not None and 0 <= day <= 6 and valid_times:
                            clean.append({'day': day, 'start': start, 'end': end})
                    profile.stream_schedule = json.dumps(clean) if clean else None
                else:
                    profile.stream_schedule = None

            tz = (data.get('stream_timezone') or '').strip()[:50]
            if tz:
                import zoneinfo
                try:
                    zoneinfo.ZoneInfo(tz)  # validate
                    profile.stream_timezone = tz
                except Exception:
                    pass
            elif data.get('stream_timezone') == '':
                profile.stream_timezone = None

            db.commit()

            return JsonResponse({'success': True, 'id': profile.id})

    # GET: list creators - live first, then COTW/COTM, then by follower count
    with get_db_session() as db:
        from sqlalchemy.orm import aliased
        Community = aliased(WebCommunity)
        viewer_games = set()
        if request.web_user:
            viewer_game_rows = db.query(WebUserGame.name).filter(
                WebUserGame.web_user_id == request.web_user.id,
            ).all()
            viewer_games = {
                row[0].strip().casefold() for row in viewer_game_rows if row[0]
            }
        rows = db.query(WebCreatorProfile, WebUser, Community).join(
            WebUser, WebUser.id == WebCreatorProfile.user_id
        ).outerjoin(
            Community, Community.id == WebUser.primary_community_id
        ).filter(
            WebCreatorProfile.allow_discovery == True,
            WebUser.allow_discovery == True,
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
        ).order_by(
            WebUser.is_live.desc(),
            WebCreatorProfile.is_current_cotm.desc(),
            WebCreatorProfile.is_current_cotw.desc(),
            WebCreatorProfile.follower_count.desc(),
        ).limit(50).all()

        _STABLE_CDN = ('https://static-cdn.jtvnw.net/', 'https://yt3.', 'https://yt3.ggpht.')
        def _resolve_avatar(
            creator_avatar,
            user_avatar,
            twitch_avatar=None,
            youtube_avatar=None,
        ):
            """Prefer durable local uploads, then approved creator CDN images."""
            for candidate in (creator_avatar, user_avatar):
                if candidate and candidate.startswith('/media/'):
                    return candidate
            for candidate in (creator_avatar, twitch_avatar, youtube_avatar):
                if candidate and any(
                    candidate.startswith(cdn) for cdn in _STABLE_CDN
                ):
                    return candidate
            return None

        def _resolve_banner(banner_url):
            """Do not send known hotlink-blocked Fluxer attachments to browsers."""
            banner_url = _validate_creator_url(banner_url, allow_media=True)
            if not banner_url or banner_url.startswith('/media/'):
                return banner_url
            try:
                from urllib.parse import urlparse
                host = (urlparse(banner_url).hostname or '').lower()
            except (TypeError, ValueError):
                return None
            if host == 'fluxerusercontent.com' or host.endswith('.fluxerusercontent.com'):
                return None
            return banner_url

        data = []
        for c, u, comm in rows:
            try:
                creator_categories = json.loads(c.categories or '[]')
                if not isinstance(creator_categories, list):
                    creator_categories = []
            except (TypeError, ValueError):
                creator_categories = []
            try:
                creator_games = json.loads(c.games or '[]')
                if not isinstance(creator_games, list):
                    creator_games = []
                else:
                    creator_games = [
                        public_game_label(game) for game in creator_games
                    ]
            except (TypeError, ValueError):
                creator_games = []
            shared_games = [
                game for game in creator_games
                if str(game).strip().casefold() in viewer_games
            ]
            data.append({
            'id': c.id,
            'username': u.username,
            'display_name': c.display_name,
            'bio': c.bio,
            'avatar_url': _resolve_avatar(
                c.avatar_url,
                u.avatar_url,
                c.twitch_avatar_url,
                c.youtube_avatar_url,
            ),
            'avatar_identity': {
                'border': u.profile_avatar_border,
                'glow': u.profile_avatar_glow,
                'border_width': u.profile_avatar_border_width,
                'glow_strength': u.profile_avatar_glow_strength,
            } if u.profile_avatar_border else None,
            'banner_url': _resolve_banner(c.banner_url),
            'twitch_url': _validate_creator_url(c.twitch_url, ('twitch.tv',)),
            'youtube_url': _validate_creator_url(c.youtube_url, ('youtube.com', 'youtu.be')),
            'kick_url': _validate_creator_url(c.kick_url, ('kick.com',)),
            'tiktok_url': _validate_creator_url(c.tiktok_url, ('tiktok.com',)),
            'twitter_url': _validate_creator_url(c.twitter_url, ('twitter.com', 'x.com')),
            'instagram_url': _validate_creator_url(c.instagram_url, ('instagram.com',)),
            'facebook_url': _validate_creator_url(c.facebook_url, ('facebook.com',)),
            'bluesky_url': _validate_creator_url(c.bluesky_url, ('bsky.app', 'bsky.social', 'bluesky.social')),
            'website_url': _validate_creator_url(c.website_url),
            'discord_url': _validate_creator_url(c.discord_url, ('discord.gg', 'discord.com')),
            'fluxer_url': _validate_creator_url(c.fluxer_url, ('fluxer.gg',)),
            'root_url': _validate_creator_url(c.root_url, ('rootapp.gg', 'root.gg')),
            'kick_follower_count': c.kick_follower_count or 0,
            'categories': creator_categories,
            'games': creator_games,
            'shared_games': shared_games,
            'is_verified': c.is_verified,
            'follower_count': u.follower_count or c.follower_count or 0,
            'twitch_follower_count': c.twitch_follower_count or 0,
            'youtube_subscriber_count': c.youtube_subscriber_count or 0,
            'is_current_cotw': c.is_current_cotw,
            'is_current_cotm': c.is_current_cotm,
            'is_live': bool(u.is_live),
            'live_platform': u.live_platform or '',
            'live_title': u.live_title or '',
            'live_url': _validate_creator_url(u.live_url) or '',
            # Rich card extras
            'current_game': u.current_game or '',
            'current_game_appid': u.current_game_appid or 0,
            'show_steam_on_profile': bool(c.show_steam_on_profile),
            'stream_schedule': json.loads(c.stream_schedule) if c.stream_schedule else [],
            'stream_timezone': c.stream_timezone or '',
            'primary_community_name': comm.name if comm else '',
            'primary_community_platform': comm.platform.value if comm else '',
            'primary_community_icon_url': comm.icon_url or '' if comm else '',
            'latest_youtube_video_id': c.latest_youtube_video_id or '',
            'latest_youtube_video_title': c.latest_youtube_video_title or '',
            'latest_youtube_thumbnail_url': c.latest_youtube_thumbnail_url or '',
            'latest_youtube_video_published_at': c.latest_youtube_video_published_at or 0,
            'latest_stream_title': c.latest_stream_title or '',
            'latest_stream_thumbnail_url': c.latest_stream_thumbnail_url or '',
            'latest_stream_platform': c.latest_stream_platform or '',
            'latest_stream_ended_at': c.latest_stream_ended_at or 0,
        })

    return JsonResponse({'creators': data})


@add_web_user_context
def api_games(request):
    """Return the game catalog plus privacy-safe QuestLog activity signals.

    Steam discovery is one source, not the catalog boundary. A game explicitly
    added by a discoverable member must also be able to appear in Play Together.
    """
    with get_db_session() as db:
        ADULT_TAGS = [
            'Sexual Content', 'Adult Only Sexual Content',
            'Frequent Nudity or Sexual Content', 'Hentai', 'Eroge',
            'Explicit Sexual Content',
        ]
        from sqlalchemy import and_
        tag_filters = [~WebFoundGame.genres.ilike(f'%{tag}%') for tag in ADULT_TAGS]
        found_games = (
            db.query(WebFoundGame)
            .filter(WebFoundGame.is_hidden == False)
            .filter(and_(*tag_filters))
            .order_by(WebFoundGame.found_at.desc())
            .all()
        )

        normalized_name = _normalized_discovery_game_name

        def json_list(value):
            try:
                parsed = json.loads(value or '[]')
            except (TypeError, ValueError):
                return []
            return parsed if isinstance(parsed, list) else []

        def identity(steam_app_id, igdb_id, name):
            if steam_app_id:
                return f'steam:{steam_app_id}'
            if igdb_id:
                return f'igdb:{igdb_id}'
            return f'name:{normalized_name(name)}'

        catalog = {}
        steam_keys = {}
        igdb_keys = {}
        name_keys = {}

        for game in found_games:
            key = identity(game.steam_app_id, game.igdb_id, game.name)
            artwork_is_stale = bool(
                game.steam_app_id
                and (
                    not game.header_url
                    or is_legacy_steam_header_url(game.header_url)
                    or not game.updated_at
                    or int(time.time()) - int(game.updated_at) > STEAM_ARTWORK_REFRESH_SECONDS
                )
            )
            catalog[key] = {
                'id': f'found-{game.id}',
                'catalog_key': key,
                'name': game.name,
                'cover_url': normalize_game_artwork_url(
                    game.cover_url,
                    game.steam_app_id,
                    name=game.name,
                ),
                'header_url': normalize_game_artwork_url(
                    game.header_url,
                    game.steam_app_id,
                    landscape=True,
                ),
                'steam_app_id': game.steam_app_id,
                'igdb_id': game.igdb_id,
                'steam_url': canonical_steam_store_url(game.steam_url),
                'igdb_url': getattr(game, 'igdb_url', None),
                'summary': game.summary,
                'release_date': game.release_date,
                'developer': game.developer,
                'price': game.price,
                'review_score': game.review_score,
                'review_count': game.review_count,
                'steam_tags': json.loads(game.steam_tags or '[]'),
                'genres': json.loads(game.genres or '[]'),
                'platforms': json.loads(game.platforms or '[]'),
                'console_platforms': json.loads(
                    getattr(game, 'console_platforms', None) or '[]'
                ),
                'is_featured': bool(game.is_featured),
                'is_fresh_find': True,
                'search_config_id': game.search_config_id,
                'found_at': game.found_at,
                'artwork_needs_refresh': artwork_is_stale,
            }
            if game.steam_app_id:
                steam_keys[game.steam_app_id] = key
            if game.igdb_id:
                igdb_keys[game.igdb_id] = key
            name_keys[normalized_name(game.name)] = key

        adult_app_ids = {
            row[0] for row in db.query(WebSteamAppTag.app_id).filter(
                WebSteamAppTag.tag_name.in_(ADULT_TAGS),
            ).distinct().all()
        }

        public_users = db.query(WebUser).filter(
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
            WebUser.allow_discovery == True,
        ).all()
        public_user_map = {user.id: user for user in public_users}
        public_user_ids = list(public_user_map)
        library_rows = (
            db.query(WebUserGame)
            .filter(WebUserGame.web_user_id.in_(public_user_ids))
            .all()
            if public_user_ids else []
        )
        library_steam_ids = {
            row.steam_app_id for row in library_rows if row.steam_app_id
        }
        steam_artwork_records = {
            row.steam_app_id: row
            for row in db.query(WebFoundGame).filter(
                WebFoundGame.steam_app_id.in_(library_steam_ids)
            ).all()
        } if library_steam_ids else {}

        viewer_rows = []
        viewer_id = request.web_user.id if request.web_user else None
        if viewer_id:
            viewer_rows = db.query(WebUserGame).filter(
                WebUserGame.web_user_id == viewer_id,
            ).all()

        def resolve_key(row):
            if row.steam_app_id and row.steam_app_id in steam_keys:
                return steam_keys[row.steam_app_id]
            if row.igdb_id and row.igdb_id in igdb_keys:
                return igdb_keys[row.igdb_id]
            name_key = normalized_name(row.name)
            if name_key in name_keys:
                return name_keys[name_key]
            return identity(row.steam_app_id, row.igdb_id, row.name)

        def ensure_member_game(row):
            key = resolve_key(row)
            if key in catalog:
                return key
            if row.steam_app_id and row.steam_app_id in adult_app_ids:
                return None
            artwork = steam_artwork_records.get(row.steam_app_id)
            artwork_updated_at = int(getattr(artwork, 'updated_at', 0) or 0)
            artwork_header = getattr(artwork, 'header_url', None)
            catalog[key] = {
                'id': f'library-{row.id}',
                'catalog_key': key,
                'name': row.name,
                'cover_url': normalize_game_artwork_url(
                    row.cover_url,
                    row.steam_app_id,
                    name=row.name,
                ),
                'header_url': normalize_game_artwork_url(
                    artwork_header,
                    row.steam_app_id,
                    landscape=True,
                ),
                'steam_app_id': row.steam_app_id,
                'igdb_id': row.igdb_id,
                'steam_url': (
                    f'https://store.steampowered.com/app/{row.steam_app_id}/'
                    if row.steam_app_id else None
                ),
                'igdb_url': None,
                'summary': getattr(artwork, 'summary', None),
                'release_date': getattr(artwork, 'release_date', None),
                'developer': getattr(artwork, 'developer', None),
                'price': getattr(artwork, 'price', None),
                'review_score': getattr(artwork, 'review_score', None),
                'review_count': getattr(artwork, 'review_count', 0) or 0,
                'steam_tags': json_list(getattr(artwork, 'steam_tags', None)),
                'genres': json_list(getattr(artwork, 'genres', None)),
                'platforms': (
                    json_list(getattr(artwork, 'platforms', None))
                    or ([row.platform] if row.platform else [])
                ),
                'console_platforms': json_list(
                    getattr(artwork, 'console_platforms', None)
                ),
                'is_featured': False,
                'is_fresh_find': False,
                'search_config_id': None,
                'found_at': row.updated_at or row.added_at,
                'artwork_needs_refresh': bool(
                    row.steam_app_id
                    and (
                        not artwork_header
                        or is_legacy_steam_header_url(artwork_header)
                        or not artwork_updated_at
                        or int(time.time()) - artwork_updated_at > STEAM_ARTWORK_REFRESH_SECONDS
                    )
                ),
            }
            if row.steam_app_id:
                steam_keys[row.steam_app_id] = key
            if row.igdb_id:
                igdb_keys[row.igdb_id] = key
            name_keys[normalized_name(row.name)] = key
            return key

        status_users = {}
        play_together_members = {}
        for row in library_rows:
            key = ensure_member_game(row)
            if not key:
                continue
            status_users.setdefault(key, {}).setdefault(row.status, set()).add(
                row.web_user_id
            )
            if row.status == 'play_together':
                play_together_members.setdefault(key, {})[row.web_user_id] = (
                    public_user_map[row.web_user_id]
                )

        viewer_by_key = {}
        for row in viewer_rows:
            key = ensure_member_game(row)
            if key:
                viewer_by_key[key] = row

        active_lfg_groups = db.query(WebLFGGroup).filter(
            WebLFGGroup.status.in_(['open', 'full']),
            WebLFGGroup.allow_network_discovery == True,
        ).order_by(WebLFGGroup.created_at.desc()).all()

        lfg_by_key = {}
        for group in active_lfg_groups:
            key = _discovery_lfg_catalog_key(
                group.game_name,
                group.game_id,
                igdb_keys,
                name_keys,
            )
            if key is None:
                try:
                    group_igdb_id = int(group.game_id) if group.game_id else None
                except (TypeError, ValueError):
                    group_igdb_id = None
                key = identity(None, group_igdb_id, group.game_name)
                if key not in catalog:
                    catalog[key] = {
                        'id': f'lfg-{group.id}',
                        'catalog_key': key,
                        'name': group.game_name,
                        'cover_url': normalize_game_artwork_url(
                            group.game_image_url, name=group.game_name,
                        ),
                        'header_url': '',
                        'steam_app_id': None,
                        'igdb_id': group_igdb_id,
                        'steam_url': None,
                        'igdb_url': None,
                        'summary': None,
                        'release_date': None,
                        'developer': None,
                        'price': None,
                        'review_score': None,
                        'review_count': 0,
                        'steam_tags': [],
                        'genres': [],
                        'platforms': [],
                        'console_platforms': [],
                        'is_featured': False,
                        'is_fresh_find': False,
                        'is_lfg_only': True,
                        'search_config_id': None,
                        'found_at': group.created_at,
                        'artwork_needs_refresh': False,
                    }
                    if group_igdb_id:
                        igdb_keys[group_igdb_id] = key
                    name_keys[normalized_name(group.game_name)] = key
            lfg_by_key.setdefault(key, []).append(group)

        # A community may have one row per connected platform. Treat rows in
        # the same unified group as one community so Discord and Fluxer do not
        # produce duplicate chips. Older ungrouped rows are deduplicated by
        # normalized display name.
        from app.communities_social.gamer_hubs import community_discovery_games

        communities_by_name = {}
        community_rows = db.query(WebCommunity).filter(
            WebCommunity.allow_discovery == True,
            WebCommunity.is_active == True,
            WebCommunity.is_banned == False,
            WebCommunity.network_status == 'approved',
        ).all()
        for community_group in group_logical_communities(community_rows):
            community = representative_community(community_group)
            community_games = []
            for connection in community_group:
                community_games.extend(community_discovery_games(db, connection))
            for community_game in community_games:
                if isinstance(community_game, dict):
                    community_game = (
                        community_game.get('name') or community_game.get('title')
                    )
                if not isinstance(community_game, str):
                    continue
                game_key = normalized_name(community_game)
                community_key = logical_community_key(community)
                community_bucket = communities_by_name.setdefault(game_key, {})
                community_bucket[community_key] = community

        hosted_by_name = {}
        try:
            from app.models import SiteActivityGame
            hosted_games = db.query(SiteActivityGame).filter(
                SiteActivityGame.is_active == True,
                SiteActivityGame.display_on.in_(['hosted', 'both']),
            ).all()
            for hosted_game in hosted_games:
                hosted_by_name.setdefault(
                    normalized_name(hosted_game.display_name), []
                ).append(hosted_game)
        except Exception as exc:
            logger.debug('Discovery hosted-game signals unavailable: %s', exc)

        data = []
        for key, game in catalog.items():
            status_map = status_users.get(key, {})
            members = list(play_together_members.get(key, {}).values())
            members.sort(key=lambda user: (user.display_name or user.username).casefold())
            game_name_key = normalized_name(game['name'])
            groups = lfg_by_key.get(key, [])
            game_communities = list(
                communities_by_name.get(game_name_key, {}).values()
            )
            game_communities.sort(key=lambda community: (
                not bool(community.is_primary),
                normalized_name(community.name),
            ))
            hosted_games = hosted_by_name.get(game_name_key, [])
            viewer_game = viewer_by_key.get(key)
            all_member_ids = set()
            for ids in status_map.values():
                all_member_ids.update(ids)

            game.update({
                'playing_count': len(status_map.get('playing', set())),
                'played_count': len(status_map.get('played', set())),
                'backlog_count': len(status_map.get('backlog', set())),
                'play_together_count': len(
                    status_map.get('play_together', set())
                ),
                'questlog_member_count': len(all_member_ids),
                'play_together_members': [{
                    'username': user.username,
                    'display_name': user.display_name or user.username,
                    'avatar_url': user.avatar_url or '',
                    'profile_url': f'/u/{user.username}/',
                } for user in members[:4]],
                'lfg_count': len(groups),
                'lfg_groups': [{
                    'title': group.title,
                    'current_size': group.current_size or 0,
                    'group_size': group.group_size or 0,
                    'url': (
                        f'/lfg/{group.share_token}/'
                        if group.share_token else f'/lfg/{group.id}/'
                    ),
                } for group in groups[:2]],
                'community_count': len(game_communities),
                'communities': [{
                    'name': community.name,
                    'member_count': community.member_count or 0,
                    'icon_url': community.icon_url or '',
                    'url': reverse('questlog_web_community_detail', args=[community.id]),
                } for community in game_communities[:2]],
                'hosted_server_count': len(hosted_games),
                'hosted_server_url': '/hosted-games/' if hosted_games else None,
                'viewer_game_id': viewer_game.id if viewer_game else None,
                'viewer_status': viewer_game.status if viewer_game else None,
                'soulslike_profiles': _discovery_soulslike_profiles(
                    game.get('steam_app_id'), game.get('name'),
                ),
            })
            game.update(_discovery_rating(
                game.get('review_score'),
                game.get('review_count'),
                playing_count=game['playing_count'],
                play_together_count=game['play_together_count'],
                member_count=game['questlog_member_count'],
                lfg_count=game['lfg_count'],
                community_count=game['community_count'],
                hosted_server_count=game['hosted_server_count'],
                is_featured=game.get('is_featured'),
                is_fresh_find=game.get('is_fresh_find'),
            ))
            game['metadata_needs_refresh'] = bool(
                game.get('steam_app_id')
                and (
                    game.get('artwork_needs_refresh')
                    or game.get('review_score') is None
                )
            )
            data.append(game)

        data.sort(
            key=lambda game: (
                game['play_together_count'] + game['playing_count'],
                game['lfg_count'],
                game['community_count'],
                game['found_at'] or 0,
            ),
            reverse=True,
        )

    return JsonResponse({'games': data})


@add_web_user_context
def api_articles(request):
    """API: List RSS articles. Intentionally public - no login required (read-only)."""
    with get_db_session() as db:
        articles = db.query(WebRSSArticle).order_by(
            WebRSSArticle.published_at.desc()
        ).limit(50).all()

        data = [{
            'id': a.id,
            'title': a.title,
            'url': a.url,
            'summary': a.summary,
            'author': a.author,
            'image_url': a.image_url,
            'published_at': a.published_at,
        } for a in articles]

    return JsonResponse({'articles': data})


@require_http_methods(["GET"])
@ratelimit(key='ip', rate='60/m', block=True)
def api_steam_game_search(request):
    """API: Search Steam store for games. Used by game suggest autocomplete.
    ?q=<query>  (min 2 chars)
    Returns: [{appid, name, header_url, tiny_image}]
    """
    import requests as _requests

    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})
    try:
        resp = _requests.get(
            'https://store.steampowered.com/api/storesearch/',
            params={'term': q, 'cc': 'US', 'l': 'english'},
            timeout=5,
        )
        resp.raise_for_status()
        items = resp.json().get('items', [])[:8]
        results = []
        for item in items:
            appid = str(item.get('id', ''))
            current_image = normalize_game_artwork_url(
                item.get('tiny_image'),
                appid,
                landscape=True,
            )
            results.append({
                'appid': appid,
                'name': item.get('name', ''),
                'tiny_image': item.get('tiny_image', ''),
                'header_url': current_image,
            })
        return JsonResponse({'results': results})
    except Exception as e:
        logger.warning('api_steam_game_search: %s', e)
        return JsonResponse({'results': []})


@require_http_methods(["GET"])
@ratelimit(key='ip', rate='60/m', block=True)
def api_steam_app_details(request):
    """API: Fetch Steam app details for game suggest enrichment.
    ?appid=<steam_app_id>
    Returns: {description, genres, tags, recommendations, metacritic, trailer_thumbnail}
    """
    import requests as _requests
    from django.core.cache import cache

    appid = safe_int(request.GET.get('appid', 0) or 0, default=0)
    if not appid:
        return JsonResponse({'error': 'appid required'}, status=400)
    cache_key = f'questlog_steam_store_details_v3_{appid}'
    cached = cache.get(cache_key)
    if isinstance(cached, dict):
        return JsonResponse(cached)
    try:
        resp = _requests.get(
            'https://store.steampowered.com/api/appdetails',
            params={'appids': appid, 'cc': 'US', 'l': 'english'},
            timeout=5,
        )
        resp.raise_for_status()
        data = resp.json().get(str(appid), {})
        if not data.get('success'):
            return JsonResponse({'error': 'not found'}, status=404)
        d = data.get('data', {})
        steam_review_score = None
        steam_review_count = 0
        try:
            reviews_response = _requests.get(
                f'https://store.steampowered.com/appreviews/{appid}',
                params={
                    'json': 1,
                    'filter': 'summary',
                    'language': 'all',
                    'purchase_type': 'all',
                },
                timeout=5,
            )
            reviews_response.raise_for_status()
            review_summary = reviews_response.json().get('query_summary') or {}
            steam_review_count = int(review_summary.get('total_reviews') or 0)
            positive_reviews = int(review_summary.get('total_positive') or 0)
            if steam_review_count > 0:
                steam_review_score = round(
                    positive_reviews * 100 / steam_review_count
                )
        except Exception as review_error:
            logger.info(
                'Steam review summary unavailable for %s: %s',
                appid,
                safe_exception_summary(review_error),
            )
        movies = d.get('movies') or []
        trailer_thumb = movies[0].get('thumbnail') if movies else None
        genres = [g['description'] for g in (d.get('genres') or [])]
        categories = [c['description'] for c in (d.get('categories') or [])[:6]]
        recs = (d.get('recommendations') or {}).get('total')
        meta = (d.get('metacritic') or {}).get('score')
        header_url = normalize_game_artwork_url(
            d.get('header_image'),
            appid,
            landscape=True,
        )
        payload = {
            'name': d.get('name', ''),
            'description': d.get('short_description', ''),
            'genres': genres,
            'categories': categories,
            'recommendations': recs,
            'metacritic': meta,
            'review_score': steam_review_score,
            'review_count': steam_review_count,
            'rating_source': (
                'Steam reviews' if steam_review_score is not None else None
            ),
            'trailer_thumbnail': trailer_thumb,
            'header_url': header_url,
            'cover_url': steam_portrait_url(appid),
        }

        # WebFoundGame is also QuestLog's durable Steam metadata cache. Hidden
        # rows enrich library-only games without publishing them as curated
        # Fresh Finds. Existing visible rows keep their display state.
        try:
            now = int(time.time())
            platforms = [
                platform for platform, enabled in (d.get('platforms') or {}).items()
                if enabled
            ]
            release_date = (d.get('release_date') or {}).get('date') or None
            price = (
                'Free' if d.get('is_free') is True
                else (d.get('price_overview') or {}).get('final_formatted')
            )
            developers = d.get('developers') or []
            publishers = d.get('publishers') or []
            descriptor_ids = set((d.get('content_descriptors') or {}).get('ids') or [])
            with get_db_session() as db:
                game = db.query(WebFoundGame).filter_by(steam_app_id=appid).first()
                if game is None:
                    # This public endpoint accepts any valid Steam app ID. Only
                    # create a durable cache row when a QuestLog member already
                    # has the game in their library, otherwise arbitrary lookups
                    # could silently grow the discovery catalog.
                    library_reference = db.query(WebUserGame.id).filter_by(
                        steam_app_id=appid,
                    ).first()
                    if not library_reference:
                        cache.set(
                            cache_key,
                            payload,
                            STEAM_ARTWORK_REFRESH_SECONDS,
                        )
                        return JsonResponse(payload)
                    game = WebFoundGame(
                        steam_app_id=appid,
                        name=(d.get('name') or f'Steam app {appid}')[:500],
                        steam_url=f'https://store.steampowered.com/app/{appid}/',
                        cover_url=steam_portrait_url(appid),
                        header_url=header_url,
                        summary=(d.get('short_description') or '')[:2000] or None,
                        release_date=release_date,
                        developer=(developers[0] if developers else None),
                        publisher=(publishers[0] if publishers else None),
                        price=price,
                        steam_tags=json.dumps(genres),
                        genres=json.dumps(genres),
                        platforms=json.dumps(platforms),
                        review_score=(
                            steam_review_score
                            if steam_review_score is not None else meta
                        ),
                        review_count=steam_review_count,
                        is_nsfw=bool(descriptor_ids & {1, 4}),
                        search_config_id=None,
                        console_platforms='[]',
                        is_featured=False,
                        is_hidden=True,
                        found_at=now,
                        updated_at=now,
                    )
                    db.add(game)
                else:
                    game.name = (d.get('name') or game.name)[:500]
                    game.header_url = header_url or game.header_url
                    game.summary = (d.get('short_description') or '')[:2000] or game.summary
                    game.release_date = release_date or game.release_date
                    game.developer = developers[0] if developers else game.developer
                    game.publisher = publishers[0] if publishers else game.publisher
                    game.price = price or game.price
                    game.steam_tags = json.dumps(genres)
                    game.genres = json.dumps(genres)
                    game.platforms = json.dumps(platforms)
                    if steam_review_score is not None:
                        game.review_score = steam_review_score
                        game.review_count = steam_review_count
                    elif game.review_score is None and meta is not None:
                        game.review_score = meta
                    game.is_nsfw = bool(descriptor_ids & {1, 4})
                    game.updated_at = now
        except Exception as persist_error:
            logger.warning(
                'api_steam_app_details: could not persist artwork for %s: %s',
                appid,
                persist_error,
            )

        cache.set(cache_key, payload, STEAM_ARTWORK_REFRESH_SECONDS)
        return JsonResponse(payload)
    except Exception as e:
        logger.warning('api_steam_app_details: %s', e)
        return JsonResponse({'error': 'Steam API error'}, status=502)


@require_http_methods(["GET"])
@ratelimit(key='ip', rate='60/m', block=True)
def api_igdb_search(request):
    """API: Search IGDB directly for games. Used by LFG create/browse autocomplete.
    No login required - IGDB is public game data.
    ?q=<query>  (min 2 chars)
    ?limit=<n>  (max 10)
    """
    from app.utils.igdb import normalize_igdb_search_query

    hub_picker = request.GET.get('purpose') == 'gamer-hub'
    q = normalize_igdb_search_query(request.GET.get('q', ''))
    if len(q) < 2:
        return JsonResponse({'games': []})

    limit = safe_int(request.GET.get('limit', 8) or 8, default=8, min_val=1, max_val=10)

    # Staging and offline development deliberately run without production IGDB
    # credentials. Use QuestLog's own catalogs directly in that environment.
    if not os.getenv('IGDB_CLIENT_ID') or not os.getenv('IGDB_CLIENT_SECRET'):
        if hub_picker:
            return JsonResponse({'error': 'IGDB search is temporarily unavailable.'}, status=503)
        return JsonResponse({'games': _local_game_search(q, limit)})

    try:
        from app.utils.igdb import search_games

        loop = asyncio.new_event_loop()
        try:
            games = loop.run_until_complete(search_games(q, limit=limit))
        finally:
            loop.close()
            asyncio.set_event_loop(None)

        if hub_picker:
            from app.communities_social.gamer_hubs import igdb_choice

            return JsonResponse({'games': [choice for game in games if (choice := igdb_choice(game))]})
        if not games:
            return JsonResponse({'games': _local_game_search(q, limit)})

        # Enrich steam_id for games IGDB doesn't have a Steam mapping for.
        # Priority: IGDB external_games > web_found_games > web_lfg_game_configs > web_users.current_game_appid
        game_names_no_steam = [g.name for g in games if not g.steam_id]
        steam_id_by_name = {}
        if game_names_no_steam:
            with get_db_session() as db:
                # 1. web_found_games (Steam-scraped, most reliable)
                for row in db.query(WebFoundGame.name, WebFoundGame.steam_app_id).filter(
                    WebFoundGame.name.in_(game_names_no_steam)
                ).all():
                    steam_id_by_name[row.name] = row.steam_app_id

                # 2. web_lfg_game_configs (admin-configured LFG games with known Steam IDs)
                still_missing = [n for n in game_names_no_steam if n not in steam_id_by_name]
                if still_missing:
                    for row in db.query(WebLFGGameConfig.game_name, WebLFGGameConfig.steam_app_id).filter(
                        WebLFGGameConfig.game_name.in_(still_missing),
                        WebLFGGameConfig.steam_app_id.isnot(None),
                    ).all():
                        steam_id_by_name[row.game_name] = row.steam_app_id

                # 3. web_users.current_game_appid - players actively playing this game right now
                still_missing = [n for n in game_names_no_steam if n not in steam_id_by_name]
                if still_missing:
                    for row in db.query(WebUser.current_game, WebUser.current_game_appid).filter(
                        WebUser.current_game.in_(still_missing),
                        WebUser.current_game_appid.isnot(None),
                    ).distinct(WebUser.current_game).all():
                        steam_id_by_name[row.current_game] = row.current_game_appid

        # 4. Steam store search fallback for any still-missing steam_ids (exact name match only)
        still_missing = [g.name for g in games if not (g.steam_id or steam_id_by_name.get(g.name))]
        if still_missing:
            import requests as _requests
            for name in still_missing[:3]:  # cap at 3 to avoid slow searches
                try:
                    resp = _requests.get(
                        'https://store.steampowered.com/api/storesearch/',
                        params={'term': name, 'cc': 'US', 'l': 'english'},
                        timeout=3,
                    )
                    if resp.status_code == 200:
                        items = resp.json().get('items', [])
                        for item in items:
                            if item.get('name', '').lower() == name.lower() and item.get('id'):
                                steam_id_by_name[name] = item['id']
                                break
                except Exception:
                    pass

        data = [{
            'id': g.id,
            'name': g.name,
            'slug': g.slug,
            'cover_url': normalize_game_artwork_url(
                g.cover_url,
                g.steam_id or steam_id_by_name.get(g.name),
                name=g.name,
            ),
            'banner_url': normalize_game_artwork_url(
                getattr(g, 'banner_url', None) or (
                    'https://shared.cloudflare.steamstatic.com/'
                    'store_item_assets/steam/apps/'
                    f'{g.steam_id or steam_id_by_name.get(g.name)}/library_hero.jpg'
                    if g.steam_id or steam_id_by_name.get(g.name) else None
                )
                or g.cover_url,
                g.steam_id or steam_id_by_name.get(g.name),
                landscape=True,
            ),
            'platforms': ', '.join(g.platforms[:3]) if g.platforms else '',
            'release_year': g.release_year,
            'steam_id': g.steam_id or steam_id_by_name.get(g.name),
            'game_modes': g.game_modes if g.game_modes else [],
        } for g in games]

        return JsonResponse({'games': data})

    except Exception as e:
        logger.error("IGDB search error: %s", safe_exception_summary(e))
        if hub_picker:
            return JsonResponse({'error': 'IGDB search is temporarily unavailable.'}, status=503)
        return JsonResponse({'games': _local_game_search(q, limit)})


@add_web_user_context
@require_http_methods(["GET"])
@ratelimit(key='ip', rate='60/m', block=True)
def api_gamers(request):
    """API: Searchable gamers directory.
    ?q=<search>          - search username/display_name/bio
    ?platform=<val>      - filter by gaming_platforms (pc, ps5, xbox, mobile, switch)
    ?playstyle=<val>     - filter by playstyle (casual, competitive, etc.)
    ?sort=followers|new  - sort order (default: followers)
    ?page=<n>            - pagination (20 per page)
    """
    q = request.GET.get('q', '').strip()
    platform_filter = request.GET.get('platform', '').strip().lower()
    playstyle_filter = request.GET.get('playstyle', '').strip().lower()
    sort = request.GET.get('sort', 'followers')
    page = safe_int(request.GET.get('page', 1) or 1, default=1, min_val=1, max_val=500)
    per_page = 20

    try:
        with get_db_session() as db:
            current_uid = request.web_user.id if request.web_user else None

            query = db.query(WebUser).filter(
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
                WebUser.is_hidden == False,
                WebUser.email_verified == True,
                WebUser.allow_discovery == True,
                ~WebUser.id.in_(EXCLUDED_USER_IDS),
            )

            # Don't exclude the logged-in user - they should see themselves in the directory

            if q:
                like = f'%{q}%'
                from sqlalchemy import or_
                query = query.filter(or_(
                    WebUser.username.ilike(like),
                    WebUser.display_name.ilike(like),
                    WebUser.bio.ilike(like),
                ))

            if platform_filter:
                query = query.filter(WebUser.gaming_platforms.ilike(f'%{platform_filter}%'))

            if playstyle_filter:
                query = query.filter(WebUser.playstyle.ilike(f'%{playstyle_filter}%'))

            if sort == 'new':
                query = query.order_by(WebUser.created_at.desc())
            elif sort == 'followers':
                query = query.order_by(WebUser.follower_count.desc(), WebUser.created_at.desc())
            else:
                query = query.order_by(WebUser.username.asc())

            total = query.count()
            offset = (page - 1) * per_page
            users = query.offset(offset).limit(per_page).all()

            # Build mutual follow set for logged-in user
            mutual_ids = set()
            if current_uid:
                page_ids = [u.id for u in users]
                i_follow = {r.following_id for r in db.query(WebFollow.following_id).filter(
                    WebFollow.follower_id == current_uid,
                    WebFollow.following_id.in_(page_ids),
                ).all()}
                they_follow = {r.follower_id for r in db.query(WebFollow.follower_id).filter(
                    WebFollow.following_id == current_uid,
                    WebFollow.follower_id.in_(page_ids),
                ).all()}
                mutual_ids = i_follow & they_follow

            data = []
            for u in users:
                data.append({
                    'id': u.id,
                    'username': u.username,
                    'display_name': u.display_name or u.username,
                    'avatar_url': u.avatar_url or '',
                    'bio': (u.bio or '')[:120],
                    'follower_count': u.follower_count or 0,
                    'post_count': u.post_count or 0,
                    'web_level': u.web_level or 1,
                    'gaming_platforms': json.loads(u.gaming_platforms) if u.gaming_platforms else [],
                    'playstyle': (
                        json.loads(u.playstyle) if u.playstyle and u.playstyle.startswith('[')
                        else ([u.playstyle] if u.playstyle else [])
                    ),
                    'twitch_username': u.twitch_username or '',
                    'youtube_channel_name': u.youtube_channel_name or '',
                    'is_live': bool(u.is_live),
                    'live_platform': u.live_platform or '',
                    'live_url': u.live_url or '',
                    'current_game': (u.current_game if u.show_playing_status else None) or '',
                    'is_admin': bool(u.is_admin),
                    'is_mod': bool(u.is_mod),
                    'is_contributor': bool(u.is_contributor),
                    'is_ffxiv_member': bool(u.is_ffxiv_member),
                    'is_eso_member': bool(u.is_eso_member),
                    'can_message': bool(u.id in mutual_ids and u.allow_messages and u.id != current_uid),
                })

            return JsonResponse({
                'users': data,
                'total': total,
                'page': page,
                'pages': max(1, (total + per_page - 1) // per_page),
            })

    except Exception as e:
        logger.error(f"api_gamers error: {e}", exc_info=True)
        return JsonResponse({'users': [], 'total': 0, 'page': 1, 'pages': 1})


def _broadcast_lfg_to_network(group_id, creator_id):
    """Enable and durably queue one creator-owned network LFG."""
    with get_db_session() as db:
        lfg = db.query(WebLFGGroup).filter_by(id=group_id, creator_id=creator_id).first()
        if not lfg:
            raise LFGError('not_found', 'LFG not found or not yours', 404)
        if lfg.status not in ('open', 'full'):
            raise LFGError('lfg_closed', 'LFG is not active', 400)

        # Network visibility is explicit and remains part of the canonical
        # QuestLog record after the broadcast request completes.
        lfg.allow_network_discovery = True
        lfg.updated_at = int(time.time())
        db.commit()
    result = deliver_network_lfg(group_id)
    logger.info("LFG %s network delivery queued: %s", group_id, result)
    return result


@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='10/h', block=True)
def api_lfg_broadcast_network(request, group_id):
    """
    POST /api/lfg/<id>/broadcast-network/
    Retry or add a network broadcast for an existing creator-owned LFG.
    """
    try:
        result = _broadcast_lfg_to_network(group_id, request.web_user.id)
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)
    return JsonResponse(result)


@require_http_methods(["GET"])
def api_lfg_community_guilds(request):
    """GET /api/lfg/community-guilds/ - All guilds (Fluxer + Discord) with LFG configured."""
    with get_db_session() as db:
        rows = db.query(WebCommunityBotConfig).filter_by(
            event_type='lfg_announce', is_enabled=True
        ).filter(WebCommunityBotConfig.channel_id.isnot(None)).order_by(
            WebCommunityBotConfig.guild_name
        ).all()

        data = [
            {
                'guild_id': str(c.guild_id),
                'guild_name': c.guild_name or 'Unnamed Server',
                'channel_name': c.channel_name,
                'platform': c.platform,
            }
            for c in rows
            if 'test' not in (c.guild_name or '').lower()
        ]
    return JsonResponse({'guilds': data, 'total': len(data)})


# ---------------------------------------------------------------------------
# Fluxer LFG management (requires linked Fluxer account)
# ---------------------------------------------------------------------------

def _get_fluxer_post_for_user(db, post_id, web_user):
    """Return a Fluxer LFG post row if it exists and the user owns it. Raises ValueError otherwise."""
    if not web_user:
        raise ValueError("login_required")
    fluxer_id = getattr(web_user, 'fluxer_id', None)
    if not fluxer_id:
        raise ValueError("no_fluxer_link")
    row = db.execute(
        text("SELECT id, user_id FROM fluxer_lfg_posts WHERE id = :id"),
        {"id": post_id},
    ).fetchone()
    if not row:
        raise ValueError("not_found")
    if str(row.user_id) != str(fluxer_id):
        raise ValueError("forbidden")
    return row


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='30/m', block=True)
def api_lfg_fluxer_edit(request, post_id):
    """POST /api/lfg/fluxer/<id>/edit/ - Edit a Fluxer LFG post the user created."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    try:
        with get_db_session() as db:
            _get_fluxer_post_for_user(db, post_id, request.web_user)

            updates = {}
            if 'description' in data and data['description'] is not None:
                from app.questlog_web.helpers import sanitize_text
                updates['description'] = sanitize_text(str(data['description'])[:500])
            if 'group_size' in data:
                updates['group_size'] = safe_int(data['group_size'], default=4, min_val=2, max_val=40)
            if 'scheduled_time' in data and data['scheduled_time'] is not None:
                updates['scheduled_time'] = safe_int(data['scheduled_time'], default=None, min_val=0, max_val=9999999999)

            if not updates:
                return JsonResponse({'error': 'No valid fields to update'}, status=400)
            if 'description' in updates:
                db.execute(
                    text("UPDATE fluxer_lfg_posts SET description=:value WHERE id=:post_id"),
                    {'value': updates['description'], 'post_id': post_id},
                )
            if 'group_size' in updates:
                db.execute(
                    text("UPDATE fluxer_lfg_posts SET group_size=:value WHERE id=:post_id"),
                    {'value': updates['group_size'], 'post_id': post_id},
                )
            if 'scheduled_time' in updates:
                db.execute(
                    text("UPDATE fluxer_lfg_posts SET scheduled_time=:value WHERE id=:post_id"),
                    {'value': updates['scheduled_time'], 'post_id': post_id},
                )
        return JsonResponse({'success': True})
    except ValueError as e:
        err = str(e)
        if err == 'login_required':
            return JsonResponse({'error': 'Login required'}, status=401)
        if err == 'no_fluxer_link':
            return JsonResponse({'error': 'Link your Fluxer account first in Settings'}, status=403)
        if err in ('not_found', 'forbidden'):
            return JsonResponse({'error': 'Post not found or not yours'}, status=404)
        raise


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='30/m', block=True)
def api_lfg_fluxer_close(request, post_id):
    """POST /api/lfg/fluxer/<id>/close/ - Cancel/close a Fluxer LFG post."""
    try:
        with get_db_session() as db:
            _get_fluxer_post_for_user(db, post_id, request.web_user)
            db.execute(
                text("UPDATE fluxer_lfg_posts SET is_active = 0 WHERE id = :id"),
                {"id": post_id},
            )
        return JsonResponse({'success': True})
    except ValueError as e:
        err = str(e)
        if err == 'login_required':
            return JsonResponse({'error': 'Login required'}, status=401)
        if err == 'no_fluxer_link':
            return JsonResponse({'error': 'Link your Fluxer account first in Settings'}, status=403)
        return JsonResponse({'error': 'Post not found or not yours'}, status=404)


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='30/m', block=True)
def api_lfg_fluxer_mark_full(request, post_id):
    """POST /api/lfg/fluxer/<id>/mark-full/ - Mark a Fluxer LFG post as full (closes it)."""
    try:
        with get_db_session() as db:
            row = _get_fluxer_post_for_user(db, post_id, request.web_user)
            # Mark full: set current_size = group_size and deactivate
            db.execute(
                text(
                    "UPDATE fluxer_lfg_posts SET is_active = 0, "
                    "description = CONCAT(COALESCE(description, ''), ' [GROUP FULL]') "
                    "WHERE id = :id"
                ),
                {"id": post_id},
            )
        return JsonResponse({'success': True})
    except ValueError as e:
        err = str(e)
        if err == 'login_required':
            return JsonResponse({'error': 'Login required'}, status=401)
        if err == 'no_fluxer_link':
            return JsonResponse({'error': 'Link your Fluxer account first in Settings'}, status=403)
        return JsonResponse({'error': 'Post not found or not yours'}, status=404)


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/m', block=True)
def api_lfg_fluxer_guild_close(request, group_id):
    """POST /api/lfg/fluxer-guild/<id>/close/ - Creator closes their Fluxer guild LFG group."""
    if not request.web_user:
        return JsonResponse({'error': 'Login required'}, status=401)

    viewer_id = request.web_user.id
    _fid = getattr(request.web_user, 'fluxer_id', None)
    my_fid = str(_fid) if _fid else None

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        is_creator = (
            (my_fid and group.creator_fluxer_id and my_fid == str(group.creator_fluxer_id)) or
            (viewer_id and group.creator_web_user_id == viewer_id)
        )
        if not is_creator:
            return JsonResponse({'error': 'Not the group creator'}, status=403)

        group.status = 'closed'
        group.closed_at = int(time.time())
        db.commit()

    return JsonResponse({'success': True})


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/m', block=True)
def api_lfg_fluxer_guild_edit(request, group_id):
    """POST /api/lfg/fluxer-guild/<id>/edit/ - Creator edits their group details."""
    if not request.web_user:
        return JsonResponse({'error': 'Login required'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    viewer_id = request.web_user.id
    _fid = getattr(request.web_user, 'fluxer_id', None)
    my_fid = str(_fid) if _fid else None

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        is_creator = (
            (my_fid and group.creator_fluxer_id and my_fid == str(group.creator_fluxer_id)) or
            (viewer_id and group.creator_web_user_id == viewer_id)
        )
        if not is_creator:
            return JsonResponse({'error': 'Not the group creator'}, status=403)

        if 'title' in data:
            t = (data['title'] or '').strip()[:200]
            if not t:
                return JsonResponse({'error': 'Title cannot be empty'}, status=400)
            group.title = t
        if 'description' in data:
            group.description = (data.get('description') or '')[:2000] or None
        if 'max_size' in data:
            group.max_size = safe_int(data['max_size'], default=group.max_size, min_val=2, max_val=100)
        if 'scheduled_time' in data:
            st = data.get('scheduled_time')
            group.scheduled_time = safe_int(st, default=0, min_val=1, max_val=9999999999) if st else None

        if group.current_size >= group.max_size:
            group.status = 'full'
        elif group.status == 'full':
            group.status = 'open'
        db.commit()

    return JsonResponse({'success': True})


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='30/m', block=True)
def api_lfg_fluxer_guild_update_member(request, group_id):
    """POST /api/lfg/fluxer-guild/<id>/update-member/ - Member updates their class/role."""
    if not request.web_user:
        return JsonResponse({'error': 'Login required'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    viewer_id = request.web_user.id
    _fid = getattr(request.web_user, 'fluxer_id', None)
    my_fid = str(_fid) if _fid else None

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)
        if group.status == 'closed':
            return JsonResponse({'error': 'Group is closed'}, status=400)

        member = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.left_at.is_(None),
        ).filter(
            (WebFluxerLfgMember.web_user_id == viewer_id) |
            ((WebFluxerLfgMember.fluxer_user_id == my_fid) if my_fid else False)
        ).first()

        if not member:
            return JsonResponse({'error': 'You are not in this group'}, status=403)

        role = (data.get('role') or 'member')[:20]
        selections = data.get('selections') or {}
        if not isinstance(selections, dict):
            selections = {}

        member.role = role
        member.selections_json = json.dumps(selections) if selections else None
        db.commit()

    return JsonResponse({'success': True})


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='10/m', block=True)
def api_lfg_fluxer_guild_reopen(request, group_id):
    """POST /api/lfg/fluxer-guild/<id>/reopen/ - Creator reopens a closed group."""
    if not request.web_user:
        return JsonResponse({'error': 'Login required'}, status=401)

    viewer_id = request.web_user.id
    _fid = getattr(request.web_user, 'fluxer_id', None)
    my_fid = str(_fid) if _fid else None

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        is_creator = (
            (my_fid and group.creator_fluxer_id and my_fid == str(group.creator_fluxer_id)) or
            (viewer_id and group.creator_web_user_id == viewer_id)
        )
        if not is_creator:
            return JsonResponse({'error': 'Not the group creator'}, status=403)

        group.status = 'full' if group.current_size >= group.max_size else 'open'
        group.closed_at = None
        db.commit()

    return JsonResponse({'success': True})


@add_web_user_context
@web_login_required
@require_http_methods(["GET"])
def api_lfg_fluxer_guild_my_closed(request):
    """GET /api/lfg/fluxer-guild/my-closed/ - Creator's own closed groups (last 30 days)."""
    if not request.web_user:
        return JsonResponse({'error': 'Login required'}, status=401)

    viewer_id = request.web_user.id
    _fid = getattr(request.web_user, 'fluxer_id', None)
    my_fid = str(_fid) if _fid else None

    cutoff = int(time.time()) - 86400 * 30
    groups = []
    with get_db_session() as db:
        from sqlalchemy import or_ as _or
        q = db.query(WebFluxerLfgGroup).filter(
            WebFluxerLfgGroup.status == 'closed',
            WebFluxerLfgGroup.created_at > cutoff,
        )
        conditions = []
        if viewer_id:
            conditions.append(WebFluxerLfgGroup.creator_web_user_id == viewer_id)
        if my_fid:
            conditions.append(WebFluxerLfgGroup.creator_fluxer_id == my_fid)
        if not conditions:
            return JsonResponse({'groups': []})
        q = q.filter(_or(*conditions))
        raw = q.order_by(WebFluxerLfgGroup.created_at.desc()).limit(20).all()

        game_ids = list({g.game_id for g in raw if g.game_id})
        guild_ids = list({g.guild_id for g in raw})
        cover_map = {}
        guild_map = {}

        if game_ids:
            for gr in db.query(WebFluxerLfgGame).filter(WebFluxerLfgGame.id.in_(game_ids)).all():
                if gr.id not in cover_map and gr.cover_url:
                    cover_map[gr.id] = gr.cover_url

        if guild_ids:
            for r in db.query(
                WebFluxerGuildChannel.guild_id,
                WebFluxerGuildChannel.guild_name,
            ).filter(
                WebFluxerGuildChannel.guild_id.in_(guild_ids),
                WebFluxerGuildChannel.guild_name.isnot(None),
                WebFluxerGuildChannel.guild_name != '',
            ).all():
                if r.guild_id not in guild_map:
                    guild_map[r.guild_id] = r.guild_name

        for g in raw:
            groups.append({
                'id': f'guild_lfg_{g.id}',
                'guild_lfg_id': g.id,
                'title': g.title or g.game_name,
                'game_name': g.game_name,
                'game_id': g.game_id,
                'game_image_url': normalize_game_artwork_url(
                    cover_map.get(g.game_id) if g.game_id else None,
                    name=g.game_name,
                ) or None,
                'group_size': g.max_size,
                'current_size': g.current_size,
                'scheduled_time': g.scheduled_time,
                'status': g.status,
                'created_at': g.created_at,
                'platform': 'fluxer_guild',
                'guild_id': g.guild_id,
                'guild_name': guild_map.get(g.guild_id, 'Unknown Server'),
                'creator_name': g.creator_name,
                'is_creator': True,
                'is_member': True,
            })

    return JsonResponse({'groups': groups})


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/m', block=True)
def api_lfg_fluxer_guild_join(request, group_id):
    """POST /api/lfg/fluxer-guild/<id>/join/ - Join a Fluxer guild LFG group via web."""
    if not request.web_user:
        return JsonResponse({'error': 'Login required'}, status=401)

    viewer_id = request.web_user.id

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)
        if group.status == 'closed':
            return JsonResponse({'error': 'Group is closed'}, status=400)
        if group.current_size >= group.max_size:
            return JsonResponse({'error': 'Group is full'}, status=400)

        existing = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.web_user_id == viewer_id,
            WebFluxerLfgMember.left_at.is_(None),
        ).first()
        if existing:
            return JsonResponse({'error': 'Already in this group'}, status=400)

        member = WebFluxerLfgMember(
            group_id=group_id,
            web_user_id=viewer_id,
            username=request.web_user.username or '',
            role='member',
            is_creator=0,
            joined_at=int(time.time()),
        )
        db.add(member)
        group.current_size = group.current_size + 1
        if group.current_size >= group.max_size:
            group.status = 'full'

        # Capture for post-commit notification
        notify_guild_id = group.guild_id
        notify_channel_id = group.channel_id
        notify_game = group.game_name
        notify_title = group.title or group.game_name
        group_creator_web_user_id = group.creator_web_user_id
        joiner_name = request.web_user.display_name or request.web_user.username
        joiner_username = request.web_user.username
        new_size = group.current_size
        new_status = group.status

        db.commit()

    # Site notification to group creator (if they have a web account)
    if group_creator_web_user_id:
        try:
            with get_db_session() as db:
                create_notification(
                    db, group_creator_web_user_id, viewer_id,
                    'lfg_join',
                    target_type='fluxer_lfg_group', target_id=group_id,
                    message=f"{joiner_name} joined your LFG group: {notify_title}",
                )
                db.commit()
        except Exception as e:
            logger.warning(f"[LFG] Failed to create site join notification for Fluxer group {group_id}: {e}")

    # Send join notification to the Fluxer guild channel
    if notify_channel_id and notify_guild_id:
        try:
            lfg_url = f"https://casual-heroes.com/ql/fluxer/{notify_guild_id}/lfg/browse/"
            embed_data = {
                "title": f"New Member Joined: {notify_title}",
                "description": (
                    f"**{joiner_name}** joined the group from the QuestLog site.\n"
                    f"[View on QuestLog]({lfg_url})"
                ),
                "color": 0x57F287,
                "fields": [
                    {"name": "Game", "value": notify_game, "inline": True},
                    {"name": "Profile", "value": f"casual-heroes.com/ql/profile/{joiner_username}/", "inline": True},
                ],
                "footer": "QuestLog Network - questlog.casual-heroes.com/lfg/",
            }
            with get_db_session() as db:
                db.execute(
                    text("INSERT INTO fluxer_pending_broadcasts (guild_id, channel_id, payload, created_at) VALUES (:g, :c, :p, :t)"),
                    {"g": notify_guild_id, "c": notify_channel_id, "p": json.dumps(embed_data), "t": int(time.time())}
                )
                db.commit()
        except Exception as e:
            logger.warning(f"[LFG] Failed to queue Fluxer join notification for group {group_id}: {e}")

    return JsonResponse({'success': True, 'new_size': new_size, 'status': new_status})


@add_web_user_context
@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/m', block=True)
def api_lfg_fluxer_guild_leave(request, group_id):
    """POST /api/lfg/fluxer-guild/<id>/leave/ - Leave a Fluxer guild LFG group via web."""
    if not request.web_user:
        return JsonResponse({'error': 'Login required'}, status=401)

    viewer_id = request.web_user.id

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        member = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.web_user_id == viewer_id,
            WebFluxerLfgMember.left_at.is_(None),
        ).first()
        if not member:
            return JsonResponse({'error': 'Not in this group'}, status=400)
        if member.is_creator:
            return JsonResponse({'error': 'Close the group instead of leaving as creator'}, status=400)

        member.left_at = int(time.time())
        group.current_size = max(1, group.current_size - 1)
        if group.status == 'full' and group.current_size < group.max_size:
            group.status = 'open'
        db.commit()
        return JsonResponse({'success': True, 'new_size': group.current_size, 'status': group.status})


# =============================================================================
# NETWORK LEAVE / REJOIN
# =============================================================================

@web_login_required
@add_web_user_context
@require_http_methods(["POST"])
def api_community_leave_network(request, community_id):
    """Owner voluntarily leaves the QuestLog Network. Can rejoin within 90 days."""
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(
            id=community_id, owner_id=request.web_user.id,
        ).first()
        if not community:
            return JsonResponse({'error': 'Community not found'}, status=404)
        if community.network_status not in ('approved', 'pending'):
            return JsonResponse({'error': 'Community is not in the network'}, status=400)
        community.network_status = 'left'
        community.network_left_at = int(time.time())
        community.network_member = False
        community.updated_at = int(time.time())
        db.commit()
    return JsonResponse({'success': True})


@web_login_required
@add_web_user_context
@require_http_methods(["POST"])
def api_community_rejoin_network(request, community_id):
    """Owner rejoins within the 90-day window - sets status back to pending."""
    REAPPLY_DAYS = 90
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(
            id=community_id, owner_id=request.web_user.id,
        ).first()
        if not community:
            return JsonResponse({'error': 'Community not found'}, status=404)
        if community.network_status != 'left':
            return JsonResponse({'error': 'Community has not left the network'}, status=400)
        left_at = community.network_left_at or 0
        days_since_left = (time.time() - left_at) / 86400
        if days_since_left >= REAPPLY_DAYS:
            return JsonResponse({'error': f'Rejoin window expired. Please submit a new application.'}, status=400)
        community.network_status = 'pending'
        community.network_left_at = None
        community.updated_at = int(time.time())
        db.commit()
    return JsonResponse({'success': True})


@web_login_required
@add_web_user_context
@require_http_methods(["POST"])
def api_community_set_primary(request, community_id):
    """Set a community as the owner's primary - clears is_primary on all others."""
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(
            id=community_id, owner_id=request.web_user.id,
        ).first()
        if not community:
            return JsonResponse({'error': 'Community not found'}, status=404)
        # Clear primary on siblings in the same group only, then set this one
        group_id = community.community_group_id
        if group_id:
            db.query(WebCommunity).filter_by(community_group_id=group_id).update({'is_primary': False}, synchronize_session=False)
        else:
            db.query(WebCommunity).filter_by(owner_id=request.web_user.id).update({'is_primary': False}, synchronize_session=False)
        community.is_primary = True
        community.updated_at = int(time.time())
        db.commit()
    invalidate_web_user_navigation(request.web_user.id)
    return JsonResponse({'success': True})


@add_web_user_context
@require_http_methods(["GET"])
@ratelimit(key='ip', rate='30/m', block=True)
def api_top_posts(request):
    """API: Top posts by engagement (likes + comments + reposts) from the last 7 days.
    No login required. Excludes banned/disabled authors and hidden/deleted posts.
    ?limit=<n>  (max 10)
    """
    limit = safe_int(request.GET.get('limit', 5) or 5, default=5, min_val=1, max_val=10)
    since = int(time.time()) - (7 * 24 * 3600)

    with get_db_session() as db:
        posts = (
            db.query(WebPost)
            .join(WebUser, WebUser.id == WebPost.author_id)
            .filter(
                WebPost.is_deleted == False,
                WebPost.is_hidden == False,
                WebPost.post_type != 'member_joined',
                WebPost.created_at >= since,
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
                WebUser.is_hidden == False,
                ~WebUser.id.in_(EXCLUDED_USER_IDS),
            )
            .order_by(
                (WebPost.like_count + WebPost.comment_count + WebPost.repost_count).desc()
            )
            .limit(limit)
            .all()
        )

        data = []
        for p in posts:
            engagement = (p.like_count or 0) + (p.comment_count or 0) + (p.repost_count or 0)
            if engagement == 0:
                continue
            author = p.author
            data.append({
                'id': p.id,
                'public_id': p.public_id,
                'content': (p.content or '')[:120],
                'like_count': p.like_count or 0,
                'comment_count': p.comment_count or 0,
                'repost_count': p.repost_count or 0,
                'game_tag_name': p.game_tag_name,
                'author_username': author.username if author else '',
                'author_display_name': author.display_name or author.username if author else '',
                'author_avatar_url': author.avatar_url if author else None,
                'created_at': p.created_at,
            })

    return JsonResponse({'posts': data})


@require_http_methods(["GET"])
def api_post_game_tags(request):
    """GET /api/posts/game-tags/
    Returns the most-used game tags from recent posts (last 30 days).
    Used to build the feed filter bar. No auth required.
    ?limit=<n> (max 20, default 15)
    """
    limit = safe_int(request.GET.get('limit', 15) or 15, default=15, min_val=1, max_val=20)

    with get_db_session() as db:
        # Group by name only so posts with/without steam_id are counted together.
        # MAX(steam_id) picks one if any post for that game has one.
        # LEFT JOIN web_found_games to get IGDB cover_url when available.
        rows = db.execute(text(
            "SELECT p.game_tag_name, MAX(p.game_tag_steam_id) as steam_id, "
            "       MAX(COALESCE(fg.header_url, fg.cover_url)) as cached_artwork, "
            "       COUNT(*) as cnt "
            "FROM web_posts p "
            "JOIN web_users u ON u.id = p.author_id "
            "LEFT JOIN web_found_games fg ON fg.steam_app_id = p.game_tag_steam_id "
            "WHERE p.game_tag_name IS NOT NULL AND p.game_tag_name != '' "
            "  AND p.is_deleted = 0 AND p.is_hidden = 0 "
            "  AND u.is_banned = 0 "
            "GROUP BY p.game_tag_name "
            "ORDER BY cnt DESC "
            "LIMIT :limit"
        ), {'limit': limit}).fetchall()

    tags = []
    for row in rows:
        steam_id = row[1]
        cached_artwork = row[2]
        cover_url = normalize_game_artwork_url(
            cached_artwork,
            steam_id,
            landscape=True,
        )
        tags.append({
            'name': row[0],
            'post_count': row[3],
            'cover_url': cover_url,
        })

    return JsonResponse({'tags': tags})


@web_login_required
@require_http_methods(["GET"])
@ratelimit(key='ip', rate='20/h', block=True)
def api_user_discord_guilds(request):
    """GET /api/user/discord-guilds/
    Returns Discord guilds the user has MANAGE_GUILD permission on,
    fetched live from Discord API using their stored OAuth token.
    """
    from app.utils.encryption import decrypt_token as _dec
    import requests as _req

    user = request.web_user
    if not user or not user.discord_id:
        return JsonResponse({'error': 'Discord not linked'}, status=400)

    enc_token = getattr(user, 'discord_access_token_enc', None)
    if not enc_token:
        return JsonResponse({'error': 'no_token', 'guilds': []})

    try:
        access_token = _dec(enc_token)
    except Exception:
        return JsonResponse({'error': 'no_token', 'guilds': []})

    try:
        resp = _req.get(
            'https://discord.com/api/v10/users/@me/guilds',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=10,
        )
        if resp.status_code == 401:
            return JsonResponse({'error': 'token_expired', 'guilds': []})
        resp.raise_for_status()
        all_guilds = resp.json()
    except Exception as e:
        logger.error(f"api_user_discord_guilds: fetch failed: {e}")
        return JsonResponse({'error': 'fetch_failed', 'guilds': []})

    MANAGE_GUILD = 0x20
    owned = [
        {
            'id': g['id'],
            'name': g['name'],
            'icon': (
                f"https://cdn.discordapp.com/icons/{g['id']}/{g['icon']}.png"
                if g.get('icon') else None
            ),
        }
        for g in all_guilds
        if (int(g.get('permissions', 0)) & MANAGE_GUILD) or g.get('owner')
    ]

    # Mark which are already registered as communities
    if owned:
        guild_ids = [g['id'] for g in owned]
        with get_db_session() as db:
            registered_query = text(
                "SELECT platform_id FROM web_communities "
                "WHERE platform='discord' AND platform_id IN :platform_ids"
            ).bindparams(bindparam('platform_ids', expanding=True))
            rows = db.execute(
                registered_query,
                {'platform_ids': guild_ids},
            ).fetchall()
            registered = {r[0] for r in rows}
        for g in owned:
            g['registered'] = g['id'] in registered

    return JsonResponse({'guilds': owned})


@web_login_required
@require_http_methods(["GET"])
@ratelimit(key='ip', rate='20/h', block=True)
def api_user_fluxer_guilds(request):
    """GET /api/user/fluxer-guilds/
    Returns Fluxer guilds the user owns or admins,
    fetched from our DB (web_fluxer_guild_settings) using their stored fluxer_id.
    """
    user = request.web_user
    if not user or not user.fluxer_id:
        return JsonResponse({'error': 'Fluxer not linked'}, status=400)

    with get_db_session() as db:
        rows = db.execute(
            text("""
                SELECT s.guild_id, s.guild_name, s.member_count, s.guild_icon_hash
                FROM web_fluxer_guild_settings s
                WHERE s.owner_id = :fid
                LIMIT 20
            """),
            {'fid': user.fluxer_id},
        ).fetchall()

        guilds = []
        for r in rows:
            icon = None
            if r[3]:
                icon = f"https://cdn.fluxer.app/icons/{r[0]}/{r[3]}.png"
            guilds.append({
                'id': r[0],
                'name': r[1] or r[0],
                'member_count': r[2] or 0,
                'icon': icon,
            })

        if guilds:
            guild_ids = [g['id'] for g in guilds]
            registered_query = text(
                "SELECT platform_id FROM web_communities "
                "WHERE platform='fluxer' AND platform_id IN :platform_ids"
            ).bindparams(bindparam('platform_ids', expanding=True))
            rows2 = db.execute(
                registered_query,
                {'platform_ids': guild_ids},
            ).fetchall()
            registered = {r[0] for r in rows2}
            for g in guilds:
                g['registered'] = g['id'] in registered

    return JsonResponse({'guilds': guilds})


@add_web_user_context
@require_http_methods(['GET', 'POST'])
def api_calendar_event_detail(request):
    """
    GET  /api/calendar/event/?type=game_night&id=<gn_id>  - full event detail + attendees
    GET  /api/calendar/event/?type=lfg&id=<group_id>       - LFG group detail + members
    POST /api/calendar/event/rsvp/                          - RSVP for game_night only
         body: {type: 'game_night', id: <gn_id>, status: 'going'|'maybe'|'not_going'|'remove'}
    POST /api/calendar/event/edit/                          - Edit game_night (owner only)
         body: {id: <gn_id>, title, description, starts_at, duration_mins, max_attendees}
    POST /api/calendar/event/cancel/                        - Cancel game_night (owner only)
         body: {id: <gn_id>}
    """
    user_id = request.web_user.id if request.web_user else None
    now = int(time.time())

    if request.method == 'GET':
        event_type = request.GET.get('type')
        raw_id = request.GET.get('id', '')

        if event_type == 'game_night':
            # Strip 'gn-' prefix if present
            gn_id = raw_id.replace('gn-', '') if raw_id.startswith('gn-') else raw_id
            try:
                gn_id = int(gn_id)
            except (ValueError, TypeError):
                return JsonResponse({'error': 'Invalid id'}, status=400)

            with get_db_session() as db:
                event = db.query(WebCommunityEvent).filter_by(id=gn_id, is_cancelled=False).first()
                if not event:
                    return JsonResponse({'error': 'Not found'}, status=404)
                community = db.query(WebCommunity).filter_by(id=event.community_id, is_active=True, is_banned=False).first()
                if not community:
                    return JsonResponse({'error': 'Not found'}, status=404)

                is_owner = bool(user_id and community.owner_id == user_id)
                my_rsvp = None
                if user_id:
                    r = db.query(WebCommunityEventRSVP).filter_by(event_id=gn_id, user_id=user_id).first()
                    my_rsvp = r.status if r else None

                # Fetch attendees
                rsvps = db.query(WebCommunityEventRSVP, WebUser).join(
                    WebUser, WebCommunityEventRSVP.user_id == WebUser.id
                ).filter(
                    WebCommunityEventRSVP.event_id == gn_id,
                    WebCommunityEventRSVP.status.in_(['going', 'maybe']),
                ).order_by(WebCommunityEventRSVP.status, WebUser.display_name).limit(50).all()

                attendees = [
                    {
                        'user_id': u.id,
                        'display_name': u.display_name or u.username,
                        'avatar_url': u.avatar_url or '',
                        'status': rsvp.status,
                    }
                    for rsvp, u in rsvps
                ]

                from app.questlog_web.views_pages import _community_public_url, _community_route_key
                slug = _community_route_key(db, community)
                # Find the wall post linked to this event
                event_post = db.query(WebCommunityPost).filter_by(
                    event_id=event.id, is_deleted=False, parent_id=None
                ).first()
                return JsonResponse({
                    'type': 'game_night',
                    'id': event.id,
                    'title': event.title,
                    'description': event.description or '',
                    'activity_type': event.activity_type or 'game_night',
                    'activity_label': _event_activity_label(event.activity_type),
                    'game_name': event.game_tag_name or '',
                    'location': event.location or '',
                    'starts_at': event.starts_at,
                    'duration_mins': event.duration_mins,
                    'max_attendees': event.max_attendees,
                    'rsvp_going': event.rsvp_going,
                    'rsvp_maybe': event.rsvp_maybe,
                    'my_rsvp': my_rsvp,
                    'is_logged_in': bool(user_id),
                    'can_manage': is_owner,
                    'community_id': community.id,
                    'community_name': community.name,
                    'community_slug': slug,
                    'community_url': _community_public_url(db, community),
                    'attendees': attendees,
                    'is_past': _community_event_has_ended(event, now),
                    'event_post_id': event_post.id if event_post else None,
                    'discord_scheduled_event_id': event.discord_scheduled_event_id or '',
                    'discord_sync_status': event.discord_sync_status or '',
                    'discord_sync_error': event.discord_sync_error or '',
                })

        elif event_type == 'lfg':
            try:
                group_id = int(raw_id)
            except (ValueError, TypeError):
                return JsonResponse({'error': 'Invalid id'}, status=400)

            with get_db_session() as db:
                group = db.query(WebLFGGroup).filter_by(id=group_id).first()
                if not group:
                    return JsonResponse({'error': 'Not found'}, status=404)

                is_creator = bool(user_id and group.creator_id == user_id)

                members = db.query(WebLFGMember, WebUser).join(
                    WebUser, WebLFGMember.user_id == WebUser.id
                ).filter(
                    WebLFGMember.group_id == group_id,
                    WebLFGMember.status.in_(['joined', 'confirmed']),
                ).order_by(WebLFGMember.is_creator.desc(), WebLFGMember.joined_at).limit(30).all()

                members_data = [
                    {
                        'user_id': u.id,
                        'display_name': u.display_name or u.username,
                        'avatar_url': u.avatar_url or '',
                        'is_creator': m.is_creator,
                        'role': m.role or '',
                    }
                    for m, u in members
                ]

                viewer_is_member = any(m['user_id'] == user_id for m in members_data) if user_id else False
                share_url = f'/lfg/{group.share_token}/' if group.share_token else f'/lfg/{group.id}/'
                return JsonResponse({
                    'type': 'lfg',
                    'id': group.id,
                    'share_token': group.share_token or '',
                    'share_url': share_url,
                    'title': group.title,
                    'game_name': group.game_name or '',
                    'description': group.description or '',
                    'scheduled_time': group.scheduled_time,
                    'duration_hours': group.duration_hours,
                    'current_size': group.current_size,
                    'group_size': group.group_size,
                    'status': group.status,
                    'voice_platform': group.voice_platform or '',
                    'is_creator': is_creator,
                    'can_manage': is_creator,
                    'is_logged_in': bool(user_id),
                    'viewer_is_member': viewer_is_member,
                    'members': members_data,
                    'is_past': bool(group.scheduled_time and group.scheduled_time < now),
                })

        return JsonResponse({'error': 'type must be game_night or lfg'}, status=400)

    # POST actions
    if not user_id:
        return JsonResponse({'error': 'Login required'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    action = request.path.rstrip('/').split('/')[-1]  # rsvp | edit | cancel

    if action == 'rsvp':
        event_type = data.get('type')

        if event_type == 'lfg':
            try:
                group_id = int(data.get('id', ''))
            except (ValueError, TypeError):
                return JsonResponse({'error': 'Invalid id'}, status=400)
            rsvp_status = data.get('status')
            if rsvp_status not in ('going', 'remove'):
                return JsonResponse({'error': 'Invalid status'}, status=400)

            try:
                with get_db_session() as db:
                    existing = db.query(WebLFGMember).filter_by(
                        group_id=group_id,
                        user_id=user_id,
                        status='joined',
                    ).first()
                    if rsvp_status == 'going' and existing:
                        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
                        return JsonResponse({
                            'ok': True,
                            'viewer_is_member': True,
                            'current_size': group.current_size if group else 0,
                        })
                    if rsvp_status == 'remove' and not existing:
                        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
                        return JsonResponse({
                            'ok': True,
                            'viewer_is_member': False,
                            'current_size': group.current_size if group else 0,
                        })
                    if rsvp_status == 'remove' and existing and existing.is_creator:
                        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
                        return JsonResponse({
                            'ok': True,
                            'viewer_is_member': True,
                            'current_size': group.current_size if group else 0,
                        })
                    result = (
                        leave_canonical_lfg(db, request.web_user, group_id)
                        if rsvp_status == 'remove'
                        else join_canonical_lfg(db, request.web_user, group_id, {})
                    )
                    db.commit()
                    current_size = result.group.current_size
            except LFGError as error:
                return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)
            try:
                from app.questlog_web.fluxer_webhooks import queue_lfg_embed_edit_for_group
                queue_lfg_embed_edit_for_group(group_id, 'web')
            except Exception as error:
                logger.warning('Calendar LFG refresh failed for %s: %s', group_id, error)
            return JsonResponse({
                'ok': True,
                'viewer_is_member': rsvp_status == 'going',
                'current_size': current_size,
            })

        if event_type != 'game_night':
            return JsonResponse({'error': 'RSVP only supported for game_night or lfg'}, status=400)
        raw_id = str(data.get('id', '')).replace('gn-', '')
        try:
            gn_id = int(raw_id)
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Invalid id'}, status=400)
        status = data.get('status')
        if status not in ('going', 'maybe', 'not_going', 'remove'):
            return JsonResponse({'error': 'Invalid status'}, status=400)

        with get_db_session() as db:
            event = db.query(WebCommunityEvent).filter_by(id=gn_id, is_cancelled=False).first()
            if not event:
                return JsonResponse({'error': 'Not found'}, status=404)

            existing = db.query(WebCommunityEventRSVP).filter_by(event_id=gn_id, user_id=user_id).first()
            old_status = existing.status if existing else None

            def _adj(field, delta):
                setattr(event, field, max(0, getattr(event, field) + delta))

            if status == 'remove':
                if existing:
                    if old_status == 'going': _adj('rsvp_going', -1)
                    if old_status == 'maybe': _adj('rsvp_maybe', -1)
                    db.delete(existing)
            else:
                if existing:
                    if old_status == 'going': _adj('rsvp_going', -1)
                    if old_status == 'maybe': _adj('rsvp_maybe', -1)
                    existing.status = status
                else:
                    db.add(WebCommunityEventRSVP(event_id=gn_id, user_id=user_id, status=status, created_at=now))
                if status == 'going': _adj('rsvp_going', 1)
                if status == 'maybe': _adj('rsvp_maybe', 1)
            db.commit()
            return JsonResponse({
                'ok': True,
                'rsvp_going': event.rsvp_going,
                'rsvp_maybe': event.rsvp_maybe,
                'my_rsvp': None if status == 'remove' else status,
            })

    if action == 'edit':
        raw_id = str(data.get('id', '')).replace('gn-', '')
        try:
            gn_id = int(raw_id)
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Invalid id'}, status=400)

        with get_db_session() as db:
            event = db.query(WebCommunityEvent).filter_by(id=gn_id, is_cancelled=False).first()
            if not event:
                return JsonResponse({'error': 'Not found'}, status=404)
            community = db.query(WebCommunity).filter_by(id=event.community_id).first()
            if not community or community.owner_id != user_id:
                return JsonResponse({'error': 'Forbidden'}, status=403)

            if data.get('title'):
                event.title = data['title'].strip()[:200]
            if 'description' in data:
                event.description = (data.get('description') or '')[:1000] or None
            if 'game_tag_name' in data:
                event.game_tag_name = (data.get('game_tag_name') or '')[:200] or None
            if 'activity_type' in data:
                activity_type = (data.get('activity_type') or 'game_night').strip()
                if activity_type not in COMMUNITY_ACTIVITY_TYPES:
                    return JsonResponse({'error': 'Invalid activity type'}, status=400)
                event.activity_type = activity_type
            if 'location' in data:
                event.location = (data.get('location') or '')[:100] or None
            if data.get('starts_at'):
                ts = safe_int(data['starts_at'], 0, 1)
                if ts:
                    event.starts_at = ts
            if data.get('duration_mins'):
                event.duration_mins = safe_int(data['duration_mins'], 120, 15, 1440)
            if 'max_attendees' in data:
                event.max_attendees = safe_int(data.get('max_attendees'), None, 1, 9999) or None
            event.updated_at = now
            _record_community_event_legacy(db, community, event)
            discord_result = None
            if event.discord_scheduled_event_id:
                discord_result = _sync_native_discord_event(db, community, event)
            db.commit()
            return JsonResponse({'ok': True, 'discord_event': discord_result})

    if action == 'cancel':
        event_type = data.get('type', 'game_night')

        if event_type == 'lfg':
            try:
                group_id = int(data.get('id', ''))
            except (ValueError, TypeError):
                return JsonResponse({'error': 'Invalid id'}, status=400)
            try:
                with get_db_session() as db:
                    transition_canonical_lfg(
                        db, request.web_user, group_id, 'cancelled'
                    )
                    db.commit()
            except LFGError as error:
                return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)
            return JsonResponse({'ok': True})

        raw_id = str(data.get('id', '')).replace('gn-', '')
        try:
            gn_id = int(raw_id)
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Invalid id'}, status=400)

        with get_db_session() as db:
            event = db.query(WebCommunityEvent).filter_by(id=gn_id, is_cancelled=False).first()
            if not event:
                return JsonResponse({'error': 'Not found'}, status=404)
            community = db.query(WebCommunity).filter_by(id=event.community_id).first()
            if not community or community.owner_id != user_id:
                return JsonResponse({'error': 'Forbidden'}, status=403)
            discord_result = None
            if event.discord_scheduled_event_id or event.create_discord_event:
                discord_result = _sync_native_discord_event(db, community, event, action='delete')
                if not discord_result.get('ok'):
                    db.commit()
                    return JsonResponse({
                        'error': discord_result.get('error') or 'Discord cancellation failed.',
                        'discord_event': discord_result,
                    }, status=502)
            from app.questlog_web.legacy_history import remove_legacy_history_source
            remove_legacy_history_source(
                db,
                user_id=event.created_by,
                source_type='community_event',
                source_id=str(event.id),
            )
            event.is_cancelled = True
            event.updated_at = now
            db.commit()
            return JsonResponse({'ok': True, 'discord_event': discord_result})

    return JsonResponse({'error': 'Unknown action'}, status=400)
