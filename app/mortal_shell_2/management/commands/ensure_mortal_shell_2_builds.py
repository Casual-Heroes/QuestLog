from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = "Create Mortal Shell II saved builds and immutable revisions."

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS ms2_builds (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    user_id BIGINT NOT NULL,
                    name VARCHAR(200) NOT NULL,
                    description TEXT NULL,
                    snapshot_json LONGTEXT NOT NULL,
                    is_public TINYINT(1) NOT NULL DEFAULT 0,
                    share_token VARCHAR(64) NOT NULL,
                    source_release_id VARCHAR(160) NULL,
                    created_at BIGINT NOT NULL,
                    updated_at BIGINT NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_ms2_build_share_token (share_token),
                    INDEX idx_ms2_build_owner (user_id, updated_at),
                    INDEX idx_ms2_build_public (is_public, updated_at)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS ms2_build_versions (
                    id BIGINT NOT NULL AUTO_INCREMENT,
                    build_id BIGINT NOT NULL,
                    version_number INT NOT NULL,
                    snapshot_json LONGTEXT NOT NULL,
                    changes_json LONGTEXT NOT NULL,
                    change_reason VARCHAR(32) NOT NULL DEFAULT 'save',
                    created_at BIGINT NOT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_ms2_build_version (build_id, version_number),
                    INDEX idx_ms2_build_version_history
                        (build_id, version_number)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))
        self.stdout.write(self.style.SUCCESS(
            "Mortal Shell II build storage is ready."
        ))
