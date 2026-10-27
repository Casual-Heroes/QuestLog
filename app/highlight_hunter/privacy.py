"""GDPR export and deletion hooks for Highlight Hunter metadata."""

from __future__ import annotations

import time

from sqlalchemy import text

from .core import _drive_urls, safe_playback_url


HIGHLIGHT_TABLES = {
    "creator_highlight_sessions",
    "creator_highlight_clips",
    "creator_highlight_deliveries",
    "creator_highlight_retention_audit",
}


class HighlightDriveCleanupRequired(ValueError):
    """Ask the creator to clean Drive or explicitly continue without cleanup."""

    def __init__(self, files):
        self.files = list(files)
        self.count = len(self.files)
        super().__init__(
            "QuestLog cannot delete these files from your Google Drive. Run "
            "Highlight Hunter cleanup, delete them in Drive, or confirm that "
            "you want to delete your QuestLog account while leaving them there."
        )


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


def _pending_drive_files(db, user_id):
    rows = db.execute(text("""
        SELECT c.title,c.state,c.drive_file_id,c.playback_url,
               s.status AS session_status,s.updated_at AS session_updated_at
        FROM creator_highlight_clips c
        LEFT JOIN creator_highlight_sessions s
          ON s.id=c.session_id AND s.user_id=c.user_id
        WHERE c.user_id=:uid AND c.drive_file_id IS NOT NULL
          AND c.storage_expired_at IS NULL
        ORDER BY c.created_at
    """), {"uid": int(user_id)}).mappings().all()
    files = []
    for raw in rows:
        row = dict(raw)
        url = safe_playback_url(row.get("playback_url"))
        if not url:
            try:
                url = _drive_urls(row.get("drive_file_id"))[0]
            except ValueError:
                url = None
        files.append({
            "name": str(row.get("title") or "Highlight clip")[:200],
            "url": url,
            "state": str(row.get("state") or "")[:24],
            "session_status": str(row.get("session_status") or "")[:24],
            "session_updated_at": int(row.get("session_updated_at") or 0),
        })
    return files


def delete_highlight_data(db, user_id, *, acknowledge_drive_files=False):
    """Remove QuestLog data without letting creator-owned Drive files block erasure."""
    if _available_tables(db) != HIGHLIGHT_TABLES:
        return 0
    values = {"uid": int(user_id)}
    pending = _pending_drive_files(db, user_id)
    stale_before = int(time.time()) - 86_400
    actionable = [
        item for item in pending
        if item["state"] not in {"processing", "unavailable"}
        and not (
            item["session_status"] == "active"
            and item["session_updated_at"] < stale_before
        )
    ]
    if actionable and not acknowledge_drive_files:
        raise HighlightDriveCleanupRequired([
            {"name": item["name"], "url": item["url"]}
            for item in pending
        ])
    # QuestLog cannot remove a creator-owned Drive object without the creator's
    # local credentials. Remove every stored capability before deleting rows.
    db.execute(text("""
        UPDATE creator_highlight_clips
        SET drive_file_id=NULL,playback_url=NULL,embed_url=NULL,
            drive_size=NULL,drive_checksum=NULL
        WHERE user_id=:uid
    """), values)
    db.execute(text("DELETE FROM creator_highlight_deliveries WHERE user_id=:uid"), values)
    db.execute(text("DELETE FROM creator_highlight_retention_audit WHERE user_id=:uid"), values)
    db.execute(text("DELETE FROM creator_highlight_clips WHERE user_id=:uid"), values)
    db.execute(text("DELETE FROM creator_highlight_sessions WHERE user_id=:uid"), values)
    return 0
