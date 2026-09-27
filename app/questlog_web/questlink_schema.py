"""Additive MySQL schema for QuestLink device authentication and delivery."""

from sqlalchemy import text


SCHEMA_VERSION = 2

DDL = (
    """
    CREATE TABLE IF NOT EXISTS web_questlink_auth_grants (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        user_id INT NOT NULL,
        code_hash CHAR(64) NOT NULL,
        state_hash CHAR(64) NOT NULL,
        pkce_challenge CHAR(43) NOT NULL,
        client VARCHAR(40) NOT NULL,
        source_ip VARCHAR(45) NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        consumed_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_questlink_grant_code (code_hash),
        KEY idx_web_questlink_grant_user (user_id, created_at),
        KEY idx_web_questlink_grant_expiry (expires_at, consumed_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_questlink_devices (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        user_id INT NOT NULL,
        device_id VARCHAR(100) NOT NULL,
        device_name VARCHAR(80) NOT NULL,
        client VARCHAR(40) NOT NULL,
        client_version INT NOT NULL,
        token_hash CHAR(64) NOT NULL,
        signing_secret_encrypted TEXT NOT NULL,
        created_at BIGINT NOT NULL,
        rotated_at BIGINT NULL,
        last_seen_at BIGINT NULL,
        revoked_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_questlink_device_owner (user_id, device_id),
        UNIQUE KEY uq_web_questlink_device_token (token_hash),
        KEY idx_web_questlink_device_user (user_id, revoked_at),
        KEY idx_web_questlink_device_id (device_id, revoked_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_questlink_request_nonces (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        device_record_id BIGINT UNSIGNED NOT NULL,
        nonce_hash CHAR(64) NOT NULL,
        used_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_questlink_nonce (device_record_id, nonce_hash),
        KEY idx_web_questlink_nonce_expiry (expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_questlink_tickets (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        ticket_id VARCHAR(100) NOT NULL,
        idempotency_key VARCHAR(100) NOT NULL,
        device_record_id BIGINT UNSIGNED NOT NULL,
        user_id INT NOT NULL,
        session_id VARCHAR(100) NOT NULL,
        capability_id VARCHAR(100) NOT NULL,
        ticket_json MEDIUMTEXT NOT NULL,
        status VARCHAR(24) NOT NULL DEFAULT 'queued',
        hero_points_reserved INT NOT NULL DEFAULT 0,
        settlement_status VARCHAR(24) NOT NULL DEFAULT 'unreserved',
        queued_at BIGINT NOT NULL,
        delivered_at BIGINT NULL,
        expires_at BIGINT NOT NULL,
        completed_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_questlink_ticket_id (ticket_id),
        UNIQUE KEY uq_web_questlink_ticket_idempotency
            (device_record_id, idempotency_key),
        KEY idx_web_questlink_ticket_queue
            (device_record_id, status, queued_at),
        KEY idx_web_questlink_ticket_expiry (status, expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_questlink_receipts (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        ticket_record_id BIGINT UNSIGNED NOT NULL,
        ticket_id VARCHAR(100) NOT NULL,
        device_record_id BIGINT UNSIGNED NOT NULL,
        idempotency_key VARCHAR(100) NOT NULL,
        capability_id VARCHAR(100) NOT NULL,
        outcome VARCHAR(24) NOT NULL,
        result_code VARCHAR(60) NOT NULL,
        receipt_hash CHAR(64) NOT NULL,
        receipt_json MEDIUMTEXT NOT NULL,
        received_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_questlink_receipt_ticket (ticket_id),
        UNIQUE KEY uq_web_questlink_receipt_idempotency
            (device_record_id, idempotency_key),
        KEY idx_web_questlink_receipt_received (received_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_questlink_ticket_settlements (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        ticket_record_id BIGINT UNSIGNED NOT NULL,
        ticket_id VARCHAR(100) NOT NULL,
        web_user_id INT NOT NULL,
        stream_session_id BIGINT UNSIGNED NULL,
        stream_encounter_id BIGINT UNSIGNED NULL,
        hero_points_reserved INT NOT NULL DEFAULT 0,
        status VARCHAR(24) NOT NULL DEFAULT 'unreserved',
        reservation_ledger_ref VARCHAR(100) NULL,
        settlement_ledger_ref VARCHAR(100) NULL,
        overlay_event_id BIGINT UNSIGNED NULL,
        created_at BIGINT NOT NULL,
        settled_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_questlink_settlement_ticket_record (ticket_record_id),
        UNIQUE KEY uq_web_questlink_settlement_ticket (ticket_id),
        UNIQUE KEY uq_web_questlink_settlement_reservation (reservation_ledger_ref),
        UNIQUE KEY uq_web_questlink_settlement_final (settlement_ledger_ref),
        KEY idx_web_questlink_settlement_status (status, created_at),
        KEY idx_web_questlink_settlement_user (web_user_id, created_at),
        KEY idx_web_questlink_settlement_stream (stream_session_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


def ensure_schema(connection):
    for statement in DDL:
        connection.execute(text(statement))
    connection.commit()
