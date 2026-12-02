"""Finite, evidence-led practice cycles for CreatorOS and LearningOS.

The two products share cycle mechanics, but never share records.  Domain
configuration is allowlisted here so table names cannot be influenced by a
request.
"""

from __future__ import annotations

import math
import secrets
import time
from datetime import date, datetime, timedelta

from sqlalchemy import text

from app.public_errors import PublicInputError, PublicPermissionError


DOMAIN_CONFIG = {
    "creator": {
        "prefix": "creator",
        "name": "CreatorOS",
        "cycle_name": "Creator Focus Cycle",
        "purpose": "Turn a clear creative direction into finished work, reusable source material, and stronger relationships.",
        "defaults": {
            "daily": (
                ("advance", "Advance the work", "Move one committed deliverable through a concrete next action."),
                ("harvest", "Harvest a useful source", "Preserve an idea, moment, question, or lesson that can support future work."),
                ("connect", "Strengthen one relationship", "Reply, ask, thank, or contribute where a real audience or peer already gathers."),
            ),
            "weekly": (
                ("release", "Release something complete", "Finish and release one useful piece at a scale that fits your capacity."),
                ("signals", "Read the signals", "Review evidence and name one choice to repeat, stop, or test."),
                ("network", "Open a creative door", "Start one sincere peer, collaborator, guest, or partner conversation."),
                ("path", "Maintain an audience path", "Give people a clear next place to continue with your work or community."),
            ),
            "checkpoint": (
                ("portfolio", "Audit the body of work", "Identify what compounded, what stalled, and what remains worth finishing."),
                ("sustainability", "Check sustainability", "Compare the plan with actual time, energy, and recovery needs."),
                ("value", "Test a value exchange", "Try one honest way your work can create mutual value without promising revenue."),
                ("reset", "Choose the next emphasis", "Keep, remove, or revise commitments for the next four-week block."),
            ),
        },
    },
    "learning": {
        "prefix": "learning",
        "name": "LearningOS",
        "cycle_name": "Learning Focus Cycle",
        "purpose": "Turn a learning intention into retrievable knowledge, applied skill, and visible proof.",
        "defaults": {
            "daily": (
                ("retrieve", "Retrieve before reviewing", "Recall an idea or procedure from memory before opening the source."),
                ("apply", "Use the knowledge", "Solve, build, explain, or practice something that requires the skill."),
                ("connect", "Capture one connection", "Write one useful takeaway in your own words and connect it to what you know."),
            ),
            "weekly": (
                ("demonstrate", "Produce proof of learning", "Create a small artifact, solution, explanation, or demonstration."),
                ("test", "Test and inspect errors", "Use recall or a practice test, then study the mistakes rather than the score."),
                ("teach", "Explain it clearly", "Teach the idea to a person, a note, or an imagined beginner."),
                ("replan", "Replan from evidence", "Adjust the next week using retention, performance, time, and friction."),
            ),
            "checkpoint": (
                ("inventory", "Map what is usable", "Separate knowledge you can use from knowledge you only recognize."),
                ("artifact", "Complete a proof artifact", "Finish a project, lab, demonstration, or written synthesis."),
                ("retention", "Audit retention", "Revisit earlier material and identify what survived without prompting."),
                ("reset", "Choose the next learning edge", "Narrow, deepen, or change the next four-week block from evidence."),
            ),
        },
    },
}


def _config(domain):
    try:
        return DOMAIN_CONFIG[domain]
    except KeyError as exc:
        raise PublicInputError("Choose a valid QuestLog operating system.") from exc


def cycle_ddl(domain):
    prefix = _config(domain)["prefix"]
    return (
        f"""
        CREATE TABLE IF NOT EXISTS {prefix}_focus_cycles (
          id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
          user_id INT NOT NULL, title VARCHAR(200) NOT NULL,
          outcome VARCHAR(1000) NOT NULL, proof VARCHAR(1000) NOT NULL,
          boundary_text VARCHAR(1000) NULL,
          duration_weeks TINYINT NOT NULL DEFAULT 12,
          status VARCHAR(20) NOT NULL DEFAULT 'active',
          starts_at BIGINT NOT NULL, ends_at BIGINT NOT NULL,
          created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
          PRIMARY KEY (id), UNIQUE KEY uq_{prefix}_focus_cycle_public (public_id),
          INDEX idx_{prefix}_focus_cycle_owner (user_id,status,starts_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {prefix}_focus_checkins (
          id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
          cycle_id BIGINT NOT NULL, practice_key VARCHAR(40) NOT NULL,
          cadence VARCHAR(20) NOT NULL, period_key VARCHAR(24) NOT NULL,
          note VARCHAR(1000) NULL, completed_at BIGINT NOT NULL,
          created_at BIGINT NOT NULL, PRIMARY KEY (id),
          UNIQUE KEY uq_{prefix}_focus_checkin
            (user_id,cycle_id,practice_key,period_key),
          INDEX idx_{prefix}_focus_checkin_owner
            (user_id,cycle_id,cadence,completed_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {prefix}_focus_reviews (
          id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
          cycle_id BIGINT NOT NULL, block_number TINYINT NOT NULL,
          evidence TEXT NULL, friction TEXT NULL, insight TEXT NULL,
          next_adjustment TEXT NULL, energy_score TINYINT NULL,
          created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
          PRIMARY KEY (id),
          UNIQUE KEY uq_{prefix}_focus_review (user_id,cycle_id,block_number),
          INDEX idx_{prefix}_focus_review_owner (user_id,cycle_id,block_number)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    )


CREATOR_CYCLE_DDL = cycle_ddl("creator")
LEARNING_CYCLE_DDL = cycle_ddl("learning")


def cycle_schema_available(db, domain):
    prefix = _config(domain)["prefix"]
    count = db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE() AND table_name IN (:cycles,:checkins,:reviews)
    """), {
        "cycles": f"{prefix}_focus_cycles",
        "checkins": f"{prefix}_focus_checkins",
        "reviews": f"{prefix}_focus_reviews",
    }).scalar()
    return int(count or 0) == 3


def _clean(value, limit):
    return " ".join(str(value or "").strip().split())[:limit]


def _public_id():
    return secrets.token_urlsafe(12)[:16]


def _local_date(epoch=None):
    if epoch is None:
        return date.today()
    return datetime.fromtimestamp(int(epoch)).astimezone().date()


def _date_epoch(value):
    raw = str(value or "").strip()
    try:
        parsed = date.fromisoformat(raw) if raw else date.today()
    except ValueError as exc:
        raise PublicInputError("Choose a valid cycle start date.") from exc
    return int(datetime.combine(parsed, datetime.min.time()).astimezone().timestamp())


def _practice_lookup(domain):
    practices = {}
    for cadence, entries in _config(domain)["defaults"].items():
        for key, title, description in entries:
            practices[key] = {
                "key": key, "title": title, "description": description,
                "cadence": cadence,
            }
    return practices


def _period_key(cadence, today, cycle_start):
    if cadence == "daily":
        return today.isoformat()
    if cadence == "weekly":
        week = max(1, ((today - cycle_start).days // 7) + 1)
        return f"W{week:02d}"
    block = max(1, ((today - cycle_start).days // 28) + 1)
    return f"B{block:02d}"


def create_focus_cycle(db, user_id, payload, *, domain):
    config = _config(domain)
    prefix = config["prefix"]
    if not cycle_schema_available(db, domain):
        raise PublicInputError(f"Install the {config['name']} Focus Cycle schema first.")
    active = db.execute(text(
        f"SELECT id FROM {prefix}_focus_cycles WHERE user_id=:uid AND status='active' LIMIT 1"
    ), {"uid": user_id}).scalar()
    if active:
        raise PublicInputError("Finish or stop the active focus cycle before starting another.")
    title = _clean(payload.get("title"), 200) or config["cycle_name"]
    outcome = _clean(payload.get("outcome"), 1000)
    proof = _clean(payload.get("proof"), 1000)
    if not outcome or not proof:
        raise PublicInputError("Describe the outcome and the proof that will show it is real.")
    try:
        duration_weeks = int(payload.get("duration_weeks") or 12)
    except (TypeError, ValueError) as exc:
        raise PublicInputError("Choose a 4, 8, or 12 week cycle.") from exc
    if duration_weeks not in {4, 8, 12}:
        raise PublicInputError("Choose a 4, 8, or 12 week cycle.")
    starts_at = _date_epoch(payload.get("start_on"))
    ends_at = starts_at + ((duration_weeks * 7) - 1) * 86400
    now = int(time.time())
    public_id = _public_id()
    db.execute(text(f"""
        INSERT INTO {prefix}_focus_cycles
          (public_id,user_id,title,outcome,proof,boundary_text,duration_weeks,
           status,starts_at,ends_at,created_at,updated_at)
        VALUES (:public,:uid,:title,:outcome,:proof,:boundary,:weeks,
                'active',:starts,:ends,:now,:now)
    """), {
        "public": public_id, "uid": user_id, "title": title,
        "outcome": outcome, "proof": proof,
        "boundary": _clean(payload.get("boundary"), 1000) or None,
        "weeks": duration_weeks, "starts": starts_at, "ends": ends_at,
        "now": now,
    })
    return public_id


def toggle_focus_checkin(db, user_id, cycle_id, payload, *, domain):
    prefix = _config(domain)["prefix"]
    practice_key = _clean(payload.get("practice_key"), 40)
    practice = _practice_lookup(domain).get(practice_key)
    if not practice:
        raise PublicInputError("Choose a valid focus-cycle practice.")
    cycle = db.execute(text(f"""
        SELECT id,starts_at,ends_at,status FROM {prefix}_focus_cycles
        WHERE id=:id AND user_id=:uid
    """), {"id": int(cycle_id), "uid": user_id}).mappings().first()
    if not cycle:
        raise PublicPermissionError("That focus cycle is not available to this account.")
    if cycle["status"] != "active":
        raise PublicInputError("Only an active focus cycle can receive check-ins.")
    today = date.today()
    start_date = _local_date(cycle["starts_at"])
    end_date = _local_date(cycle["ends_at"])
    if today < start_date or today > end_date:
        raise PublicInputError("Today is outside this focus cycle.")
    day_in_block = ((today - start_date).days % 28) + 1
    if practice["cadence"] == "checkpoint" and day_in_block < 22:
        raise PublicInputError("The four-week checkpoint opens during the final week of this block.")
    period = _period_key(practice["cadence"], today, start_date)
    values = {
        "uid": user_id, "cycle": int(cycle_id), "practice": practice_key,
        "cadence": practice["cadence"], "period": period,
    }
    existing = db.execute(text(f"""
        SELECT id FROM {prefix}_focus_checkins
        WHERE user_id=:uid AND cycle_id=:cycle AND practice_key=:practice
          AND period_key=:period
    """), values).scalar()
    if existing:
        db.execute(text(f"""
            DELETE FROM {prefix}_focus_checkins WHERE id=:id AND user_id=:uid
        """), {"id": existing, "uid": user_id})
    else:
        now = int(time.time())
        db.execute(text(f"""
            INSERT INTO {prefix}_focus_checkins
              (user_id,cycle_id,practice_key,cadence,period_key,note,completed_at,created_at)
            VALUES (:uid,:cycle,:practice,:cadence,:period,:note,:now,:now)
        """), {
            **values, "note": _clean(payload.get("note"), 1000) or None,
            "now": now,
        })
    return str(cycle_id)


def save_focus_review(db, user_id, cycle_id, payload, *, domain):
    prefix = _config(domain)["prefix"]
    cycle = db.execute(text(f"""
        SELECT id,starts_at,duration_weeks FROM {prefix}_focus_cycles
        WHERE id=:id AND user_id=:uid
    """), {"id": int(cycle_id), "uid": user_id}).mappings().first()
    if not cycle:
        raise PublicPermissionError("That focus cycle is not available to this account.")
    today = date.today()
    start_date = _local_date(cycle["starts_at"])
    if today < start_date:
        raise PublicInputError("This focus cycle has not started yet.")
    day_in_block = ((today - start_date).days % 28) + 1
    cycle_end = start_date + timedelta(days=(int(cycle["duration_weeks"]) * 7) - 1)
    if today <= cycle_end and day_in_block < 22:
        raise PublicInputError("The block review opens during the final week of this block.")
    current_block = max(1, min(
        int(cycle["duration_weeks"]) // 4,
        ((today - start_date).days // 28) + 1,
    ))
    try:
        block = int(payload.get("block_number") or current_block)
        energy = int(payload.get("energy_score") or 0) or None
    except (TypeError, ValueError) as exc:
        raise PublicInputError("Use valid review values.") from exc
    if not 1 <= block <= int(cycle["duration_weeks"]) // 4:
        raise PublicInputError("Choose a valid four-week review block.")
    if energy is not None and not 1 <= energy <= 5:
        raise PublicInputError("Energy must be between 1 and 5.")
    now = int(time.time())
    values = {
        "uid": user_id, "cycle": int(cycle_id), "block": block,
        "evidence": _clean(payload.get("evidence"), 8000) or None,
        "friction": _clean(payload.get("friction"), 8000) or None,
        "insight": _clean(payload.get("insight"), 8000) or None,
        "adjustment": _clean(payload.get("next_adjustment"), 8000) or None,
        "energy": energy, "now": now,
    }
    if not any((values["evidence"], values["friction"], values["insight"],
                values["adjustment"])):
        raise PublicInputError("Add at least one evidence-based review note.")
    db.execute(text(f"""
        INSERT INTO {prefix}_focus_reviews
          (user_id,cycle_id,block_number,evidence,friction,insight,
           next_adjustment,energy_score,created_at,updated_at)
        VALUES (:uid,:cycle,:block,:evidence,:friction,:insight,
                :adjustment,:energy,:now,:now)
        ON DUPLICATE KEY UPDATE evidence=:evidence,friction=:friction,
          insight=:insight,next_adjustment=:adjustment,energy_score=:energy,
          updated_at=:now
    """), values)
    return str(cycle_id)


def update_focus_cycle(db, user_id, cycle_id, payload, *, domain):
    prefix = _config(domain)["prefix"]
    status = _clean(payload.get("status"), 20)
    if status not in {"completed", "stopped"}:
        raise PublicInputError("Choose completed or stopped for this focus cycle.")
    result = db.execute(text(f"""
        UPDATE {prefix}_focus_cycles SET status=:status,updated_at=:now
        WHERE id=:id AND user_id=:uid AND status='active'
    """), {
        "status": status, "now": int(time.time()), "id": int(cycle_id),
        "uid": user_id,
    })
    if not result.rowcount:
        raise PublicPermissionError("That active focus cycle is not available to this account.")
    return str(cycle_id)


def _evidence_periods(db, user_id, domain, cycle_start, cycle_end):
    """Map existing OS activity to cycle practices without duplicating records."""
    if cycle_end < cycle_start:
        return {}
    start_epoch = int(datetime.combine(
        cycle_start, datetime.min.time(),
    ).astimezone().timestamp())
    end_epoch = int(datetime.combine(
        cycle_end + timedelta(days=1), datetime.min.time(),
    ).astimezone().timestamp()) - 1
    if domain == "creator":
        sources = (
            ("advance", "daily", "Completed project action", """
                SELECT completed_at AS event_at FROM creator_project_tasks
                WHERE user_id=:uid AND completed_at BETWEEN :start AND :end
            """),
            ("harvest", "daily", "Captured creator material", """
                SELECT captured_at AS event_at FROM creator_capture_items
                WHERE user_id=:uid AND captured_at BETWEEN :start AND :end
                UNION ALL
                SELECT FLOOR(occurred_at_ms / 1000) AS event_at FROM creator_markers
                WHERE user_id=:uid
                  AND FLOOR(occurred_at_ms / 1000) BETWEEN :start AND :end
            """),
            ("connect", "daily", "Completed relationship work", """
                SELECT c.completed_at AS event_at
                FROM creator_routine_checks c
                JOIN creator_routines r ON r.id=c.routine_id AND r.user_id=c.user_id
                WHERE c.user_id=:uid AND c.completed_at BETWEEN :start AND :end
                  AND (r.title LIKE '%community%' OR r.title LIKE '%relationship%')
                UNION ALL
                SELECT COALESCE(ended_at,updated_at) AS event_at FROM creator_streams
                WHERE user_id=:uid AND kind='community' AND status='completed'
                  AND COALESCE(ended_at,updated_at) BETWEEN :start AND :end
            """),
            ("release", "weekly", "Recorded publication", """
                SELECT published_at AS event_at FROM creator_publications
                WHERE user_id=:uid AND published_at BETWEEN :start AND :end
            """),
            ("signals", "weekly", "Saved CreatorOS review", """
                SELECT updated_at AS event_at FROM creator_weekly_reviews
                WHERE user_id=:uid AND updated_at BETWEEN :start AND :end
            """),
            ("path", "weekly", "Updated an audience path", """
                SELECT updated_at AS event_at FROM creator_project_audience_routes
                WHERE user_id=:uid AND updated_at BETWEEN :start AND :end
            """),
        )
    else:
        sources = (
            ("retrieve", "daily", "Completed retrieval practice", """
                SELECT reviewed_at AS event_at FROM learning_flashcard_reviews
                WHERE user_id=:uid AND reviewed_at BETWEEN :start AND :end
                UNION ALL
                SELECT attempted_at AS event_at FROM learning_test_attempts
                WHERE user_id=:uid AND attempted_at BETWEEN :start AND :end
            """),
            ("apply", "daily", "Logged applied study", """
                SELECT studied_at AS event_at FROM learning_study_sessions
                WHERE user_id=:uid AND studied_at BETWEEN :start AND :end
            """),
            ("connect", "daily", "Captured a learning note", """
                SELECT created_at AS event_at FROM learning_notes
                WHERE user_id=:uid AND created_at BETWEEN :start AND :end
            """),
            ("demonstrate", "weekly", "Logged project-based practice", """
                SELECT studied_at AS event_at FROM learning_study_sessions
                WHERE user_id=:uid AND method='project'
                  AND studied_at BETWEEN :start AND :end
            """),
            ("test", "weekly", "Completed a knowledge check", """
                SELECT reviewed_at AS event_at FROM learning_flashcard_reviews
                WHERE user_id=:uid AND reviewed_at BETWEEN :start AND :end
                UNION ALL
                SELECT attempted_at AS event_at FROM learning_test_attempts
                WHERE user_id=:uid AND attempted_at BETWEEN :start AND :end
            """),
            ("teach", "weekly", "Saved a written synthesis", """
                SELECT created_at AS event_at FROM learning_notes
                WHERE user_id=:uid AND note_type='summary'
                  AND created_at BETWEEN :start AND :end
            """),
            ("replan", "weekly", "Revised a study plan", """
                SELECT updated_at AS event_at FROM learning_study_plans
                WHERE user_id=:uid AND updated_at>created_at
                  AND updated_at BETWEEN :start AND :end
            """),
        )
    detected = {}
    values = {"uid": user_id, "start": start_epoch, "end": end_epoch}
    for practice_key, cadence, label, statement in sources:
        rows = db.execute(text(statement), values).mappings().all()
        for row in rows:
            if not row.get("event_at"):
                continue
            event_date = _local_date(row["event_at"])
            period = _period_key(cadence, event_date, cycle_start)
            detected[(practice_key, period)] = label
    return detected


def _decorate_practices(domain, completed, evidence, today, cycle_start, cadence):
    period = _period_key(cadence, today, cycle_start)
    return [
        {
            "key": key, "title": title, "description": description,
            "cadence": cadence, "period_key": period,
            "manual_completed": (key, period) in completed,
            "evidence_detected": (key, period) in evidence,
            "evidence_label": evidence.get((key, period)),
            "completed": (key, period) in completed or (key, period) in evidence,
        }
        for key, title, description in _config(domain)["defaults"][cadence]
    ]


def load_focus_cycles(db, user_id, *, domain, now=None):
    config = _config(domain)
    prefix = config["prefix"]
    base = {
        "available": False, "domain": domain, "name": config["cycle_name"],
        "purpose": config["purpose"], "active": None, "history": [],
    }
    if not cycle_schema_available(db, domain):
        return base
    base["available"] = True
    rows = [dict(row) for row in db.execute(text(f"""
        SELECT * FROM {prefix}_focus_cycles
        WHERE user_id=:uid ORDER BY status='active' DESC,starts_at DESC LIMIT 12
    """), {"uid": user_id}).mappings().all()]
    active = next((row for row in rows if row["status"] == "active"), None)
    base["history"] = [row for row in rows if row["status"] != "active"]
    if not active:
        return base
    today = _local_date(now)
    start_date = _local_date(active["starts_at"])
    end_date = _local_date(active["ends_at"])
    elapsed = max(0, min((today - start_date).days + 1, int(active["duration_weeks"]) * 7))
    day_number = max(0, min(elapsed, int(active["duration_weeks"]) * 7))
    block_count = int(active["duration_weeks"]) // 4
    block_number = max(1, min(block_count, ((max(1, elapsed) - 1) // 28) + 1))
    day_in_block = ((max(1, elapsed) - 1) % 28) + 1
    checkins = [dict(row) for row in db.execute(text(f"""
        SELECT practice_key,cadence,period_key,note,completed_at
        FROM {prefix}_focus_checkins
        WHERE user_id=:uid AND cycle_id=:cycle ORDER BY completed_at DESC
    """), {"uid": user_id, "cycle": active["id"]}).mappings().all()]
    completed = {(row["practice_key"], row["period_key"]) for row in checkins}
    evidence = _evidence_periods(
        db, user_id, domain, start_date, min(end_date, today),
    )
    reviews = [dict(row) for row in db.execute(text(f"""
        SELECT * FROM {prefix}_focus_reviews
        WHERE user_id=:uid AND cycle_id=:cycle ORDER BY block_number
    """), {"uid": user_id, "cycle": active["id"]}).mappings().all()]
    all_completed = completed | set(evidence)
    practice_lookup = _practice_lookup(domain)
    daily_count = sum(
        1 for key, _ in all_completed
        if practice_lookup.get(key, {}).get("cadence") == "daily"
    )
    weekly_count = sum(
        1 for key, _ in all_completed
        if practice_lookup.get(key, {}).get("cadence") == "weekly"
    )
    checkpoint_count = sum(
        1 for key, _ in all_completed
        if practice_lookup.get(key, {}).get("cadence") == "checkpoint"
    )
    eligible_weeks = min(int(active["duration_weeks"]), math.ceil(max(0, elapsed) / 7))
    eligible_blocks = min(
        block_count,
        (max(0, elapsed - 1) // 28) + (1 if elapsed and day_in_block >= 22 else 0),
    )
    expected = (elapsed * 3) + (eligible_weeks * 4) + (eligible_blocks * 4)
    total_complete = daily_count + weekly_count + checkpoint_count
    daily_practices = _decorate_practices(
        domain, completed, evidence, today, start_date, "daily",
    )
    weekly_practices = _decorate_practices(
        domain, completed, evidence, today, start_date, "weekly",
    )
    checkpoint_practices = _decorate_practices(
        domain, completed, evidence, today, start_date, "checkpoint",
    )
    next_practice = next(
        (item for item in daily_practices + weekly_practices if not item["completed"]),
        None,
    )
    if not next_practice and (day_in_block >= 22 or today >= end_date):
        next_practice = next(
            (item for item in checkpoint_practices if not item["completed"]), None,
        )
    active.update({
        "start_label": start_date.strftime("%b %-d, %Y"),
        "end_label": end_date.strftime("%b %-d, %Y"),
        "day_number": day_number,
        "total_days": int(active["duration_weeks"]) * 7,
        "block_number": block_number,
        "block_count": block_count,
        "day_in_block": day_in_block,
        "checkpoint_due": day_in_block >= 22 or today >= end_date,
        "has_started": today >= start_date,
        "has_ended": today > end_date,
        "daily": daily_practices,
        "weekly": weekly_practices,
        "checkpoint": checkpoint_practices,
        "next_practice": next_practice,
        "reviews": reviews,
        "completed_count": total_complete,
        "expected_count": expected,
        "adherence_percent": min(100, round((total_complete / expected) * 100)) if expected else 0,
        "progress_percent": round((day_number / (int(active["duration_weeks"]) * 7)) * 100),
    })
    base["active"] = active
    return base
