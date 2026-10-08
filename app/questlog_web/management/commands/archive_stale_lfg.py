"""
Management command: archive stale LFG groups.

Rules:
  - Standard open/full groups archive seven days after creation/latest repost,
  - Groups created with Expected Duration = Long session archive after 14 days,
  - Scheduled time is not treated as a hard end date,
  - Legacy closed rows are normalized to the archived status,
  - On archive: hide feed/wall activity and unpin platform embeds.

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
LONG_SESSION_DAYS = 14


class Command(BaseCommand):
    help = 'Archive stale Play Together groups'

    def handle(self, *args, **options):
        archived = []

        with get_db_session() as db:
            groups = archive_stale_groups(
                db,
                stale_days=STALE_DAYS,
                long_session_days=LONG_SESSION_DAYS,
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
