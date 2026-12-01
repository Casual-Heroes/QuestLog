import json
import logging
import re
import time

from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from sqlalchemy import func, text

from app.db import get_db_session
from app.questlog_web.helpers import add_web_user_context
from app.questlog_web.models import WebCommunity, WebCommunityEvent, WebLFGGroup


logger = logging.getLogger(__name__)


def _community_slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _palworld_display_name(character_id: str) -> tuple[str, bool]:
    """Palworld's raw CharacterID is a CamelCase code (e.g. 'KendoFrog',
    'BOSS_LeafMomonga') - not something to show a player directly. Splits
    CamelCase into spaced words and strips the BOSS_ prefix, returning
    (display_name, is_boss) so the template can badge boss variants instead of
    showing an ugly raw prefix."""
    is_boss = character_id.startswith('BOSS_') or character_id.lower().startswith('boss_')
    name = character_id[5:] if is_boss else character_id
    name = re.sub(r'[_-]+', ' ', name)
    # Insert spaces at CamelCase and acronym boundaries, then normalize any
    # remaining internal separators without altering player-entered names.
    spaced = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', name)
    spaced = re.sub(r'(?<=[A-Z])(?=[A-Z][a-z])', ' ', spaced)
    spaced = re.sub(r'\s+', ' ', spaced).strip()
    return spaced, is_boss


_PALWORLD_ELEMENT_LABELS = {
    'aqua': 'Water',
    'dark': 'Dark',
    'dragon': 'Dragon',
    'earth': 'Earth',
    'fire': 'Fire',
    'ice': 'Ice',
    'leaf': 'Grass',
    'normal': 'Neutral',
    'thunder': 'Electric',
}


def _palworld_display_passive(raw_value: str) -> str:
    """Turn a save-file passive ID into readable, factual UI text.

    This intentionally describes the encoded effect family and level rather
    than guessing a localized in-game trait name.  It keeps the snapshot useful
    across game updates while ensuring internal underscores, hyphens, and PAL
    namespace markers never leak into the public page.
    """
    value = str(raw_value or '').strip()
    if not value:
        return ''

    original = value
    value = re.sub(r'^PAL[_-]?', '', value, flags=re.IGNORECASE)
    value = re.sub(r'[_-]?PAL$', '', value, flags=re.IGNORECASE)

    # Element traits encode their level before an optional PAL suffix.
    element_match = re.fullmatch(
        r'Element(Boost|Resist)[_-]([A-Za-z]+)[_-](\d+)',
        value,
        flags=re.IGNORECASE,
    )
    if element_match:
        family, element_code, level = element_match.groups()
        element = _PALWORLD_ELEMENT_LABELS.get(element_code.lower(), element_code.title())
        effect = 'Damage' if family.lower() == 'boost' else 'Damage Reduction'
        return f'{element} {effect} Level {int(level)}'

    # Most scalable traits use Up/Down plus a numeric tier.  Keep negative
    # direction visible where it changes meaning.
    tier_match = re.search(r'[_-]?(up|down)[_-]?(\d+)$', value, flags=re.IGNORECASE)
    direction = None
    level = None
    if tier_match:
        direction = tier_match.group(1).lower()
        level = int(tier_match.group(2))
        value = value[:tier_match.start()]

    normalized_key = re.sub(r'[^a-z0-9]+', '', value.casefold())
    known_labels = {
        'allattack': 'Attack',
        'attackspeed': 'Attack Speed',
        'coolspeed': 'Cooldown Speed',
        'cooltimereduction': 'Cooldown Reduction',
        'craftspeed': 'Work Speed',
        'deffence': 'Defense',
        'defense': 'Defense',
        'fullstomach': 'Hunger',
        'maxinventoryweight': 'Carrying Capacity',
        'movespeed': 'Movement Speed',
        'mutationpalimmortal': 'Immortal',
        'sanity': 'Sanity Drain',
        'shotattack': 'Attack',
        'stamina': 'Stamina',
    }
    label = known_labels.get(normalized_key)
    if not label:
        value = re.sub(r'[_-]+', ' ', value)
        value = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', value)
        value = re.sub(r'(?<=[A-Z])(?=[A-Z][a-z])', ' ', value)
        label = re.sub(r'\s+', ' ', value).strip()
        label = re.sub(r'\bPal\b', '', label, flags=re.IGNORECASE)
        label = re.sub(r'\s+', ' ', label).strip()

    if direction == 'down':
        label += ' Reduction' if label == 'Sanity Drain' else ' Penalty'
    if level is not None:
        label += f' Level {level}'

    # Final guard for unexpected new identifiers introduced by a game update.
    label = re.sub(r'[_-]+', ' ', label)
    label = re.sub(r'\s+', ' ', label).strip()
    return label or re.sub(r'[_-]+', ' ', original)


@ensure_csrf_cookie
@add_web_user_context
def survival_palworld(request):
    """Palworld Realm page backed by save snapshots and QuestControl."""
    from datetime import datetime, timezone

    from .palworld_breeding import planner_payload
    from app.questlog_web.realm_status import (
        backup_archive_status,
        backup_status_for,
        find_latest_backup_archive,
        find_palworld_level_save,
        next_schedule_utc,
        palworld_rest_status,
        palworld_watchdog_events,
    )

    context_data = {
        'best_pals': [], 'top_catchers': [], 'top_levels': [],
        'guilds': [], 'breeding_candidates': [], 'snapshot': None,
        'breeding_planner': planner_payload(),
        'realm': {
            'instance_name': None,
            'live': {'state': 'unknown', 'label': 'Status unavailable', 'online': None, 'max': None},
            'world_save': None,
            'backup': {'state': 'unknown', 'label': 'Awaiting backup report'},
            'mirror_backup': {'state': 'unknown', 'label': 'Awaiting mirror report'},
            'next_backup_iso': None,
            'automatic_restart': False,
            'events': [],
        },
        'palworld_lfg_groups': [], 'palworld_game_nights': [],
        'palworld_communities': [],
    }
    try:
        official_live_status = palworld_rest_status()
        if official_live_status:
            context_data['realm']['live'] = official_live_status
    except Exception as exc:
        logger.warning('survival_palworld: live REST status unavailable: %s', exc)
    try:
        with get_db_session() as db:
            config_row = db.execute(text(
                "SELECT instance_name, amp_log_dir, backups_enabled, backup_hour, backup_minute, "
                "       backup_days, backup_wait_after_stop_sec, backup_wait_after_backup_sec, "
                "       backup_wait_after_start_sec "
                "FROM gamebot_configs "
                "WHERE LOWER(game_type) LIKE '%palworld%' OR LOWER(instance_name) LIKE '%palpagos%' "
                "ORDER BY configured DESC, updated_at DESC LIMIT 1"
            )).fetchone()
            instance_name = config_row[0] if config_row else None
            amp_log_dir = config_row[1] if config_row else None
            context_data['realm']['instance_name'] = instance_name

            # Realm operations are supplemental to the save snapshot. Keep each
            # filesystem/status source isolated so an inaccessible backup path,
            # malformed status file, or schedule issue can never suppress the
            # Palworld analytics loaded below.
            if instance_name:
                try:
                    level_save = find_palworld_level_save(instance_name, amp_log_dir)
                    if level_save:
                        saved_at = int(level_save.stat().st_mtime)
                        age_seconds = max(0, int(time.time()) - saved_at)
                        context_data['realm']['world_save'] = {
                            'saved_at': saved_at,
                            'age_seconds': age_seconds,
                            'state': 'fresh' if age_seconds <= 15 * 60 else ('aging' if age_seconds <= 60 * 60 else 'stale'),
                        }
                except Exception as exc:
                    logger.warning('survival_palworld: world-save status unavailable: %s', exc)

                try:
                    context_data['realm']['backup'] = backup_archive_status(
                        find_latest_backup_archive(instance_name, amp_log_dir)
                    )
                except Exception as exc:
                    logger.warning('survival_palworld: backup archive status unavailable: %s', exc)

                try:
                    context_data['realm']['mirror_backup'] = backup_status_for(instance_name)
                except Exception as exc:
                    logger.warning('survival_palworld: mirror backup status unavailable: %s', exc)

                try:
                    context_data['realm']['events'] = palworld_watchdog_events()
                except Exception as exc:
                    logger.warning('survival_palworld: Realm events unavailable: %s', exc)

            if config_row and bool(config_row[2]):
                try:
                    next_backup = next_schedule_utc(
                        hour=int(config_row[3] or 0),
                        minute=int(config_row[4] or 0),
                        raw_days=config_row[5],
                        timezone_name=django_settings.TIME_ZONE,
                        now_utc=datetime.now(timezone.utc),
                    )
                    context_data['realm']['next_backup_iso'] = next_backup.isoformat().replace('+00:00', 'Z')
                    context_data['realm']['automatic_restart'] = True
                except Exception as exc:
                    logger.warning('survival_palworld: backup schedule unavailable: %s', exc)

            snapshot_row = db.execute(text(
                "SELECT id, instance_name, snapshot_date, taken_at, total_players, total_pals, total_guilds "
                "FROM palworld_snapshots WHERE parse_ok = 1 "
                "AND (:instance_name IS NULL OR instance_name = :instance_name) "
                "ORDER BY snapshot_date DESC, taken_at DESC LIMIT 1"
            ), {'instance_name': instance_name}).fetchone()

            if snapshot_row:
                snapshot_id = snapshot_row[0]
                context_data['snapshot'] = {
                    'instance_name': snapshot_row[1], 'snapshot_date': snapshot_row[2],
                    'taken_at': snapshot_row[3], 'total_players': snapshot_row[4],
                    'total_pals': snapshot_row[5], 'total_guilds': snapshot_row[6],
                }

                context_data['snapshot']['avg_level'] = db.execute(text(
                    "SELECT ROUND(AVG(level)) FROM palworld_player_snapshots WHERE snapshot_id = :sid"
                ), {'sid': snapshot_id}).scalar() or 0
                context_data['snapshot']['total_captures'] = db.execute(text(
                    "SELECT COALESCE(SUM(total_captures), 0) "
                    "FROM palworld_player_snapshots WHERE snapshot_id = :sid"
                ), {'sid': snapshot_id}).scalar() or 0

                best_pals = db.execute(text(
                    "SELECT pps.species, pps.level, pps.talent_hp, pps.talent_shot, pps.talent_defense, "
                    "       pps.iv_total, pps.gender, pps.is_rare_pal, plp.player_name "
                    "FROM palworld_pal_snapshots pps "
                    "LEFT JOIN palworld_player_snapshots plp "
                    "       ON pps.owner_player_uid = plp.player_uid AND pps.snapshot_id = plp.snapshot_id "
                    "WHERE pps.snapshot_id = :sid "
                    "ORDER BY pps.iv_total DESC LIMIT 10"
                ), {'sid': snapshot_id}).fetchall()
                def _pal_row(r):
                    display_name, is_boss = _palworld_display_name(r[0])
                    return {'species': display_name, 'is_boss': is_boss, 'level': r[1],
                            'talent_hp': r[2], 'talent_shot': r[3], 'talent_defense': r[4],
                            'iv_total': r[5], 'gender': r[6], 'is_rare_pal': bool(r[7]),
                            'owner_name': r[8] or 'Unowned'}
                context_data['best_pals'] = [_pal_row(r) for r in best_pals]

                breeding_rows = db.execute(text(
                    "SELECT pps.species, pps.level, pps.talent_hp, pps.talent_shot, pps.talent_defense, "
                    "       pps.iv_total, pps.gender, pps.passive_skills, plp.player_name "
                    "FROM palworld_pal_snapshots pps "
                    "LEFT JOIN palworld_player_snapshots plp "
                    "       ON pps.owner_player_uid = plp.player_uid AND pps.snapshot_id = plp.snapshot_id "
                    "WHERE pps.snapshot_id = :sid AND pps.gender IN ('Male', 'Female') "
                    "ORDER BY pps.iv_total DESC LIMIT 12"
                ), {'sid': snapshot_id}).fetchall()

                def _passives(raw):
                    if not raw:
                        return []
                    try:
                        value = json.loads(raw) if isinstance(raw, str) else raw
                        return [
                            label
                            for label in (_palworld_display_passive(item) for item in value[:4])
                            if label
                        ] if isinstance(value, list) else []
                    except (TypeError, json.JSONDecodeError):
                        return []

                context_data['breeding_candidates'] = [
                    {
                        'species': _palworld_display_name(r[0])[0], 'level': r[1],
                        'talent_hp': r[2], 'talent_shot': r[3], 'talent_defense': r[4],
                        'iv_total': r[5], 'gender': r[6], 'passives': _passives(r[7]),
                        'owner_name': r[8] or 'Unowned',
                        'search_text': ' '.join(filter(None, [
                            _palworld_display_name(r[0])[0], r[6], r[8] or 'Unowned',
                            ' '.join(_passives(r[7])),
                        ])).casefold(),
                    }
                    for r in breeding_rows
                ]

                owned_breeding_rows = db.execute(text(
                    "SELECT species, gender, COUNT(*) AS pal_count, MAX(iv_total) AS best_iv "
                    "FROM palworld_pal_snapshots "
                    "WHERE snapshot_id = :sid AND gender IN ('Male', 'Female') "
                    "GROUP BY species, gender"
                ), {'sid': snapshot_id}).fetchall()
                context_data['breeding_planner'] = planner_payload([
                    {
                        'species': _palworld_display_name(row[0])[0],
                        'gender': row[1],
                        'count': row[2],
                        'best_iv': row[3],
                    }
                    for row in owned_breeding_rows
                ])

                top_catchers = db.execute(text(
                    "SELECT player_name, guild_name, total_captures, species_discovered, favorite_species "
                    "FROM palworld_player_snapshots "
                    "WHERE snapshot_id = :sid AND total_captures IS NOT NULL "
                    "ORDER BY total_captures DESC LIMIT 10"
                ), {'sid': snapshot_id}).fetchall()
                context_data['top_catchers'] = [
                    {'player_name': r[0], 'guild_name': r[1], 'total_captures': r[2],
                     'species_discovered': r[3],
                     'favorite_species': _palworld_display_name(r[4])[0] if r[4] else None}
                    for r in top_catchers
                ]

                top_levels = db.execute(text(
                    "SELECT player_name, level, guild_name, boss_kills "
                    "FROM palworld_player_snapshots "
                    "WHERE snapshot_id = :sid "
                    "ORDER BY level DESC LIMIT 10"
                ), {'sid': snapshot_id}).fetchall()
                context_data['top_levels'] = [
                    {'player_name': r[0], 'level': r[1], 'guild_name': r[2], 'boss_kills': r[3]}
                    for r in top_levels
                ]

                guilds = db.execute(text(
                    "SELECT guild_name, COUNT(*) as member_count, MAX(base_camp_level) as base_camp_level, "
                    "       ROUND(AVG(level), 1) as avg_level "
                    "FROM palworld_player_snapshots "
                    "WHERE snapshot_id = :sid AND guild_id IS NOT NULL "
                    "GROUP BY guild_id, guild_name "
                    "ORDER BY member_count DESC, base_camp_level DESC"
                ), {'sid': snapshot_id}).fetchall()
                context_data['guilds'] = [
                    {'guild_name': r[0] or 'Unnamed Guild', 'member_count': r[1],
                     'base_camp_level': r[2], 'avg_level': r[3]}
                    for r in guilds
                ]

            lfg_rows = db.query(WebLFGGroup).filter(
                func.lower(WebLFGGroup.game_name) == 'palworld',
                WebLFGGroup.status.in_(['open', 'full']),
                WebLFGGroup.allow_network_discovery == True,
            ).order_by(WebLFGGroup.scheduled_time.asc(), WebLFGGroup.created_at.desc()).limit(4).all()
            context_data['palworld_lfg_groups'] = [
                {
                    'title': group.title,
                    'current_size': group.current_size,
                    'group_size': group.group_size,
                    'scheduled_time': group.scheduled_time,
                    'url': f'/lfg/{group.share_token}/' if group.share_token else f'/lfg/{group.id}/',
                }
                for group in lfg_rows
            ]

            now_ts = int(time.time())
            event_rows = db.query(WebCommunityEvent, WebCommunity).join(
                WebCommunity, WebCommunity.id == WebCommunityEvent.community_id,
            ).filter(
                func.lower(WebCommunityEvent.game_tag_name) == 'palworld',
                WebCommunityEvent.is_cancelled == False,
                WebCommunityEvent.starts_at >= now_ts,
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
                WebCommunity.allow_discovery == True,
            ).order_by(WebCommunityEvent.starts_at.asc()).limit(4).all()
            context_data['palworld_game_nights'] = [
                {
                    'title': event.title,
                    'starts_at': event.starts_at,
                    'community_name': community.name,
                    'community_url': f'/communities/{_community_slug(community.name)}/',
                }
                for event, community in event_rows
            ]

            from app.communities_social.gamer_hubs import community_game_match

            community_rows = db.query(WebCommunity).filter(
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
                WebCommunity.allow_discovery == True,
                community_game_match(db, 'palworld'),
            ).order_by(WebCommunity.member_count.desc()).limit(24).all()

            # A community may have separate Discord and Fluxer rows. Present
            # the unified community once, using its configured primary row.
            # Discord is the fallback when legacy rows have no primary flag.
            primary_communities = {}
            for community in community_rows:
                platform = (
                    community.platform.value
                    if hasattr(community.platform, 'value')
                    else str(community.platform or '')
                )
                group_key = (
                    f'group:{community.community_group_id}'
                    if community.community_group_id
                    else f'name:{_community_slug(community.name)}'
                )
                priority = (
                    1 if community.is_primary else 0,
                    1 if platform == 'discord' else 0,
                    int(community.member_count or 0),
                )
                existing = primary_communities.get(group_key)
                if existing is None or priority > existing[0]:
                    primary_communities[group_key] = (priority, community)

            community_rows = sorted(
                (entry[1] for entry in primary_communities.values()),
                key=lambda community: int(community.member_count or 0),
                reverse=True,
            )[:6]
            context_data['palworld_communities'] = [
                {
                    'name': community.name,
                    'member_count': community.member_count or 0,
                    'url': f'/communities/{_community_slug(community.name)}/',
                }
                for community in community_rows
            ]
    except Exception as e:
        logger.warning('survival_palworld: query failed: %s', e)

    return render(request, 'questlog_web/survival_palworld.html', {
        'web_user': request.web_user,
        'active_page': 'survival_palworld',
        **context_data,
    })
