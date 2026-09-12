from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Add persisted weapon upgrade levels to Elden Ring and ERR builds.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            for table in ('sl_er_builds', 'sl_err_builds'):
                exists = connection.execute(text("""
                    SELECT COUNT(*) FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:table
                      AND COLUMN_NAME='weapon_upgrade_levels'
                """), {'table': table}).scalar() or 0
                if exists:
                    continue
                connection.execute(text(f"""
                    ALTER TABLE {table}
                    ADD COLUMN weapon_upgrade_levels TEXT NULL
                    AFTER lh3_affinity
                """))

        self.stdout.write(self.style.SUCCESS(
            'ER and ERR weapon upgrade-level storage is ready.'
        ))
