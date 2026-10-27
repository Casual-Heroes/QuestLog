"""GDPR export and deletion hooks for Highlight Hunter metadata."""

from __future__ import annotations

import json
import time

from sqlalchemy import text


HIGHLIGHT_TABLES = {
    "creator_highlight_sessions",
    "creator_highlight_clips",
    "creator_highlight_deliveries",
    "creator_highlight_retention_audit",
}


def _available_tables(db):
    return set(db.execute(text("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema=DATABASE() AND table_name IN
          ('creator_highlight_sessions','creator_highlight_clips',
           'creator_highlight_deliveries','creator_highlight_retention_audit')
    """)).scalars())


def export_highlight_data(db, user_id):
    """Return all creator-owned Highlight Hunter records when installed."""
    if _available_tables(db) != HIGHLIGHT_TABLES:
        return {"sessions": [], "clips": [], "deliveries": [], "retention_audit": []}
    values = {"uid": int(user_id)}
    return {
        "sessions": [dict(row) for row in db.execute(text("""
            SELECT public_id,service_session_id,title,status,feed_limit,started_at_ms,
                   ended_at_ms,created_at,updated_at
            FROM creator_highlight_sessions WHERE user_id=:uid ORDER BY created_at
        """), values).mappings().all()],
        "clips": [dict(row) for row in db.execute(text("""
            SELECT public_id,service_clip_id,title,duration_seconds,captured_at_ms,
                   score,score_explanation,state,approval_actor,decided_at,
                   drive_file_id,drive_size,drive_checksum,playback_url,embed_url,
                   availability_checked_at,available_at,unavailable_reason,pinned,
                   feed_removed_at,storage_expired_at,created_at,updated_at
            FROM creator_highlight_clips WHERE user_id=:uid ORDER BY created_at
        """), values).mappings().all()],
        "deliveries": [dict(row) for row in db.execute(text("""
            SELECT channel,idempotency_key,state,attempts,last_error,delivered_at,
                   created_at,updated_at
            FROM creator_highlight_deliveries WHERE user_id=:uid ORDER BY created_at
        """), values).mappings().all()],
        "retention_audit": [dict(row) for row in db.execute(text("""
            SELECT service_clip_id,action,outcome,reason,evidence_json,created_at
            FROM creator_highlight_retention_audit WHERE user_id=:uid ORDER BY created_at
        """), values).mappings().all()],
    }


def delete_highlight_data(db, user_id):
    """Remove account data and leave only anonymous Drive-trash work items.

    QuestLog cannot directly touch creator-owned Drive credentials. Public feed
    access is revoked in the same transaction, while the minimum file identity
    needed for operational Drive cleanup is retained without the account ID.
    """
    if _available_tables(db) != HIGHLIGHT_TABLES:
        return 0
    values = {"uid": int(user_id)}
    clips = [dict(row) for row in db.execute(text("""
        SELECT service_clip_id,drive_file_id FROM creator_highlight_clips
        WHERE user_id=:uid AND drive_file_id IS NOT NULL
    """), values).mappings().all()]
    now = int(time.time())
    db.execute(text("""
        UPDATE creator_highlight_clips
        SET state='expired',feed_removed_at=COALESCE(feed_removed_at,:now),updated_at=:now
        WHERE user_id=:uid
    """), {**values, "now": now})
    db.execute(text("DELETE FROM creator_highlight_deliveries WHERE user_id=:uid"), values)
    db.execute(text("DELETE FROM creator_highlight_retention_audit WHERE user_id=:uid"), values)
    db.execute(text("DELETE FROM creator_highlight_clips WHERE user_id=:uid"), values)
    db.execute(text("DELETE FROM creator_highlight_sessions WHERE user_id=:uid"), values)
    for clip in clips:
        db.execute(text("""
            INSERT INTO creator_highlight_retention_audit
              (user_id,clip_id,service_clip_id,action,outcome,reason,evidence_json,created_at)
            VALUES (0,NULL,:clip,'trash','allowed',:reason,:evidence,:now)
        """), {
            "clip": clip["service_clip_id"],
            "reason": "Account deletion queued Drive trash",
            "evidence": json.dumps({
                "account_deletion_requested": True,
                "drive_file_id": clip["drive_file_id"],
            }, sort_keys=True),
            "now": now,
        })
    return len(clips)
