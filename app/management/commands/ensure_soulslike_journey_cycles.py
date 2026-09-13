"""Install the additive journey-cycle field used by ER/ERR runs."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Add New Game Plus cycle tracking to SoulsLike journeys.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            exists = connection.execute(text("""
                SELECT 1 FROM information_schema.columns
                WHERE table_schema=DATABASE()
                  AND table_name='sl_collection_sessions'
                  AND column_name='journey_cycle'
                LIMIT 1
            """)).scalar()
            if not exists:
                connection.execute(text("""
                    ALTER TABLE sl_collection_sessions
                    ADD COLUMN journey_cycle TINYINT UNSIGNED NOT NULL DEFAULT 0
                    AFTER game_mode
                """))
        self.stdout.write(self.style.SUCCESS(
            'SoulsLike journey cycles are ready. Existing journeys remain New Game.'
        ))
