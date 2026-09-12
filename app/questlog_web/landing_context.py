"""Privacy-aware public context for the QuestLog marketing landing page."""

import json
import logging
import random
import re

from app.db import get_db_session
from .community_identity import dedupe_community_rows

logger = logging.getLogger(__name__)
_landing_random = random.SystemRandom()


def _json_list(value):
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _sample_unique_users(users, limit=3, rng=None):
    """Choose a random landing sample with no repeated account IDs."""
    unique_users = {}
    for user in users:
        user_id = getattr(user, 'id', None)
        if user_id is not None and user_id not in unique_users:
            unique_users[user_id] = user
    pool = list(unique_users.values())
    sample_size = min(max(int(limit), 0), len(pool))
    return (rng or _landing_random).sample(pool, sample_size)


def build_public_landing_context():
    """Return public community proof without exposing private profile fields."""
    context = {
        'landing_gamers': [],
        'landing_stats': {
            'gamers': 0,
            'groups': 0,
            'communities': 0,
        },
        'lfg_groups': [],
        'live_streamers': [],
        'recently_streamed': [],
        'featured_communities': [],
    }

    try:
        from .models import (
            WebCommunity,
            WebCreatorProfile,
            WebLFGGroup,
            WebUser,
            WebUserGame,
        )

        with get_db_session() as db:
            eligible_users = db.query(WebUser).filter(
                WebUser.allow_discovery == True,
                WebUser.email_verified == True,
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
                WebUser.is_hidden == False,
            )
            eligible_user_rows = eligible_users.all()
            context['landing_stats']['gamers'] = len(eligible_user_rows)

            # The landing page is community discovery, not a permanent ranking.
            # Draw a fresh, duplicate-free set for every page request.
            gamer_rows = _sample_unique_users(eligible_user_rows, limit=3)
            gamer_ids = [user.id for user in gamer_rows]

            library_by_user = {}
            if gamer_ids:
                library_rows = db.query(WebUserGame).filter(
                    WebUserGame.web_user_id.in_(gamer_ids),
                ).order_by(
                    WebUserGame.is_favorite.desc(),
                    WebUserGame.updated_at.desc(),
                ).all()
                for game in library_rows:
                    library_by_user.setdefault(game.web_user_id, []).append(game)

            for user in gamer_rows:
                top_games = []
                for favorite in _json_list(user.favorite_games):
                    if isinstance(favorite, dict) and favorite.get('name'):
                        top_games.append({
                            'name': favorite['name'],
                            'cover_url': favorite.get('cover_url') or '',
                        })
                    elif isinstance(favorite, str) and favorite.strip():
                        top_games.append({
                            'name': favorite.strip(),
                            'cover_url': '',
                        })
                if not top_games and user.share_steam_library:
                    top_games = [{
                        'name': game.name,
                        'cover_url': game.cover_url or '',
                    } for game in library_by_user.get(user.id, [])]

                context['landing_gamers'].append({
                    'username': user.username,
                    'display_name': user.display_name or user.username,
                    'avatar_url': user.avatar_url or user.steam_avatar or '',
                    'bio': (user.bio or '').strip(),
                    'is_live': bool(user.is_live),
                    'live_url': user.live_url or '',
                    'current_game': (
                        user.current_game
                        if user.show_playing_status and user.current_game
                        else ''
                    ),
                    'follower_count': user.follower_count or 0,
                    'top_games': top_games[:3],
                })

            open_lfg_query = db.query(WebLFGGroup).filter(
                WebLFGGroup.status == 'open',
            )
            # The aggregate shows all groups currently forming. Group details
            # remain limited to records explicitly enabled for network discovery.
            context['landing_stats']['groups'] = open_lfg_query.count()
            public_lfg_query = open_lfg_query.filter(
                WebLFGGroup.allow_network_discovery == True,
            )
            for group in public_lfg_query.order_by(
                WebLFGGroup.created_at.desc(),
            ).limit(4).all():
                context['lfg_groups'].append({
                    'share_token': group.share_token,
                    'title': group.title,
                    'game_name': group.game_name,
                    'game_image_url': group.game_image_url or '',
                    'current_size': group.current_size or 1,
                    'group_size': group.group_size or 4,
                })

            community_query = db.query(WebCommunity).filter(
                WebCommunity.network_status == 'approved',
                WebCommunity.allow_discovery == True,
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
            )
            community_rows = community_query.order_by(
                WebCommunity.is_primary.desc(),
                WebCommunity.member_count.desc(),
            ).all()
            logical_communities = dedupe_community_rows(community_rows)
            context['landing_stats']['communities'] = len(logical_communities)
            for community in logical_communities[:3]:
                platform = (
                    community.platform.value
                    if hasattr(community.platform, 'value')
                    else str(community.platform or 'discord')
                )
                context['featured_communities'].append({
                    'slug': re.sub(
                        r'[^a-z0-9]+',
                        '-',
                        community.name.lower(),
                    ).strip('-'),
                    'name': community.name,
                    'avatar_url': community.icon_url or '',
                    'member_count': community.member_count or 0,
                    'platform': platform,
                })

            creator_rows = db.query(
                WebCreatorProfile,
                WebUser,
            ).join(
                WebUser,
                WebUser.id == WebCreatorProfile.user_id,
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
            ).limit(8).all()

            for creator, user in creator_rows:
                entry = {
                    'username': user.username,
                    'display_name': creator.display_name or user.display_name or user.username,
                    'avatar_url': creator.avatar_url or user.avatar_url or '',
                    'current_game': (
                        user.current_game
                        if user.show_playing_status and user.current_game
                        else ''
                    ),
                    'is_live': bool(user.is_live),
                }
                if user.is_live and len(context['live_streamers']) < 3:
                    context['live_streamers'].append(entry)
                elif len(context['recently_streamed']) < 3:
                    context['recently_streamed'].append(entry)

    except Exception as exc:
        logger.warning('public landing context failed: %s', exc)

    return context
