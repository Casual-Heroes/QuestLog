"""Additive MySQL schema for creator subscriptions, rules, and event audit.

QuestLog's existing ``web_users`` and ``web_creator_profiles`` remain the user
and tenant authorities.  These tables add gateway-specific state without
duplicating identity, Hero Points, or QuestLink ticket/receipt ledgers.
"""

from sqlalchemy import text


SCHEMA_VERSION = 1

DDL = (
    """
    CREATE TABLE IF NOT EXISTS web_creator_connected_accounts (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        creator_user_id INT NOT NULL,
        platform VARCHAR(24) NOT NULL,
        platform_account_id VARCHAR(160) NOT NULL,
        display_name VARCHAR(160) NOT NULL,
        avatar_url VARCHAR(500) NULL,
        scopes_json TEXT NOT NULL,
        access_token_encrypted MEDIUMTEXT NULL,
        refresh_token_encrypted MEDIUMTEXT NULL,
        token_expires_at BIGINT NULL,
        webhook_secret_encrypted MEDIUMTEXT NULL,
        status VARCHAR(24) NOT NULL DEFAULT 'active',
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        revoked_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_creator_platform_account
            (creator_user_id, platform, platform_account_id),
        KEY idx_creator_account_status (creator_user_id, status)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_creator_gateway_subscriptions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        creator_user_id INT NOT NULL,
        tier VARCHAR(24) NOT NULL DEFAULT 'COMMUNITY',
        status VARCHAR(24) NOT NULL DEFAULT 'inactive',
        stripe_customer_id VARCHAR(100) NULL,
        stripe_subscription_id VARCHAR(100) NULL,
        stripe_price_id VARCHAR(100) NULL,
        current_period_end BIGINT NULL,
        cancel_at_period_end TINYINT(1) NOT NULL DEFAULT 0,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_creator_gateway_subscription_user (creator_user_id),
        UNIQUE KEY uq_creator_gateway_subscription_stripe (stripe_subscription_id),
        KEY idx_creator_gateway_subscription_customer (stripe_customer_id),
        KEY idx_creator_gateway_subscription_status (status, tier)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_creator_gateway_subscription_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        stripe_event_id VARCHAR(100) NOT NULL,
        creator_user_id INT NULL,
        event_type VARCHAR(100) NOT NULL,
        resulting_tier VARCHAR(24) NULL,
        resulting_status VARCHAR(24) NULL,
        payload_sha256 CHAR(64) NOT NULL,
        received_at BIGINT NOT NULL,
        processed_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_creator_gateway_stripe_event (stripe_event_id),
        KEY idx_creator_gateway_stripe_user (creator_user_id, received_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_creator_mod_rules (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        creator_user_id INT NOT NULL,
        capability_id VARCHAR(160) NOT NULL,
        capability_class VARCHAR(80) NOT NULL,
        catalog_version VARCHAR(80) NOT NULL,
        enabled TINYINT(1) NOT NULL DEFAULT 0,
        minimum_tier VARCHAR(24) NOT NULL DEFAULT 'CREATOR_PRO',
        parameters_json TEXT NOT NULL,
        global_cooldown_seconds INT NOT NULL DEFAULT 60,
        viewer_cooldown_seconds INT NOT NULL DEFAULT 60,
        maximum_duration_seconds INT NOT NULL DEFAULT 60,
        minimum_usd_cents INT NOT NULL DEFAULT 0,
        maximum_uses_per_session INT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_creator_mod_rule (creator_user_id, capability_id),
        KEY idx_creator_mod_rule_enabled (creator_user_id, enabled, capability_class)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_creator_gateway_state (
        creator_user_id INT NOT NULL,
        emergency_stop TINYINT(1) NOT NULL DEFAULT 1,
        emergency_stop_version BIGINT UNSIGNED NOT NULL DEFAULT 1,
        global_cooldown_seconds INT NOT NULL DEFAULT 60,
        last_invocation_at BIGINT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (creator_user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_creator_daemon_credentials (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        creator_user_id INT NOT NULL,
        device_id VARCHAR(100) NOT NULL,
        label VARCHAR(100) NOT NULL,
        secret_hash CHAR(64) NOT NULL,
        secret_salt CHAR(32) NOT NULL,
        key_version INT NOT NULL DEFAULT 1,
        created_at BIGINT NOT NULL,
        rotated_at BIGINT NULL,
        last_used_at BIGINT NULL,
        revoked_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_creator_daemon_device (creator_user_id, device_id),
        UNIQUE KEY uq_creator_daemon_secret (secret_hash),
        KEY idx_creator_daemon_active (creator_user_id, revoked_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_normalized_stream_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        event_id CHAR(36) NOT NULL,
        provider_event_id VARCHAR(180) NOT NULL,
        creator_user_id INT NOT NULL,
        platform VARCHAR(24) NOT NULL,
        event_type VARCHAR(40) NOT NULL,
        sender_platform_user_id VARCHAR(180) NOT NULL,
        sender_display_name VARCHAR(160) NOT NULL,
        sender_role VARCHAR(24) NOT NULL,
        payload_json MEDIUMTEXT NOT NULL,
        payload_sha256 CHAR(64) NOT NULL,
        occurred_at_ms BIGINT NOT NULL,
        received_at BIGINT NOT NULL,
        processing_status VARCHAR(24) NOT NULL DEFAULT 'received',
        processed_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_normalized_stream_event_id (event_id),
        UNIQUE KEY uq_normalized_provider_event (platform, provider_event_id),
        KEY idx_normalized_stream_event_creator
            (creator_user_id, processing_status, received_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_creator_invocation_audit (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        order_id CHAR(36) NOT NULL,
        creator_user_id INT NOT NULL,
        source_event_id CHAR(36) NULL,
        questlink_ticket_id VARCHAR(100) NULL,
        capability_id VARCHAR(160) NOT NULL,
        catalog_version VARCHAR(80) NOT NULL,
        viewer_display_name VARCHAR(160) NOT NULL,
        decision VARCHAR(24) NOT NULL,
        decision_code VARCHAR(80) NOT NULL,
        execution_status VARCHAR(24) NOT NULL DEFAULT 'not_dispatched',
        duration_seconds INT NOT NULL DEFAULT 0,
        contribution_usd_cents INT NOT NULL DEFAULT 0,
        request_json MEDIUMTEXT NOT NULL,
        created_at BIGINT NOT NULL,
        dispatched_at BIGINT NULL,
        completed_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_creator_invocation_order (order_id),
        UNIQUE KEY uq_creator_invocation_ticket (questlink_ticket_id),
        KEY idx_creator_invocation_live
            (creator_user_id, execution_status, created_at),
        KEY idx_creator_invocation_event (source_event_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_creator_viewer_cooldowns (
        creator_user_id INT NOT NULL,
        capability_id VARCHAR(160) NOT NULL,
        platform VARCHAR(24) NOT NULL,
        platform_user_id VARCHAR(180) NOT NULL,
        next_allowed_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (creator_user_id, capability_id, platform, platform_user_id),
        KEY idx_creator_viewer_cooldown_expiry (next_allowed_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


def ensure_schema(connection):
    for statement in DDL:
        connection.execute(text(statement))
    connection.commit()
