"""Additive schema for Phase 5 permanent Legacy records."""

from sqlalchemy import text


DDL = """
CREATE TABLE IF NOT EXISTS web_legacy_records (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    user_id INT NOT NULL,
    record_type VARCHAR(30) NOT NULL,
    source_type VARCHAR(40) NOT NULL,
    source_id VARCHAR(160) NOT NULL,
    title VARCHAR(200) NOT NULL,
    summary VARCHAR(500) NULL,
    game_name VARCHAR(200) NULL,
    image_url VARCHAR(500) NULL,
    record_url VARCHAR(500) NULL,
    legacy_event_id INT NULL,
    legacy_points INT NOT NULL DEFAULT 0,
    occurred_at BIGINT NOT NULL,
    is_public TINYINT(1) NOT NULL DEFAULT 1,
    metadata_json MEDIUMTEXT NULL,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_web_legacy_record_evidence (user_id, source_type, source_id),
    KEY idx_web_legacy_record_profile (user_id, is_public, occurred_at),
    KEY idx_web_legacy_record_type (record_type, occurred_at),
    KEY idx_web_legacy_record_event (legacy_event_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


def ensure_legacy_history_schema(connection):
    connection.execute(text(DDL))
