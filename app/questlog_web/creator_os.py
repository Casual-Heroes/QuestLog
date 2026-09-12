"""CreatorOS domain services.

CreatorOS stores the creator workflow while existing QuestLog records remain
authoritative for journeys, play sessions, and build revisions.  References are
always owner-scoped so a creator cannot attach somebody else's private journey.
"""

from __future__ import annotations

import json
import secrets
import time

from django.conf import settings
from sqlalchemy import text


SCHEMA_VERSION = "creator-os.foundation.v1"
MARKER_TYPES = {
    "clip", "highlight", "funny", "reaction", "boss_attempt", "boss_clear",
    "build_explanation", "guide_idea", "short_idea", "fix_in_edit", "note",
}
PROJECT_FORMATS = {
    "video", "short", "clip", "livestream", "guide", "social_post",
    "build_breakdown", "other",
}
PROJECT_STATUSES = {
    "idea", "planned", "recorded", "reviewing", "editing", "ready",
    "scheduled", "published", "archived",
}

DDL = (
    """
    CREATE TABLE IF NOT EXISTS creator_streams (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, title VARCHAR(200) NOT NULL,
      kind VARCHAR(20) NOT NULL DEFAULT 'stream', platform VARCHAR(24) NULL,
      game_key VARCHAR(64) NULL, run_id BIGINT NULL, play_session_id BIGINT NULL,
      planned_build_id BIGINT NULL, status VARCHAR(24) NOT NULL DEFAULT 'planned',
      scheduled_at BIGINT NULL, started_at BIGINT NULL, ended_at BIGINT NULL,
      vod_url VARCHAR(1000) NULL, notes TEXT NULL, created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_stream_public (public_id),
      INDEX idx_creator_stream_owner (user_id, status, scheduled_at),
      INDEX idx_creator_stream_run (user_id, run_id, play_session_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_markers (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, stream_id BIGINT NULL, run_id BIGINT NULL,
      play_session_id BIGINT NULL, marker_type VARCHAR(32) NOT NULL,
      note VARCHAR(1000) NULL, source VARCHAR(32) NOT NULL DEFAULT 'web',
      external_event_id VARCHAR(160) NULL, occurred_at_ms BIGINT NOT NULL,
      stream_offset_ms BIGINT NULL, received_at_ms BIGINT NOT NULL,
      inbox_status VARCHAR(24) NOT NULL DEFAULT 'new', created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_marker_public (public_id),
      UNIQUE KEY uq_creator_marker_source (user_id, source, external_event_id),
      INDEX idx_creator_marker_inbox (user_id, inbox_status, occurred_at_ms),
      INDEX idx_creator_marker_stream (user_id, stream_id, occurred_at_ms)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_inbox_items (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      marker_id BIGINT NOT NULL, state VARCHAR(24) NOT NULL DEFAULT 'new',
      suggested_format VARCHAR(32) NULL, reviewed_at BIGINT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_inbox_marker (marker_id),
      INDEX idx_creator_inbox_owner (user_id, state, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_projects (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, title VARCHAR(200) NOT NULL,
      format VARCHAR(32) NOT NULL, status VARCHAR(24) NOT NULL DEFAULT 'idea',
      purpose VARCHAR(500) NULL, audience VARCHAR(500) NULL, promise VARCHAR(500) NULL,
      notes TEXT NULL, due_at BIGINT NULL, published_at BIGINT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_project_public (public_id),
      INDEX idx_creator_project_owner (user_id, status, due_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_project_sources (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      project_id BIGINT NOT NULL, source_type VARCHAR(32) NOT NULL,
      source_id BIGINT NOT NULL, created_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_project_source (project_id, source_type, source_id),
      INDEX idx_creator_project_source_owner (user_id, source_type, source_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_publications (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      project_id BIGINT NOT NULL, platform VARCHAR(32) NOT NULL,
      public_url VARCHAR(1000) NOT NULL, platform_content_id VARCHAR(200) NULL,
      published_at BIGINT NOT NULL, metrics_json TEXT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_publication_url (user_id, public_url(191)),
      INDEX idx_creator_publication_project (user_id, project_id, published_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


def creator_os_environment_enabled():
    return bool(
        getattr(settings, "IS_NON_PRODUCTION", False)
        and getattr(settings, "CREATOR_OS_ENABLED", False)
    )


def creator_os_user_allowed(user):
    if not creator_os_environment_enabled() or not user:
        return False
    if bool(getattr(user, "is_admin", False)):
        return True
    allowed = set(getattr(settings, "CREATOR_OS_ALLOWLIST", ()) or ())
    return str(getattr(user, "id", "")).lower() in allowed or str(
        getattr(user, "username", "")
    ).lower() in allowed


def ensure_schema(db):
    for statement in DDL:
        db.execute(text(statement))


def schema_available(db):
    return bool(db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE() AND table_name='creator_projects'
    """)).scalar())


def _public_id():
    return secrets.token_urlsafe(12)[:16]


def _clean(value, limit):
    return " ".join(str(value or "").strip().split())[:limit]


def owned_journey(db, user_id, run_id):
    if not run_id:
        return None
    return db.execute(text("""
        SELECT id, session_token, build_name, game, game_mode, started_at, ended_at,
               COALESCE(death_count,0) AS death_count, last_attempted_boss
        FROM sl_collection_sessions WHERE id=:run_id AND user_id=:user_id LIMIT 1
    """), {"run_id": int(run_id), "user_id": user_id}).mappings().first()


def load_journeys(db, user_id, limit=50):
    rows = db.execute(text("""
        SELECT id, session_token, build_name, game, game_mode, started_at, ended_at,
               COALESCE(death_count,0) AS death_count, last_attempted_boss
        FROM sl_collection_sessions WHERE user_id=:user_id
        ORDER BY COALESCE(ended_at, 9999999999) DESC, started_at DESC LIMIT :limit
    """), {"user_id": user_id, "limit": limit}).mappings().all()
    return [dict(row) for row in rows]


def load_play_sessions(db, user_id, limit=100):
    table_exists = db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()
        AND table_name='sl_run_play_sessions'
    """)).scalar()
    if not table_exists:
        return []
    rows = db.execute(text("""
        SELECT ps.id, ps.public_id, ps.run_id, ps.status, ps.started_at, ps.ended_at,
               ps.source, s.build_name AS journey_name
        FROM sl_run_play_sessions ps JOIN sl_collection_sessions s
          ON s.id=ps.run_id AND s.user_id=ps.user_id
        WHERE ps.user_id=:uid ORDER BY ps.started_at DESC LIMIT :limit
    """), {"uid": user_id, "limit": limit}).mappings().all()
    return [dict(row) for row in rows]


def load_dashboard(db, user_id):
    journeys = load_journeys(db, user_id)
    play_sessions = load_play_sessions(db, user_id)
    streams = [dict(row) for row in db.execute(text("""
        SELECT cs.*, s.build_name AS journey_name, s.last_attempted_boss
        FROM creator_streams cs LEFT JOIN sl_collection_sessions s
          ON s.id=cs.run_id AND s.user_id=cs.user_id
        WHERE cs.user_id=:uid ORDER BY COALESCE(cs.scheduled_at,cs.created_at) DESC LIMIT 30
    """), {"uid": user_id}).mappings().all()]
    inbox = [dict(row) for row in db.execute(text("""
        SELECT i.id AS inbox_id, i.state, i.suggested_format, m.*,
               cs.title AS stream_title, s.build_name AS journey_name
        FROM creator_inbox_items i JOIN creator_markers m ON m.id=i.marker_id
        LEFT JOIN creator_streams cs ON cs.id=m.stream_id AND cs.user_id=i.user_id
        LEFT JOIN sl_collection_sessions s ON s.id=m.run_id AND s.user_id=i.user_id
        WHERE i.user_id=:uid AND i.state IN ('new','reviewed')
        ORDER BY m.occurred_at_ms DESC LIMIT 100
    """), {"uid": user_id}).mappings().all()]
    projects = [dict(row) for row in db.execute(text("""
        SELECT p.*, COUNT(ps.id) AS source_count FROM creator_projects p
        LEFT JOIN creator_project_sources ps ON ps.project_id=p.id
        WHERE p.user_id=:uid GROUP BY p.id ORDER BY p.updated_at DESC LIMIT 50
    """), {"uid": user_id}).mappings().all()]
    return {"schema_version": SCHEMA_VERSION, "journeys": journeys,
            "play_sessions": play_sessions,
            "streams": streams, "inbox": inbox, "projects": projects}


def create_stream(db, user_id, payload):
    title = _clean(payload.get("title"), 200)
    if not title:
        raise ValueError("Give this stream or recording a title.")
    run_id = payload.get("run_id") or None
    journey = owned_journey(db, user_id, run_id) if run_id else None
    if run_id and not journey:
        raise PermissionError("That journey is not available to this creator.")
    play_session_id = payload.get("play_session_id") or None
    if play_session_id:
        play_session = db.execute(text("""
            SELECT id,run_id FROM sl_run_play_sessions
            WHERE id=:id AND user_id=:uid LIMIT 1
        """), {"id": int(play_session_id), "uid": user_id}).mappings().first()
        if not play_session or (run_id and int(play_session["run_id"]) != int(run_id)):
            raise PermissionError("That gameplay session does not belong to the selected journey.")
        run_id = play_session["run_id"]
        journey = owned_journey(db, user_id, run_id)
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_streams
          (public_id,user_id,title,kind,platform,game_key,run_id,play_session_id,status,scheduled_at,
           vod_url,notes,created_at,updated_at)
        VALUES (:public_id,:uid,:title,:kind,:platform,:game,:run_id,:play_session_id,:status,
                :scheduled,:vod,:notes,:now,:now)
    """), {"public_id": public_id, "uid": user_id, "title": title,
        "kind": payload.get("kind") if payload.get("kind") in {"stream", "recording"} else "stream",
        "platform": _clean(payload.get("platform"), 24) or None,
        "game": (journey.get("game") if journey else _clean(payload.get("game_key"), 64)) or None,
        "run_id": int(run_id) if run_id else None,
        "play_session_id": int(play_session_id) if play_session_id else None,
        "status": "planned", "scheduled": payload.get("scheduled_at") or None,
        "vod": _clean(payload.get("vod_url"), 1000) or None,
        "notes": _clean(payload.get("notes"), 4000) or None, "now": now})
    return public_id


def create_marker(db, user_id, payload, *, source="web", external_event_id=None):
    marker_type = payload.get("marker_type") or "note"
    if marker_type not in MARKER_TYPES:
        raise ValueError("Choose a valid moment type.")
    stream_id = payload.get("stream_id") or None
    stream = None
    if stream_id:
        stream = db.execute(text("SELECT id,run_id,play_session_id,started_at FROM creator_streams WHERE id=:id AND user_id=:uid"), {"id": int(stream_id), "uid": user_id}).mappings().first()
        if not stream:
            raise PermissionError("That stream is not available to this creator.")
    now_ms = int(time.time() * 1000)
    occurred = int(payload.get("occurred_at_ms") or now_ms)
    if occurred < now_ms - 366 * 86400000 or occurred > now_ms + 86400000:
        raise ValueError("The moment timestamp is outside the allowed range.")
    offset = payload.get("stream_offset_ms")
    if offset is None and stream and stream.get("started_at"):
        offset = max(0, occurred - int(stream["started_at"]) * 1000)
    public_id = _public_id()
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_markers
          (public_id,user_id,stream_id,run_id,play_session_id,marker_type,note,source,
           external_event_id,occurred_at_ms,stream_offset_ms,received_at_ms,
           inbox_status,created_at,updated_at)
        VALUES (:public_id,:uid,:stream,:run,:play,:type,:note,:source,:external,
                :occurred,:offset,:received,'new',:now,:now)
    """), {"public_id": public_id, "uid": user_id,
        "stream": int(stream_id) if stream_id else None,
        "run": stream.get("run_id") if stream else None,
        "play": stream.get("play_session_id") if stream else None,
        "type": marker_type, "note": _clean(payload.get("note"), 1000) or None,
        "source": _clean(source, 32) or "web",
        "external": _clean(external_event_id, 160) or None,
        "occurred": occurred, "offset": int(offset) if offset is not None else None,
        "received": now_ms, "now": now})
    marker_id = db.execute(text("SELECT id FROM creator_markers WHERE public_id=:pid"), {"pid": public_id}).scalar()
    db.execute(text("INSERT INTO creator_inbox_items (user_id,marker_id,state,created_at,updated_at) VALUES (:uid,:mid,'new',:now,:now)"), {"uid": user_id, "mid": marker_id, "now": now})
    return public_id


def create_project(db, user_id, payload, marker_id=None):
    title = _clean(payload.get("title"), 200)
    if not title:
        raise ValueError("Give the project a working title.")
    project_format = payload.get("format") or "video"
    status = payload.get("status") or "idea"
    if project_format not in PROJECT_FORMATS or status not in PROJECT_STATUSES:
        raise ValueError("Choose a valid project format and status.")
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_projects
          (public_id,user_id,title,format,status,purpose,audience,promise,notes,due_at,created_at,updated_at)
        VALUES (:pid,:uid,:title,:format,:status,:purpose,:audience,:promise,:notes,:due,:now,:now)
    """), {"pid": public_id, "uid": user_id, "title": title,
        "format": project_format, "status": status,
        "purpose": _clean(payload.get("purpose"), 500) or None,
        "audience": _clean(payload.get("audience"), 500) or None,
        "promise": _clean(payload.get("promise"), 500) or None,
        "notes": _clean(payload.get("notes"), 8000) or None,
        "due": payload.get("due_at") or None, "now": now})
    project_id = db.execute(text("SELECT id FROM creator_projects WHERE public_id=:pid"), {"pid": public_id}).scalar()
    if marker_id:
        marker = db.execute(text("SELECT id FROM creator_markers WHERE id=:mid AND user_id=:uid"), {"mid": int(marker_id), "uid": user_id}).scalar()
        if not marker:
            raise PermissionError("That moment is not available to this creator.")
        db.execute(text("INSERT INTO creator_project_sources (user_id,project_id,source_type,source_id,created_at) VALUES (:uid,:pid,'marker',:mid,:now)"), {"uid": user_id, "pid": project_id, "mid": marker, "now": now})
        db.execute(text("UPDATE creator_inbox_items SET state='converted',reviewed_at=:now,updated_at=:now WHERE marker_id=:mid AND user_id=:uid"), {"now": now, "mid": marker, "uid": user_id})
        db.execute(text("UPDATE creator_markers SET inbox_status='converted',updated_at=:now WHERE id=:mid AND user_id=:uid"), {"now": now, "mid": marker, "uid": user_id})
    return public_id


def parse_payload(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Send a valid JSON request.")
    return request.POST.dict()
