"""Additive MySQL schema for the QuestLog stream arena."""

from sqlalchemy import text


SCHEMA_VERSION = 24

DDL = (
    """
    CREATE TABLE IF NOT EXISTS web_stream_power_entitlements (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        web_user_id INT NOT NULL,
        game_key VARCHAR(80) NOT NULL,
        capability_id VARCHAR(80) NOT NULL,
        acquisition_type VARCHAR(30) NOT NULL,
        acquisition_ref VARCHAR(120) NOT NULL,
        hero_points_paid INT NOT NULL DEFAULT 0,
        catalog_version VARCHAR(80) NOT NULL,
        acquired_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_power_owned
            (web_user_id, game_key, capability_id),
        KEY idx_web_stream_power_capability
            (game_key, capability_id, acquired_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_power_unlocks (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        request_id CHAR(32) NOT NULL,
        web_user_id INT NOT NULL,
        game_key VARCHAR(80) NOT NULL,
        capability_id VARCHAR(80) NOT NULL,
        hero_points_cost INT NOT NULL,
        status VARCHAR(20) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_power_unlock_request
            (web_user_id, request_id),
        KEY idx_web_stream_power_unlock_user
            (web_user_id, capability_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    ALTER TABLE web_creator_profiles
        ADD COLUMN IF NOT EXISTS twitch_avatar_url VARCHAR(500)
        NULL AFTER twitch_display_name
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_questlink_actions (
        session_id BIGINT UNSIGNED NOT NULL,
        capability_id VARCHAR(80) NOT NULL,
        enabled TINYINT(1) NOT NULL DEFAULT 0,
        hero_points_cost INT NOT NULL DEFAULT 50,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (session_id, capability_id),
        KEY idx_web_stream_questlink_action_enabled (session_id, enabled)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    ALTER TABLE web_creator_profiles
        ADD COLUMN IF NOT EXISTS youtube_avatar_url VARCHAR(500)
        NULL AFTER youtube_channel_name
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_twitch_deliveries (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        message_id VARCHAR(180) NOT NULL,
        message_type VARCHAR(60) NOT NULL,
        subscription_type VARCHAR(80) NULL,
        status VARCHAR(30) NOT NULL DEFAULT 'received',
        received_at BIGINT NOT NULL,
        processed_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_twitch_message (message_id),
        KEY idx_web_stream_twitch_status (status, received_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_youtube_deliveries (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        message_id VARCHAR(255) NOT NULL,
        live_chat_id VARCHAR(255) NOT NULL,
        session_id BIGINT UNSIGNED NOT NULL,
        status VARCHAR(30) NOT NULL DEFAULT 'received',
        received_at BIGINT NOT NULL,
        processed_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_youtube_message (message_id),
        KEY idx_web_stream_youtube_delivery_status (status, received_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_sessions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        public_id CHAR(32) NOT NULL,
        owner_user_id INT NOT NULL,
        title VARCHAR(160) NOT NULL DEFAULT 'QuestLog Stream Arena',
        status VARCHAR(20) NOT NULL DEFAULT 'draft',
        rewards_enabled TINYINT(1) NOT NULL DEFAULT 0,
        twitch_broadcaster_id VARCHAR(50) NULL,
        twitch_channel_login VARCHAR(100) NULL,
        youtube_channel_id VARCHAR(100) NULL,
        allow_twitch_actions TINYINT(1) NOT NULL DEFAULT 1,
        allow_youtube_actions TINYINT(1) NOT NULL DEFAULT 1,
        allow_stream_rewards TINYINT(1) NOT NULL DEFAULT 1,
        active_mode VARCHAR(20) NOT NULL DEFAULT 'souls',
        questlink_economy_mode VARCHAR(20) NOT NULL DEFAULT 'test',
        questlink_execution_mode VARCHAR(20) NOT NULL DEFAULT 'simulator',
        questlink_hard_troll_enabled TINYINT(1) NOT NULL DEFAULT 0,
        invocation_presentation_mode VARCHAR(20) NOT NULL DEFAULT 'premade',
        scene_key_version INT NOT NULL DEFAULT 1,
        active_encounter_id BIGINT UNSIGNED NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_session_public (public_id),
        KEY idx_web_stream_session_owner (owner_user_id, status),
        KEY idx_web_stream_session_twitch (twitch_broadcaster_id, status)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS questlink_economy_mode VARCHAR(20)
        NOT NULL DEFAULT 'test' AFTER active_mode
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS questlink_execution_mode VARCHAR(20)
        NOT NULL DEFAULT 'simulator' AFTER questlink_economy_mode
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS questlink_hard_troll_enabled TINYINT(1)
        NOT NULL DEFAULT 0 AFTER questlink_execution_mode
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS invocation_presentation_mode VARCHAR(20)
        NOT NULL DEFAULT 'premade' AFTER questlink_hard_troll_enabled
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS allow_twitch_actions TINYINT(1)
        NOT NULL DEFAULT 1 AFTER youtube_channel_id
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS allow_youtube_actions TINYINT(1)
        NOT NULL DEFAULT 1 AFTER allow_twitch_actions
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS allow_stream_rewards TINYINT(1)
        NOT NULL DEFAULT 1 AFTER allow_youtube_actions
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS active_mode VARCHAR(20)
        NOT NULL DEFAULT 'souls' AFTER allow_stream_rewards
    """,
    """
    ALTER TABLE web_stream_sessions
        ADD COLUMN IF NOT EXISTS scene_key_version INT
        NOT NULL DEFAULT 1 AFTER active_mode
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_youtube_chats (
        session_id BIGINT UNSIGNED NOT NULL,
        broadcast_id VARCHAR(100) NULL,
        live_chat_id VARCHAR(255) NULL,
        next_page_token TEXT NULL,
        bootstrapped TINYINT(1) NOT NULL DEFAULT 0,
        status VARCHAR(30) NOT NULL DEFAULT 'discovering',
        polling_interval_ms INT NOT NULL DEFAULT 5000,
        discovered_at BIGINT NULL,
        last_polled_at BIGINT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (session_id),
        UNIQUE KEY uq_web_stream_youtube_live_chat (live_chat_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_automation (
        session_id BIGINT UNSIGNED NOT NULL,
        enabled TINYINT(1) NOT NULL DEFAULT 0,
        interval_seconds INT NOT NULL DEFAULT 900,
        encounter_type VARCHAR(20) NOT NULL DEFAULT 'mixed',
        game_filter VARCHAR(120) NULL,
        next_spawn_at BIGINT NULL,
        last_spawned_at BIGINT NULL,
        last_encounter_key VARCHAR(80) NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (session_id),
        KEY idx_web_stream_automation_clock (enabled, next_spawn_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_automation_rules (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        session_id BIGINT UNSIGNED NOT NULL,
        rule_name VARCHAR(80) NOT NULL,
        enabled TINYINT(1) NOT NULL DEFAULT 1,
        target_type VARCHAR(20) NOT NULL DEFAULT 'encounter',
        event_key VARCHAR(80) NULL,
        interval_seconds INT NOT NULL DEFAULT 900,
        encounter_type VARCHAR(20) NOT NULL DEFAULT 'mixed',
        game_filter VARCHAR(120) NULL,
        next_run_at BIGINT NULL,
        last_run_at BIGINT NULL,
        last_encounter_key VARCHAR(80) NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_web_stream_automation_rule_session (session_id, enabled, id),
        KEY idx_web_stream_automation_rule_clock (enabled, next_run_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_encounters (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        session_id BIGINT UNSIGNED NOT NULL,
        encounter_key VARCHAR(80) NOT NULL,
        encounter_name VARCHAR(160) NOT NULL,
        game_name VARCHAR(120) NOT NULL,
        tier VARCHAR(80) NOT NULL,
        is_boss TINYINT(1) NOT NULL DEFAULT 0,
        status VARCHAR(20) NOT NULL DEFAULT 'active',
        max_hp INT NOT NULL,
        current_hp INT NOT NULL,
        version INT NOT NULL DEFAULT 1,
        started_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        ended_at BIGINT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_web_stream_encounter_session (session_id, status, created_at),
        KEY idx_web_stream_encounter_expiry (status, expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        public_id CHAR(32) NOT NULL,
        session_id BIGINT UNSIGNED NOT NULL,
        event_key VARCHAR(80) NOT NULL,
        event_name VARCHAR(160) NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'active',
        rounds_total INT NOT NULL,
        current_round INT NOT NULL DEFAULT 0,
        wins INT NOT NULL DEFAULT 0,
        losses INT NOT NULL DEFAULT 0,
        next_round_at BIGINT NULL,
        started_at BIGINT NOT NULL,
        ended_at BIGINT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_event_public (public_id),
        KEY idx_web_stream_event_session (session_id, status, created_at),
        KEY idx_web_stream_event_clock (status, next_round_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_event_rounds (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        event_id BIGINT UNSIGNED NOT NULL,
        round_number INT NOT NULL,
        encounter_key VARCHAR(80) NOT NULL,
        encounter_id BIGINT UNSIGNED NULL,
        hp_multiplier DECIMAL(6,2) NOT NULL DEFAULT 1.00,
        duration_multiplier DECIMAL(6,2) NOT NULL DEFAULT 1.00,
        status VARCHAR(20) NOT NULL DEFAULT 'queued',
        started_at BIGINT NULL,
        ended_at BIGINT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_event_round (event_id, round_number),
        UNIQUE KEY uq_web_stream_event_encounter (encounter_id),
        KEY idx_web_stream_event_round_status (event_id, status, round_number)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_telegraphs (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        session_id BIGINT UNSIGNED NOT NULL,
        encounter_id BIGINT UNSIGNED NOT NULL,
        attack_name VARCHAR(160) NOT NULL,
        state VARCHAR(20) NOT NULL DEFAULT 'scheduled',
        cycle INT NOT NULL DEFAULT 1,
        opens_at BIGINT NOT NULL,
        closes_at BIGINT NOT NULL,
        resolved_at BIGINT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_telegraph_encounter (encounter_id),
        KEY idx_web_stream_telegraph_clock (session_id, state, opens_at, closes_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_viewer_identities (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        platform VARCHAR(20) NOT NULL,
        platform_user_id VARCHAR(100) NOT NULL,
        web_user_id INT NULL,
        platform_username VARCHAR(100) NULL,
        display_name VARCHAR(100) NULL,
        verified_at BIGINT NULL,
        last_seen_at BIGINT NOT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_viewer_platform (platform, platform_user_id),
        KEY idx_web_stream_viewer_user (web_user_id, platform)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_player_state (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        web_user_id INT NOT NULL,
        equipped_weapon_key VARCHAR(80) NOT NULL DEFAULT 'weathered_blade',
        equipped_spell_key VARCHAR(80) NOT NULL DEFAULT 'glintstone_pebble',
        equipped_armor_key VARCHAR(80) NOT NULL DEFAULT 'cloth_tunic',
        equipped_talisman_key VARCHAR(80) NOT NULL DEFAULT 'weathered_charm',
        total_damage BIGINT NOT NULL DEFAULT 0,
        boss_kills INT NOT NULL DEFAULT 0,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_player_user (web_user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    ALTER TABLE web_stream_player_state
        ADD COLUMN IF NOT EXISTS equipped_talisman_key VARCHAR(80)
        NOT NULL DEFAULT 'weathered_charm' AFTER equipped_armor_key
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_player_items (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        web_user_id INT NOT NULL,
        item_key VARCHAR(80) NOT NULL,
        acquired_at BIGINT NOT NULL,
        acquisition_type VARCHAR(30) NOT NULL,
        acquisition_ref VARCHAR(120) NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_player_item (web_user_id, item_key),
        KEY idx_web_stream_item_key (item_key)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_party_members (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        session_id BIGINT UNSIGNED NOT NULL,
        encounter_id BIGINT UNSIGNED NOT NULL,
        viewer_identity_id BIGINT UNSIGNED NOT NULL,
        web_user_id INT NULL,
        display_name VARCHAR(100) NOT NULL,
        joined TINYINT(1) NOT NULL DEFAULT 1,
        felled TINYINT(1) NOT NULL DEFAULT 0,
        armor_equipped TINYINT(1) NOT NULL DEFAULT 0,
        reserve_armor_count TINYINT UNSIGNED NOT NULL DEFAULT 0,
        dodged_cycle INT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_party_member (encounter_id, viewer_identity_id),
        KEY idx_web_stream_party_session (session_id, encounter_id, joined, felled)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_actions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        session_id BIGINT UNSIGNED NOT NULL,
        encounter_id BIGINT UNSIGNED NULL,
        event_id VARCHAR(220) NOT NULL,
        provider_message_id VARCHAR(180) NOT NULL,
        platform VARCHAR(20) NOT NULL,
        platform_user_id VARCHAR(100) NOT NULL,
        sender_upid VARCHAR(120) NOT NULL,
        display_name VARCHAR(100) NOT NULL,
        command VARCHAR(20) NOT NULL,
        action_mode VARCHAR(20) NOT NULL DEFAULT 'souls',
        occurred_at BIGINT NOT NULL,
        verification_status VARCHAR(20) NOT NULL DEFAULT 'pending',
        verification_ref VARCHAR(220) NULL,
        result_json MEDIUMTEXT NULL,
        created_at BIGINT NOT NULL,
        verified_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_action_event (session_id, event_id),
        KEY idx_web_stream_action_verify (verification_status, created_at),
        KEY idx_web_stream_action_player (session_id, platform, platform_user_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    ALTER TABLE web_stream_actions
        ADD COLUMN IF NOT EXISTS action_mode VARCHAR(20)
        NOT NULL DEFAULT 'souls' AFTER command
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_chaos_meters (
        session_id BIGINT UNSIGNED NOT NULL,
        mode VARCHAR(20) NOT NULL,
        current_points BIGINT UNSIGNED NOT NULL DEFAULT 0,
        threshold_points BIGINT UNSIGNED NOT NULL DEFAULT 500,
        cycle INT NOT NULL DEFAULT 1,
        status VARCHAR(20) NOT NULL DEFAULT 'building',
        version INT NOT NULL DEFAULT 1,
        triggered_at BIGINT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (session_id, mode),
        KEY idx_web_stream_chaos_status (session_id, status, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    ALTER TABLE web_stream_chaos_meters
        MODIFY COLUMN current_points BIGINT UNSIGNED NOT NULL DEFAULT 0,
        MODIFY COLUMN threshold_points BIGINT UNSIGNED NOT NULL DEFAULT 500
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_chaos_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        public_id CHAR(32) NOT NULL,
        session_id BIGINT UNSIGNED NOT NULL,
        mode VARCHAR(20) NOT NULL,
        source_type VARCHAR(40) NOT NULL,
        source_ref VARCHAR(220) NOT NULL,
        action_key VARCHAR(80) NOT NULL,
        base_points INT NOT NULL,
        multiplier DECIMAL(6,2) NOT NULL DEFAULT 1.00,
        applied_points INT NOT NULL,
        metadata_json MEDIUMTEXT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_chaos_source (session_id, source_type, source_ref),
        KEY idx_web_stream_chaos_event_mode (session_id, mode, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_chaos_spins (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        public_id CHAR(32) NOT NULL,
        session_id BIGINT UNSIGNED NOT NULL,
        mode VARCHAR(20) NOT NULL,
        cycle INT NOT NULL,
        outcome_key VARCHAR(80) NOT NULL,
        outcome_label VARCHAR(160) NOT NULL,
        effect_json MEDIUMTEXT NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'ready',
        triggered_event_id CHAR(32) NOT NULL,
        created_at BIGINT NOT NULL,
        acknowledged_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_chaos_spin_cycle (session_id, mode, cycle),
        UNIQUE KEY uq_web_stream_chaos_spin_public (public_id),
        KEY idx_web_stream_chaos_spin_status (session_id, status, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_support_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        public_id CHAR(32) NOT NULL,
        session_id BIGINT UNSIGNED NOT NULL,
        mode VARCHAR(20) NOT NULL,
        platform VARCHAR(20) NOT NULL,
        provider_event_id VARCHAR(255) NOT NULL,
        support_type VARCHAR(50) NOT NULL,
        supporter_platform_user_id VARCHAR(100) NULL,
        supporter_display_name VARCHAR(100) NULL,
        amount_micros BIGINT UNSIGNED NULL,
        currency CHAR(3) NULL,
        quantity INT NOT NULL DEFAULT 1,
        base_points INT NOT NULL,
        multiplier DECIMAL(6,2) NOT NULL,
        applied_points INT NOT NULL,
        metadata_json MEDIUMTEXT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_support_provider (session_id, platform, provider_event_id),
        UNIQUE KEY uq_web_stream_support_public (public_id),
        KEY idx_web_stream_support_mode (session_id, mode, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_hp_daily (
        web_user_id INT NOT NULL,
        award_day CHAR(10) NOT NULL,
        hero_points INT NOT NULL DEFAULT 0,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (web_user_id, award_day),
        KEY idx_web_stream_hp_day (award_day)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_rewards (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        session_id BIGINT UNSIGNED NOT NULL,
        encounter_id BIGINT UNSIGNED NOT NULL,
        viewer_identity_id BIGINT UNSIGNED NOT NULL,
        web_user_id INT NULL,
        hero_points INT NOT NULL,
        is_mvp TINYINT(1) NOT NULL DEFAULT 0,
        status VARCHAR(20) NOT NULL DEFAULT 'pending',
        ledger_ref VARCHAR(100) NOT NULL,
        created_at BIGINT NOT NULL,
        credited_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_reward_user (encounter_id, viewer_identity_id),
        UNIQUE KEY uq_web_stream_reward_ledger (ledger_ref),
        KEY idx_web_stream_reward_status (status, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_point_adjustments (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        public_id CHAR(32) NOT NULL,
        session_id BIGINT UNSIGNED NOT NULL,
        viewer_identity_id BIGINT UNSIGNED NOT NULL,
        web_user_id INT NOT NULL,
        granted_by_user_id INT NOT NULL,
        amount INT NOT NULL,
        reason VARCHAR(120) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_point_adjustment_public (public_id),
        KEY idx_web_stream_point_adjustment_user (web_user_id, created_at),
        KEY idx_web_stream_point_adjustment_session (session_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_feedback (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        public_id CHAR(32) NOT NULL,
        session_id BIGINT UNSIGNED NOT NULL,
        web_user_id INT NOT NULL,
        audience VARCHAR(20) NOT NULL DEFAULT 'viewer',
        feedback_signal VARCHAR(30) NOT NULL,
        message VARCHAR(500) NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_feedback_public (public_id),
        UNIQUE KEY uq_web_stream_feedback_response (session_id, web_user_id, audience),
        KEY idx_web_stream_feedback_session (session_id, audience, feedback_signal, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_reward_redemptions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        public_id CHAR(32) NOT NULL,
        request_id CHAR(32) NOT NULL,
        session_id BIGINT UNSIGNED NOT NULL,
        web_user_id INT NOT NULL,
        viewer_identity_id BIGINT UNSIGNED NOT NULL,
        reward_key VARCHAR(80) NOT NULL,
        hero_points_cost INT NOT NULL,
        status VARCHAR(20) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_web_stream_reward_redemption_public (public_id),
        UNIQUE KEY uq_web_stream_reward_redemption_request (session_id, web_user_id, request_id),
        KEY idx_web_stream_reward_redemption_cooldown (session_id, web_user_id, reward_key, created_at),
        KEY idx_web_stream_reward_redemption_session (session_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS web_stream_overlay_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        session_id BIGINT UNSIGNED NOT NULL,
        encounter_id BIGINT UNSIGNED NULL,
        event_type VARCHAR(40) NOT NULL,
        payload_json MEDIUMTEXT NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_web_stream_overlay_cursor (session_id, id),
        KEY idx_web_stream_overlay_created (created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    DELETE FROM web_stream_power_entitlements
    WHERE capability_id='ms2.harden_refresh'
    """,
    """
    DELETE FROM web_stream_power_unlocks
    WHERE capability_id='ms2.harden_refresh'
    """,
    """
    DELETE FROM web_stream_questlink_actions
    WHERE capability_id='ms2.harden_refresh'
    """,
    """
    DELETE FROM web_stream_power_entitlements
    WHERE capability_id='ms2.gloom_guard'
    """,
    """
    DELETE FROM web_stream_power_unlocks
    WHERE capability_id='ms2.gloom_guard'
    """,
    """
    DELETE FROM web_stream_questlink_actions
    WHERE capability_id='ms2.gloom_guard'
    """,
)


def ensure_schema(connection):
    for statement in DDL:
        connection.execute(text(statement))
    connection.commit()
