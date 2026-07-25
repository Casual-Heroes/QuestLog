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
                    featured_run_token VARCHAR(32) NULL,
                    updated_at BIGINT NOT NULL,
                    PRIMARY KEY (user_id),
                    INDEX idx_sl_user_preferences_featured_run
                        (featured_run_token)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_general_ci
            """))
            token_collation = connection.execute(text("""
                SELECT collation_name
                FROM information_schema.columns
                WHERE table_schema = DATABASE()
                  AND table_name = 'sl_user_preferences'
                  AND column_name = 'featured_run_token'
                LIMIT 1
            """)).scalar()
            if token_collation != 'utf8mb4_general_ci':
                connection.execute(text("""
                    ALTER TABLE sl_user_preferences
                    MODIFY featured_run_token
                        VARCHAR(32)
                        CHARACTER SET utf8mb4
                        COLLATE utf8mb4_general_ci
                        NULL
                """))
        self.stdout.write(self.style.SUCCESS(
            'SoulsLike user preferences schema is ready.'
        ))
