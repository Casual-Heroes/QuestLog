"""Additive database schema for Phase 4 LFG portability.

The SQLAlchemy model module is intentionally left untouched. These operational
tables are accessed through explicit SQL so they can be deployed independently
from the older bot-owned schema.
"""

from sqlalchemy import text


DDL = (
    """
    CREATE TABLE IF NOT EXISTS web_api_clients (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        client_key VARCHAR(64) NOT NULL,
        name VARCHAR(120) NOT NULL,
        token_hash CHAR(64) NOT NULL,
        token_prefix VARCHAR(20) NOT NULL,
        owner_user_id INT NOT NULL,
        scopes VARCHAR(255) NOT NULL,
        is_active TINYINT(1) NOT NULL DEFAULT 1,
        created_at BIGINT NOT NULL,
        created_by_user_id INT NULL,
        last_used_at BIGINT NULL,
        expires_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_api_client_key (client_key),
        UNIQUE KEY uq_web_api_token_hash (token_hash),
        KEY idx_web_api_owner (owner_user_id, is_active),
        KEY idx_web_api_expiry (expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_api_idempotency (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        principal_key VARCHAR(80) NOT NULL,
        idempotency_key VARCHAR(120) NOT NULL,
        method VARCHAR(12) NOT NULL,
        request_path VARCHAR(255) NOT NULL,
        request_hash CHAR(64) NOT NULL,
        response_status INT NOT NULL,
        response_body MEDIUMTEXT NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_api_idempotency (principal_key, idempotency_key),
        KEY idx_web_api_idempotency_expiry (expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_lfg_delivery_jobs (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        group_id INT NOT NULL,
        community_id INT NOT NULL,
        platform VARCHAR(20) NOT NULL,
        transport VARCHAR(20) NOT NULL,
        config_id INT NULL,
        action VARCHAR(20) NOT NULL DEFAULT 'create',
        status VARCHAR(20) NOT NULL DEFAULT 'pending',
        attempts INT NOT NULL DEFAULT 0,
        max_attempts INT NOT NULL DEFAULT 5,
        next_attempt_at BIGINT NOT NULL,
        last_attempt_at BIGINT NULL,
        delivered_at BIGINT NULL,
        last_error_code VARCHAR(80) NULL,
        last_error_message VARCHAR(500) NULL,
        idempotency_key VARCHAR(160) NOT NULL,
        locked_at BIGINT NULL,
        locked_by VARCHAR(80) NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_lfg_delivery_job (idempotency_key),
        KEY idx_web_lfg_delivery_ready (status, next_attempt_at),
        KEY idx_web_lfg_delivery_group (group_id, created_at),
        KEY idx_web_lfg_delivery_community (community_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_lfg_game_schemas (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        game_key VARCHAR(120) NOT NULL,
        game_name VARCHAR(200) NOT NULL,
        schema_version INT NOT NULL DEFAULT 1,
        schema_json MEDIUMTEXT NOT NULL,
        schema_checksum CHAR(64) NOT NULL,
        source_type VARCHAR(40) NOT NULL DEFAULT 'questlog_builtin',
        source_ref VARCHAR(255) NULL,
        is_active TINYINT(1) NOT NULL DEFAULT 1,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_lfg_game_schema (game_key),
        KEY idx_web_lfg_game_schema_active (is_active, game_name)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_lfg_community_game_schemas (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        community_id INT NOT NULL,
        game_key VARCHAR(120) NOT NULL,
        game_name VARCHAR(200) NOT NULL,
        schema_version INT NOT NULL DEFAULT 1,
        schema_json MEDIUMTEXT NOT NULL,
        schema_checksum CHAR(64) NOT NULL,
        source_type VARCHAR(40) NOT NULL DEFAULT 'community_override',
        source_ref VARCHAR(255) NULL,
        legacy_payload MEDIUMTEXT NULL,
        migration_notes MEDIUMTEXT NULL,
        is_active TINYINT(1) NOT NULL DEFAULT 1,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_lfg_community_game_schema (community_id, game_key),
        KEY idx_web_lfg_community_schema_game (game_key, is_active),
        KEY idx_web_lfg_community_schema_community (community_id, is_active)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_lfg_group_schema_snapshots (
        group_id INT NOT NULL,
        game_key VARCHAR(120) NOT NULL,
        schema_version INT NOT NULL,
        schema_json MEDIUMTEXT NOT NULL,
        schema_checksum CHAR(64) NOT NULL,
        resolved_from VARCHAR(40) NOT NULL,
        source_schema_id BIGINT NULL,
        group_values_json MEDIUMTEXT NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (group_id),
        KEY idx_web_lfg_snapshot_checksum (schema_checksum),
        KEY idx_web_lfg_snapshot_game (game_key)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_lfg_schema_revisions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        schema_scope VARCHAR(20) NOT NULL,
        source_schema_id BIGINT NOT NULL,
        schema_version INT NOT NULL,
        schema_json MEDIUMTEXT NOT NULL,
        schema_checksum CHAR(64) NOT NULL,
        change_reason VARCHAR(255) NOT NULL,
        archived_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_web_lfg_revision_source (schema_scope, source_schema_id, archived_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


def ensure_lfg_portability_schema(connection):
    for statement in DDL:
        connection.execute(text(statement))


def portability_table_status(connection):
    names = (
        "web_api_clients",
        "web_api_idempotency",
        "web_lfg_delivery_jobs",
        "web_lfg_game_schemas",
        "web_lfg_community_game_schemas",
        "web_lfg_group_schema_snapshots",
        "web_lfg_schema_revisions",
    )
    rows = connection.execute(text(
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN "
        "('web_api_clients','web_api_idempotency','web_lfg_delivery_jobs',"
        "'web_lfg_game_schemas','web_lfg_community_game_schemas',"
        "'web_lfg_group_schema_snapshots','web_lfg_schema_revisions')"
    )).fetchall()
    present = {row[0] for row in rows}
    return {name: name in present for name in names}
