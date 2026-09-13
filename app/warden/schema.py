"""Additive MySQL schema for the Warden control plane.

The installer is defined here but is never executed at import time. Production
installation remains an explicit human operation.
"""

from sqlalchemy import text


SCHEMA_VERSION = "warden-control-plane-v3"

DDL = (
    """
    CREATE TABLE IF NOT EXISTS warden_schema_versions (
        version VARCHAR(80) NOT NULL,
        installed_at BIGINT NOT NULL,
        installed_by VARCHAR(160) NOT NULL,
        PRIMARY KEY (version)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_versions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        agent_id VARCHAR(64) NOT NULL,
        version VARCHAR(32) NOT NULL,
        manifest_json MEDIUMTEXT NOT NULL,
        manifest_digest CHAR(64) NOT NULL,
        created_by VARCHAR(160) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_agent_version (agent_id, version),
        UNIQUE KEY uq_warden_agent_manifest_digest (manifest_digest),
        KEY idx_warden_agent_versions_created (created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        agent_id VARCHAR(64) NOT NULL,
        agent_version VARCHAR(32) NOT NULL,
        state VARCHAR(32) NOT NULL,
        reason VARCHAR(500) NOT NULL,
        human_actor_id VARCHAR(160) NULL,
        approval_id VARCHAR(80) NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_agent_state_latest (agent_id, created_at, id),
        KEY idx_warden_agent_state_approval (approval_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        event_id VARCHAR(80) NOT NULL,
        event_type VARCHAR(128) NOT NULL,
        source VARCHAR(128) NOT NULL,
        environment VARCHAR(20) NOT NULL,
        occurred_at_ms BIGINT NOT NULL,
        observed_at_ms BIGINT NOT NULL,
        severity TINYINT UNSIGNED NOT NULL,
        outcome VARCHAR(20) NOT NULL,
        classification VARCHAR(20) NOT NULL,
        retention_class VARCHAR(40) NOT NULL,
        actor_type VARCHAR(40) NULL,
        actor_id VARCHAR(160) NULL,
        subject_type VARCHAR(40) NULL,
        subject_id VARCHAR(160) NULL,
        request_id VARCHAR(100) NULL,
        session_id_hash CHAR(64) NULL,
        network_identity CHAR(64) NULL,
        reason_code VARCHAR(100) NULL,
        attributes_json MEDIUMTEXT NOT NULL,
        raw_evidence_reference VARCHAR(255) NULL,
        event_digest CHAR(64) NOT NULL,
        schema_version VARCHAR(20) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_event_id (event_id),
        UNIQUE KEY uq_warden_event_digest (event_digest),
        KEY idx_warden_events_type_time (event_type, occurred_at_ms),
        KEY idx_warden_events_actor_time (actor_id, occurred_at_ms),
        KEY idx_warden_events_subject_time (subject_id, occurred_at_ms),
        KEY idx_warden_events_request (request_id),
        KEY idx_warden_events_severity_time (severity, occurred_at_ms)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_event_outbox (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        event_id VARCHAR(80) NOT NULL,
        destination VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_outbox_destination (event_id, destination),
        KEY idx_warden_outbox_created (created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_outbox_delivery_attempts (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        outbox_id BIGINT UNSIGNED NOT NULL,
        worker_id VARCHAR(160) NOT NULL,
        outcome VARCHAR(20) NOT NULL,
        error_code VARCHAR(100) NULL,
        attempted_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_outbox_attempts (outbox_id, attempted_at),
        CONSTRAINT fk_warden_outbox_attempt
            FOREIGN KEY (outbox_id) REFERENCES warden_event_outbox(id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_runs (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        run_id VARCHAR(80) NOT NULL,
        invocation_id VARCHAR(80) NOT NULL,
        isolation_partition CHAR(64) NOT NULL,
        agent_id VARCHAR(64) NOT NULL,
        agent_version VARCHAR(32) NOT NULL,
        workflow_id VARCHAR(128) NOT NULL,
        manifest_digest CHAR(64) NOT NULL,
        context_digest CHAR(64) NOT NULL,
        requested_by VARCHAR(160) NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_run_id (run_id),
        UNIQUE KEY uq_warden_run_invocation (invocation_id),
        KEY idx_warden_runs_agent_time (agent_id, created_at),
        KEY idx_warden_runs_requester_time (requested_by, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_run_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        run_id VARCHAR(80) NOT NULL,
        state VARCHAR(32) NOT NULL,
        reason VARCHAR(500) NOT NULL,
        actor_id VARCHAR(160) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_run_state_latest (run_id, created_at, id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_run_evidence_access (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        run_id VARCHAR(80) NOT NULL,
        event_id VARCHAR(80) NOT NULL,
        data_scope VARCHAR(128) NOT NULL,
        classification VARCHAR(20) NOT NULL,
        policy_decision VARCHAR(20) NOT NULL,
        policy_reason VARCHAR(255) NOT NULL,
        accessed_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_run_access_run (run_id, accessed_at),
        KEY idx_warden_run_access_event (event_id, accessed_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_invocations (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        invocation_id VARCHAR(80) NOT NULL,
        invocation_digest CHAR(64) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        authentication_context_id VARCHAR(160) NOT NULL,
        context_boundary_digest CHAR(64) NOT NULL,
        isolation_partition CHAR(64) NOT NULL,
        agent_id VARCHAR(64) NOT NULL,
        agent_version VARCHAR(32) NOT NULL,
        agent_definition_digest CHAR(64) NOT NULL,
        workflow_id VARCHAR(128) NOT NULL,
        user_intent TEXT NOT NULL,
        requested_scopes_json MEDIUMTEXT NOT NULL,
        requested_tools_json MEDIUMTEXT NOT NULL,
        resource_references_json MEDIUMTEXT NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_invocation_id (invocation_id),
        UNIQUE KEY uq_warden_invocation_digest (invocation_digest),
        KEY idx_warden_invocation_human_time (human_actor_id, created_at),
        KEY idx_warden_invocation_agent_time (agent_id, created_at),
        KEY idx_warden_invocation_partition_time (isolation_partition, created_at),
        KEY idx_warden_invocation_workflow_time (workflow_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_game_data_snapshots (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        snapshot_id VARCHAR(100) NOT NULL,
        game_key VARCHAR(64) NOT NULL,
        release_version VARCHAR(100) NOT NULL,
        schema_version VARCHAR(80) NOT NULL,
        manifest_digest CHAR(64) NOT NULL,
        payload_digest CHAR(64) NOT NULL,
        artifact_reference VARCHAR(255) NOT NULL,
        imported_by VARCHAR(160) NOT NULL,
        imported_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_game_snapshot_id (snapshot_id),
        UNIQUE KEY uq_warden_game_payload (game_key, payload_digest),
        KEY idx_warden_game_release (game_key, release_version)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_game_data_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        snapshot_id VARCHAR(100) NOT NULL,
        state VARCHAR(24) NOT NULL,
        actor_id VARCHAR(160) NOT NULL,
        validation_digest CHAR(64) NULL,
        reason VARCHAR(1000) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_game_state_latest (snapshot_id, created_at, id),
        KEY idx_warden_game_state_actor (actor_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_conversations (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        conversation_id VARCHAR(80) NOT NULL,
        invocation_id VARCHAR(80) NOT NULL,
        invocation_digest CHAR(64) NOT NULL,
        isolation_partition CHAR(64) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        encrypted_summary LONGBLOB NULL,
        encryption_key_id VARCHAR(160) NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_conversation_id (conversation_id),
        UNIQUE KEY uq_warden_conversation_invocation (invocation_id),
        KEY idx_warden_conversation_partition (isolation_partition, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_conversation_messages (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        message_id VARCHAR(80) NOT NULL,
        conversation_id VARCHAR(80) NOT NULL,
        request_id VARCHAR(80) NULL,
        role VARCHAR(20) NOT NULL,
        isolation_partition CHAR(64) NOT NULL,
        encrypted_content LONGBLOB NOT NULL,
        encryption_key_id VARCHAR(160) NOT NULL,
        content_digest CHAR(64) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_message_id (message_id),
        KEY idx_warden_message_conversation (conversation_id, created_at),
        KEY idx_warden_message_partition (isolation_partition, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_jobs (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        job_id VARCHAR(80) NOT NULL,
        request_id VARCHAR(80) NOT NULL,
        invocation_id VARCHAR(80) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        isolation_partition CHAR(64) NOT NULL,
        idempotency_key CHAR(64) NOT NULL,
        encrypted_payload LONGBLOB NOT NULL,
        encryption_key_id VARCHAR(160) NOT NULL,
        payload_digest CHAR(64) NOT NULL,
        queued_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_agent_job_id (job_id),
        UNIQUE KEY uq_warden_agent_job_request (request_id),
        UNIQUE KEY uq_warden_agent_job_idempotency (idempotency_key),
        KEY idx_warden_agent_job_partition (isolation_partition, queued_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_entitlements (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        entitlement_id VARCHAR(80) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        billing_source VARCHAR(40) NOT NULL,
        billing_reference VARCHAR(160) NOT NULL,
        plan_key VARCHAR(80) NOT NULL,
        agent_ids_json TEXT NOT NULL,
        status VARCHAR(24) NOT NULL,
        period_start BIGINT NOT NULL,
        period_end BIGINT NOT NULL,
        request_limit INT UNSIGNED NOT NULL,
        input_token_limit BIGINT UNSIGNED NOT NULL,
        output_token_limit BIGINT UNSIGNED NOT NULL,
        spend_limit_micros BIGINT UNSIGNED NOT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_entitlement_id (entitlement_id),
        UNIQUE KEY uq_warden_entitlement_billing (billing_source,billing_reference),
        KEY idx_warden_entitlement_human_period (human_actor_id,status,period_end)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_plans (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        plan_key VARCHAR(80) NOT NULL,
        stripe_price_id VARCHAR(160) NOT NULL,
        display_name VARCHAR(160) NOT NULL,
        agent_ids_json TEXT NOT NULL,
        request_limit INT UNSIGNED NOT NULL,
        input_token_limit BIGINT UNSIGNED NOT NULL,
        output_token_limit BIGINT UNSIGNED NOT NULL,
        spend_limit_micros BIGINT UNSIGNED NOT NULL,
        state VARCHAR(24) NOT NULL,
        approved_by VARCHAR(160) NULL,
        approval_id VARCHAR(80) NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_agent_plan_key (plan_key),
        UNIQUE KEY uq_warden_agent_plan_price (stripe_price_id),
        KEY idx_warden_agent_plan_state (state,updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_token_families (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        family_id VARCHAR(80) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        entitlement_id VARCHAR(80) NOT NULL,
        session_digest CHAR(64) NOT NULL,
        current_refresh_digest CHAR(64) NOT NULL,
        generation INT UNSIGNED NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        revoked_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_token_family (family_id),
        UNIQUE KEY uq_warden_current_refresh (current_refresh_digest),
        KEY idx_warden_token_family_human (human_actor_id,expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_access_tokens (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        access_digest CHAR(64) NOT NULL,
        family_id VARCHAR(80) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        entitlement_id VARCHAR(80) NOT NULL,
        agent_ids_json TEXT NOT NULL,
        session_digest CHAR(64) NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        revoked_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_access_digest (access_digest),
        KEY idx_warden_access_family (family_id,expires_at),
        KEY idx_warden_access_human (human_actor_id,expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_refresh_token_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        family_id VARCHAR(80) NOT NULL,
        generation INT UNSIGNED NOT NULL,
        refresh_digest CHAR(64) NOT NULL,
        state VARCHAR(24) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_refresh_digest (refresh_digest),
        KEY idx_warden_refresh_family (family_id,generation)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_model_rates (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        model VARCHAR(160) NOT NULL,
        input_micros_per_million BIGINT UNSIGNED NOT NULL,
        output_micros_per_million BIGINT UNSIGNED NOT NULL,
        state VARCHAR(24) NOT NULL,
        approved_by VARCHAR(160) NOT NULL,
        approval_id VARCHAR(80) NOT NULL,
        effective_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_model_rate (model,effective_at),
        KEY idx_warden_model_rate_state (model,state,effective_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_global_spend_limits (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        limit_id VARCHAR(80) NOT NULL,
        period_start BIGINT NOT NULL,
        period_end BIGINT NOT NULL,
        spend_limit_micros BIGINT UNSIGNED NOT NULL,
        state VARCHAR(24) NOT NULL,
        approved_by VARCHAR(160) NOT NULL,
        approval_id VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_global_spend_limit (limit_id),
        KEY idx_warden_global_spend_period (state,period_end)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_usage_reservations (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        reservation_id VARCHAR(80) NOT NULL,
        idempotency_key CHAR(64) NOT NULL,
        entitlement_id VARCHAR(80) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        agent_id VARCHAR(64) NOT NULL,
        model VARCHAR(160) NOT NULL,
        job_id VARCHAR(80) NULL,
        reserved_input_tokens BIGINT UNSIGNED NOT NULL,
        reserved_output_tokens BIGINT UNSIGNED NOT NULL,
        reserved_cost_micros BIGINT UNSIGNED NOT NULL,
        actual_input_tokens BIGINT UNSIGNED NULL,
        actual_output_tokens BIGINT UNSIGNED NULL,
        actual_cost_micros BIGINT UNSIGNED NULL,
        state VARCHAR(24) NOT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_usage_reservation (reservation_id),
        UNIQUE KEY uq_warden_usage_idempotency (idempotency_key),
        UNIQUE KEY uq_warden_usage_job (job_id),
        KEY idx_warden_usage_entitlement (entitlement_id,state,created_at),
        KEY idx_warden_usage_human (human_actor_id,state,created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_job_results (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        job_id VARCHAR(80) NOT NULL,
        isolation_partition CHAR(64) NOT NULL,
        encrypted_result LONGBLOB NOT NULL,
        encryption_key_id VARCHAR(160) NOT NULL,
        result_digest CHAR(64) NOT NULL,
        provider_response_id VARCHAR(160) NULL,
        model_version VARCHAR(160) NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_job_result (job_id),
        KEY idx_warden_job_result_partition (isolation_partition, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_agent_job_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        job_id VARCHAR(80) NOT NULL,
        state VARCHAR(24) NOT NULL,
        worker_id VARCHAR(160) NULL,
        lease_expires_at BIGINT NULL,
        reason VARCHAR(500) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_job_state_latest (job_id, created_at, id),
        KEY idx_warden_job_state_worker (worker_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_proposals (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        proposal_id VARCHAR(80) NOT NULL,
        run_id VARCHAR(80) NOT NULL,
        agent_id VARCHAR(64) NOT NULL,
        agent_version VARCHAR(32) NOT NULL,
        action VARCHAR(128) NOT NULL,
        target_type VARCHAR(80) NOT NULL,
        target_id VARCHAR(160) NOT NULL,
        parameters_json MEDIUMTEXT NOT NULL,
        preconditions_json MEDIUMTEXT NOT NULL,
        reason TEXT NOT NULL,
        rollback TEXT NOT NULL,
        evidence_ids_json MEDIUMTEXT NOT NULL,
        proposal_digest CHAR(64) NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_proposal_id (proposal_id),
        UNIQUE KEY uq_warden_proposal_digest (proposal_digest),
        KEY idx_warden_proposals_run (run_id, created_at),
        KEY idx_warden_proposals_target (target_type, target_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_access_requests (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        request_id VARCHAR(80) NOT NULL,
        requester_id VARCHAR(160) NOT NULL,
        subject_id VARCHAR(160) NOT NULL,
        entitlement VARCHAR(80) NOT NULL,
        isolation_partition CHAR(64) NOT NULL,
        encrypted_request LONGBLOB NOT NULL,
        encryption_key_id VARCHAR(160) NOT NULL,
        encrypted_payload_digest CHAR(64) NOT NULL,
        reason_digest CHAR(64) NOT NULL,
        request_digest CHAR(64) NOT NULL,
        policy_version VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_access_request_id (request_id),
        UNIQUE KEY uq_warden_access_request_digest (request_digest),
        KEY idx_warden_access_request_subject (subject_id, created_at),
        KEY idx_warden_access_request_entitlement (entitlement, created_at),
        KEY idx_warden_access_request_expiration (expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_access_request_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        request_id VARCHAR(80) NOT NULL,
        state VARCHAR(32) NOT NULL,
        actor_id VARCHAR(160) NOT NULL,
        reason_code VARCHAR(100) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_access_request_state_latest (request_id, id),
        KEY idx_warden_access_request_state_actor (actor_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_access_request_open_keys (
        subject_id VARCHAR(160) NOT NULL,
        entitlement VARCHAR(80) NOT NULL,
        request_id VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (subject_id, entitlement),
        UNIQUE KEY uq_warden_access_request_open_id (request_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_proposal_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        proposal_id VARCHAR(80) NOT NULL,
        state VARCHAR(32) NOT NULL,
        actor_id VARCHAR(160) NOT NULL,
        reason VARCHAR(500) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_proposal_state_latest (proposal_id, created_at, id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_approval_challenges (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        challenge_id VARCHAR(80) NOT NULL,
        proposal_id VARCHAR(80) NOT NULL,
        proposal_digest CHAR(64) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        challenge_hash CHAR(64) NOT NULL,
        relying_party_id VARCHAR(255) NOT NULL,
        expected_origin VARCHAR(500) NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_approval_challenge (challenge_id),
        UNIQUE KEY uq_warden_challenge_hash (challenge_hash),
        KEY idx_warden_challenge_proposal (proposal_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_credentials (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        credential_id_hash CHAR(64) NOT NULL,
        credential_id VARBINARY(1024) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        public_key VARBINARY(2048) NOT NULL,
        sign_count BIGINT UNSIGNED NOT NULL,
        device_type VARCHAR(40) NOT NULL,
        backed_up BOOLEAN NOT NULL,
        aaguid VARCHAR(80) NOT NULL,
        label VARCHAR(80) NOT NULL,
        status VARCHAR(20) NOT NULL,
        created_at BIGINT NOT NULL,
        last_used_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_webauthn_credential_hash (credential_id_hash),
        KEY idx_warden_webauthn_credential_actor (human_actor_id,status)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_challenges (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        challenge_id VARCHAR(80) NOT NULL,
        ceremony VARCHAR(24) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        proposal_id VARCHAR(80) NULL,
        proposal_digest CHAR(64) NULL,
        management_action VARCHAR(40) NULL,
        target_credential_hash CHAR(64) NULL,
        management_authorization_id VARCHAR(80) NULL,
        challenge_bytes VARBINARY(128) NOT NULL,
        challenge_hash CHAR(64) NOT NULL,
        relying_party_id VARCHAR(255) NOT NULL,
        expected_origin VARCHAR(500) NOT NULL,
        bootstrap_token_hash CHAR(64) NULL,
        policy_version VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_webauthn_challenge_id (challenge_id),
        UNIQUE KEY uq_warden_webauthn_challenge_hash (challenge_hash),
        KEY idx_warden_webauthn_challenge_actor (human_actor_id,ceremony,created_at),
        KEY idx_warden_webauthn_challenge_proposal (proposal_id,created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_challenge_consumptions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        challenge_id VARCHAR(80) NOT NULL,
        result_id VARCHAR(80) NOT NULL,
        consumed_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_webauthn_challenge_consumed (challenge_id),
        UNIQUE KEY uq_warden_webauthn_challenge_result (result_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_bootstrap_consumptions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        bootstrap_token_hash CHAR(64) NOT NULL,
        challenge_id VARCHAR(80) NOT NULL,
        credential_id_hash CHAR(64) NOT NULL,
        consumed_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_webauthn_bootstrap_token (bootstrap_token_hash),
        UNIQUE KEY uq_warden_webauthn_bootstrap_challenge (challenge_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_credential_uses (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        credential_id_hash CHAR(64) NOT NULL,
        challenge_id VARCHAR(80) NOT NULL,
        proposal_id VARCHAR(80) NULL,
        purpose VARCHAR(40) NOT NULL,
        sign_count BIGINT UNSIGNED NOT NULL,
        used_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_webauthn_use_challenge (challenge_id),
        KEY idx_warden_webauthn_use_credential (credential_id_hash,used_at),
        KEY idx_warden_webauthn_use_proposal (proposal_id,used_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_management_authorizations (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        authorization_id VARCHAR(80) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        action VARCHAR(40) NOT NULL,
        target_credential_hash CHAR(64) NULL,
        verifying_credential_hash CHAR(64) NOT NULL,
        challenge_id VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_webauthn_management_auth (authorization_id),
        UNIQUE KEY uq_warden_webauthn_management_challenge (challenge_id),
        KEY idx_warden_webauthn_management_actor (human_actor_id,created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_management_consumptions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        authorization_id VARCHAR(80) NOT NULL,
        result_id VARCHAR(80) NOT NULL,
        consumed_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_webauthn_management_consumed (authorization_id),
        UNIQUE KEY uq_warden_webauthn_management_result (result_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_credential_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        credential_id_hash CHAR(64) NOT NULL,
        state VARCHAR(20) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        authorization_id VARCHAR(80) NULL,
        reason_code VARCHAR(100) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_webauthn_credential_state
          (credential_id_hash,created_at,id),
        KEY idx_warden_webauthn_credential_state_actor
          (human_actor_id,created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_webauthn_recovery_incidents (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        incident_id VARCHAR(80) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        invoked_by VARCHAR(160) NOT NULL,
        ticket_digest CHAR(64) NOT NULL,
        new_bootstrap_token_hash CHAR(64) NOT NULL,
        revoked_credential_count INT UNSIGNED NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_webauthn_recovery_incident (incident_id),
        UNIQUE KEY uq_warden_webauthn_recovery_bootstrap
          (new_bootstrap_token_hash),
        KEY idx_warden_webauthn_recovery_actor (human_actor_id,created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_challenge_consumptions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        challenge_id VARCHAR(80) NOT NULL,
        approval_id VARCHAR(80) NOT NULL,
        consumed_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_challenge_consumed (challenge_id),
        UNIQUE KEY uq_warden_challenge_approval (approval_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_approvals (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        approval_id VARCHAR(80) NOT NULL,
        proposal_id VARCHAR(80) NOT NULL,
        proposal_digest CHAR(64) NOT NULL,
        decision VARCHAR(24) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        authentication_method VARCHAR(40) NOT NULL,
        credential_id VARCHAR(500) NOT NULL,
        verifier_receipt_id VARCHAR(80) NOT NULL,
        written_reason VARCHAR(1000) NOT NULL,
        approved_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_approval_id (approval_id),
        UNIQUE KEY uq_warden_verifier_receipt (verifier_receipt_id),
        KEY idx_warden_approvals_proposal (proposal_id, approved_at),
        KEY idx_warden_approvals_actor (human_actor_id, approved_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_execution_permits (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        permit_id VARCHAR(80) NOT NULL,
        proposal_id VARCHAR(80) NOT NULL,
        proposal_digest CHAR(64) NOT NULL,
        approval_id VARCHAR(80) NOT NULL,
        human_actor_id VARCHAR(160) NOT NULL,
        action VARCHAR(128) NOT NULL,
        target_type VARCHAR(80) NOT NULL,
        target_id VARCHAR(160) NOT NULL,
        parameters_json MEDIUMTEXT NOT NULL,
        preconditions_json MEDIUMTEXT NOT NULL,
        issued_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_permit_id (permit_id),
        UNIQUE KEY uq_warden_permit_approval (approval_id),
        KEY idx_warden_permits_expiration (expires_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_permit_consumptions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        permit_id VARCHAR(80) NOT NULL,
        execution_id VARCHAR(80) NOT NULL,
        executor_id VARCHAR(160) NOT NULL,
        consumed_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_permit_consumed (permit_id),
        UNIQUE KEY uq_warden_permit_execution (execution_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_user_entitlement_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        subject_id VARCHAR(160) NOT NULL,
        entitlement VARCHAR(80) NOT NULL,
        state VARCHAR(20) NOT NULL,
        approval_id VARCHAR(80) NOT NULL,
        permit_id VARCHAR(80) NOT NULL,
        execution_id VARCHAR(80) NOT NULL,
        actor_id VARCHAR(160) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_entitlement_execution (execution_id),
        KEY idx_warden_entitlement_latest (subject_id,entitlement,id),
        KEY idx_warden_entitlement_approval (approval_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_executions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        execution_id VARCHAR(80) NOT NULL,
        permit_id VARCHAR(80) NOT NULL,
        executor_id VARCHAR(160) NOT NULL,
        action VARCHAR(128) NOT NULL,
        target_type VARCHAR(80) NOT NULL,
        target_id VARCHAR(160) NOT NULL,
        before_digest CHAR(64) NOT NULL,
        after_digest CHAR(64) NULL,
        outcome VARCHAR(20) NOT NULL,
        error_code VARCHAR(100) NULL,
        started_at BIGINT NOT NULL,
        finished_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_execution_id (execution_id),
        UNIQUE KEY uq_warden_execution_permit (permit_id),
        KEY idx_warden_execution_target (target_type, target_id, started_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_receipts (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        receipt_id VARCHAR(80) NOT NULL,
        receipt_type VARCHAR(40) NOT NULL,
        subject_id VARCHAR(160) NOT NULL,
        receipt_json MEDIUMTEXT NOT NULL,
        previous_digest CHAR(64) NULL,
        receipt_digest CHAR(64) NOT NULL,
        signing_key_id VARCHAR(160) NULL,
        server_signature TEXT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_receipt_id (receipt_id),
        UNIQUE KEY uq_warden_receipt_digest (receipt_digest),
        KEY idx_warden_receipt_subject (subject_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_receipt_signing_keys (
        signing_key_id VARCHAR(160) NOT NULL,
        algorithm VARCHAR(40) NOT NULL,
        public_key VARBINARY(256) NOT NULL,
        created_at BIGINT NOT NULL,
        retired_at BIGINT NULL,
        PRIMARY KEY (signing_key_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_tool_decisions (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        decision_id VARCHAR(80) NOT NULL,
        run_id VARCHAR(80) NOT NULL,
        agent_id VARCHAR(64) NOT NULL,
        tool_id VARCHAR(128) NOT NULL,
        connector_id VARCHAR(128) NULL,
        decision VARCHAR(20) NOT NULL,
        policy_reason VARCHAR(500) NOT NULL,
        request_digest CHAR(64) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_tool_decision (decision_id),
        KEY idx_warden_tool_run (run_id, created_at),
        KEY idx_warden_tool_agent (agent_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_review_cases (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        case_id VARCHAR(80) NOT NULL,
        observer_id VARCHAR(80) NOT NULL,
        lane VARCHAR(40) NOT NULL,
        rule_id VARCHAR(128) NOT NULL,
        case_type VARCHAR(80) NOT NULL,
        severity TINYINT UNSIGNED NOT NULL,
        group_key_digest CHAR(64) NOT NULL,
        evidence_digest CHAR(64) NOT NULL,
        observed_count INT UNSIGNED NOT NULL,
        window_started_ms BIGINT NOT NULL,
        window_ended_ms BIGINT NOT NULL,
        requires_human_decision BOOLEAN NOT NULL DEFAULT TRUE,
        candidate_digest CHAR(64) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_review_case_id (case_id),
        UNIQUE KEY uq_warden_review_candidate (candidate_digest),
        KEY idx_warden_review_lane_time (lane, created_at),
        KEY idx_warden_review_rule_time (rule_id, created_at),
        KEY idx_warden_review_severity_time (severity, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_review_case_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        case_id VARCHAR(80) NOT NULL,
        event_id VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_review_case_event (case_id, event_id),
        KEY idx_warden_review_event (event_id, created_at),
        CONSTRAINT fk_warden_review_case_event_case
            FOREIGN KEY (case_id) REFERENCES warden_review_cases(case_id),
        CONSTRAINT fk_warden_review_case_event_event
            FOREIGN KEY (event_id) REFERENCES warden_events(event_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_review_case_state_events (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        case_id VARCHAR(80) NOT NULL,
        state VARCHAR(32) NOT NULL,
        reason_code VARCHAR(100) NOT NULL,
        actor_type VARCHAR(40) NOT NULL,
        actor_id VARCHAR(160) NOT NULL,
        human_actor_id VARCHAR(160) NULL,
        approval_id VARCHAR(80) NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        KEY idx_warden_review_state_latest (case_id, created_at, id),
        KEY idx_warden_review_state_human (human_actor_id, created_at),
        CONSTRAINT fk_warden_review_state_case
            FOREIGN KEY (case_id) REFERENCES warden_review_cases(case_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_review_case_open_keys (
        lane VARCHAR(40) NOT NULL,
        rule_id VARCHAR(128) NOT NULL,
        group_key_digest CHAR(64) NOT NULL,
        case_id VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (lane, rule_id, group_key_digest),
        UNIQUE KEY uq_warden_review_open_case (case_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_observability_lane_heads (
        lane VARCHAR(40) NOT NULL,
        sequence_number BIGINT UNSIGNED NOT NULL,
        chain_digest CHAR(64) NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (lane)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_event_ledger (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        event_id VARCHAR(80) NOT NULL,
        lane VARCHAR(40) NOT NULL,
        sequence_number BIGINT UNSIGNED NOT NULL,
        previous_digest CHAR(64) NULL,
        chain_digest CHAR(64) NOT NULL,
        retained_until_ms BIGINT NOT NULL,
        redaction_version VARCHAR(80) NOT NULL,
        policy_version VARCHAR(80) NOT NULL,
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_warden_event_ledger_event (event_id),
        UNIQUE KEY uq_warden_event_ledger_lane_sequence (lane, sequence_number),
        UNIQUE KEY uq_warden_event_ledger_chain (chain_digest),
        KEY idx_warden_event_ledger_retention (retained_until_ms),
        KEY idx_warden_event_ledger_lane_time (lane, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE OR REPLACE SQL SECURITY DEFINER VIEW warden_observer_traffic_events AS
    SELECT e.event_id,e.event_type,e.observed_at_ms,
           e.actor_id,e.subject_id,e.request_id
    FROM warden_event_ledger ledger
    JOIN warden_events e ON e.event_id=ledger.event_id
    WHERE ledger.lane='traffic'
    """,
    """
    CREATE OR REPLACE SQL SECURITY DEFINER VIEW warden_observer_security_events AS
    SELECT e.event_id,e.event_type,e.observed_at_ms,
           e.actor_id,e.subject_id,e.request_id
    FROM warden_event_ledger ledger
    JOIN warden_events e ON e.event_id=ledger.event_id
    WHERE ledger.lane='security'
    """,
    """
    CREATE OR REPLACE SQL SECURITY DEFINER VIEW warden_observer_reliability_events AS
    SELECT e.event_id,e.event_type,e.observed_at_ms,
           e.actor_id,e.subject_id,e.request_id
    FROM warden_event_ledger ledger
    JOIN warden_events e ON e.event_id=ledger.event_id
    WHERE ledger.lane='reliability'
    """,
    """
    CREATE TABLE IF NOT EXISTS warden_receipt_chain_heads (
        chain_name VARCHAR(80) NOT NULL,
        sequence_number BIGINT UNSIGNED NOT NULL,
        chain_digest CHAR(64) NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (chain_name)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


def ensure_schema(connection) -> None:
    for statement in DDL:
        connection.execute(text(statement))
    _ensure_column(
        connection, "warden_webauthn_challenges", "management_action",
        "VARCHAR(40) NULL AFTER proposal_digest",
    )
    _ensure_column(
        connection, "warden_webauthn_challenges", "target_credential_hash",
        "CHAR(64) NULL AFTER management_action",
    )
    _ensure_column(
        connection, "warden_webauthn_challenges", "management_authorization_id",
        "VARCHAR(80) NULL AFTER target_credential_hash",
    )
    _ensure_column(
        connection, "warden_webauthn_credential_uses", "purpose",
        "VARCHAR(40) NULL AFTER proposal_id",
    )
    connection.execute(text("""
        UPDATE warden_webauthn_credential_uses
        SET purpose='proposal-approval' WHERE purpose IS NULL
    """))
    proposal_nullable = _column_nullable(
        connection, "warden_webauthn_credential_uses", "proposal_id"
    )
    purpose_nullable = _column_nullable(
        connection, "warden_webauthn_credential_uses", "purpose"
    )
    changes = []
    if proposal_nullable is False:
        changes.append("MODIFY proposal_id VARCHAR(80) NULL")
    if purpose_nullable is True:
        changes.append("MODIFY purpose VARCHAR(40) NOT NULL")
    if changes:
        connection.execute(text(
            "ALTER TABLE warden_webauthn_credential_uses " + ", ".join(changes)
        ))


def _ensure_column(connection, table_name: str, column_name: str, definition: str) -> None:
    exists = connection.execute(text("""
        SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema=DATABASE() AND table_name=:table_name
          AND column_name=:column_name
    """), {"table_name": table_name, "column_name": column_name}).scalar()
    if int(exists or 0) == 0:
        connection.execute(text(
            f"ALTER TABLE `{table_name}` ADD COLUMN `{column_name}` {definition}"
        ))


def _column_nullable(connection, table_name: str, column_name: str):
    value = connection.execute(text("""
        SELECT is_nullable FROM information_schema.columns
        WHERE table_schema=DATABASE() AND table_name=:table_name
          AND column_name=:column_name
    """), {"table_name": table_name, "column_name": column_name}).scalar()
    if value is None:
        return None
    return str(value).upper() == "YES"
