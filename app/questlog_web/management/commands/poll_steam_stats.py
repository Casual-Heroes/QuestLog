"""
Management command: poll_steam_stats
Runs hourly (via cron). For each user who has opted in, fetches their
latest Steam achievement count and/or hours played, computes deltas,
and awards QuestLog XP accordingly.

Cron setup (run as www-data or the app user):
    0 * * * * /srv/ch-webserver/chwebsiteprj/bin/python /srv/ch-webserver/manage.py poll_steam_stats >> /srv/ch-webserver/logs/steam_poll.log 2>&1
"""
import os
import time
import logging

from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.questlog_web.models import WebUser
from app.questlog_web.steam_auth import get_steam_stats
from app.questlog_web.helpers import award_hero_points

logger = logging.getLogger(__name__)

STEAM_API_KEY = os.getenv('STEAM_API_KEY', '')


class Command(BaseCommand):
    help = 'Poll Steam API for opted-in users and award QuestLog XP for new achievements/hours.'

    def handle(self, *args, **options):
        if not STEAM_API_KEY:
            self.stderr.write('STEAM_API_KEY not set - aborting poll.')
            return

        with get_db_session() as db:
            users = db.query(WebUser).filter(
                WebUser.steam_id.isnot(None),
                (WebUser.track_achievements == True) | (WebUser.track_hours_played == True),
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
            ).all()

        self.stdout.write(f'Polling Steam stats for {len(users)} user(s)...')
        total_xp = 0

        for user in users:
            try:
                stats = get_steam_stats(user.steam_id, STEAM_API_KEY)
                if not stats:
                    continue

                # Read the counters, then close this session before awarding.
                # award_xp() owns its own transaction and must not be nested in
                # the polling session.
                with get_db_session() as db:
                    u = db.query(WebUser).filter_by(id=user.id).first()
                    if not u:
                        continue
                    user_id = u.id
                    username = u.username
                    track_achievements = bool(u.track_achievements)
                    track_hours = bool(u.track_hours_played)
                    old_achievements = int(u.steam_achievements_total or 0)
                    old_minutes = int(u.steam_hours_total or 0)

                new_achievements = int(stats['achievements_total'] or 0)
                achievement_delta = max(0, new_achievements - old_achievements)
                achievement_xp = 0
                if track_achievements and achievement_delta:
                    # The aggregate response does not include individual IDs.
                    # Each newly observed ordinal is durable retry evidence.
                    for achievement_total in range(
                        old_achievements + 1, new_achievements + 1
                    ):
                        achievement_xp += award_hero_points(
                            user_id,
                            'steam_achievement',
                            source='steam',
                            ref_id=f'total:{achievement_total}',
                        )
                    total_xp += achievement_xp
                    self.stdout.write(
                        f'  {username}: +{achievement_delta} achievement(s), '
                        f'+{achievement_xp} XP'
                    )

                new_minutes = int(stats['hours_total'] or 0)
                old_hours = old_minutes // 60
                new_hours = new_minutes // 60
                hours_delta = max(0, new_hours - old_hours)
                hours_xp = 0
                if track_hours and hours_delta:
                    for total_hour in range(old_hours + 1, new_hours + 1):
                        hours_xp += award_hero_points(
                            user_id,
                            'steam_hours',
                            source='steam',
                            ref_id=f'total-hour:{total_hour}',
                        )
                    total_xp += hours_xp
                    self.stdout.write(
                        f'  {username}: +{hours_delta}h played, +{hours_xp} XP'
                    )

                # Advance observed provider state only after durable awards have
                # been attempted. Idempotent refs make a command retry safe.
                if (track_achievements and achievement_delta) or (track_hours and hours_delta):
                    with get_db_session() as db:
                        current = db.query(WebUser).filter_by(id=user_id).first()
                        if current:
                            if track_achievements:
                                current.steam_achievements_total = max(
                                    int(current.steam_achievements_total or 0),
                                    new_achievements,
                                )
                            if track_hours:
                                current.steam_hours_total = max(
                                    int(current.steam_hours_total or 0),
                                    new_minutes,
                                )
                            db.commit()

            except Exception as e:
                logger.error(f'poll_steam_stats: error processing user {user.id}: {e}')
                continue

            # Rate limit - avoid hammering the Steam API
            time.sleep(0.5)

        self.stdout.write(f'Done. Total XP awarded this run: {total_xp}')
