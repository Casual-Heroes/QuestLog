"""Additive Highlight Hunter schema.

Local candidates and unapproved video files remain in the creator-owned local
service. QuestLog stores lifecycle metadata and only exposes playable clips
after the service has recorded explicit approval and verified availability.
"""

from sqlalchemy import text


SCHEMA_VERSION = "highlight-hunter.v1"

DDL = (
    """
    CREATE TABLE IF NOT EXISTS creator_highlight_sessions (
      id BIGINT NOT NULL AUTO_INCREMENT,
      public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL,
      service_session_id VARCHAR(96) NOT NULL,
      title VARCHAR(200) NOT NULL,
      status VARCHAR(24) NOT NULL DEFAULT 'active',
      active_slot TINYINT NULL DEFAULT 1,
      feed_limit TINYINT NOT NULL DEFAULT 5,
      started_at_ms BIGINT NOT NULL,
      ended_at_ms BIGINT NULL,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_highlight_session_public (public_id),
      UNIQUE KEY uq_highlight_session_service (user_id,service_session_id),
      UNIQUE KEY uq_highlight_session_active (user_id,active_slot),
      INDEX idx_highlight_session_active (user_id,status,started_at_ms)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_highlight_clips (
      id BIGINT NOT NULL AUTO_INCREMENT,
      public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL,
      session_id BIGINT NOT NULL,
      service_clip_id VARCHAR(96) NOT NULL,
      title VARCHAR(200) NOT NULL,
      duration_seconds INT NOT NULL,
      captured_at_ms BIGINT NOT NULL,
      score DECIMAL(6,3) NULL,
      score_explanation VARCHAR(1000) NULL,
      state VARCHAR(24) NOT NULL DEFAULT 'captured',
      approval_actor VARCHAR(120) NULL,
      decided_at BIGINT NULL,
      drive_file_id VARCHAR(200) NULL,
      drive_size BIGINT NULL,
      drive_checksum VARCHAR(128) NULL,
      playback_url VARCHAR(1000) NULL,
      embed_url VARCHAR(1000) NULL,
      availability_checked_at BIGINT NULL,
      available_at BIGINT NULL,
      unavailable_reason VARCHAR(500) NULL,
      pinned TINYINT(1) NOT NULL DEFAULT 0,
      cleanup_token VARCHAR(64) NULL,
      cleanup_action VARCHAR(24) NULL,
      cleanup_expires_at BIGINT NULL,
      feed_removed_at BIGINT NULL,
      storage_expired_at BIGINT NULL,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_highlight_clip_public (public_id),
      UNIQUE KEY uq_highlight_clip_service (user_id,service_clip_id),
      UNIQUE KEY uq_highlight_clip_drive (drive_file_id),
      INDEX idx_highlight_clip_feed (user_id,session_id,state,captured_at_ms),
      INDEX idx_highlight_clip_retention (user_id,pinned,storage_expired_at,created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_highlight_deliveries (
      id BIGINT NOT NULL AUTO_INCREMENT,
      user_id INT NOT NULL,
      clip_id BIGINT NOT NULL,
      channel VARCHAR(32) NOT NULL,
      idempotency_key VARCHAR(160) NOT NULL,
      state VARCHAR(24) NOT NULL DEFAULT 'pending',
      attempts INT NOT NULL DEFAULT 0,
      last_error VARCHAR(500) NULL,
      delivered_at BIGINT NULL,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_highlight_delivery (user_id,channel,idempotency_key),
      INDEX idx_highlight_delivery_pending (user_id,state,updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_highlight_retention_audit (
      id BIGINT NOT NULL AUTO_INCREMENT,
      user_id INT NOT NULL,
      clip_id BIGINT NULL,
      service_clip_id VARCHAR(96) NULL,
      action VARCHAR(32) NOT NULL,
      outcome VARCHAR(24) NOT NULL,
      reason VARCHAR(500) NULL,
      evidence_json TEXT NULL,
      created_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      INDEX idx_highlight_retention_audit (user_id,created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


def ensure_schema(connection):
    for statement in DDL:
        connection.execute(text(statement))
    columns = {
        row[0] for row in connection.execute(text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema=DATABASE() AND table_name='creator_highlight_clips'
        """)).all()
    }
    additions = {
        "cleanup_token": "VARCHAR(64) NULL",
        "cleanup_action": "VARCHAR(24) NULL",
        "cleanup_expires_at": "BIGINT NULL",
    }
    for name, definition in additions.items():
        if name not in columns:
            connection.execute(text(
                f"ALTER TABLE creator_highlight_clips ADD COLUMN {name} {definition}"
            ))
    session_columns = {
        row[0] for row in connection.execute(text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema=DATABASE() AND table_name='creator_highlight_sessions'
        """)).all()
    }
    if "active_slot" not in session_columns:
        connection.execute(text(
            "ALTER TABLE creator_highlight_sessions ADD COLUMN active_slot TINYINT NULL DEFAULT NULL"
        ))
        connection.execute(text(
            "UPDATE creator_highlight_sessions SET active_slot=1 WHERE status='active'"
        ))
    if "feed_limit" not in session_columns:
        connection.execute(text(
            "ALTER TABLE creator_highlight_sessions ADD COLUMN feed_limit TINYINT NOT NULL DEFAULT 5"
        ))
    indexes = {
        row[0] for row in connection.execute(text("""
            SELECT index_name FROM information_schema.statistics
            WHERE table_schema=DATABASE() AND table_name='creator_highlight_sessions'
        """)).all()
    }
    if "uq_highlight_session_active" not in indexes:
        connection.execute(text(
            "ALTER TABLE creator_highlight_sessions ADD UNIQUE KEY "
            "uq_highlight_session_active (user_id,active_slot)"
        ))


def schema_available(connection):
    return int(connection.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE() AND table_name IN
          ('creator_highlight_sessions','creator_highlight_clips',
           'creator_highlight_deliveries','creator_highlight_retention_audit')
    """)).scalar() or 0) == 4
