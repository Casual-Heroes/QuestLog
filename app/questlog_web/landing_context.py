"""Privacy-aware public context for the QuestLog marketing landing page."""

import json
import logging
import os
import random
import re
import time
from datetime import datetime, timezone

from sqlalchemy import bindparam, column, select, table, text
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session
from .community_identity import dedupe_community_rows
from .game_identity import game_cover
from app.journeys.state import SOURCE_SOULSLIKE, load_journey_state

logger = logging.getLogger(__name__)
_landing_random = random.SystemRandom()
_PUBLIC_JOURNEY_TOKEN_RE = re.compile(r'^[A-Za-z0-9_-]{8,128}$')


_ELDEN_RING_CARD_TOOLS = ('Bosses', 'Weapons', 'Builds', 'Journeys', 'Database')


_LANDING_GAME_CAPABILITIES = {
    'elden_ring': {
        'name': 'Elden Ring', 'aliases': ['elden ring'],
        'hub_href': '/soulslike/elden-ring/',
        'cover_url': '/static/questlog_web/hub-covers/elden-ring.3ad82b55c246.webp',
        'badge': 'Live Tracking',
        'capabilities': [*_ELDEN_RING_CARD_TOOLS, 'LIVE Tracking'],
        'destination': 'soulslike', 'label': 'Elden Ring Journey tools',
        'copy': 'Track a Journey, plan a build, review bosses, and share progress.',
        'actions': [
            {'href': '/soulslike/runs/?game=elden_ring', 'icon': 'route', 'title': 'Start a Journey', 'copy': 'Create or resume an Elden Ring run', 'color': 'amber', 'intent': 'tracker'},
            {'href': '/soulslike/builder/?game=elden_ring', 'icon': 'shield-halved', 'title': 'Plan a Build', 'copy': 'Build for Elden Ring', 'color': 'amber', 'intent': 'build'},
        ],
    },
    'elden_ring_reforged': {
        'name': 'Elden Ring Reforged', 'aliases': ['elden ring reforged'],
        'hub_href': '/soulslike/err/',
        'cover_url': '/static/questlog_web/hub-covers/elden-ring-reforged-portrait.aea489c5e365.webp',
        'badge': 'Live Tracking',
        'capabilities': [*_ELDEN_RING_CARD_TOOLS, 'LIVE Tracking'],
        'destination': 'soulslike', 'label': 'Elden Ring Reforged Journey tools',
        'copy': 'Track the run, use Reforged build data, and keep boss progress together.',
        'actions': [
            {'href': '/soulslike/runs/?game=err', 'icon': 'route', 'title': 'Start a Journey', 'copy': 'Create or resume a Reforged run', 'color': 'amber', 'intent': 'tracker'},
            {'href': '/soulslike/builder/?game=err', 'icon': 'shield-halved', 'title': 'Plan a Reforged Build', 'copy': 'Use the Reforged builder', 'color': 'violet', 'intent': 'build'},
        ],
    },
    'elden_ring_vins': {
        'name': 'Elden Ring Vins', 'aliases': ['elden ring vins', 'vins'],
        'hub_href': '/soulslike/elden-ring-vins/',
        'cover_url': '/static/questlog_web/hub-covers/elden-ring-vins-portrait.c1caf9475ec7.webp',
        'badge': 'Journey + Build',
        'capabilities': list(_ELDEN_RING_CARD_TOOLS),
        'destination': 'soulslike', 'label': 'Elden Ring Vins tools',
        'copy': 'Plan Vins equipment and compare weapon scaling. Live tracking coming soon.',
        'actions': [{'href': '/soulslike/elden-ring-vins/builder/', 'icon': 'shield-halved',
                     'title': 'Plan a Vins Build', 'copy': 'Create a browser draft with Vins equipment',
                     'color': 'teal', 'intent': 'build'},
                    {'href': '/soulslike/database/elden-ring-vins/', 'icon': 'book',
                     'title': 'Explore Vins', 'copy': 'Browse the isolated Vins release',
                     'color': 'violet', 'intent': 'reference'}],
    },
    'elden_ring_convergence': {
        'name': 'Elden Ring The Convergence', 'aliases': ['elden ring convergence', 'the convergence'],
        'hub_href': '/soulslike/elden-ring-convergence/',
        'cover_url': (
            '/static/questlog_web/hub-covers/'
            'elden-ring-convergence-portrait.8283c80db9fe.webp'
        ),
        'badge': 'Journey + Build', 'capabilities': list(_ELDEN_RING_CARD_TOOLS),
        'destination': 'soulslike', 'label': 'The Convergence reference',
        'copy': 'Explore Convergence equipment and spells. Live tracking coming soon.',
        'actions': [{'href': '/soulslike/database/elden-ring-convergence/', 'icon': 'book',
                     'title': 'Browse database', 'copy': 'Find a Convergence regulation row',
                     'color': 'violet', 'intent': 'reference'}],
    },
    'mortal_shell_2': {
        'name': 'Mortal Shell II', 'aliases': ['mortal shell ii', 'mortal shell 2'],
        'hub_href': '/soulslike/mortal-shell-2/',
        'cover_url': '/static/questlog_web/hub-covers/mortal-shell-ii.875a3702a2e8.webp',
        'badge': 'Journey + Build',
        'capabilities': ['Journeys', 'Builds', 'Bosses', 'Reference'],
        'destination': 'soulslike', 'label': 'Mortal Shell II Journey tools',
        'copy': 'Track a Journey and use the available build, boss, shell, and item tools.',
        'actions': [
            {'href': '/soulslike/runs/?game=mortal_shell_2', 'icon': 'route', 'title': 'Start a Journey', 'copy': 'Create or resume a Mortal Shell II run', 'color': 'amber', 'intent': 'tracker'},
            {'href': '/soulslike/builder/?game=mortal_shell_2', 'icon': 'shield-halved', 'title': 'Plan a Build', 'copy': 'Use the Mortal Shell II builder', 'color': 'amber', 'intent': 'build'},
        ],
    },
    'remnant_2': {
        'name': 'Remnant II', 'aliases': ['remnant ii', 'remnant 2'],
        'hub_href': '/soulslike/r2/',
        'cover_url': '/static/questlog_web/hub-covers/remnant-ii.e66a95c54efe.webp',
        'badge': 'Journey + Build',
        'capabilities': ['Builds', 'Archetypes', 'Equipment', 'Shared Journeys'],
        'destination': 'soulslike', 'label': 'Remnant II Journey tools',
        'copy': 'Explore Journeys, plan and save builds, and use the dedicated game hub.',
        'actions': [
            {'href': '/soulslike/runs/?game=remnant_2', 'icon': 'route', 'title': 'Start a Journey', 'copy': 'Create a private Remnant II Journey', 'color': 'amber', 'intent': 'tracker'},
            {'href': '/soulslike/builder/?game=remnant_2', 'icon': 'shield-halved', 'title': 'Plan a Build', 'copy': 'Use the Remnant II build planner', 'color': 'rose', 'intent': 'build'},
            {'href': '/soulslike/community-runs/?game=remnant_2', 'icon': 'route', 'title': 'Explore Journeys', 'copy': 'See shared Remnant II playthroughs', 'color': 'amber', 'intent': 'tracker'},
        ],
    },
    'nrftw': {
        'name': 'No Rest for the Wicked',
        'aliases': ['no rest for the wicked', 'nrftw'],
        'hub_href': '/soulslike/nrftw/',
        'cover_url': '/static/questlog_web/hub-covers/no-rest-for-the-wicked.6c7fdb3cab60.webp',
        'badge': 'Journey + Build',
        'capabilities': ['Journeys', 'Builds', 'Items', 'World Reference'],
        'destination': 'soulslike', 'label': 'No Rest for the Wicked tools',
        'copy': 'Track a Journey, plan builds, and use the item, world, and boss reference.',
        'actions': [
            {'href': '/soulslike/runs/?game=nrftw', 'icon': 'route', 'title': 'Start a Journey', 'copy': 'Create or resume a Wicked run', 'color': 'amber', 'intent': 'tracker'},
            {'href': '/soulslike/nrftw/builder/', 'icon': 'shield-halved', 'title': 'Plan a Build', 'copy': 'Use the Wicked build planner', 'color': 'amber', 'intent': 'build'},
        ],
    },
    'enshrouded': {
        'name': 'Enshrouded', 'aliases': ['enshrouded'],
        'hub_href': '/survival/enshrouded/',
        'cover_url': '/static/questlog_web/hub-covers/enshrouded.bc4a047d52e7.webp',
        'badge': 'Journey + Build',
        'capabilities': ['Realm Status', 'World Rules', 'Expeditions', 'Realm Chronicle'],
        'destination': 'survival', 'label': 'Enshrouded server and community tools',
        'copy': 'Follow ShroudQuest, form expeditions, and share what the realm discovers and builds.',
        'actions': [
            {'href': '/survival/enshrouded/', 'icon': 'fire-flame-curved', 'title': 'Explore ShroudQuest', 'copy': 'See the live realm and community chronicle', 'color': 'amber', 'intent': 'community'},
            {'href': '/gamers/?game=Enshrouded#by-game', 'icon': 'users', 'title': 'Find Players', 'copy': 'See who else plays Enshrouded', 'color': 'emerald', 'intent': 'players'},
        ],
    },
    'ffxiv': {
        'name': 'Final Fantasy XIV',
        'aliases': ['final fantasy xiv', 'final fantasy 14', 'ffxiv'],
        'hub_href': '/ffxiv/tools/',
        'cover_url': '/static/questlog_web/hub-covers/final-fantasy-xiv.e1a81e2676eb.webp',
        'badge': 'Utility Suite',
        'capabilities': ['Character Tools', 'Planning', 'Collections', 'Free Company', 'Elric-FFXIV'],
        'destination': 'ffxiv', 'label': 'Final Fantasy XIV utility suite',
        'copy': 'Use character, collection, reset, hunt, market, planning, and Free Company tools.',
        'actions': [
            {'href': '/ffxiv/tools/fc/', 'icon': 'house', 'title': 'Free Company Tools', 'copy': 'Open Free Company utilities', 'color': 'indigo', 'intent': 'community'},
            {'href': '/gamers/?game=Final%20Fantasy%20XIV#by-game', 'icon': 'users', 'title': 'Find Players', 'copy': 'See who else plays FFXIV', 'color': 'emerald', 'intent': 'players'},
        ],
    },
    'wow_forever': {
        'name': 'WoW Forever', 'aliases': ['wow forever', 'world of warcraft forever'],
        'hub_href': '/mmo/wow-forever/',
        'cover_url': '/static/questlog_web/hub-covers/wow-forever.2cf400ce5136.webp',
        'badge': 'Utility Suite',
        'capabilities': ['Elric-WoW', 'Quest Database', 'My Character'],
        'destination': 'mmo', 'label': 'WoW Forever utility suite',
        'copy': 'Find quests, view your character, and meet the Elric-WoW add-on.',
        'actions': [
            {'href': '/mmo/wow-forever/quests/', 'icon': 'book', 'title': 'Browse Quests', 'copy': 'Search by quest name or ID', 'color': 'violet'},
            {'href': '/mmo/wow-forever/alfador-wow/', 'icon': 'puzzle-piece', 'title': 'Open Elric-WoW', 'copy': 'See how the add-on works', 'color': 'indigo'},
        ],
    },
    'crimson_desert': {
        'name': 'Crimson Desert', 'aliases': ['crimson desert'],
        'hub_href': '/soulslike/crimson-desert/',
        'cover_url': '/static/questlog_web/hub-covers/crimson-desert.e810f30e4f63.webp',
        'badge': 'Journey + Build',
        'capabilities': ['Builds', 'Database', 'Manual Journeys', 'Objectives'],
        'destination': 'crimson_desert', 'label': 'Crimson Desert planning tools',
        'copy': 'Track your Journey, look up equipment, and plan a build.',
        'actions': [
            {'href': '/soulslike/runs/?game=crimson_desert', 'icon': 'route', 'title': 'Start a Journey', 'copy': 'Create a private Crimson Desert Journey', 'color': 'amber', 'intent': 'tracker'},
            {'href': '/soulslike/crimson-desert/builder/', 'icon': 'shield-halved', 'title': 'Plan a Build', 'copy': 'Use the current equipment planner', 'color': 'rose', 'intent': 'build'},
            {'href': '/soulslike/database/crimson-desert/', 'icon': 'book', 'title': 'Browse the Database', 'copy': 'Explore the available equipment data', 'color': 'violet', 'intent': 'tracker'},
        ],
    },
    'dragons_dogma_2': {
        'name': "Dragon's Dogma 2",
        'aliases': ["dragon's dogma 2", 'dragons dogma 2', 'dd2'],
        'hub_href': '/soulslike/database/dragons-dogma-2/',
        'home_href': '/soulslike/dragons-dogma-2/',
        'cover_url': '/static/questlog_web/hub-covers/dragons-dogma-2.7f4e294529b4.webp',
        'badge': 'Journey + Build',
        'capabilities': [
            'Journeys', 'Arisen Builds', 'Pawn Builds', 'Game Database',
        ],
        'destination': 'soulslike',
        'label': "Dragon's Dogma 2 Journey tools",
        'copy': (
            'Choose an objective, plan an Arisen or Pawn loadout, and keep '
            'useful quests, equipment, and discoveries with your Journey.'
        ),
        'actions': [
            {
                'href': '/soulslike/runs/?game=dragons_dogma_2',
                'icon': 'route',
                'title': 'Start a Journey',
                'copy': "Create or resume a Dragon's Dogma 2 Journey",
                'color': 'amber',
                'intent': 'tracker',
            },
            {
                'href': '/soulslike/builder/?game=dragons_dogma_2',
                'icon': 'shield-halved',
                'title': 'Plan a Build',
                'copy': 'Plan an Arisen, Main Pawn, or party loadout',
                'color': 'amber',
                'intent': 'build',
            },
            {
                'href': '/soulslike/database/dragons-dogma-2/',
                'icon': 'book',
                'title': 'Browse the Database',
                'copy': 'Find quests, NPCs, equipment, merchants, and more',
                'color': 'violet',
                'intent': 'tracker',
            },
        ],
    },
    'helldivers_2': {
        'name': 'Helldivers 2', 'aliases': ['helldivers 2', 'helldivers ii'],
        'hub_href': '/helldivers-2/',
        'cover_url': '/static/questlog_web/hub-covers/helldivers-2.e21293659a7a.webp',
        'badge': 'Operations Hub',
        'hub_cta': 'Open Operations Hub',
        'capabilities': [
            'Command Center', 'Armory', 'Loadouts', 'War Records',
        ],
        'destination': 'helldivers_2',
        'label': 'Helldivers 2 operations hub',
        'copy': (
            'Follow Major Orders, active campaigns, and Super Earth dispatches '
            'from one operations hub.'
        ),
        'actions': [],
    },
}

_LANDING_PLANNED_GAMES = ({
    'key': 'soulframe',
    'name': 'Soulframe',
    'badge': 'Planned',
    'copy': 'A dedicated Game Hub is planned. Live tools will appear only when they are ready to use.',
    'cover_url': '/static/questlog_web/hub-covers/soulframe.2b5350b20e5d.webp',
},)

_LANDING_JOURNEY_EXAMPLES = {
    'elden_ring': {
        'name': 'Elden Ring Journey', 'game_label': 'Elden Ring',
        'deaths': 42, 'items_collected': 118, 'items_total': 164,
        'bosses_defeated': 14, 'bosses_total': 23,
        'last_boss': 'Most recently defeated boss',
        'current_goal': 'Finish the current region',
        'next_action': 'Return to the next Site of Grace',
        'action_url': '/soulslike/elden-ring/',
    },
    'elden_ring_reforged': {
        'name': 'Reforged Journey',
        'game_label': 'Elden Ring Reforged', 'deaths': 67,
        'items_collected': 142, 'items_total': 210,
        'bosses_defeated': 19, 'bosses_total': 31,
        'last_boss': 'Most recently defeated Reforged boss',
        'current_goal': 'Prepare for the next legacy dungeon',
        'next_action': 'Review the build before the next attempt',
        'action_url': '/soulslike/err/',
    },
    'mortal_shell_2': {
        'name': 'Mortal Shell II Journey',
        'game_label': 'Mortal Shell II', 'deaths': 18,
        'items_collected': 36, 'items_total': 58,
        'bosses_defeated': 5, 'bosses_total': 11,
        'last_boss': 'Most recently defeated boss',
        'current_goal': 'Strengthen the current shell',
        'next_action': 'Explore the unfinished area',
        'action_url': '/soulslike/mortal-shell-2/',
    },
    'remnant_2': {
        'name': 'Remnant II Journey', 'game_label': 'Remnant II',
        'deaths': 24, 'items_collected': 73, 'items_total': 112,
        'bosses_defeated': 9, 'bosses_total': 16,
        'last_boss': 'Most recently defeated world boss',
        'current_goal': 'Finish the current campaign world',
        'next_action': 'Revisit the last checkpoint with the updated build',
        'action_url': '/soulslike/r2/',
    },
    'nrftw': {
        'name': 'Wicked Journey',
        'game_label': 'No Rest for the Wicked', 'deaths': 31,
        'items_collected': 84, 'items_total': 127,
        'bosses_defeated': 7, 'bosses_total': 13,
        'last_boss': 'Most recently defeated boss',
        'current_goal': 'Improve gear for the next region',
        'next_action': 'Return to Sacrament and prepare supplies',
        'action_url': '/soulslike/nrftw/',
    },
    'enshrouded': {
        'name': 'Enshrouded Journey', 'game_label': 'Enshrouded',
        'deaths': 8, 'items_collected': 29, 'items_total': 47,
        'bosses_defeated': 3, 'bosses_total': 8,
        'last_boss': 'Most recently defeated encounter',
        'current_goal': 'Expand the shared base',
        'next_action': 'Gather materials with the group',
        'action_url': '/survival/enshrouded/', 'concept_only': True,
    },
    'ffxiv': {
        'name': 'FFXIV Journey',
        'game_label': 'Final Fantasy XIV', 'deaths': 0,
        'items_collected': 21, 'items_total': 36,
        'bosses_defeated': 4, 'bosses_total': 8,
        'last_boss': 'Most recently completed duty',
        'current_goal': 'Finish the current character goal',
        'next_action': 'Continue the next planned activity',
        'action_url': '/ffxiv/tools/', 'concept_only': True,
    },
    'crimson_desert': {
        'name': 'Crimson Desert Journey',
        'game_label': 'Crimson Desert', 'deaths': 12,
        'items_collected': 32, 'items_total': 71,
        'bosses_defeated': 6, 'bosses_total': 15,
        'last_boss': 'Most recently defeated boss',
        'current_goal': 'Continue the current exploration goal',
        'next_action': 'Review equipment before moving on',
        'action_url': '/soulslike/crimson-desert/', 'concept_only': True,
    },
    'dragons_dogma_2': {
        'name': "Dragon's Dogma 2 Journey",
        'game_label': "Dragon's Dogma 2",
        'deaths': 14,
        'items_collected': 46,
        'items_total': 82,
        'bosses_defeated': 4,
        'bosses_total': 12,
        'last_boss': 'Most recently defeated monster',
        'current_goal': 'Continue the current quest',
        'next_action': 'Review the loadout before setting out',
        'action_url': '/soulslike/database/dragons-dogma-2/',
    },
    'helldivers_2': {
        'name': 'Helldivers 2 War Record',
        'game_label': 'Helldivers 2',
        'deaths': 19,
        'items_collected': 24,
        'items_total': 36,
        'bosses_defeated': 5,
        'bosses_total': 9,
        'last_boss': 'Most recently completed operation',
        'current_goal': 'Contribute to the active Major Order',
        'next_action': 'Review the next operation and loadout',
        'action_url': '/helldivers-2/',
        'concept_only': True,
    },
}


def build_landing_game_capabilities():
    """Return the audited server-owned actions for promoted landing games."""
    return _LANDING_GAME_CAPABILITIES


def build_landing_planned_games():
    """Return roadmap cards that are explicitly not presented as live tools."""
    return _LANDING_PLANNED_GAMES


def build_landing_game_capabilities_json():
    """Serialize the registry for a non-executable JSON script data block."""
    payload = json.dumps(
        _LANDING_GAME_CAPABILITIES,
        ensure_ascii=True,
        separators=(',', ':'),
    )
    # Keep the payload safe when Django marks it as trusted inside the inert
    # application/json block. In particular, user-facing labels added later
    # must never be able to terminate the script element.
    return payload.translate(str.maketrans({
        '<': r'\u003C',
        '>': r'\u003E',
        '&': r'\u0026',
    }))


def _finalize_journey_showcase(showcase, *, is_example):
    result = dict(showcase)
    result['is_example'] = bool(is_example)
    result['items_collected'] = int(result.get('items_collected') or 0)
    result['items_total'] = int(result.get('items_total') or 0)
    result['items_remaining'] = max(
        0, result['items_total'] - result['items_collected'],
    )
    result['bosses_defeated'] = int(result.get('bosses_defeated') or 0)
    result['bosses_total'] = int(result.get('bosses_total') or 0)
    result['bosses_remaining'] = max(
        0, result['bosses_total'] - result['bosses_defeated'],
    )
    result.setdefault('build', None)
    result.setdefault('owner_username', '')
    result.setdefault('current_goal', None)
    result.setdefault('next_action', None)
    result.setdefault('last_boss', '')
    result.setdefault('is_active', not is_example)
    result['updated_label'] = _landing_updated_label(result.get('updated_at'))
    if is_example:
        result.setdefault('action_label', 'Explore current tools')
    else:
        result.setdefault('action_label', 'Open the public Journey')
    return result


def _landing_updated_label(value):
    """Return a stable, plain-language freshness label for public proof."""
    try:
        timestamp = int(value or 0)
    except (TypeError, ValueError):
        return ''
    if timestamp <= 0:
        return ''
    age_seconds = max(0, int(time.time()) - timestamp)
    if age_seconds < 3600:
        return 'within the last hour'
    if age_seconds < 86400:
        return 'today'
    age_days = age_seconds // 86400
    if age_days < 30:
        return f'{age_days} day' + ('' if age_days == 1 else 's') + ' ago'
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime(
        '%b %d, %Y',
    ).replace(' 0', ' ')


def _journey_capability_key(game, game_mode):
    if game == 'elden_ring':
        return 'elden_ring_reforged' if game_mode == 'err' else 'elden_ring'
    return {
        'mortal_shell_2': 'mortal_shell_2',
        'nrftw': 'nrftw',
    }.get(game)


def _public_er_build_query(game_mode: str):
    builds = table(
        'sl_err_builds' if game_mode == 'err' else 'sl_er_builds',
        column('id'), column('user_id'), column('is_public'),
        column('name'), column('total_level'), column('share_token'),
    )
    return select(builds.c.name, builds.c.total_level, builds.c.share_token).where(
        builds.c.id == bindparam('build_id'),
        builds.c.user_id == bindparam('user_id'),
        builds.c.is_public == 1,
    ).limit(1)


def _public_build_for_journey(db, row):
    build_id = row.get('build_id')
    if not build_id:
        return None
    game = row.get('game')
    game_mode = row.get('game_mode') or 'vanilla'
    try:
        if game == 'elden_ring':
            build = db.execute(_public_er_build_query(game_mode), {
                'build_id': build_id, 'user_id': row.get('user_id'),
            }).mappings().first()
            game_query = '&game=err' if game_mode == 'err' else ''
        elif game == 'mortal_shell_2':
            build = db.execute(text("""
                SELECT name, NULL AS total_level, share_token
                FROM ms2_builds
                WHERE id=:build_id AND user_id=:user_id AND is_public=1
                LIMIT 1
            """), {
                'build_id': build_id, 'user_id': row.get('user_id'),
            }).mappings().first()
            game_query = '&game=mortal_shell_2'
        elif game == 'nrftw':
            build = db.execute(text("""
                SELECT name, NULL AS total_level, share_token
                FROM sl_builds_v2
                WHERE id=:build_id AND user_id=:user_id
                  AND game_key='no_rest_for_the_wicked' AND is_public=1
                LIMIT 1
            """), {
                'build_id': build_id, 'user_id': row.get('user_id'),
            }).mappings().first()
            game_query = '&game=nrftw'
        else:
            return None
    except SQLAlchemyError:
        logger.warning('public landing linked build unavailable', exc_info=True)
        return None
    token = str((build or {}).get('share_token') or '').strip()
    if not build or not _PUBLIC_JOURNEY_TOKEN_RE.fullmatch(token):
        return None
    return {
        'name': build.get('name') or 'Linked build',
        'level': int(build.get('total_level') or 0),
        'url': f'/soulslike/builder/?view={token}{game_query}',
    }


def _featured_public_journey_id():
    value = os.getenv('QUESTLOG_LANDING_PUBLIC_JOURNEY_ID', '').strip()
    if re.fullmatch(r'[1-9][0-9]{0,18}', value):
        return int(value)
    return None


def build_landing_journey_showcases():
    """Return one privacy-safe real or explicitly illustrative card per game."""
    showcases = {
        key: _finalize_journey_showcase(value, is_example=True)
        for key, value in _LANDING_JOURNEY_EXAMPLES.items()
    }
    try:
        featured_id = _featured_public_journey_id()
        with get_db_session() as db:
            rows = db.execute(text("""
                SELECT s.id, s.session_token, s.build_name, s.game,
                       s.game_mode, s.death_count, s.ended_at, s.build_id,
                       s.user_id, s.started_at, u.username,
                       (SELECT COUNT(*) FROM sl_collection_item_status i
                        WHERE i.session_id=s.id) AS items_total,
                       (SELECT COALESCE(SUM(i.is_collected), 0)
                        FROM sl_collection_item_status i
                        WHERE i.session_id=s.id) AS items_collected,
                       (SELECT COUNT(*) FROM sl_session_bosses b
                        WHERE b.session_id=s.id) AS bosses_total,
                       (SELECT COUNT(*) FROM sl_session_bosses b
                        WHERE b.session_id=s.id AND b.is_defeated=1)
                           AS bosses_defeated,
                       (SELECT b.boss_name FROM sl_session_bosses b
                        WHERE b.session_id=s.id AND b.is_defeated=1
                        ORDER BY COALESCE(b.defeated_at, 0) DESC, b.id DESC
                        LIMIT 1) AS last_boss
                FROM sl_collection_sessions s
                JOIN web_users u ON u.id=s.user_id
                WHERE s.is_public=1
                  AND COALESCE(s.is_archived, 0) != 2
                  AND s.game IN ('elden_ring', 'mortal_shell_2', 'nrftw')
                  AND u.is_banned=0 AND u.is_disabled=0 AND u.is_hidden=0
                  AND u.email_verified=1 AND u.allow_discovery=1
                ORDER BY (s.id=:featured_id) DESC,
                         (s.ended_at IS NULL) DESC, s.started_at DESC
                LIMIT 80
            """), {'featured_id': featured_id}).mappings().all()

            selected = {}
            for row in rows:
                key = _journey_capability_key(
                    row.get('game'), row.get('game_mode') or 'vanilla',
                )
                if key and key not in selected:
                    selected[key] = row
                if len(selected) == 4:
                    break

            labels = {
                'elden_ring': 'Elden Ring',
                'elden_ring_reforged': 'Elden Ring Reforged',
                'mortal_shell_2': 'Mortal Shell II',
                'nrftw': 'No Rest for the Wicked',
            }
            for key, row in selected.items():
                state = load_journey_state(
                    db,
                    source_type=SOURCE_SOULSLIKE,
                    source_id=row['session_token'],
                    owner_user_id=row['user_id'],
                    is_owner=False,
                )
                showcases[key] = _finalize_journey_showcase({
                    'name': row.get('build_name') or 'Public Journey',
                    'game_label': labels[key],
                    'deaths': int(row.get('death_count') or 0),
                    'is_active': row.get('ended_at') is None,
                    'owner_username': row.get('username') or '',
                    'journey_url': (
                        f"/soulslike/runs/public-{row['id']}/"
                    ),
                    'action_url': (
                        f"/soulslike/runs/public-{row['id']}/"
                    ),
                    'items_collected': row.get('items_collected'),
                    'items_total': row.get('items_total'),
                    'bosses_defeated': row.get('bosses_defeated'),
                    'bosses_total': row.get('bosses_total'),
                    'last_boss': row.get('last_boss') or '',
                    'current_goal': state.get('current_goal'),
                    'next_action': state.get('next_action'),
                    'updated_at': state.get('updated_at') or row.get('started_at'),
                    'build': _public_build_for_journey(db, row),
                }, is_example=False)
    except Exception as exc:
        logger.warning(
            'per-game landing Journey showcases unavailable (%s)',
            type(exc).__name__,
        )
    return showcases


def build_public_journey_showcase():
    """Load the explicitly configured public Journey used as product proof.

    The configured token is only a selector. Database visibility remains the
    authority, and a missing/private/archived record fails closed.
    """
    featured_id = _featured_public_journey_id()
    if featured_id is None:
        return None

    try:
        with get_db_session() as db:
            journey = db.execute(text("""
                SELECT s.id, s.session_token, s.build_name, s.game, s.game_mode,
                       s.death_count, s.ended_at, s.build_id, s.user_id,
                       u.username
                FROM sl_collection_sessions s
                JOIN web_users u ON u.id=s.user_id
                WHERE s.id=:featured_id
                  AND s.is_public=1
                  AND COALESCE(s.is_archived, 0) != 2
                  AND u.is_banned=0
                  AND u.is_disabled=0
                  AND u.is_hidden=0
                  AND u.email_verified=1
                  AND u.allow_discovery=1
                LIMIT 1
            """), {'featured_id': featured_id}).mappings().first()
            if not journey:
                return None

            game = journey['game'] or 'elden_ring'
            game_mode = journey['game_mode'] or 'vanilla'
            build = None
            if journey['build_id'] and game == 'elden_ring':
                build = db.execute(_public_er_build_query(game_mode), {
                    'build_id': journey['build_id'],
                    'user_id': journey['user_id'],
                }).mappings().first()

            journey_state = load_journey_state(
                db,
                source_type=SOURCE_SOULSLIKE,
                source_id=journey['session_token'],
                owner_user_id=journey['user_id'],
                is_owner=False,
            )

            game_label = {
                'mortal_shell_2': 'Mortal Shell II',
                'nrftw': 'No Rest for the Wicked',
            }.get(
                game,
                'Elden Ring Reforged' if game_mode == 'err' else 'Elden Ring',
            )
            showcase = {
                'name': journey['build_name'] or 'Public Journey',
                'game_label': game_label,
                'deaths': int(journey['death_count'] or 0),
                'is_active': journey['ended_at'] is None,
                'owner_username': journey['username'] or '',
                'journey_url': f"/soulslike/runs/public-{journey['id']}/",
                'current_goal': journey_state.get('current_goal'),
                'next_action': journey_state.get('next_action'),
                'build': None,
            }
            build_token = str((build or {}).get('share_token') or '').strip()
            if build and _PUBLIC_JOURNEY_TOKEN_RE.fullmatch(build_token):
                game_query = '&game=err' if game_mode == 'err' else ''
                showcase['build'] = {
                    'name': build['name'] or 'Linked build',
                    'level': int(build['total_level'] or 0),
                    'url': (
                        f"/soulslike/builder/?view={build_token}"
                        f"{game_query}"
                    ),
                }
            return showcase
    except Exception as exc:
        logger.warning(
            'public landing Journey showcase unavailable (%s)',
            type(exc).__name__,
        )
        return None


def build_member_continue_game(web_user, member_home=None):
    """Return the member's Journey first, then a useful recent-game fallback."""
    if not web_user:
        return None
    member_home = member_home or {}
    active_run = member_home.get('active_run') or {}
    if active_run.get('token'):
        return {
            'game_name': active_run.get('build_name') or 'Active Journey',
            'href': f"/soulslike/runs/{active_run['token']}/",
            'action': 'Resume Journey',
            'button_label': 'Resume Journey',
            'destination': 'soulslike',
        }
    if member_home.get('active_run_count'):
        return {
            'game_name': 'My Journeys',
            'href': '/soulslike/runs/',
            'action': 'Choose a Journey',
            'button_label': 'Choose a Journey',
            'destination': 'soulslike',
        }
    game_name = ''
    steam_app_id = None
    steam_id = (getattr(web_user, 'steam_id', '') or '').strip()
    if steam_id:
        try:
            from django.core.cache import cache
            from .helpers import STEAM_API_KEY
            from .steam_auth import get_steam_owned_games

            cache_key = f'landing_last_played_{steam_id}'
            recent = cache.get(cache_key)
            if recent is None:
                library = cache.get(f'steamquest_library_{steam_id}')
                if library is None:
                    library = get_steam_owned_games(
                        steam_id,
                        STEAM_API_KEY,
                        include_free=True,
                    ) or []
                played = [game for game in library if game.get('last_played')]
                latest = max(
                    played,
                    key=lambda game: int(game.get('last_played') or 0),
                    default=None,
                )
                recent = ({
                    'name': (latest.get('name') or '').strip(),
                    'app_id': latest.get('app_id'),
                } if latest else {})
                cache.set(cache_key, recent, 900)
            game_name = (recent.get('name') or '').strip()
            steam_app_id = recent.get('app_id')
        except Exception as exc:
            logger.warning(
                'verified last-played lookup failed for user %s: %s',
                getattr(web_user, 'id', None),
                exc,
            )
    if not game_name:
        return {
            'game_name': 'My Journeys',
            'href': '/soulslike/runs/',
            'action': 'Start or continue a Journey',
            'button_label': 'Start a Journey',
        }
    from .views_pages import _questlog_destination_card, _questlog_game_destination
    return _questlog_destination_card({
        'name': game_name,
        'steam_app_id': steam_app_id,
        'destination': _questlog_game_destination(game_name),
    })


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
                            'cover_url': favorite.get('cover_url')
                            or game_cover(favorite.get('name')),
                        })
                    elif isinstance(favorite, str) and favorite.strip():
                        top_games.append({
                            'name': favorite.strip(),
                            'cover_url': game_cover(favorite),
                        })
                if not top_games and user.share_steam_library:
                    top_games = [{
                        'name': game.name,
                        'cover_url': game.cover_url or game_cover(game.name),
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
