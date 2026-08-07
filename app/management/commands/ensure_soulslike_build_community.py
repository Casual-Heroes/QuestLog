from django.core.management.base import BaseCommand
from sqlalchemy import inspect, text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Create the schema-only SoulsLike build voting and comment tables if missing.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS sl_build_votes (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    game VARCHAR(32) NOT NULL,
                    build_id BIGINT NOT NULL,
                    user_id INT NOT NULL,
                    vote SMALLINT NOT NULL,
                    created_at BIGINT NOT NULL,
                    updated_at BIGINT NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_sl_build_vote (game, build_id, user_id),
                    INDEX idx_sl_build_votes_build (game, build_id),
                    INDEX idx_sl_build_votes_user (user_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS sl_build_comments (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    game VARCHAR(32) NOT NULL,
                    build_id BIGINT NOT NULL,
                    user_id INT NOT NULL,
                    comment TEXT NOT NULL,
                    image_url VARCHAR(500) NULL,
                    gif_url VARCHAR(500) NULL,
                    created_at BIGINT NOT NULL,
                    updated_at BIGINT NULL,
                    PRIMARY KEY (id),
                    INDEX idx_sl_build_comments_build (game, build_id, created_at),
                    INDEX idx_sl_build_comments_author (user_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))

            comment_columns = {
                column['name']
                for column in inspect(connection).get_columns('sl_build_comments')
            }
            if 'image_url' not in comment_columns:
                connection.execute(text(
                    "ALTER TABLE sl_build_comments "
                    "ADD COLUMN image_url VARCHAR(500) NULL AFTER comment"
                ))
            if 'gif_url' not in comment_columns:
                connection.execute(text(
                    "ALTER TABLE sl_build_comments "
                    "ADD COLUMN gif_url VARCHAR(500) NULL AFTER image_url"
                ))
            if 'updated_at' not in comment_columns:
                connection.execute(text(
                    "ALTER TABLE sl_build_comments "
                    "ADD COLUMN updated_at BIGINT NULL AFTER created_at"
                ))

        self.stdout.write(self.style.SUCCESS(
            'SoulsLike build community schema is ready.'
        ))
