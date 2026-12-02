"""Fail-closed Highlight Hunter lifecycle and public-feed queries."""

from __future__ import annotations

import json
import math
import re
import secrets
import time
from urllib.parse import quote, urlsplit

from sqlalchemy import text
from app.public_errors import PublicInputError


CLIP_STATES = {
    "captured", "approved", "rejected", "uploading", "processing",
    "available", "unavailable", "expired",
}
PUBLIC_STATES = {"available", "expired"}
TRANSITIONS = {
    "captured": {"approved", "rejected"},
    "approved": {"uploading"},
    "uploading": {"processing", "unavailable"},
    "processing": {"available", "unavailable"},
    "available": {"unavailable", "expired"},
    "unavailable": {"processing", "available", "expired"},
    "rejected": set(),
    "expired": set(),
}
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:-]{1,96}$")
_CHECKSUM = re.compile(r"^(?:[a-fA-F0-9]{32}|[a-fA-F0-9]{64})$")


def _public_id():
    return secrets.token_urlsafe(18)[:24]


def _clean(value, limit):
    return " ".join(str(value or "").strip().split())[:limit]


def _identifier(value, label):
    result = str(value or "").strip()
    if not _IDENTIFIER.fullmatch(result):
        raise PublicInputError(f"{label} is invalid.")
    return result


def _bounded_int(value, label, minimum, maximum):
    if isinstance(value, bool):
        raise PublicInputError(f"{label} is invalid.")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise PublicInputError(f"{label} is invalid.") from exc
    if result < minimum or result > maximum:
        raise PublicInputError(f"{label} is outside the supported range.")
    return result


def _drive_urls(file_id):
    file_id = str(file_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", file_id):
        raise PublicInputError("Drive file ID is invalid.")
    encoded = quote(file_id, safe="")
    return (
        f"https://drive.google.com/file/d/{encoded}/view",
        f"https://drive.google.com/file/d/{encoded}/preview",
    )


def safe_playback_url(value):
    raw = str(value or "").strip()
    if not raw or "\\" in raw or any(char.isspace() for char in raw):
        return None
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return None
    if host != "drive.google.com" or parsed.netloc != "drive.google.com":
        return None
    if parsed.query or parsed.fragment:
        return None
    if not re.fullmatch(r"/file/d/[A-Za-z0-9_-]{10,200}/(?:view|preview)", parsed.path):
        return None
    return raw[:1000]


def start_session(db, user_id, payload):
    service_id = _identifier(payload.get("session_id"), "Session ID")
    title = _clean(payload.get("title"), 200) or "Livestream highlights"
    feed_limit = _bounded_int(payload.get("feed_limit") or 5, "Feed limit", 1, 5)
    started = _bounded_int(
        payload.get("started_at_ms") or int(time.time() * 1000),
        "Start time", 1, int(time.time() * 1000) + 300_000,
    )
    existing = db.execute(text("""
        SELECT * FROM creator_highlight_sessions
        WHERE user_id=:uid AND service_session_id=:service LIMIT 1
    """), {"uid": user_id, "service": service_id}).mappings().first()
    if existing:
        return dict(existing)
    active = db.execute(text("""
        SELECT id FROM creator_highlight_sessions
        WHERE user_id=:uid AND status='active' FOR UPDATE
    """), {"uid": user_id}).scalar()
    if active:
        raise PublicInputError("Complete the active highlight session before starting another.")
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_highlight_sessions
          (public_id,user_id,service_session_id,title,status,feed_limit,started_at_ms,
           created_at,updated_at)
        VALUES (:public,:uid,:service,:title,'active',:feed_limit,:started,:now,:now)
    """), {"public": public_id, "uid": user_id, "service": service_id,
             "title": title, "feed_limit": feed_limit, "started": started, "now": now})
    return {"public_id": public_id, "service_session_id": service_id,
            "title": title, "status": "active", "started_at_ms": started}


def complete_session(db, user_id, service_session_id, ended_at_ms=None):
    service_id = _identifier(service_session_id, "Session ID")
    ended = _bounded_int(
        ended_at_ms or int(time.time() * 1000), "End time", 1,
        int(time.time() * 1000) + 300_000,
    )
    row = db.execute(text("""
        SELECT id,status,started_at_ms FROM creator_highlight_sessions
        WHERE user_id=:uid AND service_session_id=:service FOR UPDATE
    """), {"uid": user_id, "service": service_id}).mappings().first()
    if not row:
        raise PublicInputError("Highlight session was not found.")
    if row["status"] == "completed":
        return
    if ended < int(row["started_at_ms"]):
        raise PublicInputError("Session end cannot be before its start.")
    db.execute(text("""
        UPDATE creator_highlight_sessions SET status='completed',active_slot=NULL,ended_at_ms=:ended,
          updated_at=:now WHERE id=:id AND user_id=:uid
    """), {"ended": ended, "now": int(time.time()), "id": row["id"],
             "uid": user_id})


def _session_row(db, user_id, service_session_id):
    row = db.execute(text("""
        SELECT * FROM creator_highlight_sessions
        WHERE user_id=:uid AND service_session_id=:service LIMIT 1
    """), {"uid": user_id,
             "service": _identifier(service_session_id, "Session ID")}).mappings().first()
    if not row:
        raise PublicInputError("Highlight session was not found.")
    return row


def record_clip(db, user_id, payload):
    service_clip_id = _identifier(payload.get("clip_id"), "Clip ID")
    session = _session_row(db, user_id, payload.get("session_id"))
    captured = _bounded_int(payload.get("captured_at_ms"), "Capture time", 1,
                            int(time.time() * 1000) + 300_000)
    duration = _bounded_int(payload.get("duration_seconds"), "Duration", 1, 600)
    state = str(payload.get("state") or "captured").strip().lower()
    if state not in {"captured", "approved", "rejected"}:
        raise PublicInputError("A new clip must be captured, approved, or rejected.")
    actor = _clean(payload.get("approval_actor"), 120) or None
    decided = None
    if state in {"approved", "rejected"}:
        if not actor:
            raise PublicInputError("Approval and rejection require an actor.")
        decided = _bounded_int(payload.get("decided_at") or int(time.time()),
                               "Decision time", 1, int(time.time()) + 300)
    score = payload.get("score")
    if score not in (None, ""):
        score = float(score)
        if not math.isfinite(score) or score < 0 or score > 100:
            raise PublicInputError("Score must be between 0 and 100.")
    existing = db.execute(text("""
        SELECT * FROM creator_highlight_clips
        WHERE user_id=:uid AND service_clip_id=:clip FOR UPDATE
    """), {"uid": user_id, "clip": service_clip_id}).mappings().first()
    if existing:
        if int(existing["session_id"]) != int(session["id"]):
            raise PublicInputError("A clip cannot move between stream sessions.")
        return transition_clip(db, user_id, service_clip_id, payload)
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_highlight_clips
          (public_id,user_id,session_id,service_clip_id,title,duration_seconds,
           captured_at_ms,score,score_explanation,state,approval_actor,
           decided_at,created_at,updated_at)
        VALUES (:public,:uid,:session,:clip,:title,:duration,:captured,:score,
                :explanation,:state,:actor,:decided,:now,:now)
    """), {
        "public": public_id, "uid": user_id, "session": session["id"],
        "clip": service_clip_id,
        "title": _clean(payload.get("title"), 200) or "Untitled highlight",
        "duration": duration, "captured": captured, "score": score,
        "explanation": _clean(payload.get("score_explanation"), 1000) or None,
        "state": state, "actor": actor, "decided": decided, "now": now,
    })
    return {"public_id": public_id, "state": state}


def transition_clip(db, user_id, service_clip_id, payload):
    clip_id = _identifier(service_clip_id, "Clip ID")
    row = db.execute(text("""
        SELECT * FROM creator_highlight_clips
        WHERE user_id=:uid AND service_clip_id=:clip FOR UPDATE
    """), {"uid": user_id, "clip": clip_id}).mappings().first()
    if not row:
        raise PublicInputError("Highlight clip was not found.")
    current = row["state"]
    target = str(payload.get("state") or current).strip().lower()
    if target not in CLIP_STATES:
        raise PublicInputError("Clip state is invalid.")
    if target != current and target not in TRANSITIONS.get(current, set()):
        raise PublicInputError(f"Clip state cannot move from {current} to {target}.")
    actor = row.get("approval_actor")
    decided_at = row.get("decided_at")
    if target in {"approved", "rejected"} and current == "captured":
        actor = _clean(payload.get("approval_actor"), 120)
        if not actor:
            raise PublicInputError("Approval and rejection require an actor.")
        decided_at = _bounded_int(payload.get("decided_at") or int(time.time()),
                                  "Decision time", 1, int(time.time()) + 300)
    if current == "rejected" and target != "rejected":
        raise PublicInputError("Rejected clips cannot be revived.")
    drive_file_id = row.get("drive_file_id")
    playback_url = row.get("playback_url")
    embed_url = row.get("embed_url")
    drive_size = row.get("drive_size")
    checksum = row.get("drive_checksum")
    checked = row.get("availability_checked_at")
    available_at = row.get("available_at")
    unavailable_reason = row.get("unavailable_reason")
    if target in {"uploading", "processing", "available", "unavailable"}:
        if not actor or current == "captured":
            raise PublicInputError("A clip must be explicitly approved before upload.")
    if target in {"processing", "available", "unavailable"}:
        drive_file_id = str(payload.get("drive_file_id") or drive_file_id or "").strip()
        playback_url, embed_url = _drive_urls(drive_file_id)
        drive_size = _bounded_int(payload.get("drive_size") or drive_size, "Drive size", 1,
                                  100 * 1024 * 1024 * 1024)
        checksum = str(payload.get("drive_checksum") or checksum or "").strip()
        if not _CHECKSUM.fullmatch(checksum):
            raise PublicInputError("Drive checksum must be MD5 or SHA-256 hex.")
    if target in {"available", "unavailable"}:
        checked = _bounded_int(payload.get("availability_checked_at") or int(time.time()),
                               "Availability check time", 1, int(time.time()) + 300)
    if target == "available":
        if payload.get("playback_confirmed") is not True:
            raise PublicInputError("Available requires an explicit playback confirmation.")
        available_at = available_at or int(time.time())
        unavailable_reason = None
    elif target == "unavailable":
        unavailable_reason = _clean(payload.get("unavailable_reason"), 500)
        if not unavailable_reason:
            raise PublicInputError("Unavailable clips require a reason.")
    title = _clean(payload.get("title"), 200) or row["title"]
    now = int(time.time())
    db.execute(text("""
        UPDATE creator_highlight_clips SET title=:title,state=:state,
          approval_actor=:actor,decided_at=:decided,drive_file_id=:drive,
          drive_size=:size,drive_checksum=:checksum,playback_url=:playback,
          embed_url=:embed,availability_checked_at=:checked,
          available_at=:available,unavailable_reason=:reason,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"title": title, "state": target, "actor": actor,
             "decided": decided_at, "drive": drive_file_id, "size": drive_size,
             "checksum": checksum, "playback": playback_url, "embed": embed_url,
             "checked": checked, "available": available_at,
             "reason": unavailable_reason, "now": now, "id": row["id"],
             "uid": user_id})
    if target == "available" and current != "available":
        for channel in ("spark", "streamerbot"):
            key = f"clip:{row['public_id']}:{channel}"
            db.execute(text("""
                INSERT IGNORE INTO creator_highlight_deliveries
                  (user_id,clip_id,channel,idempotency_key,state,attempts,
                   created_at,updated_at)
                VALUES (:uid,:clip,:channel,:key,'pending',0,:now,:now)
            """), {"uid": user_id, "clip": row["id"], "channel": channel,
                     "key": key, "now": now})
    return {"public_id": row["public_id"], "state": target}


def set_pin(db, user_id, public_id, pinned):
    public_id = _identifier(public_id, "Clip ID")
    if pinned:
        leased = db.execute(text("""
            SELECT cleanup_expires_at FROM creator_highlight_clips
            WHERE user_id=:uid AND public_id=:public FOR UPDATE
        """), {"uid": user_id, "public": public_id}).scalar()
        if leased and int(leased) >= int(time.time()):
            raise PublicInputError("This clip is completing storage cleanup. Try pinning it again shortly.")
    result = db.execute(text("""
        UPDATE creator_highlight_clips SET pinned=:pinned,updated_at=:now
        WHERE user_id=:uid AND public_id=:public
    """), {"pinned": 1 if pinned else 0, "now": int(time.time()),
             "uid": user_id, "public": public_id})
    if result.rowcount != 1:
        raise PublicInputError("Highlight clip was not found.")


def remove_from_feed(db, public_id, *, user_id=None):
    """Take a clip off QuestLog immediately without claiming Drive deletion."""
    public_id = _identifier(public_id, "Clip ID")
    values = {"public": public_id, "now": int(time.time())}
    owner_clause = ""
    joined_owner_clause = ""
    if user_id is not None:
        values["uid"] = int(user_id)
        owner_clause = " AND user_id=:uid"
        joined_owner_clause = " AND c.user_id=:uid"
    result = db.execute(text(f"""
        UPDATE creator_highlight_clips
        SET feed_removed_at=COALESCE(feed_removed_at,:now),updated_at=:now
        WHERE public_id=:public{owner_clause}
    """), values)
    if result.rowcount != 1:
        raise PublicInputError("Highlight clip was not found.")
    db.execute(text(f"""
        UPDATE creator_highlight_deliveries d
        JOIN creator_highlight_clips c ON c.id=d.clip_id AND c.user_id=d.user_id
        SET d.state='cancelled',d.updated_at=:now
        WHERE c.public_id=:public{joined_owner_clause} AND d.state IN ('pending','retry')
    """), values)


def _public_clip(row):
    value = dict(row)
    value["playback_url"] = safe_playback_url(value.get("playback_url"))
    value["embed_url"] = safe_playback_url(value.get("embed_url"))
    value["is_playable"] = (
        value.get("state") == "available" and value["playback_url"]
        and value["embed_url"] and not value.get("storage_expired_at")
    )
    value.pop("drive_file_id", None)
    value.pop("drive_checksum", None)
    value.pop("service_clip_id", None)
    return value


def public_active_feed(db, user_id, limit=5):
    limit = _bounded_int(limit, "Feed limit", 1, 5)
    rows = db.execute(text("""
        SELECT c.public_id,c.title,c.duration_seconds,c.captured_at_ms,c.state,
               c.playback_url,c.embed_url,c.available_at,c.storage_expired_at,
               s.public_id AS session_public_id,s.title AS session_title,
               s.started_at_ms AS session_started_at_ms
        FROM creator_highlight_sessions s
        JOIN creator_highlight_clips c ON c.session_id=s.id AND c.user_id=s.user_id
        WHERE s.user_id=:uid AND s.status='active' AND c.state='available'
          AND c.feed_removed_at IS NULL AND c.storage_expired_at IS NULL
        ORDER BY c.captured_at_ms DESC,c.public_id DESC LIMIT :limit
    """), {"uid": user_id, "limit": limit}).mappings().all()
    return [_public_clip(row) for row in rows]


def public_feed_status(db, user_id, limit=5):
    limit = _bounded_int(limit, "Feed limit", 1, 5)
    session = db.execute(text("""
        SELECT public_id,title,started_at_ms,feed_limit FROM creator_highlight_sessions
        WHERE user_id=:uid AND status='active' ORDER BY started_at_ms DESC LIMIT 1
    """), {"uid": user_id}).mappings().first()
    clips = public_active_feed(db, user_id, min(int(limit), int(session["feed_limit"]))) if session else []
    counts = {"processing": 0, "unavailable": 0}
    if session:
        rows = db.execute(text("""
            SELECT c.state,COUNT(*) AS total FROM creator_highlight_clips c
            JOIN creator_highlight_sessions s ON s.id=c.session_id AND s.user_id=c.user_id
            WHERE c.user_id=:uid AND s.public_id=:session
              AND c.state IN ('uploading','processing','unavailable')
              AND c.feed_removed_at IS NULL
            GROUP BY c.state
        """), {"uid": user_id, "session": session["public_id"]}).mappings().all()
        for row in rows:
            key = "processing" if row["state"] in {"uploading", "processing"} else "unavailable"
            counts[key] += int(row["total"])
    return {"session": dict(session) if session else None, "clips": clips, **counts}


def public_clip(db, public_id):
    row = db.execute(text("""
        SELECT c.public_id,c.title,c.duration_seconds,c.captured_at_ms,c.state,
               c.playback_url,c.embed_url,c.available_at,c.storage_expired_at,
               s.public_id AS session_public_id,s.title AS session_title,
               s.status AS session_status,s.started_at_ms AS session_started_at_ms,
               u.username AS creator_username
        FROM creator_highlight_clips c JOIN creator_highlight_sessions s
          ON s.id=c.session_id AND s.user_id=c.user_id
        JOIN web_users u ON u.id=c.user_id
        WHERE c.public_id=:public AND c.state IN ('available','expired')
          AND c.feed_removed_at IS NULL LIMIT 1
    """), {"public": _identifier(public_id, "Clip ID")}).mappings().first()
    return _public_clip(row) if row else None


def creator_queue(db, user_id, limit=100):
    rows = db.execute(text("""
        SELECT c.public_id,c.service_clip_id,c.title,c.duration_seconds,
               c.captured_at_ms,c.score,c.score_explanation,c.state,
               c.approval_actor,c.decided_at,c.pinned,c.unavailable_reason,
               c.feed_removed_at,
               s.public_id AS session_public_id,s.title AS session_title
        FROM creator_highlight_clips c JOIN creator_highlight_sessions s
          ON s.id=c.session_id AND s.user_id=c.user_id
        WHERE c.user_id=:uid ORDER BY c.captured_at_ms DESC,c.id DESC LIMIT :limit
    """), {"uid": user_id, "limit": min(250, max(1, int(limit)))}).mappings().all()
    return [dict(row) for row in rows]


def service_clip_page(db, user_id, after_id=0):
    rows = db.execute(text("""
        SELECT id,service_clip_id,state,pinned,feed_removed_at,storage_expired_at
        FROM creator_highlight_clips WHERE user_id=:uid AND id>:after
        ORDER BY id LIMIT 251
    """), {"uid": user_id, "after": after_id}).mappings().all()
    page = [dict(row) for row in rows[:250]]
    return page, page[-1]["id"] if len(rows) > 250 else None


def missing_drive_file_count(db, user_id):
    return int(db.execute(text("""
        SELECT COUNT(*) FROM creator_highlight_clips c
        WHERE c.user_id=:uid AND EXISTS (
            SELECT 1 FROM creator_highlight_retention_audit a
            WHERE a.user_id=c.user_id AND a.clip_id=c.id
              AND a.action='missing' AND a.outcome='completed'
        )
    """), {"uid": user_id}).scalar() or 0)


def pending_deliveries(db, user_id, limit=20):
    rows = db.execute(text("""
        SELECT d.id,d.channel,d.idempotency_key,d.attempts,c.public_id,c.title
        FROM creator_highlight_deliveries d JOIN creator_highlight_clips c
          ON c.id=d.clip_id AND c.user_id=d.user_id
        WHERE d.user_id=:uid AND d.state IN ('pending','retry')
          AND c.state='available' AND c.feed_removed_at IS NULL
        ORDER BY d.created_at,d.id LIMIT :limit
    """), {"uid": user_id, "limit": min(100, max(1, int(limit)))}).mappings().all()
    return [dict(row) for row in rows]


def record_delivery(db, user_id, delivery_id, *, delivered, error=None):
    state = "delivered" if delivered else "retry"
    result = db.execute(text("""
        UPDATE creator_highlight_deliveries
        SET state=:state,attempts=attempts+1,last_error=:error,
            delivered_at=CASE WHEN :delivered=1 THEN :now ELSE delivered_at END,
            updated_at=:now WHERE id=:id AND user_id=:uid AND state!='delivered'
    """), {"state": state, "error": _clean(error, 500) or None,
             "delivered": 1 if delivered else 0, "now": int(time.time()),
             "id": int(delivery_id), "uid": user_id})
    if result.rowcount not in {0, 1}:
        raise PublicInputError("Delivery update failed.")


def authorize_cleanup(db, user_id, payload):
    service_clip_id = _identifier(payload.get("clip_id"), "Clip ID")
    action = _clean(payload.get("action"), 24)
    if action not in {"trash", "permanent_delete"}:
        raise PublicInputError("Cleanup authorization action is invalid.")
    if payload.get("ownership_verified") is not True or payload.get("folder_verified") is not True:
        raise PublicInputError("Cleanup requires verified ownership and application folder evidence.")
    now = int(time.time())
    clip = db.execute(text("""
        SELECT c.id,c.pinned,c.state,c.storage_expired_at,c.cleanup_token,
               c.cleanup_action,c.cleanup_expires_at,c.feed_removed_at,s.status AS session_status
        FROM creator_highlight_clips c JOIN creator_highlight_sessions s
          ON s.id=c.session_id AND s.user_id=c.user_id
        WHERE c.user_id=:uid AND c.service_clip_id=:clip FOR UPDATE
    """), {"uid": user_id, "clip": service_clip_id}).mappings().first()
    if not clip or clip["pinned"]:
        raise PublicInputError("Clip is not eligible for storage cleanup.")
    if action == "trash":
        if not clip.get("feed_removed_at") and (clip["state"] != "available" or clip["session_status"] == "active"):
            raise PublicInputError("Active-feed and non-available clips cannot be removed.")
    elif clip["state"] != "expired" or not clip["storage_expired_at"]:
        raise PublicInputError("Only expired clips can be permanently deleted.")
    if (clip.get("cleanup_token") and clip.get("cleanup_action") == action
            and int(clip.get("cleanup_expires_at") or 0) >= now):
        return {"cleanup_token": clip["cleanup_token"], "expires_at": clip["cleanup_expires_at"]}
    token = secrets.token_urlsafe(32)
    expires = now + 300
    db.execute(text("""
        UPDATE creator_highlight_clips SET cleanup_token=:token,
          cleanup_action=:action,cleanup_expires_at=:expires,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"token": token, "action": action, "expires": expires, "now": now,
             "id": clip["id"], "uid": user_id})
    return {"cleanup_token": token, "expires_at": expires}


def record_retention_audit(db, user_id, payload):
    service_clip_id = _identifier(payload.get("clip_id"), "Clip ID")
    clip = db.execute(text("""
        SELECT id,pinned,state,storage_expired_at,cleanup_token,cleanup_action,
               cleanup_expires_at,feed_removed_at,drive_file_id FROM creator_highlight_clips
        WHERE user_id=:uid AND service_clip_id=:clip FOR UPDATE
    """), {"uid": user_id, "clip": service_clip_id}).mappings().first()
    outcome = str(payload.get("outcome") or "denied").lower()
    action = _clean(payload.get("action"), 32)
    if action not in {"dry_run", "trash", "restore", "permanent_delete", "missing"}:
        raise PublicInputError("Retention action is invalid.")
    if outcome not in {"allowed", "denied", "completed", "failed"}:
        raise PublicInputError("Retention outcome is invalid.")
    if action in {"trash", "permanent_delete"}:
        if not clip or clip["pinned"] or (clip["state"] not in {"available", "expired"}
                                       and not clip.get("feed_removed_at")):
            raise PublicInputError("Clip is not eligible for storage cleanup.")
        if payload.get("ownership_verified") is not True or payload.get("folder_verified") is not True:
            raise PublicInputError("Cleanup requires verified ownership and application folder evidence.")
        if outcome in {"completed", "failed"}:
            token = str(payload.get("cleanup_token") or "")
            if (not secrets.compare_digest(token, str(clip.get("cleanup_token") or ""))
                    or clip.get("cleanup_action") != action
                    or int(clip.get("cleanup_expires_at") or 0) < int(time.time())):
                raise PublicInputError("Cleanup authorization is missing or expired.")
    evidence = payload.get("evidence") or {}
    if not isinstance(evidence, dict):
        raise PublicInputError("Retention evidence must be an object.")
    if action == "missing":
        # Server commit may succeed while the local acknowledgment is lost.
        # Recognize retries after capabilities have already been erased.
        if (clip and clip.get("feed_removed_at") and clip.get("storage_expired_at")
                and not clip.get("drive_file_id") and outcome == "completed"
                and evidence.get("drive_file_missing") is True):
            previous = db.execute(text("""
                SELECT id FROM creator_highlight_retention_audit
                WHERE user_id=:uid AND clip_id=:clip AND action='missing'
                  AND outcome='completed' LIMIT 1
            """), {"uid": user_id, "clip": clip["id"]}).scalar()
            if previous:
                return
        if (not clip or not clip.get("feed_removed_at") or clip["pinned"]
                or outcome != "completed" or evidence.get("drive_file_missing") is not True
                or not clip.get("drive_file_id")
                or payload.get("drive_file_id") != clip["drive_file_id"]):
            raise PublicInputError("Missing-file reconciliation requires a matching removed clip and Drive file.")
    allowed_evidence = {
        "server_record_found", "pinned", "state", "ownership_verified",
        "association_verified", "folder_verified", "trashed",
        "grace_period_days", "account_deletion_requested", "drive_file_missing",
    }
    evidence = {
        str(key): value
        for key, value in evidence.items()
        if key in allowed_evidence and isinstance(value, (str, int, float, bool, type(None)))
    }
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_highlight_retention_audit
          (user_id,clip_id,service_clip_id,action,outcome,reason,evidence_json,created_at)
        VALUES (:uid,:dbclip,:clip,:action,:outcome,:reason,:evidence,:now)
    """), {"uid": user_id, "dbclip": clip["id"] if clip else None,
             "clip": service_clip_id, "action": action, "outcome": outcome,
             "reason": _clean(payload.get("reason"), 500) or None,
             "evidence": json.dumps(evidence, sort_keys=True)[:2000], "now": now})
    if action in {"trash", "missing"} and outcome == "completed":
        db.execute(text("""
            UPDATE creator_highlight_clips SET state='expired',storage_expired_at=:now,
              cleanup_token=NULL,cleanup_action=NULL,cleanup_expires_at=NULL,
              updated_at=:now WHERE id=:id AND user_id=:uid
        """), {"now": now, "id": clip["id"], "uid": user_id})
        if action == "missing":
            db.execute(text("""
                UPDATE creator_highlight_clips
                SET drive_file_id=NULL,playback_url=NULL,embed_url=NULL,
                    drive_size=NULL,drive_checksum=NULL,unavailable_reason=:reason
                WHERE id=:id AND user_id=:uid
            """), {"id": clip["id"], "uid": user_id,
                     "reason": "Drive file could not be verified. Check your Google Drive and delete it manually; it may still be shared."})
    elif action in {"trash", "permanent_delete"} and outcome in {"completed", "failed"}:
        db.execute(text("""
            UPDATE creator_highlight_clips SET cleanup_token=NULL,
              cleanup_action=NULL,cleanup_expires_at=NULL,updated_at=:now
            WHERE id=:id AND user_id=:uid
        """), {"now": now, "id": clip["id"], "uid": user_id})
