from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Create the generic, version-pinned SoulsLike build table if missing.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS sl_builds_v2 (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    user_id INT NOT NULL,
                    game_key VARCHAR(64) NOT NULL,
                    catalog_release_id VARCHAR(128) NOT NULL,
                    schema_version SMALLINT NOT NULL DEFAULT 1,
                    name VARCHAR(200) NOT NULL,
                    description TEXT NOT NULL,
                    payload_json LONGTEXT NOT NULL,
                    playstyle_tag VARCHAR(32) NOT NULL DEFAULT 'pve',
                    is_public TINYINT(1) NOT NULL DEFAULT 0,
                    share_token VARCHAR(100) NOT NULL,
                    upvotes INT NOT NULL DEFAULT 0,
                    archived_at BIGINT NULL,
                    created_at BIGINT NOT NULL,
                    updated_at BIGINT NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_sl_builds_v2_share_token (share_token),
                    UNIQUE KEY uq_sl_builds_v2_owner_name (user_id, game_key, name),
                    INDEX idx_sl_builds_v2_owner (user_id, game_key, updated_at),
                    INDEX idx_sl_builds_v2_public (game_key, is_public, updated_at)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))
            archived_column = connection.execute(text("""
                SELECT COUNT(*) FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sl_builds_v2'
                  AND COLUMN_NAME='archived_at'
            """)).scalar() or 0
            if not archived_column:
                connection.execute(text("""
                    ALTER TABLE sl_builds_v2
                    ADD COLUMN archived_at BIGINT NULL AFTER upvotes
                """))
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS sl_build_revisions (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    build_id BIGINT NOT NULL,
                    revision_number INT NOT NULL,
                    catalog_release_id VARCHAR(128) NOT NULL,
                    calculation_profile VARCHAR(128) NOT NULL,
                    schema_version SMALLINT NOT NULL,
                    name VARCHAR(200) NOT NULL,
                    description TEXT NOT NULL,
                    payload_json LONGTEXT NOT NULL,
                    calculation_json LONGTEXT NOT NULL,
                    playstyle_tag VARCHAR(32) NOT NULL,
                    is_public TINYINT(1) NOT NULL DEFAULT 0,
                    change_reason VARCHAR(32) NOT NULL DEFAULT 'save',
                    created_at BIGINT NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_sl_build_revision (build_id, revision_number),
                    INDEX idx_sl_build_revision_release
                        (catalog_release_id, created_at),
                    INDEX idx_sl_build_revision_build (build_id, created_at)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))
            calculation_column = connection.execute(text("""
                SELECT COUNT(*) FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA=DATABASE()
                  AND TABLE_NAME='sl_build_revisions'
                  AND COLUMN_NAME='calculation_json'
            """)).scalar() or 0
            if not calculation_column:
                connection.execute(text("""
                    ALTER TABLE sl_build_revisions
                    ADD COLUMN calculation_json LONGTEXT NULL
                    AFTER payload_json
                """))
                connection.execute(text("""
                    UPDATE sl_build_revisions
                    SET calculation_json=
                        '{"available":false,"reason":"Calculation snapshot unavailable"}'
                    WHERE calculation_json IS NULL
                """))
                connection.execute(text("""
                    ALTER TABLE sl_build_revisions
                    MODIFY COLUMN calculation_json LONGTEXT NOT NULL
                """))

        self.stdout.write(self.style.SUCCESS(
            'Generic SoulsLike build and revision schema is ready.'
        ))
