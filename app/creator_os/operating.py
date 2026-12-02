"""CreatorOS operating rhythm, media library, and deterministic guidance."""

from __future__ import annotations

import json
import re
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

from sqlalchemy import text

from app.public_errors import PublicInputError, PublicPermissionError
from .clip_reel import clip_reel_schema_available

from app.questlog_web.focus_cycles import cycle_schema_available


OPERATING_DDL = (
    """
    CREATE TABLE IF NOT EXISTS creator_workspaces (
      user_id INT NOT NULL, mission VARCHAR(500) NULL, audience VARCHAR(500) NULL,
      content_pillars TEXT NULL, primary_platform VARCHAR(32) NULL,
      weekly_capacity_hours INT NOT NULL DEFAULT 6,
      weekly_stream_goal INT NOT NULL DEFAULT 1,
      weekly_long_goal INT NOT NULL DEFAULT 1,
      weekly_short_goal INT NOT NULL DEFAULT 2,
      weekly_community_goal INT NOT NULL DEFAULT 2,
      review_weekday TINYINT NOT NULL DEFAULT 0, timezone_name VARCHAR(64) NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_routines (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, cadence VARCHAR(24) NOT NULL, title VARCHAR(200) NOT NULL,
      description VARCHAR(1000) NULL, minutes_estimate INT NOT NULL DEFAULT 5,
      sort_order INT NOT NULL DEFAULT 0, is_active TINYINT(1) NOT NULL DEFAULT 1,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_routine_public (public_id),
      INDEX idx_creator_routine_owner (user_id,is_active,cadence,sort_order)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_routine_checks (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL, routine_id BIGINT NOT NULL,
      period_key VARCHAR(40) NOT NULL, completed_at BIGINT NOT NULL, note VARCHAR(500) NULL,
      created_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_routine_period (user_id,routine_id,period_key),
      INDEX idx_creator_routine_check_owner (user_id,period_key,completed_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_capture_items (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, item_type VARCHAR(32) NOT NULL, title VARCHAR(200) NOT NULL,
      body TEXT NULL, state VARCHAR(24) NOT NULL DEFAULT 'new',
      source_type VARCHAR(32) NULL, source_id BIGINT NULL, project_id BIGINT NULL,
      run_id BIGINT NULL, captured_at BIGINT NOT NULL, reviewed_at BIGINT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_capture_public (public_id),
      INDEX idx_creator_capture_owner (user_id,state,captured_at),
      INDEX idx_creator_capture_source (user_id,source_type,source_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_media_assets (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, provider VARCHAR(32) NOT NULL, asset_type VARCHAR(24) NOT NULL,
      external_id VARCHAR(200) NULL, title VARCHAR(300) NOT NULL, public_url VARCHAR(1000) NULL,
      thumbnail_url VARCHAR(1000) NULL, creator_name VARCHAR(200) NULL,
      duration_seconds INT NULL, view_count BIGINT NULL, occurred_at BIGINT NULL,
      vod_offset_seconds INT NULL, stream_id BIGINT NULL, play_session_id BIGINT NULL,
      run_id BIGINT NULL, match_method VARCHAR(32) NULL, match_confidence DECIMAL(5,4) NULL,
      metadata_json TEXT NULL, state VARCHAR(24) NOT NULL DEFAULT 'new',
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_media_public (public_id),
      UNIQUE KEY uq_creator_media_external (user_id,provider,external_id),
      INDEX idx_creator_media_owner (user_id,state,occurred_at),
      INDEX idx_creator_media_session (user_id,play_session_id,occurred_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_project_tasks (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL, project_id BIGINT NOT NULL,
      title VARCHAR(300) NOT NULL, stage VARCHAR(32) NOT NULL DEFAULT 'next',
      due_at BIGINT NULL, completed_at BIGINT NULL, sort_order INT NOT NULL DEFAULT 0,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      INDEX idx_creator_task_owner (user_id,completed_at,due_at),
      INDEX idx_creator_task_project (project_id,sort_order)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_project_audience_routes (
      user_id INT NOT NULL, project_id BIGINT NOT NULL,
      ladder_stage VARCHAR(24) NOT NULL,
      viewer_next_step VARCHAR(500) NULL, destination_url VARCHAR(1000) NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (user_id,project_id),
      INDEX idx_creator_audience_stage (user_id,ladder_stage,updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_weekly_reviews (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL, week_key VARCHAR(10) NOT NULL,
      wins TEXT NULL, friction TEXT NULL, learned TEXT NULL, next_focus VARCHAR(1000) NULL,
      energy_score TINYINT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_creator_weekly_review (user_id,week_key)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS creator_experiments (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, title VARCHAR(200) NOT NULL, hypothesis VARCHAR(1000) NOT NULL,
      measure VARCHAR(500) NULL, starts_at BIGINT NULL, ends_at BIGINT NULL,
      status VARCHAR(24) NOT NULL DEFAULT 'planned', result TEXT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY (id),
      UNIQUE KEY uq_creator_experiment_public (public_id),
      INDEX idx_creator_experiment_owner (user_id,status,starts_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


DEFAULT_ROUTINES = (
    ("prep", "Define the stream promise", "Know what viewers should experience before going live.", 5),
    ("prep", "Prepare one conversation thread", "Choose a story, question, or community topic for quiet moments.", 5),
    ("post_stream", "Preserve the source", "Confirm the VOD or recording exists and clips have synchronized.", 5),
    ("post_stream", "Review captured intent", "Process markers and clips while the context is still fresh.", 10),
    ("daily", "Move one project forward", "Finish the smallest concrete next action on active work.", 20),
    ("daily", "Create one community touchpoint", "Respond, ask, thank, or share where your audience already is.", 10),
    ("weekly", "Plan within capacity", "Choose commitments that fit the hours you actually have.", 15),
    ("weekly", "Repurpose one strong source", "Turn a proven stream moment into another useful format.", 30),
    ("monthly", "Review platform dependence", "Check whether your work is building reach and ownership beyond one platform.", 20),
)


AUDIENCE_LADDER = (
    {
        "key": "discover",
        "name": "Discover",
        "format": "Short-form",
        "job": "Give a new viewer one complete mini story and a reason to want more.",
        "next": "Move to a related long-form piece.",
    },
    {
        "key": "deepen",
        "name": "Spend more time",
        "format": "Long-form",
        "job": "Deliver the same promise with enough time to build recognition and trust.",
        "next": "Move to the live experience or another deeper piece.",
    },
    {
        "key": "join",
        "name": "Join live",
        "format": "Livestream and community",
        "job": "Confirm the experience the edited content promised and invite participation.",
        "next": "Return for the next live experience while the stream feeds the next content cycle.",
    },
)
AUDIENCE_LADDER_KEYS = {stage["key"] for stage in AUDIENCE_LADDER}


def _clean(value, limit):
    return " ".join(str(value or "").strip().split())[:limit]


def _url(value):
    cleaned = _clean(value, 1000)
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PublicInputError("Use a valid web link beginning with http or https.")
    return cleaned


def _public_id():
    return secrets.token_urlsafe(12)[:16]


def _period_key(cadence, now=None):
    value = datetime.fromtimestamp(now or time.time()).astimezone()
    if cadence == "weekly":
        year, week, _ = value.isocalendar()
        return f"{year}-W{week:02d}"
    if cadence == "monthly":
        return value.strftime("%Y-%m")
    return value.strftime("%Y-%m-%d")


def load_operating_system(db, user_id):
    workspace = db.execute(text(
        "SELECT * FROM creator_workspaces WHERE user_id=:uid"
    ), {"uid": user_id}).mappings().first()
    workspace = dict(workspace) if workspace else None
    routines = [dict(row) for row in db.execute(text("""
        SELECT r.*, EXISTS(
          SELECT 1 FROM creator_routine_checks c
          WHERE c.user_id=r.user_id AND c.routine_id=r.id
            AND c.period_key=CASE
              WHEN r.cadence='weekly' THEN :week_key
              WHEN r.cadence='monthly' THEN :month_key ELSE :day_key END
        ) AS completed
        FROM creator_routines r WHERE r.user_id=:uid AND r.is_active=1
        ORDER BY FIELD(r.cadence,'daily','prep','post_stream','weekly','monthly'),r.sort_order,r.id
    """), {"uid": user_id, "day_key": _period_key("daily"),
             "week_key": _period_key("weekly"), "month_key": _period_key("monthly")}).mappings().all()]
    for routine in routines:
        routine["period_key"] = _period_key(routine["cadence"])
        routine["cadence_label"] = routine["cadence"].replace("_", " ").title()
    captures = [dict(row) for row in db.execute(text("""
        SELECT c.*,cs.title AS source_plan_title,cs.scheduled_at AS source_plan_at
        FROM creator_capture_items c
        LEFT JOIN creator_streams cs
          ON c.source_type='stream' AND cs.id=c.source_id AND cs.user_id=c.user_id
        WHERE c.user_id=:uid AND c.state IN ('new','saved')
          AND NOT (item_type='clip' AND source_type='media')
        ORDER BY c.captured_at DESC LIMIT 100
    """), {"uid": user_id}).mappings().all()]
    capture_labels = {"idea": "Content idea", "community": "Community follow-up",
                      "story": "Story to tell", "question": "Audience question",
                      "reference": "Reference", "follow_up": "Promise or follow-up",
                      "clip": "Clip candidate"}
    for capture in captures:
        capture["type_label"] = capture_labels.get(capture["item_type"], "Captured item")
        capture["item_type"] = capture["type_label"]
        capture["source_plan_label"] = (
            datetime.fromtimestamp(int(capture["source_plan_at"])).astimezone().strftime("%b %-d")
            if capture.get("source_plan_at") else None
        )
    media = [dict(row) for row in db.execute(text("""
        SELECT m.*,s.build_name AS journey_name,ps.public_id AS session_public_id,
               EXISTS(
                 SELECT 1 FROM creator_project_sources cps
                 WHERE cps.user_id=m.user_id AND cps.source_type='media'
                   AND cps.source_id=m.id
               ) AS used_in_project
        FROM creator_media_assets m
        LEFT JOIN sl_collection_sessions s ON s.id=m.run_id AND s.user_id=m.user_id
        LEFT JOIN sl_run_play_sessions ps ON ps.id=m.play_session_id AND ps.user_id=m.user_id
        WHERE m.user_id=:uid AND m.state!='deleted'
        ORDER BY COALESCE(m.occurred_at,m.created_at) DESC LIMIT 100
    """), {"uid": user_id}).mappings().all()]
    for asset in media:
        asset["provider_label"] = asset["provider"].replace("_", " ").title()
        asset["type_label"] = asset["asset_type"].replace("_", " ").title()
        if asset.get("used_in_project"):
            asset["workflow_state"] = "In a project"
        elif asset.get("state") == "published":
            asset["workflow_state"] = "Published work"
        elif asset.get("asset_type") in {"clip", "short", "short_candidate"}:
            asset["workflow_state"] = "Needs decision"
        else:
            asset["workflow_state"] = "Reference"
        asset["occurred_label"] = datetime.fromtimestamp(
            int(asset.get("occurred_at") or asset["created_at"])
        ).astimezone().strftime("%b %-d · %-I:%M %p")
        asset["offset_label"] = (
            f"{int(asset['vod_offset_seconds']) // 60}:{int(asset['vod_offset_seconds']) % 60:02d}"
            if asset.get("vod_offset_seconds") is not None else None
        )
        external_id = str(asset.get("external_id") or "")
        asset["embed_kind"] = None
        asset["embed_id"] = None
        if re.fullmatch(r"[A-Za-z0-9_-]{6,100}", external_id):
            if asset.get("provider") == "youtube":
                asset["embed_kind"] = "youtube"
            elif asset.get("provider") == "twitch" and asset.get("asset_type") == "clip":
                asset["embed_kind"] = "twitch_clip"
            asset["embed_id"] = external_id
    tasks = [dict(row) for row in db.execute(text("""
        SELECT t.*,p.title AS project_title,p.status AS project_status
        FROM creator_project_tasks t JOIN creator_projects p
          ON p.id=t.project_id AND p.user_id=t.user_id
        WHERE t.user_id=:uid AND t.completed_at IS NULL
        ORDER BY COALESCE(t.due_at,9999999999),t.sort_order,t.id
    """), {"uid": user_id}).mappings().all()]
    reviews = [dict(row) for row in db.execute(text("""
        SELECT * FROM creator_weekly_reviews WHERE user_id=:uid ORDER BY week_key DESC LIMIT 12
    """), {"uid": user_id}).mappings().all()]
    experiments = [dict(row) for row in db.execute(text("""
        SELECT * FROM creator_experiments WHERE user_id=:uid AND status!='archived'
        ORDER BY COALESCE(starts_at,created_at) DESC
    """), {"uid": user_id}).mappings().all()]
    return {"workspace": workspace, "routines": routines, "captures": captures,
            "media": media, "tasks": tasks, "weekly_reviews": reviews,
            "experiments": experiments, "week_key": _period_key("weekly")}


def save_workspace(db, user_id, payload):
    now = int(time.time())
    current = db.execute(text(
        "SELECT * FROM creator_workspaces WHERE user_id=:uid"
    ), {"uid": user_id}).mappings().first() or {}

    def goal_value(name, default, maximum):
        raw = payload.get(name)
        if raw in (None, "") and current:
            raw = current.get(name)
        return max(0, min(maximum, int(raw if raw not in (None, "") else default)))

    values = {
        "uid": user_id, "mission": _clean(payload.get("mission"), 500) or None,
        "audience": _clean(payload.get("audience"), 500) or None,
        "pillars": _clean(payload.get("content_pillars"), 2000) or None,
        "platform": _clean(payload.get("primary_platform"), 32) or None,
        "capacity": max(1, min(80, int(payload.get("weekly_capacity_hours") or 6))),
        "streams": goal_value("weekly_stream_goal", 1, 14),
        "long_goal": goal_value("weekly_long_goal", 1, 14),
        "short_goal": goal_value("weekly_short_goal", 2, 50),
        "community": goal_value("weekly_community_goal", 2, 50),
        "now": now,
    }
    db.execute(text("""
        INSERT INTO creator_workspaces
          (user_id,mission,audience,content_pillars,primary_platform,
           weekly_capacity_hours,weekly_stream_goal,weekly_long_goal,
           weekly_short_goal,weekly_community_goal,created_at,updated_at)
        VALUES (:uid,:mission,:audience,:pillars,:platform,:capacity,:streams,
                :long_goal,:short_goal,:community,:now,:now)
        ON DUPLICATE KEY UPDATE mission=:mission,audience=:audience,
          content_pillars=:pillars,primary_platform=:platform,
          weekly_capacity_hours=:capacity,weekly_stream_goal=:streams,
          weekly_long_goal=:long_goal,weekly_short_goal=:short_goal,
          weekly_community_goal=:community,updated_at=:now
    """), values)
    if not db.execute(text(
        "SELECT COUNT(*) FROM creator_routines WHERE user_id=:uid"
    ), {"uid": user_id}).scalar():
        for order, (cadence, title, description, minutes) in enumerate(DEFAULT_ROUTINES):
            db.execute(text("""
                INSERT INTO creator_routines
                  (public_id,user_id,cadence,title,description,minutes_estimate,
                   sort_order,created_at,updated_at)
                VALUES (:public,:uid,:cadence,:title,:description,:minutes,:sort,:now,:now)
            """), {"public": _public_id(), "uid": user_id, "cadence": cadence,
                     "title": title, "description": description, "minutes": minutes,
                     "sort": order, "now": now})
    return str(user_id)


def delete_workspace(db, user_id):
    """Delete CreatorOS-authored data while preserving QuestLog gameplay records."""
    uid = {"uid": user_id}
    statements = (
        "DELETE FROM creator_project_audience_routes WHERE user_id=:uid",
        "DELETE FROM creator_project_tasks WHERE user_id=:uid",
        "DELETE FROM creator_publications WHERE user_id=:uid",
        "DELETE FROM creator_project_sources WHERE user_id=:uid",
        "DELETE FROM creator_projects WHERE user_id=:uid",
        "DELETE FROM creator_capture_items WHERE user_id=:uid",
        "DELETE FROM creator_media_assets WHERE user_id=:uid",
        "DELETE FROM creator_routine_checks WHERE user_id=:uid",
        "DELETE FROM creator_routines WHERE user_id=:uid",
        "DELETE FROM creator_weekly_reviews WHERE user_id=:uid",
        "DELETE FROM creator_experiments WHERE user_id=:uid",
        "DELETE FROM creator_session_reviews WHERE user_id=:uid",
        "DELETE FROM creator_inbox_items WHERE user_id=:uid",
        "DELETE FROM creator_markers WHERE user_id=:uid",
        "DELETE FROM creator_stream_segment_notes WHERE user_id=:uid",
        "DELETE FROM creator_streams WHERE user_id=:uid",
        "DELETE FROM creator_workspaces WHERE user_id=:uid",
    )
    from .recording_context_store import table_available
    if table_available(db):
        statements = ('DELETE FROM creator_recording_moment_contexts WHERE user_id=:uid',) + statements
    if clip_reel_schema_available(db):
        statements = (
            "DELETE FROM creator_clip_reel_items WHERE user_id=:uid",
            "DELETE FROM creator_clip_reel_settings WHERE user_id=:uid",
        ) + statements
    if cycle_schema_available(db, "creator"):
        statements = (
            "DELETE FROM creator_focus_reviews WHERE user_id=:uid",
            "DELETE FROM creator_focus_checkins WHERE user_id=:uid",
            "DELETE FROM creator_focus_cycles WHERE user_id=:uid",
        ) + statements
    for statement in statements:
        db.execute(text(statement), uid)
    return str(user_id)


def toggle_routine(db, user_id, routine_id, payload):
    routine = db.execute(text("""
        SELECT id,cadence FROM creator_routines WHERE id=:id AND user_id=:uid AND is_active=1
    """), {"id": int(routine_id), "uid": user_id}).mappings().first()
    if not routine:
        raise PublicPermissionError("That routine is not available to this creator.")
    period = payload.get("period_key") or _period_key(routine["cadence"])
    now = int(time.time())
    existing = db.execute(text("""
        SELECT id FROM creator_routine_checks
        WHERE user_id=:uid AND routine_id=:rid AND period_key=:period
    """), {"uid": user_id, "rid": routine["id"], "period": period}).scalar()
    if existing:
        db.execute(text("DELETE FROM creator_routine_checks WHERE id=:id AND user_id=:uid"), {"id": existing, "uid": user_id})
    else:
        db.execute(text("""
            INSERT INTO creator_routine_checks
              (user_id,routine_id,period_key,completed_at,note,created_at)
            VALUES (:uid,:rid,:period,:now,:note,:now)
        """), {"uid": user_id, "rid": routine["id"], "period": period,
                 "now": now, "note": _clean(payload.get("note"), 500) or None})
    return str(routine_id)


def create_capture(db, user_id, payload):
    title = _clean(payload.get("title"), 200)
    if not title:
        raise PublicInputError("Capture the thought before saving it.")
    item_type = payload.get("item_type") or "idea"
    if item_type not in {"idea", "community", "story", "question", "reference", "follow_up"}:
        raise PublicInputError("Choose a valid capture type.")
    source_stream_id = (
        payload.get("source_plan_id") or payload.get("source_stream_id") or None
    )
    source_stream = None
    if source_stream_id:
        source_stream = db.execute(text("""
            SELECT id,run_id FROM creator_streams WHERE id=:id AND user_id=:uid
        """), {"id": int(source_stream_id), "uid": user_id}).mappings().first()
        if not source_stream:
            raise PublicPermissionError("That calendar plan is not available to this creator.")
        existing = db.execute(text("""
            SELECT public_id FROM creator_capture_items
            WHERE user_id=:uid AND source_type='stream' AND source_id=:source
              AND title=:title AND state!='discarded' LIMIT 1
        """), {"uid": user_id, "source": source_stream["id"],
                 "title": title}).scalar()
        if existing:
            return existing
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_capture_items
          (public_id,user_id,item_type,title,body,state,source_type,source_id,
           run_id,captured_at,created_at,updated_at)
        VALUES (:public,:uid,:type,:title,:body,'new',:source_type,:source_id,
                :run_id,:now,:now,:now)
    """), {"public": public_id, "uid": user_id, "type": item_type,
             "title": title, "body": _clean(payload.get("body"), 8000) or None,
             "source_type": "stream" if source_stream else None,
             "source_id": source_stream["id"] if source_stream else None,
             "run_id": source_stream.get("run_id") if source_stream else None,
             "now": now})
    return public_id


def update_capture(db, user_id, capture_id, payload):
    state = payload.get("state") or "saved"
    if state not in {"new", "saved", "converted", "discarded"}:
        raise PublicInputError("Choose a valid inbox action.")
    now = int(time.time())
    result = db.execute(text("""
        UPDATE creator_capture_items SET state=:state,reviewed_at=:reviewed,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"state": state, "reviewed": now if state != "new" else None,
             "now": now, "id": int(capture_id), "uid": user_id})
    if not result.rowcount:
        raise PublicPermissionError("That inbox item is not available to this creator.")
    return str(capture_id)


def convert_capture(db, user_id, capture_id, payload):
    from .core import create_project
    capture = db.execute(text("""
        SELECT id,title,body,source_type,source_id FROM creator_capture_items
        WHERE id=:id AND user_id=:uid AND state IN ('new','saved')
    """), {"id": int(capture_id), "uid": user_id}).mappings().first()
    if not capture:
        raise PublicPermissionError("That inbox item is not available to this creator.")
    project_payload = dict(payload)
    project_payload["title"] = _clean(payload.get("title") or capture["title"], 200)
    project_payload["notes"] = payload.get("notes") or capture.get("body")
    public_id = create_project(db, user_id, project_payload)
    project_id = db.execute(text(
        "SELECT id FROM creator_projects WHERE public_id=:public AND user_id=:uid"
    ), {"public": public_id, "uid": user_id}).scalar()
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_project_sources
          (user_id,project_id,source_type,source_id,created_at)
        VALUES (:uid,:project,'capture',:source,:now)
    """), {"uid": user_id, "project": project_id, "source": capture["id"], "now": now})
    if capture.get("source_type") == "media" and capture.get("source_id"):
        db.execute(text("""
            INSERT IGNORE INTO creator_project_sources
              (user_id,project_id,source_type,source_id,created_at)
            VALUES (:uid,:project,'media',:source,:now)
        """), {"uid": user_id, "project": project_id,
                 "source": capture["source_id"], "now": now})
    if capture.get("source_type") == "stream" and capture.get("source_id"):
        db.execute(text("""
            INSERT IGNORE INTO creator_project_sources
              (user_id,project_id,source_type,source_id,created_at)
            VALUES (:uid,:project,'stream',:source,:now)
        """), {"uid": user_id, "project": project_id,
                 "source": capture["source_id"], "now": now})
    db.execute(text("""
        UPDATE creator_capture_items SET state='converted',project_id=:project,
          reviewed_at=:now,updated_at=:now WHERE id=:id AND user_id=:uid
    """), {"project": project_id, "now": now, "id": capture["id"], "uid": user_id})
    return public_id


def create_task(db, user_id, project_id, payload):
    title = _clean(payload.get("title"), 300)
    if not title:
        raise PublicInputError("Describe the next concrete action.")
    project = db.execute(text("SELECT id FROM creator_projects WHERE id=:id AND user_id=:uid"), {"id": int(project_id), "uid": user_id}).scalar()
    if not project:
        raise PublicPermissionError("That project is not available to this creator.")
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_project_tasks (user_id,project_id,title,stage,created_at,updated_at)
        VALUES (:uid,:project,:title,'next',:now,:now)
    """), {"uid": user_id, "project": project, "title": title, "now": now})
    return str(project)


def complete_task(db, user_id, task_id):
    now = int(time.time())
    result = db.execute(text("""
        UPDATE creator_project_tasks SET completed_at=:now,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"now": now, "id": int(task_id), "uid": user_id})
    if not result.rowcount:
        raise PublicPermissionError("That project action is not available to this creator.")
    return str(task_id)


def save_project_audience_route(db, user_id, project_id, payload):
    project = db.execute(text(
        "SELECT id FROM creator_projects WHERE id=:id AND user_id=:uid"
    ), {"id": int(project_id), "uid": user_id}).scalar()
    if not project:
        raise PublicPermissionError("That project is not available to this creator.")
    stage = _clean(payload.get("ladder_stage"), 24)
    if stage not in AUDIENCE_LADDER_KEYS:
        raise PublicInputError("Choose a valid audience path stage.")
    now = int(time.time())
    db.execute(text("""
        INSERT INTO creator_project_audience_routes
          (user_id,project_id,ladder_stage,viewer_next_step,destination_url,created_at,updated_at)
        VALUES (:uid,:project,:stage,:next_step,:destination,:now,:now)
        ON DUPLICATE KEY UPDATE ladder_stage=:stage,viewer_next_step=:next_step,
          destination_url=:destination,updated_at=:now
    """), {
        "uid": user_id, "project": project, "stage": stage,
        "next_step": _clean(payload.get("viewer_next_step"), 500) or None,
        "destination": _url(payload.get("destination_url")) or None,
        "now": now,
    })
    return str(project)


def save_weekly_review(db, user_id, payload):
    week = _clean(payload.get("week_key"), 10) or _period_key("weekly")
    now = int(time.time())
    energy = int(payload.get("energy_score") or 0) or None
    if energy is not None and not 1 <= energy <= 5:
        raise PublicInputError("Energy must be between 1 and 5.")
    db.execute(text("""
        INSERT INTO creator_weekly_reviews
          (user_id,week_key,wins,friction,learned,next_focus,energy_score,created_at,updated_at)
        VALUES (:uid,:week,:wins,:friction,:learned,:focus,:energy,:now,:now)
        ON DUPLICATE KEY UPDATE wins=:wins,friction=:friction,learned=:learned,
          next_focus=:focus,energy_score=:energy,updated_at=:now
    """), {"uid": user_id, "week": week,
             "wins": _clean(payload.get("wins"), 8000) or None,
             "friction": _clean(payload.get("friction"), 8000) or None,
             "learned": _clean(payload.get("learned"), 8000) or None,
             "focus": _clean(payload.get("next_focus"), 1000) or None,
             "energy": energy, "now": now})
    return week


def create_experiment(db, user_id, payload):
    title = _clean(payload.get("title"), 200)
    hypothesis = _clean(payload.get("hypothesis"), 1000)
    if not title or not hypothesis:
        raise PublicInputError("Add an experiment and what you expect to learn.")
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_experiments
          (public_id,user_id,title,hypothesis,measure,status,created_at,updated_at)
        VALUES (:public,:uid,:title,:hypothesis,:measure,'planned',:now,:now)
    """), {"public": public_id, "uid": user_id, "title": title,
             "hypothesis": hypothesis, "measure": _clean(payload.get("measure"), 500) or None,
             "now": now})
    return public_id


def update_experiment(db, user_id, experiment_id, payload):
    status = payload.get("status") or "active"
    if status not in {"planned", "active", "completed", "archived"}:
        raise PublicInputError("Choose a valid experiment status.")
    result = db.execute(text("""
        UPDATE creator_experiments SET status=:status,result=:result,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"status": status, "result": _clean(payload.get("result"), 8000) or None,
             "now": int(time.time()), "id": int(experiment_id), "uid": user_id})
    if not result.rowcount:
        raise PublicPermissionError("That experiment is not available to this creator.")
    return str(experiment_id)


def create_routine(db, user_id, payload):
    title = _clean(payload.get("title"), 200)
    cadence = payload.get("cadence") or "weekly"
    if not title or cadence not in {"daily", "prep", "post_stream", "weekly", "monthly"}:
        raise PublicInputError("Add a routine and choose a valid cadence.")
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_routines
          (public_id,user_id,cadence,title,description,minutes_estimate,created_at,updated_at)
        VALUES (:public,:uid,:cadence,:title,:description,:minutes,:now,:now)
    """), {"public": public_id, "uid": user_id, "cadence": cadence, "title": title,
             "description": _clean(payload.get("description"), 1000) or None,
             "minutes": max(1, min(240, int(payload.get("minutes_estimate") or 5))),
             "now": now})
    return public_id


def delete_routine(db, user_id, routine_id):
    routine = db.execute(text(
        "SELECT id FROM creator_routines WHERE id=:id AND user_id=:uid"
    ), {"id": int(routine_id), "uid": user_id}).scalar()
    if not routine:
        raise PublicPermissionError("That routine is not available to this creator.")
    db.execute(text("DELETE FROM creator_routine_checks WHERE routine_id=:id AND user_id=:uid"), {"id": routine, "uid": user_id})
    db.execute(text("DELETE FROM creator_routines WHERE id=:id AND user_id=:uid"), {"id": routine, "uid": user_id})
    return str(routine)


def import_media_asset(db, user_id, payload):
    title = _clean(payload.get("title"), 300)
    url = _url(payload.get("public_url"))
    if not title:
        raise PublicInputError("Add the source title.")
    provider = _clean(payload.get("provider"), 32) or "manual"
    external_id = _clean(payload.get("external_id"), 200) or None
    if not url and provider == "manual":
        raise PublicInputError("Add the source link.")
    play_session_id = payload.get("play_session_id") or None
    run_id = payload.get("run_id") or None
    if play_session_id:
        session = db.execute(text("""
            SELECT ps.id,ps.run_id FROM sl_run_play_sessions ps
            JOIN sl_collection_sessions s ON s.id=ps.run_id AND s.user_id=ps.user_id
            WHERE ps.id=:id AND ps.user_id=:uid AND COALESCE(s.is_archived,0) != 2
        """), {"id": int(play_session_id), "uid": user_id}).mappings().first()
        if not session:
            raise PublicPermissionError("That gameplay session is not available to this creator.")
        run_id = session["run_id"]
    now = int(time.time())
    public_id = _public_id()
    db.execute(text("""
        INSERT INTO creator_media_assets
          (public_id,user_id,provider,asset_type,external_id,title,public_url,
           duration_seconds,occurred_at,vod_offset_seconds,play_session_id,run_id,
           match_method,match_confidence,metadata_json,state,created_at,updated_at)
        VALUES (:public,:uid,:provider,:type,:external,:title,:url,:duration,
                :occurred,:offset,:session,:run,:method,:confidence,:metadata,
                'new',:now,:now)
    """), {"public": public_id, "uid": user_id,
             "provider": provider, "external": external_id,
             "type": payload.get("asset_type") if payload.get("asset_type") in {"clip", "vod", "recording", "image", "audio"} else "clip",
             "title": title, "url": url or None,
             "duration": int(float(payload.get("duration_seconds") or 0)) or None,
             "occurred": int(payload.get("occurred_at") or now),
             "offset": int(payload["vod_offset_seconds"]) if payload.get("vod_offset_seconds") not in (None, "") else None,
             "session": int(play_session_id) if play_session_id else None,
             "run": int(run_id) if run_id else None,
             "method": "producer_link" if play_session_id else None,
             "confidence": 1.0 if play_session_id else None,
             "metadata": json.dumps(payload.get("metadata") or {}), "now": now})
    return public_id


def delete_media_asset(db, user_id, media_id):
    media = db.execute(text(
        "SELECT id FROM creator_media_assets WHERE id=:id AND user_id=:uid"
    ), {"id": int(media_id), "uid": user_id}).scalar()
    if not media:
        raise PublicPermissionError("That source is not available to this creator.")
    db.execute(text("""
        DELETE FROM creator_project_sources
        WHERE user_id=:uid AND source_type='media' AND source_id=:id
    """), {"uid": user_id, "id": media})
    db.execute(text("""
        DELETE FROM creator_capture_items
        WHERE user_id=:uid AND source_type='media' AND source_id=:id
    """), {"uid": user_id, "id": media})
    if clip_reel_schema_available(db):
        db.execute(text("""
            DELETE FROM creator_clip_reel_items WHERE user_id=:uid AND media_id=:id
        """), {"uid": user_id, "id": media})
    db.execute(text("""
        UPDATE creator_media_assets SET state='deleted',updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"id": media, "uid": user_id, "now": int(time.time())})
    return str(media)


def ingest_twitch_clips(db, user_id, clips):
    """Persist Twitch clips as sources and associate them by event time.

    A synchronized clip is evidence, not a creator idea. It stays in the media
    library and Workbench until the creator intentionally turns it into work.
    """
    inserted = 0
    now = int(time.time())
    for clip in clips:
        created = clip.get("created_at")
        occurred = int(datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()) if created else now
        session = db.execute(text("""
            SELECT ps.id,ps.run_id FROM sl_run_play_sessions ps
            JOIN sl_collection_sessions s ON s.id=ps.run_id AND s.user_id=ps.user_id
            WHERE ps.user_id=:uid AND :occurred BETWEEN ps.started_at AND COALESCE(ps.ended_at,:occurred)
              AND COALESCE(s.is_archived,0) != 2 ORDER BY ps.started_at DESC LIMIT 1
        """), {"uid": user_id, "occurred": occurred}).mappings().first()
        public_id = _public_id()
        result = db.execute(text("""
            INSERT IGNORE INTO creator_media_assets
              (public_id,user_id,provider,asset_type,external_id,title,public_url,
               thumbnail_url,creator_name,duration_seconds,view_count,occurred_at,
               vod_offset_seconds,play_session_id,run_id,match_method,match_confidence,
               metadata_json,state,created_at,updated_at)
            VALUES (:public,:uid,'twitch','clip',:external,:title,:url,:thumb,:creator,
                    :duration,:views,:occurred,:offset,:session,:run,:method,:confidence,
                    :metadata,'new',:now,:now)
        """), {"public": public_id, "uid": user_id, "external": clip.get("id"),
                 "title": _clean(clip.get("title"), 300) or "Twitch clip",
                 "url": _clean(clip.get("url"), 1000) or None,
                 "thumb": _clean(clip.get("thumbnail_url"), 1000) or None,
                 "creator": _clean(clip.get("creator_name"), 200) or None,
                 "duration": int(float(clip.get("duration") or 0)) or None,
                 "views": int(clip.get("view_count") or 0), "occurred": occurred,
                 "offset": int(clip.get("vod_offset") or 0) if clip.get("vod_offset") is not None else None,
                 "session": session.get("id") if session else None,
                 "run": session.get("run_id") if session else None,
                 "method": "captured_during_session" if session else None,
                 "confidence": 0.9 if session else None,
                 "metadata": json.dumps({"video_id": clip.get("video_id"), "game_id": clip.get("game_id")}),
                 "now": now})
        inserted += int(result.rowcount or 0)
    return inserted


def ingest_youtube_videos(db, user_id, videos):
    """Persist channel uploads as published media without inventing projects."""
    inserted = 0
    now = int(time.time())
    for video in videos:
        published = video.get("published_at")
        occurred = int(datetime.fromisoformat(published.replace("Z", "+00:00")).timestamp()) if published else now
        content_kind = video.get("content_kind") or "video"
        result = db.execute(text("""
            INSERT IGNORE INTO creator_media_assets
              (public_id,user_id,provider,asset_type,external_id,title,public_url,
               thumbnail_url,duration_seconds,view_count,occurred_at,metadata_json,
               state,created_at,updated_at)
            VALUES (:public,:uid,'youtube',:type,:external,:title,:url,:thumb,
                    :duration,:views,:occurred,:metadata,'published',:now,:now)
        """), {
            "public": _public_id(), "uid": user_id, "type": content_kind,
            "external": video.get("id"),
            "title": _clean(video.get("title"), 300) or "YouTube video",
            "url": f"https://www.youtube.com/watch?v={video.get('id')}",
            "thumb": _clean(video.get("thumbnail_url"), 1000) or None,
            "duration": int(video.get("duration") or 0) or None,
            "views": int(video.get("view_count") or 0), "occurred": occurred,
            "metadata": json.dumps({
                "description": video.get("description"),
                "content_kind": content_kind,
                "classification": video.get("classification"),
                "aspect_ratio": video.get("aspect_ratio"),
                "like_count": video.get("like_count"),
                "comment_count": video.get("comment_count"),
                "actual_start_time": video.get("actual_start_time"),
                "actual_end_time": video.get("actual_end_time"),
                "privacy_status": video.get("privacy_status"),
            }),
            "now": now,
        })
        inserted += int(result.rowcount or 0)
    return inserted
