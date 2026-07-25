from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Create the schema-only SoulsLike user preference table if missing.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS sl_user_preferences (
                    user_id INT NOT NULL,
                    featured_run_token VARCHAR(64) NULL,
                    updated_at BIGINT NOT NULL,
                    PRIMARY KEY (user_id),
                    INDEX idx_sl_user_preferences_featured_run
                        (featured_run_token)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))
        self.stdout.write(self.style.SUCCESS(
            'SoulsLike user preferences schema is ready.'
        ))
