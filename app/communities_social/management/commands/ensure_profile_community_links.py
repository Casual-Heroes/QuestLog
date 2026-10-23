"""Add durable Root and Stoat profile-link storage to web users."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


_COLUMNS = {
    # Keep the existing API/database name after Revolt became Stoat.
    'revolt_url': 'VARCHAR(500) NULL',
    'root_url': 'VARCHAR(500) NULL',
}


class Command(BaseCommand):
    help = 'Add the idempotent Root and Stoat profile-link columns.'

    def handle(self, *args, **options):
        with get_engine().begin() as db:
            for column, definition in _COLUMNS.items():
                exists = db.execute(text("""
                    SELECT COUNT(*)
                    FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA=DATABASE()
                      AND TABLE_NAME='web_users'
                      AND COLUMN_NAME=:column
                """), {'column': column}).scalar()
                if exists:
                    self.stdout.write(f'{column}: already present')
                    continue

                db.execute(text(
                    'ALTER TABLE web_users '
                    f'ADD COLUMN {column} {definition}'
                ))
                self.stdout.write(self.style.SUCCESS(f'{column}: added'))
