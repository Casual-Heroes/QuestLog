"""Add durable pause state to Soulslike run sessions without changing run data."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


_COLUMNS = {
    'is_paused': 'TINYINT(1) NOT NULL DEFAULT 0',
    'session_paused_at': 'BIGINT NULL',
}


class Command(BaseCommand):
    help = 'Add the idempotent Soulslike session pause columns.'

    def handle(self, *args, **options):
        engine = get_engine()
        with engine.begin() as db:
            for column, definition in _COLUMNS.items():
                exists = db.execute(text("""
                    SELECT COUNT(*)
                    FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA=DATABASE()
                      AND TABLE_NAME='sl_collection_sessions'
                      AND COLUMN_NAME=:column
                """), {'column': column}).scalar()
                if exists:
                    self.stdout.write(f'{column}: already present')
                    continue
                db.execute(text(
                    'ALTER TABLE sl_collection_sessions '
                    f'ADD COLUMN {column} {definition}'
                ))
                self.stdout.write(self.style.SUCCESS(f'{column}: added'))
