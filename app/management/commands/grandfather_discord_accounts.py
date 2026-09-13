"""Remove retroactive Discord restrictions from existing QuestLog members."""

import time

from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.questlog_web.discord_protection import grandfather_discord_user
from app.questlog_web.models import WebUser


class Command(BaseCommand):
    help = 'Grandfather every existing Discord-linked QuestLog member.'

    def handle(self, *args, **options):
        now = int(time.time())
        with get_db_session() as db:
            users = db.query(WebUser).filter(WebUser.discord_id.isnot(None)).all()
            previous_restricted = sum(
                1 for user in users
                if user.discord_protection_status in {'restricted', 'appeal_pending'}
            )
            for user in users:
                grandfather_discord_user(user)
                user.discord_protection_checked_at = now
                user.updated_at = now
            db.commit()

        self.stdout.write(self.style.SUCCESS(
            f'Grandfathered {len(users)} Discord-linked members; '
            f'cleared {previous_restricted} restrictions.'
        ))
