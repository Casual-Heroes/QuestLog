"""Create the durable Discord account-protection columns."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


_COLUMNS = {
    'discord_email_verified': 'TINYINT(1) NULL',
    'discord_account_created_at': 'BIGINT NULL',
    'discord_protection_status': 'VARCHAR(20) NULL',
    'discord_protection_reasons': 'TEXT NULL',
    'discord_protection_checked_at': 'BIGINT NULL',
    'discord_appeal_message': 'TEXT NULL',
    'discord_appealed_at': 'BIGINT NULL',
}


class Command(BaseCommand):
    help = 'Add the idempotent Discord account-protection columns to web_users.'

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
                    f'ALTER TABLE web_users ADD COLUMN {column} {definition}'
                ))
                self.stdout.write(self.style.SUCCESS(f'{column}: added'))

            index_exists = db.execute(text("""
                SELECT COUNT(*)
                FROM information_schema.STATISTICS
                WHERE TABLE_SCHEMA=DATABASE()
                  AND TABLE_NAME='web_users'
                  AND INDEX_NAME='ix_web_users_discord_protection_status'
            """)).scalar()
            if not index_exists:
                db.execute(text(
                    'CREATE INDEX ix_web_users_discord_protection_status '
                    'ON web_users (discord_protection_status)'
                ))
                self.stdout.write(self.style.SUCCESS('Discord protection index: added'))
