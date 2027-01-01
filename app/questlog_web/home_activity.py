"""Live activity shown on Home and Game Hubs.

Public records follow the same rules as the landing page: a Journey must be
shared by a discoverable account, and a group must be listed on the network.
"""

import logging
import random
import time
from urllib.parse import urlencode

from sqlalchemy import case, column, func, or_, select, table
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session
from app.journeys.state import SOURCE_SOULSLIKE, load_journey_state

from .game_artwork import igdb_preferred_portrait_url
from .game_identity import game_cover, game_hub_key
from .models import WebLFGGroup, WebUser

logger = logging.getLogger(__name__)

_FEED_STRIP_POOL = 30
_FEED_STRIP_SESSION_KEY = 'feed_strip_shown'
# Journeys the site owner has taken off the Feed strip.
_FEED_STRIP_HIDDEN_JOURNEYS = frozenset({'/soulslike/runs/public-102/'})

_SESSIONS = table(
    'sl_collection_sessions',
    *(column(name) for name in (
        'id', 'user_id', 'session_token', 'build_name', 'game', 'game_mode',
        'death_count', 'started_at', 'session_start_ts', 'ended_at', 'is_public', 'is_archived',
    )),
)
_BOSSES = table(
    'sl_session_bosses', column('id'), column('session_id'),
    column('boss_name'), column('is_defeated'), column('defeated_at'),
)
_ITEMS = table(
    'sl_collection_item_status', column('session_id'), column('is_collected'),
)
_PREFERENCES = table(
    'sl_user_preferences', column('user_id'), column('featured_run_token'),
)

_JOURNEY_LABELS = {
    'elden_ring': 'Elden Ring',
    'nrftw': 'No Rest for the Wicked',
    'mortal_shell_2': 'Mortal Shell II',
    'remnant_2': 'Remnant II',
    'crimson_desert': 'Crimson Desert',
    'dragons_dogma_2': "Dragon's Dogma 2",
    'ffxiv': 'Final Fantasy XIV',
}


# Hub key -> the game value the Journeys page uses to start one.
JOURNEY_START_KEYS = {
    'elden_ring': 'elden_ring',
    'elden_ring_reforged': 'err',
    'mortal_shell_2': 'mortal_shell_2',
    'remnant_2': 'remnant_2',
    'nrftw': 'nrftw',
    'crimson_desert': 'crimson_desert',
    'dragons_dogma_2': 'dragons_dogma_2',
    'enshrouded': 'enshrouded',
    'ffxiv': 'ffxiv',
}


def journey_start_url(web_user, game_key):
    """Return where this member starts a Journey for a game, or ''."""
    start_key = JOURNEY_START_KEYS.get(game_key)
    if not web_user or not start_key:
        return ''
    if start_key == 'ffxiv':
        from questlog_ffxiv_journeys.workspace import allowed

        if not allowed(web_user):
            return ''
    return f'/soulslike/runs/?game={start_key}#start-journey'


def journey_game_label(game, game_mode):
    """Return the title a player would use for a stored Journey game."""
    if (game or 'elden_ring') == 'elden_ring' and game_mode == 'err':
        return 'Elden Ring Reforged'
    key = game or 'elden_ring'
    return _JOURNEY_LABELS.get(key, key.replace('_', ' ').title())


def _cover(label, stored_url=''):
    return game_cover(label) or igdb_preferred_portrait_url(label, stored_url)


def load_public_journeys(limit=3):
    """Return the newest shared Journeys that are still being played."""
    query = (
        select(
            _SESSIONS.c.id, _SESSIONS.c.build_name, _SESSIONS.c.game,
            _SESSIONS.c.game_mode, _SESSIONS.c.death_count, WebUser.username,
        )
        .select_from(_SESSIONS.join(
            WebUser.__table__, WebUser.id == _SESSIONS.c.user_id,
        ))
        .where(
            _SESSIONS.c.is_public == 1,
            _SESSIONS.c.ended_at.is_(None),
            func.coalesce(_SESSIONS.c.is_archived, 0) == 0,
            or_(_SESSIONS.c.game.is_(None), _SESSIONS.c.game != 'ffxiv'),
            WebUser.is_banned == False,  # noqa: E712
            WebUser.is_disabled == False,  # noqa: E712
            WebUser.is_hidden == False,  # noqa: E712
            WebUser.email_verified == True,  # noqa: E712
            WebUser.allow_discovery == True,  # noqa: E712
        )
        .order_by(_SESSIONS.c.started_at.desc())
        .limit(limit)
    )
    try:
        with get_db_session() as db:
            rows = db.execute(query).mappings().all()
    except SQLAlchemyError:
        logger.warning('public Journeys unavailable for Home', exc_info=True)
        return []
    journeys = []
    for row in rows:
        label = journey_game_label(row['game'], row['game_mode'])
        journeys.append({
            'name': row['build_name'] or 'Untitled Journey',
            'game_label': label,
            'username': row['username'],
            'deaths': int(row['death_count'] or 0),
            'cover_url': _cover(label),
            'url': f"/soulslike/runs/public-{row['id']}/",
        })
    return journeys


def load_open_groups(limit=3):
    """Return open network groups, soonest scheduled first."""
    now = int(time.time())
    try:
        with get_db_session() as db:
            groups = db.query(WebLFGGroup).join(
                WebUser, WebUser.id == WebLFGGroup.creator_id,
            ).filter(
                WebLFGGroup.status == 'open',
                WebLFGGroup.allow_network_discovery == True,  # noqa: E712
                WebUser.is_banned == False,  # noqa: E712
                WebUser.is_disabled == False,  # noqa: E712
                or_(
                    WebLFGGroup.scheduled_time.is_(None),
                    WebLFGGroup.scheduled_time >= now,
                ),
            ).order_by(
                WebLFGGroup.scheduled_time.is_(None),
                WebLFGGroup.scheduled_time,
                WebLFGGroup.created_at.desc(),
            ).limit(limit).all()
            result = []
            for group in groups:
                size = max(1, min(int(group.group_size or 4), 40))
                filled = max(0, min(int(group.current_size or 1), size))
                result.append({
                    'title': group.title,
                    'game_name': group.game_name,
                    'scheduled_time': group.scheduled_time,
                    'filled': filled,
                    'size': size,
                    # A raid-sized group reads better as a number than as pips.
                    'seats': (
                        [index < filled for index in range(size)]
                        if size <= 8 else []
                    ),
                    'cover_url': _cover(
                        group.game_name, group.game_image_url or '',
                    ),
                    'url': (
                        f'/lfg/{group.share_token}/'
                        if group.share_token else '/lfg/'
                    ),
                })
            return result
    except SQLAlchemyError:
        logger.warning('open groups unavailable for Home', exc_info=True)
        return []


def load_public_builds(limit=3):
    """Return the newest public Elden Ring and Reforged builds."""
    found = []
    try:
        with get_db_session() as db:
            for table_name, label, game_key in (
                ('sl_er_builds', 'Elden Ring', 'elden_ring'),
                ('sl_err_builds', 'Elden Ring Reforged', 'err'),
            ):
                builds = table(table_name, *(column(name) for name in (
                    'user_id', 'name', 'share_token', 'is_public', 'updated_at',
                )))
                rows = db.execute(
                    select(builds.c.name, builds.c.share_token, builds.c.updated_at)
                    .select_from(builds.join(
                        WebUser.__table__, WebUser.id == builds.c.user_id,
                    ))
                    .where(
                        builds.c.is_public == 1,
                        builds.c.share_token.is_not(None),
                        WebUser.is_banned == False,  # noqa: E712
                        WebUser.is_disabled == False,  # noqa: E712
                        WebUser.is_hidden == False,  # noqa: E712
                        WebUser.allow_discovery == True,  # noqa: E712
                    )
                    .order_by(builds.c.updated_at.desc())
                    .limit(limit)
                ).mappings().all()
                found.extend({
                    'name': row['name'] or 'Untitled build',
                    'game_label': label,
                    'updated_at': row['updated_at'] or 0,
                    'cover_url': game_cover(label),
                    'url': '/soulslike/builder/?' + urlencode({
                        'view': row['share_token'], 'game': game_key,
                    }),
                } for row in rows)
    except SQLAlchemyError:
        logger.warning('public builds unavailable for the Feed', exc_info=True)
        return []
    found.sort(key=lambda build: build['updated_at'], reverse=True)
    return found[:limit]


def load_live_player():
    """Return one player who is live now and shares that on the marquee."""
    try:
        with get_db_session() as db:
            user = db.query(WebUser).filter(
                WebUser.is_live == 1,
                WebUser.live_checked_at >= int(time.time()) - 86400,
                WebUser.live_url.is_not(None),
                WebUser.ticker_show_live == True,  # noqa: E712
                WebUser.is_banned == False,  # noqa: E712
                WebUser.is_disabled == False,  # noqa: E712
                WebUser.is_hidden == False,  # noqa: E712
                WebUser.allow_discovery == True,  # noqa: E712
            ).order_by(WebUser.live_checked_at.desc()).first()
            if not user:
                return None
            return {
                'name': user.display_name or user.username,
                'title': user.live_title or 'Live now',
                'avatar_url': user.avatar_url or '',
                'url': f'/u/{user.username}/',
            }
    except SQLAlchemyError:
        logger.warning('live player unavailable for the Feed', exc_info=True)
        return None


def _next_pick(items, last_url):
    """Return a random item, never the one shown on the previous visit."""
    fresh = [item for item in items if item['url'] != last_url]
    choices = fresh or items
    return random.choice(choices) if choices else None


def build_feed_strip(session=None):
    """Collect what is happening now, changing the cards on every visit."""
    shown = (session or {}).get(_FEED_STRIP_SESSION_KEY)
    shown = shown if isinstance(shown, dict) else {}
    pools = {
        'journey': [
            journey for journey in load_public_journeys(limit=_FEED_STRIP_POOL)
            if journey['url'] not in _FEED_STRIP_HIDDEN_JOURNEYS
        ],
        'group': load_open_groups(limit=_FEED_STRIP_POOL),
        'build': load_public_builds(limit=_FEED_STRIP_POOL),
    }
    picks = {
        kind: _next_pick(items, shown.get(kind))
        for kind, items in pools.items()
    }
    if session is not None:
        session[_FEED_STRIP_SESSION_KEY] = {
            kind: pick['url'] for kind, pick in picks.items() if pick
        }
    return {'live': load_live_player(), **picks}


def load_member_journeys(user_id, game_key=''):
    """Return the member's active Journey for each game, main Journey first.

    A game with several active Journeys shows the featured one, or the one
    played most recently. Pass game_key to load a single game.
    """
    played = func.coalesce(_SESSIONS.c.session_start_ts, _SESSIONS.c.started_at)
    try:
        with get_db_session() as db:
            featured = db.execute(
                select(_PREFERENCES.c.featured_run_token)
                .where(_PREFERENCES.c.user_id == user_id).limit(1)
            ).scalar()
            active = db.execute(
                select(_SESSIONS).where(
                    _SESSIONS.c.user_id == user_id,
                    _SESSIONS.c.ended_at.is_(None),
                    func.coalesce(_SESSIONS.c.is_archived, 0) == 0,
                ).order_by(
                    case((_SESSIONS.c.session_token == (featured or ''), 0), else_=1),
                    played.desc(), _SESSIONS.c.id.desc(),
                )
            ).mappings().all()
            chosen = {}
            for row in active:
                label = journey_game_label(row['game'], row['game_mode'])
                key = game_hub_key(label) or label
                if not game_key or key == game_key:
                    chosen.setdefault(key, (label, row))
            if not chosen:
                return []
            ids = [row['id'] for _label, row in chosen.values()]
            bosses = {
                session_id: (int(total), int(killed))
                for session_id, total, killed in db.execute(
                    select(
                        _BOSSES.c.session_id, func.count(),
                        func.coalesce(func.sum(_BOSSES.c.is_defeated), 0),
                    ).where(_BOSSES.c.session_id.in_(ids))
                    .group_by(_BOSSES.c.session_id)
                )
            }
            items = {
                session_id: (int(total), int(found))
                for session_id, total, found in db.execute(
                    select(
                        _ITEMS.c.session_id, func.count(),
                        func.coalesce(func.sum(_ITEMS.c.is_collected), 0),
                    ).where(_ITEMS.c.session_id.in_(ids))
                    .group_by(_ITEMS.c.session_id)
                )
            }
            journeys = []
            for key, (label, row) in chosen.items():
                last_boss = db.execute(
                    select(_BOSSES.c.boss_name).where(
                        _BOSSES.c.session_id == row['id'],
                        _BOSSES.c.is_defeated == 1,
                    ).order_by(
                        func.coalesce(_BOSSES.c.defeated_at, 0).desc(),
                        _BOSSES.c.id.desc(),
                    ).limit(1)
                ).scalar()
                state = load_journey_state(
                    db, source_type=SOURCE_SOULSLIKE,
                    source_id=row['session_token'], owner_user_id=user_id,
                    is_owner=True,
                )
                bosses_total, bosses_killed = bosses.get(row['id'], (0, 0))
                items_total, items_found = items.get(row['id'], (0, 0))
                journeys.append({
                    'name': row['build_name'] or 'Untitled Journey',
                    'url': f"/soulslike/runs/{row['session_token']}/",
                    'game_label': label,
                    'game_key': game_hub_key(label),
                    'cover_url': _cover(label),
                    'deaths': int(row['death_count'] or 0),
                    'bosses_killed': bosses_killed,
                    'bosses_total': bosses_total,
                    # The ring is drawn as an SVG dash on a 100-unit path.
                    'bosses_percent': (
                        round(bosses_killed * 100 / bosses_total)
                        if bosses_total else 0
                    ),
                    'items_found': items_found,
                    'items_total': items_total,
                    'last_boss': last_boss or '',
                    'current_goal': state.get('current_goal') or '',
                    'next_action': state.get('next_action') or '',
                })
            return journeys
    except SQLAlchemyError:
        logger.warning('member Journeys unavailable', exc_info=True)
        return []


def load_member_journey(user_id):
    """Return the member's featured Journey, or the one played most recently."""
    journeys = load_member_journeys(user_id)
    return journeys[0] if journeys else None


def build_legacy_progress(web_user):
    """Return the five Legacy ranks and progress toward the next one."""
    from .helpers import LEGACY_TIER_NAMES, LEGACY_TIERS

    score = max(0, int(getattr(web_user, 'legacy_score', 0) or 0))
    current = int(getattr(web_user, 'legacy_tier', 1) or 1)
    starts = {tier: threshold for threshold, tier in LEGACY_TIERS}
    goal = starts.get(current + 1)
    return {
        'score': score,
        'name': LEGACY_TIER_NAMES.get(current, 'Wanderer'),
        'next_name': LEGACY_TIER_NAMES.get(current + 1, ''),
        'goal': goal or score or 1,
        'points_left': max(0, goal - score) if goal else 0,
        'ranks': [
            {'tier': tier, 'name': name, 'reached': tier <= current}
            for tier, name in sorted(LEGACY_TIER_NAMES.items())
        ],
    }


def build_member_landing(web_user):
    """Return everything the signed-in Home adds to the landing context."""
    from .landing_context import build_landing_game_capabilities

    journeys = load_member_journeys(web_user.id)
    by_game = {
        journey['game_key']: journey
        for journey in journeys if journey['game_key']
    }
    starts = []
    for key, game in build_landing_game_capabilities().items():
        url = '' if key in by_game else journey_start_url(web_user, key)
        if url:
            starts.append({'key': key, 'name': game['name'], 'url': url})
    return {
        'home_journey': journeys[0] if journeys else None,
        'home_journeys': by_game,
        'home_journey_starts': starts,
        # Games without Journeys keep their cover in the side panel.
        'home_journey_panels': {*by_game, *(start['key'] for start in starts)},
        'home_public_journeys': load_public_journeys(),
        'home_open_groups': load_open_groups(),
        'home_legacy': build_legacy_progress(web_user),
    }
