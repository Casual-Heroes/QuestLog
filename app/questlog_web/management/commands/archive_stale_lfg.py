"""
Management command: archive stale LFG groups.

Rules:
  - Non-recurring groups: close if scheduled_time + 2h has passed,
    OR if no join activity in 7 days (updated_at < now - 7d) AND status is 'open'
  - Recurring groups: never auto-archive
  - On archive: set status='closed', queue embed unpin to all stored channels

Run via cron every hour:
    chwebsiteprj/bin/python3 manage.py archive_stale_lfg

Or add to crontab:
    0 * * * * cd /srv/ch-webserver && chwebsiteprj/bin/python3 manage.py archive_stale_lfg >> /var/log/lfg_archive.log 2>&1
"""

import logging

from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.questlog_web.fluxer_webhooks import queue_lfg_embed_edit_for_group
from app.questlog_web.lfg_service import archive_stale_groups

logger = logging.getLogger(__name__)

STALE_DAYS = 7
SCHEDULED_GRACE_SECONDS = 2 * 3600  # 2 hours after scheduled time


class Command(BaseCommand):
    help = 'Archive stale non-recurring LFG groups'

    def handle(self, *args, **options):
        archived = []

        with get_db_session() as db:
            groups = archive_stale_groups(
                db,
                stale_days=STALE_DAYS,
                scheduled_grace_seconds=SCHEDULED_GRACE_SECONDS,
            )
            archived = [group.id for group in groups]
            for group in groups:
                logger.info(
                    f"[archive_stale_lfg] Archived group {group.id}: "
                    f"{group.title} ({group.game_name})"
                )

        # Queue embed edits (unpin) for each archived group
        for group_id in archived:
            try:
                queue_lfg_embed_edit_for_group(group_id, 'web', pin_state='unpin')
            except Exception as e:
                logger.warning(f"[archive_stale_lfg] Failed to queue unpin for group {group_id}: {e}")

        self.stdout.write(f"Archived {len(archived)} stale LFG groups.")
