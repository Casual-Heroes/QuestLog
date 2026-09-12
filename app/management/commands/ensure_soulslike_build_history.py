from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Create immutable Elden Ring and ERR build history storage.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS sl_er_build_history (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    game_key VARCHAR(32) NOT NULL,
                    build_id BIGINT NOT NULL,
                    version_number INT NOT NULL,
                    payload_json LONGTEXT NOT NULL,
                    changes_json LONGTEXT NOT NULL,
                    change_reason VARCHAR(32) NOT NULL DEFAULT 'save',
                    created_at BIGINT NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_sl_er_build_history_version
                        (game_key, build_id, version_number),
                    INDEX idx_sl_er_build_history_build
                        (game_key, build_id, version_number),
                    INDEX idx_sl_er_build_history_retention
                        (created_at)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))
        self.stdout.write(self.style.SUCCESS(
            'ER and ERR build history schema is ready.'
        ))
