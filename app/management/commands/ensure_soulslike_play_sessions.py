"""Install durable per-sitting SoulsLike play-session storage."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.soulslike_play_sessions import DDL


class Command(BaseCommand):
    help = 'Create the additive SoulsLike play-session history table.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            connection.execute(text(DDL))
        self.stdout.write(self.style.SUCCESS(
            'SoulsLike play-session history is ready. Existing runs were not '
            'backfilled because old sitting boundaries cannot be proven.'
        ))
