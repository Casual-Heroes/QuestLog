"""Add explicit rune-level override state to legacy ER/ERR build tables."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = (
        'Add level_override_enabled to ER and ERR builds. Existing builds '
        'remain regulation-derived by default.'
    )

    def handle(self, *args, **options):
        engine = get_engine()
        with engine.begin() as db:
            for table in ('sl_er_builds', 'sl_err_builds'):
                exists = db.execute(text(
                    f"SHOW COLUMNS FROM {table} LIKE 'level_override_enabled'"
                )).first()
                if not exists:
                    db.execute(text(
                        f'ALTER TABLE {table} ADD COLUMN '
                        'level_override_enabled TINYINT(1) NOT NULL DEFAULT 0 '
                        'AFTER total_level'
                    ))
        self.stdout.write(self.style.SUCCESS(
            'ER and ERR explicit rune-level override storage is ready.'
        ))
