"""Private LearningOS domain services.

LearningOS borrows CreatorOS's operating-system shape while keeping learning
records independent from creator publishing, media, and audience workflows.
Every read and write is scoped to the owning QuestLog account.
"""

from __future__ import annotations

import json
import calendar
import secrets
import time
from datetime import date, datetime, timedelta, timezone

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from sqlalchemy import text

from app.public_errors import PublicInputError, PublicPermissionError
from app.questlog_web.focus_cycles import LEARNING_CYCLE_DDL, cycle_schema_available, load_focus_cycles

SCHEMA_VERSION = "learning-os.focus-cycles.v3"
SUBJECT_STATUSES = {"active", "paused", "completed", "archived"}
GOAL_STATUSES = {"active", "completed", "paused", "archived"}
NOTE_TYPES = {"note", "question", "insight", "resource", "summary"}
REFLECTION_TYPES = {"manifestation", "intention", "reflection", "win", "lesson"}
STUDY_METHODS = {"reading", "practice", "course", "video", "recall", "project", "other"}
REVIEW_RATINGS = {"again": 0, "hard": 1, "good": 2, "easy": 3}
PLAN_STATUSES = {"planned", "completed", "skipped", "cancelled"}
CALENDAR_MODES = {"month", "week", "agenda"}
RECURRENCE_FREQUENCIES = {"daily", "weekly", "monthly"}
STARTER_SUBJECTS = (
    ("Security", "Security principles, risk, controls, operations, and defensive practice."),
    ("Identity & Access Management (IAM)", "Identity lifecycle, authentication, authorization, access, and operations."),
    ("Identity Governance & Administration (IGA)", "Governance, access reviews, role design, policy, and compliance."),
    ("AI Security", "Securing AI systems and using AI safely in security work."),
    ("Technology", "Technical systems, tools, architecture, engineering, and emerging technology."),
    ("Other Skills", "Professional, practical, and personal skills outside the primary technical tracks."),
)

DDL = (
    """
    CREATE TABLE IF NOT EXISTS learning_workspaces (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      vision TEXT NULL, motivation TEXT NULL, focus_statement VARCHAR(500) NULL,
      weekly_capacity_hours INT NOT NULL DEFAULT 5,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_workspace_user (user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_subjects (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, title VARCHAR(200) NOT NULL,
      description TEXT NULL, status VARCHAR(20) NOT NULL DEFAULT 'active',
      target_date BIGINT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_subject_public (public_id),
      UNIQUE KEY uq_learning_subject_owner_title (user_id,title),
      INDEX idx_learning_subject_owner (user_id,status,updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_goals (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, subject_id BIGINT NULL, title VARCHAR(200) NOT NULL,
      outcome TEXT NULL, status VARCHAR(20) NOT NULL DEFAULT 'active',
      progress_percent INT NOT NULL DEFAULT 0, target_date BIGINT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_goal_public (public_id),
      INDEX idx_learning_goal_owner (user_id,status,target_date)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_notes (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, subject_id BIGINT NULL, title VARCHAR(200) NOT NULL,
      body TEXT NOT NULL, note_type VARCHAR(20) NOT NULL DEFAULT 'note',
      source_url VARCHAR(1000) NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_note_public (public_id),
      INDEX idx_learning_note_owner (user_id,subject_id,updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_study_sessions (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, subject_id BIGINT NULL, goal_id BIGINT NULL,
      title VARCHAR(200) NOT NULL, method VARCHAR(20) NOT NULL DEFAULT 'other',
      duration_minutes INT NOT NULL, studied_at BIGINT NOT NULL,
      confidence_before INT NULL, confidence_after INT NULL, notes TEXT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_session_public (public_id),
      INDEX idx_learning_session_owner (user_id,studied_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_flashcards (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, subject_id BIGINT NULL,
      front TEXT NOT NULL, back TEXT NOT NULL, hint TEXT NULL,
      due_at BIGINT NOT NULL, interval_days INT NOT NULL DEFAULT 0,
      review_count INT NOT NULL DEFAULT 0, correct_count INT NOT NULL DEFAULT 0,
      last_reviewed_at BIGINT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_flashcard_public (public_id),
      INDEX idx_learning_flashcard_due (user_id,due_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_flashcard_reviews (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      flashcard_id BIGINT NOT NULL, rating VARCHAR(12) NOT NULL,
      reviewed_at BIGINT NOT NULL, next_due_at BIGINT NOT NULL,
      interval_days INT NOT NULL, PRIMARY KEY (id),
      INDEX idx_learning_review_owner (user_id,reviewed_at),
      INDEX idx_learning_review_card (user_id,flashcard_id,reviewed_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_questions (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, subject_id BIGINT NULL, prompt TEXT NOT NULL,
      expected_answer TEXT NOT NULL, explanation TEXT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_question_public (public_id),
      INDEX idx_learning_question_owner (user_id,subject_id,updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_test_attempts (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      question_id BIGINT NOT NULL, answer TEXT NULL,
      self_score INT NOT NULL, confidence INT NULL, attempted_at BIGINT NOT NULL,
      PRIMARY KEY (id), INDEX idx_learning_attempt_owner (user_id,attempted_at),
      INDEX idx_learning_attempt_question (user_id,question_id,attempted_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_reflections (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, subject_id BIGINT NULL,
      reflection_type VARCHAR(20) NOT NULL DEFAULT 'reflection',
      statement TEXT NOT NULL, evidence TEXT NULL, next_step TEXT NULL,
      created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_reflection_public (public_id),
      INDEX idx_learning_reflection_owner (user_id,reflection_type,updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_study_plans (
      id BIGINT NOT NULL AUTO_INCREMENT, public_id VARCHAR(32) NOT NULL,
      user_id INT NOT NULL, subject_id BIGINT NULL, goal_id BIGINT NULL,
      title VARCHAR(200) NOT NULL, method VARCHAR(20) NOT NULL DEFAULT 'other',
      status VARCHAR(20) NOT NULL DEFAULT 'planned', scheduled_at BIGINT NOT NULL,
      duration_minutes INT NOT NULL, definition_of_done TEXT NULL, notes TEXT NULL,
      recurrence_group_id VARCHAR(32) NULL, recurrence_frequency VARCHAR(16) NULL,
      recurrence_interval INT NULL, recurrence_position INT NULL, recurrence_total INT NULL,
      completed_session_id BIGINT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_plan_public (public_id),
      INDEX idx_learning_plan_owner (user_id,status,scheduled_at),
      INDEX idx_learning_plan_recurrence (user_id,recurrence_group_id,scheduled_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS learning_calendar_feeds (
      id BIGINT NOT NULL AUTO_INCREMENT, user_id INT NOT NULL,
      token VARCHAR(96) NOT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL,
      PRIMARY KEY (id), UNIQUE KEY uq_learning_calendar_feed_user (user_id),
      UNIQUE KEY uq_learning_calendar_feed_token (token)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
) + LEARNING_CYCLE_DDL


def learning_os_environment_enabled():
    default_enabled = not getattr(settings, "IS_NON_PRODUCTION", False)
    return bool(getattr(settings, "LEARNING_OS_ENABLED", default_enabled))


def learning_os_user_allowed(user):
    if not learning_os_environment_enabled() or not user:
        return False
    from app.labs.policy import labs_feature_allowed

    return labs_feature_allowed(user, "learning_os")


def ensure_schema(db):
    for statement in DDL:
        db.execute(text(statement))


def schema_available(db):
    return int(db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE()
          AND table_name IN ('learning_workspaces','learning_subjects','learning_flashcards',
                             'learning_study_plans','learning_calendar_feeds')
    """)).scalar() or 0) == 5


def parse_payload(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PublicInputError("Send a valid JSON request.") from exc
    return request.POST.dict()


def _now():
    return int(time.time())


def _public_id():
    return secrets.token_urlsafe(12)[:16]


def _clean(value, limit, *, required=False, label="Value"):
    result = " ".join(str(value or "").strip().split())[:limit]
    if required and not result:
        raise PublicInputError(f"{label} is required.")
    return result


def _text(value, limit=20000):
    return str(value or "").strip()[:limit]


def _integer(value, minimum, maximum, *, label):
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise PublicInputError(f"{label} must be a whole number.") from exc
    if result < minimum or result > maximum:
        raise PublicInputError(f"{label} must be between {minimum} and {maximum}.")
    return result


def _optional_id(db, user_id, table_name, value, label):
    if value in (None, ""):
        return None
    identifier = _integer(value, 1, 2**63 - 1, label=label)
    allowed = {"learning_subjects", "learning_goals"}
    if table_name not in allowed:
        raise PublicInputError("Invalid relationship target.")
    owned = db.execute(text(
        f"SELECT id FROM {table_name} WHERE id=:id AND user_id=:uid"
    ), {"id": identifier, "uid": user_id}).scalar()
    if not owned:
        raise PublicPermissionError(f"That {label.lower()} is not available.")
    return identifier


def _date_epoch(value):
    if value in (None, ""):
        return None
    try:
        return int(time.mktime(time.strptime(str(value)[:10], "%Y-%m-%d")))
    except (TypeError, ValueError) as exc:
        raise PublicInputError("Use a valid date.") from exc


def _datetime_epoch(value):
    if value in (None, ""):
        raise PublicInputError("Choose a study date and time.")
    try:
        parsed = datetime.fromisoformat(str(value)[:16])
        return int(time.mktime(parsed.timetuple()))
    except (TypeError, ValueError) as exc:
        raise PublicInputError("Use a valid study date and time.") from exc


def _advance_epoch(epoch, frequency, interval, position):
    current = datetime.fromtimestamp(epoch)
    amount = interval * position
    if frequency == "daily":
        return int((current + timedelta(days=amount)).timestamp())
    if frequency == "weekly":
        return int((current + timedelta(weeks=amount)).timestamp())
    month_index = current.month - 1 + amount
    year = current.year + month_index // 12
    month = month_index % 12 + 1
    day = min(current.day, calendar.monthrange(year, month)[1])
    return int(current.replace(year=year, month=month, day=day).timestamp())


def _source_url(value):
    result = _clean(value, 1000)
    if not result:
        return ""
    try:
        URLValidator(schemes=("http", "https"))(result)
    except ValidationError as exc:
        raise PublicInputError("Source URL must be a valid http or https address.") from exc
    return result


def save_workspace(db, user_id, payload):
    now = _now()
    values = {
        "uid": user_id, "vision": _text(payload.get("vision"), 5000),
        "motivation": _text(payload.get("motivation"), 5000),
        "focus": _clean(payload.get("focus_statement"), 500),
        "hours": _integer(payload.get("weekly_capacity_hours", 5), 1, 80, label="Weekly hours"),
        "now": now,
    }
    db.execute(text("""
        INSERT INTO learning_workspaces
          (user_id,vision,motivation,focus_statement,weekly_capacity_hours,created_at,updated_at)
        VALUES (:uid,:vision,:motivation,:focus,:hours,:now,:now)
        ON DUPLICATE KEY UPDATE vision=:vision,motivation=:motivation,
          focus_statement=:focus,weekly_capacity_hours=:hours,updated_at=:now
    """), values)
    return "workspace"


def create_subject(db, user_id, payload):
    now = _now()
    public_id = _public_id()
    title = _clean(payload.get("title"), 200, required=True, label="Subject title")
    if db.execute(text("""
        SELECT id FROM learning_subjects WHERE user_id=:uid AND title=:title LIMIT 1
    """), {"uid": user_id, "title": title}).scalar():
        raise PublicInputError("That subject already exists.")
    db.execute(text("""
        INSERT INTO learning_subjects
          (public_id,user_id,title,description,status,target_date,created_at,updated_at)
        VALUES (:public,:uid,:title,:description,'active',:target,:now,:now)
    """), {"public": public_id, "uid": user_id,
             "title": title,
             "description": _text(payload.get("description"), 10000),
             "target": _date_epoch(payload.get("target_date")), "now": now})
    return public_id


def create_starter_subjects(db, user_id, payload=None):
    existing = {
        str(value).strip().casefold()
        for value in db.execute(text(
            "SELECT title FROM learning_subjects WHERE user_id=:uid"
        ), {"uid": user_id}).scalars().all()
    }
    now = _now()
    created = 0
    for title, description in STARTER_SUBJECTS:
        if title.casefold() in existing:
            continue
        db.execute(text("""
            INSERT IGNORE INTO learning_subjects
              (public_id,user_id,title,description,status,target_date,created_at,updated_at)
            VALUES (:public,:uid,:title,:description,'active',NULL,:now,:now)
        """), {"public": _public_id(), "uid": user_id, "title": title,
                 "description": description, "now": now})
        existing.add(title.casefold())
        created += 1
    return f"starter-subjects:{created}"


def create_goal(db, user_id, payload):
    now = _now()
    public_id = _public_id()
    subject_id = _optional_id(db, user_id, "learning_subjects", payload.get("subject_id"), "Subject")
    db.execute(text("""
        INSERT INTO learning_goals
          (public_id,user_id,subject_id,title,outcome,status,progress_percent,target_date,created_at,updated_at)
        VALUES (:public,:uid,:subject,:title,:outcome,'active',0,:target,:now,:now)
    """), {"public": public_id, "uid": user_id, "subject": subject_id,
             "title": _clean(payload.get("title"), 200, required=True, label="Goal"),
             "outcome": _text(payload.get("outcome"), 10000),
             "target": _date_epoch(payload.get("target_date")), "now": now})
    return public_id


def update_goal(db, user_id, goal_id, payload):
    status = _clean(payload.get("status", "active"), 20)
    if status not in GOAL_STATUSES:
        raise PublicInputError("Choose a valid goal status.")
    progress = _integer(payload.get("progress_percent", 0), 0, 100, label="Progress")
    if status == "completed":
        progress = 100
    owned = db.execute(text(
        "SELECT id FROM learning_goals WHERE id=:id AND user_id=:uid"
    ), {"id": goal_id, "uid": user_id}).scalar()
    if not owned:
        raise PublicPermissionError("That goal is not available.")
    db.execute(text("""
        UPDATE learning_goals SET status=:status,progress_percent=:progress,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {"status": status, "progress": progress, "now": _now(), "id": goal_id, "uid": user_id})
    return str(goal_id)


def create_note(db, user_id, payload):
    now = _now()
    public_id = _public_id()
    note_type = _clean(payload.get("note_type", "note"), 20)
    if note_type not in NOTE_TYPES:
        raise PublicInputError("Choose a valid note type.")
    subject_id = _optional_id(db, user_id, "learning_subjects", payload.get("subject_id"), "Subject")
    body = _text(payload.get("body"), 30000)
    if not body:
        raise PublicInputError("Note text is required.")
    db.execute(text("""
        INSERT INTO learning_notes
          (public_id,user_id,subject_id,title,body,note_type,source_url,created_at,updated_at)
        VALUES (:public,:uid,:subject,:title,:body,:kind,:source,:now,:now)
    """), {"public": public_id, "uid": user_id, "subject": subject_id,
             "title": _clean(payload.get("title"), 200, required=True, label="Note title"),
             "body": body, "kind": note_type,
             "source": _source_url(payload.get("source_url")), "now": now})
    return public_id


def create_study_session(db, user_id, payload):
    now = _now()
    public_id = _public_id()
    method = _clean(payload.get("method", "other"), 20)
    if method not in STUDY_METHODS:
        raise PublicInputError("Choose a valid study method.")
    subject_id = _optional_id(db, user_id, "learning_subjects", payload.get("subject_id"), "Subject")
    goal_id = _optional_id(db, user_id, "learning_goals", payload.get("goal_id"), "Goal")
    before = payload.get("confidence_before")
    after = payload.get("confidence_after")
    db.execute(text("""
        INSERT INTO learning_study_sessions
          (public_id,user_id,subject_id,goal_id,title,method,duration_minutes,studied_at,
           confidence_before,confidence_after,notes,created_at,updated_at)
        VALUES (:public,:uid,:subject,:goal,:title,:method,:duration,:studied,:before,:after,:notes,:now,:now)
    """), {"public": public_id, "uid": user_id, "subject": subject_id, "goal": goal_id,
             "title": _clean(payload.get("title"), 200, required=True, label="Session title"),
             "method": method,
             "duration": _integer(payload.get("duration_minutes"), 1, 1440, label="Duration"),
             "studied": _date_epoch(payload.get("studied_on")) or now,
             "before": None if before in (None, "") else _integer(before, 1, 5, label="Starting confidence"),
             "after": None if after in (None, "") else _integer(after, 1, 5, label="Ending confidence"),
             "notes": _text(payload.get("notes"), 20000), "now": now})
    return public_id


def create_flashcard(db, user_id, payload):
    now = _now()
    public_id = _public_id()
    subject_id = _optional_id(db, user_id, "learning_subjects", payload.get("subject_id"), "Subject")
    front = _text(payload.get("front"), 10000)
    back = _text(payload.get("back"), 10000)
    if not front or not back:
        raise PublicInputError("Both sides of the flashcard are required.")
    db.execute(text("""
        INSERT INTO learning_flashcards
          (public_id,user_id,subject_id,front,back,hint,due_at,created_at,updated_at)
        VALUES (:public,:uid,:subject,:front,:back,:hint,:now,:now,:now)
    """), {"public": public_id, "uid": user_id, "subject": subject_id,
             "front": front, "back": back,
             "hint": _text(payload.get("hint"), 5000), "now": now})
    return public_id


def review_flashcard(db, user_id, flashcard_id, payload):
    rating = _clean(payload.get("rating"), 12)
    if rating not in REVIEW_RATINGS:
        raise PublicInputError("Choose Again, Hard, Good, or Easy.")
    card = db.execute(text("""
        SELECT id,interval_days FROM learning_flashcards WHERE id=:id AND user_id=:uid
    """), {"id": flashcard_id, "uid": user_id}).mappings().first()
    if not card:
        raise PublicPermissionError("That flashcard is not available.")
    current = int(card["interval_days"] or 0)
    intervals = {
        "again": 0,
        "hard": max(1, current),
        "good": 1 if current == 0 else max(2, round(current * 2.2)),
        "easy": 4 if current == 0 else max(4, round(current * 3.2)),
    }
    interval = intervals[rating]
    now = _now()
    due = now + (interval * 86400 if interval else 600)
    correct = 1 if rating in {"good", "easy"} else 0
    db.execute(text("""
        UPDATE learning_flashcards SET due_at=:due,interval_days=:interval,
          review_count=review_count+1,correct_count=correct_count+:correct,
          last_reviewed_at=:now,updated_at=:now WHERE id=:id AND user_id=:uid
    """), {"due": due, "interval": interval, "correct": correct,
             "now": now, "id": flashcard_id, "uid": user_id})
    db.execute(text("""
        INSERT INTO learning_flashcard_reviews
          (user_id,flashcard_id,rating,reviewed_at,next_due_at,interval_days)
        VALUES (:uid,:id,:rating,:now,:due,:interval)
    """), {"uid": user_id, "id": flashcard_id, "rating": rating,
             "now": now, "due": due, "interval": interval})
    return str(flashcard_id)


def create_question(db, user_id, payload):
    now = _now()
    public_id = _public_id()
    subject_id = _optional_id(db, user_id, "learning_subjects", payload.get("subject_id"), "Subject")
    prompt = _text(payload.get("prompt"), 10000)
    answer = _text(payload.get("expected_answer"), 10000)
    if not prompt or not answer:
        raise PublicInputError("A question and expected answer are required.")
    db.execute(text("""
        INSERT INTO learning_questions
          (public_id,user_id,subject_id,prompt,expected_answer,explanation,created_at,updated_at)
        VALUES (:public,:uid,:subject,:prompt,:answer,:explanation,:now,:now)
    """), {"public": public_id, "uid": user_id, "subject": subject_id,
             "prompt": prompt, "answer": answer,
             "explanation": _text(payload.get("explanation"), 10000), "now": now})
    return public_id


def record_test_attempt(db, user_id, question_id, payload):
    owned = db.execute(text(
        "SELECT id FROM learning_questions WHERE id=:id AND user_id=:uid"
    ), {"id": question_id, "uid": user_id}).scalar()
    if not owned:
        raise PublicPermissionError("That test question is not available.")
    score = _integer(payload.get("self_score"), 0, 1, label="Score")
    confidence = payload.get("confidence")
    db.execute(text("""
        INSERT INTO learning_test_attempts
          (user_id,question_id,answer,self_score,confidence,attempted_at)
        VALUES (:uid,:question,:answer,:score,:confidence,:now)
    """), {"uid": user_id, "question": question_id,
             "answer": _text(payload.get("answer"), 10000), "score": score,
             "confidence": None if confidence in (None, "") else _integer(confidence, 1, 5, label="Confidence"),
             "now": _now()})
    return str(question_id)


def create_reflection(db, user_id, payload):
    now = _now()
    public_id = _public_id()
    kind = _clean(payload.get("reflection_type", "reflection"), 20)
    if kind not in REFLECTION_TYPES:
        raise PublicInputError("Choose a valid reflection type.")
    subject_id = _optional_id(db, user_id, "learning_subjects", payload.get("subject_id"), "Subject")
    statement = _text(payload.get("statement"), 20000)
    if not statement:
        raise PublicInputError("Write the thought you want to remember.")
    db.execute(text("""
        INSERT INTO learning_reflections
          (public_id,user_id,subject_id,reflection_type,statement,evidence,next_step,created_at,updated_at)
        VALUES (:public,:uid,:subject,:kind,:statement,:evidence,:next,:now,:now)
    """), {"public": public_id, "uid": user_id, "subject": subject_id, "kind": kind,
             "statement": statement, "evidence": _text(payload.get("evidence"), 20000),
             "next": _text(payload.get("next_step"), 10000), "now": now})
    return public_id


def _insert_study_plan(db, user_id, values, *, scheduled_at, public_id, position, total):
    db.execute(text("""
        INSERT INTO learning_study_plans
          (public_id,user_id,subject_id,goal_id,title,method,status,scheduled_at,
           duration_minutes,definition_of_done,notes,recurrence_group_id,
           recurrence_frequency,recurrence_interval,recurrence_position,
           recurrence_total,created_at,updated_at)
        VALUES (:public,:uid,:subject,:goal,:title,:method,'planned',:scheduled,
          :duration,:done,:notes,:group_id,:frequency,:interval,:position,:total,:now,:now)
    """), {**values, "public": public_id, "uid": user_id,
             "scheduled": scheduled_at, "position": position, "total": total})


def create_study_plan(db, user_id, payload):
    now = _now()
    method = _clean(payload.get("method", "other"), 20)
    if method not in STUDY_METHODS:
        raise PublicInputError("Choose a valid study method.")
    frequency = _clean(payload.get("recurrence_frequency"), 16)
    if frequency and frequency not in RECURRENCE_FREQUENCIES:
        raise PublicInputError("Choose a valid repeat schedule.")
    if frequency:
        total = _integer(payload.get("recurrence_total", 1), 1, 52, label="Occurrences")
        interval = _integer(payload.get("recurrence_interval", 1), 1, 12, label="Repeat interval")
    else:
        total, interval = 1, 1
    scheduled = _datetime_epoch(payload.get("scheduled_at"))
    group_id = _public_id() if total > 1 else None
    first_public_id = _public_id()
    values = {
        "subject": _optional_id(db, user_id, "learning_subjects", payload.get("subject_id"), "Subject"),
        "goal": _optional_id(db, user_id, "learning_goals", payload.get("goal_id"), "Goal"),
        "title": _clean(payload.get("title"), 200, required=True, label="Study plan title"),
        "method": method,
        "duration": _integer(payload.get("duration_minutes"), 1, 1440, label="Duration"),
        "done": _text(payload.get("definition_of_done"), 10000),
        "notes": _text(payload.get("notes"), 20000),
        "group_id": group_id, "frequency": frequency or None,
        "interval": interval if frequency else None, "now": now,
    }
    for position in range(total):
        _insert_study_plan(
            db, user_id, values,
            scheduled_at=_advance_epoch(scheduled, frequency, interval, position) if frequency else scheduled,
            public_id=first_public_id if position == 0 else _public_id(),
            position=position + 1 if group_id else None, total=total if group_id else None,
        )
    return first_public_id


def update_study_plan(db, user_id, plan_id, payload):
    plan = db.execute(text(
        "SELECT * FROM learning_study_plans WHERE id=:id AND user_id=:uid"
    ), {"id": plan_id, "uid": user_id}).mappings().first()
    if not plan:
        raise PublicPermissionError("That study plan is not available.")
    status = _clean(payload.get("status", plan["status"]), 20)
    method = _clean(payload.get("method", plan["method"]), 20)
    if status not in PLAN_STATUSES:
        raise PublicInputError("Choose a valid plan status.")
    if status == "completed" and plan["status"] != "completed":
        raise PublicInputError("Use Complete & log so this study appears in your learning history.")
    if method not in STUDY_METHODS:
        raise PublicInputError("Choose a valid study method.")
    scheduled = plan["scheduled_at"] if payload.get("scheduled_at") in (None, "") else _datetime_epoch(payload.get("scheduled_at"))
    duration = plan["duration_minutes"] if payload.get("duration_minutes") in (None, "") else _integer(payload.get("duration_minutes"), 1, 1440, label="Duration")
    db.execute(text("""
        UPDATE learning_study_plans SET title=:title,method=:method,status=:status,
          scheduled_at=:scheduled,duration_minutes=:duration,
          definition_of_done=:done,notes=:notes,updated_at=:now
        WHERE id=:id AND user_id=:uid
    """), {
        "title": _clean(payload.get("title", plan["title"]), 200, required=True, label="Study plan title"),
        "method": method, "status": status, "scheduled": scheduled, "duration": duration,
        "done": _text(payload.get("definition_of_done", plan["definition_of_done"]), 10000),
        "notes": _text(payload.get("notes", plan["notes"]), 20000),
        "now": _now(), "id": plan_id, "uid": user_id,
    })
    return str(plan_id)


def repeat_study_plan(db, user_id, plan_id, payload):
    """Turn one plan into a series or append dates to its existing series."""
    plan = db.execute(text(
        "SELECT * FROM learning_study_plans WHERE id=:id AND user_id=:uid"
    ), {"id": plan_id, "uid": user_id}).mappings().first()
    if not plan:
        raise PublicPermissionError("That study plan is not available.")
    frequency = _clean(payload.get("recurrence_frequency"), 16)
    if frequency not in RECURRENCE_FREQUENCIES:
        raise PublicInputError("Choose daily, weekly, or monthly repetition.")
    interval = _integer(
        payload.get("recurrence_interval", 1), 1, 12,
        label="Repeat interval",
    )
    additional = _integer(
        payload.get("additional_occurrences", 1), 1, 52,
        label="Additional dates",
    )
    now = _now()
    group_id = plan.get("recurrence_group_id") or _public_id()
    if plan.get("recurrence_group_id"):
        stats = db.execute(text("""
            SELECT COUNT(*) AS occurrence_count,
                   COALESCE(MAX(recurrence_position),0) AS last_position,
                   MAX(scheduled_at) AS last_scheduled_at
            FROM learning_study_plans
            WHERE user_id=:uid AND recurrence_group_id=:group_id
        """), {"uid": user_id, "group_id": group_id}).mappings().first()
        existing_count = int(stats["occurrence_count"] or 0)
        last_position = int(stats["last_position"] or existing_count)
        last_scheduled = int(stats["last_scheduled_at"] or plan["scheduled_at"])
    else:
        existing_count = 1
        last_position = 1
        last_scheduled = int(plan["scheduled_at"])

    new_total = last_position + additional
    db.execute(text("""
        UPDATE learning_study_plans
        SET recurrence_group_id=:group_id,
            recurrence_frequency=:frequency,
            recurrence_interval=:interval,
            recurrence_position=COALESCE(recurrence_position,1),
            recurrence_total=:total,updated_at=:now
        WHERE user_id=:uid AND (
          id=:id OR recurrence_group_id=:group_id
        )
    """), {
        "group_id": group_id, "frequency": frequency,
        "interval": interval, "total": new_total, "now": now,
        "uid": user_id, "id": plan_id,
    })
    values = {
        "subject": plan.get("subject_id"), "goal": plan.get("goal_id"),
        "title": plan["title"], "method": plan["method"],
        "duration": plan["duration_minutes"],
        "done": plan.get("definition_of_done"), "notes": plan.get("notes"),
        "group_id": group_id, "frequency": frequency,
        "interval": interval, "now": now,
    }
    for offset in range(1, additional + 1):
        _insert_study_plan(
            db, user_id, values,
            scheduled_at=_advance_epoch(
                last_scheduled, frequency, interval, offset,
            ),
            public_id=_public_id(),
            position=last_position + offset,
            total=new_total,
        )
    return str(plan_id)


def complete_study_plan(db, user_id, plan_id, payload):
    plan = db.execute(text(
        "SELECT * FROM learning_study_plans WHERE id=:id AND user_id=:uid FOR UPDATE"
    ), {"id": plan_id, "uid": user_id}).mappings().first()
    if not plan:
        raise PublicPermissionError("That study plan is not available.")
    if plan.get("completed_session_id"):
        return str(plan_id)
    duration = _integer(
        payload.get("duration_minutes") or plan["duration_minutes"], 1, 1440, label="Duration"
    )
    now = _now()
    session_public_id = _public_id()
    result = db.execute(text("""
        INSERT INTO learning_study_sessions
          (public_id,user_id,subject_id,goal_id,title,method,duration_minutes,studied_at,
           confidence_before,confidence_after,notes,created_at,updated_at)
        VALUES (:public,:uid,:subject,:goal,:title,:method,:duration,:studied,
          NULL,:confidence,:notes,:now,:now)
    """), {
        "public": session_public_id, "uid": user_id, "subject": plan["subject_id"],
        "goal": plan["goal_id"], "title": plan["title"], "method": plan["method"],
        "duration": duration, "studied": now,
        "confidence": None if payload.get("confidence_after") in (None, "") else _integer(payload.get("confidence_after"), 1, 5, label="Confidence"),
        "notes": _text(payload.get("notes") or plan["notes"], 20000), "now": now,
    })
    session_id = result.lastrowid
    db.execute(text("""
        UPDATE learning_study_plans SET status='completed',completed_session_id=:session,
          updated_at=:now WHERE id=:id AND user_id=:uid AND completed_session_id IS NULL
    """), {"session": session_id, "now": now, "id": plan_id, "uid": user_id})
    return str(plan_id)


def delete_study_plan(db, user_id, plan_id):
    owned = db.execute(text(
        "SELECT id FROM learning_study_plans WHERE id=:id AND user_id=:uid"
    ), {"id": plan_id, "uid": user_id}).scalar()
    if not owned:
        raise PublicPermissionError("That study plan is not available.")
    db.execute(text(
        "DELETE FROM learning_study_plans WHERE id=:id AND user_id=:uid"
    ), {"id": plan_id, "uid": user_id})
    return str(plan_id)


def _calendar_window(mode, requested_date=None):
    mode = mode if mode in CALENDAR_MODES else "month"
    try:
        reference = date.fromisoformat(str(requested_date)[:10]) if requested_date else date.today()
    except ValueError:
        reference = date.today()
    if mode == "week":
        start = reference - timedelta(days=reference.weekday())
        end = start + timedelta(days=6)
        previous = start - timedelta(days=7)
        following = start + timedelta(days=7)
        label = f"{start.strftime('%b %-d')} – {end.strftime('%b %-d, %Y')}"
    elif mode == "agenda":
        start = reference
        end = start + timedelta(days=29)
        previous = start - timedelta(days=30)
        following = start + timedelta(days=30)
        label = f"Next 30 days from {start.strftime('%b %-d, %Y')}"
    else:
        first = reference.replace(day=1)
        start = first - timedelta(days=first.weekday())
        month_end = reference.replace(day=calendar.monthrange(reference.year, reference.month)[1])
        end = month_end + timedelta(days=6 - month_end.weekday())
        previous = (first - timedelta(days=1)).replace(day=1)
        next_month = month_end + timedelta(days=1)
        following = next_month.replace(day=1)
        label = reference.strftime("%B %Y")
    start_epoch = int(time.mktime(datetime.combine(start, datetime.min.time()).timetuple()))
    end_epoch = int(time.mktime(datetime.combine(end + timedelta(days=1), datetime.min.time()).timetuple())) - 1
    return {
        "mode": mode, "reference": reference, "start": start, "end": end,
        "start_epoch": start_epoch, "end_epoch": end_epoch, "label": label,
        "previous": previous.isoformat(), "next": following.isoformat(),
    }


def _calendar_data(plans, mode, requested_date, creator_day_keys):
    window = _calendar_window(mode, requested_date)
    by_date = {}
    for plan in plans:
        moment = datetime.fromtimestamp(int(plan["scheduled_at"]))
        plan["date_key"] = moment.date().isoformat()
        plan["date_label"] = moment.strftime("%a, %b %-d")
        plan["time_label"] = moment.strftime("%-I:%M %p")
        plan["scheduled_input"] = moment.strftime("%Y-%m-%dT%H:%M")
        by_date.setdefault(plan["date_key"], []).append(plan)
    days = []
    cursor = window["start"]
    while cursor <= window["end"]:
        days.append({
            "date_key": cursor.isoformat(), "day_number": cursor.day,
            "month": cursor.strftime("%b"), "weekday": cursor.strftime("%a"),
            "is_today": cursor == date.today(),
            "is_current_month": cursor.month == window["reference"].month,
            "has_creator_work": cursor.isoformat() in creator_day_keys,
            "plans": by_date.get(cursor.isoformat(), []),
        })
        cursor += timedelta(days=1)
    return {
        "calendar_mode": window["mode"], "calendar_date": window["reference"].isoformat(),
        "calendar_label": window["label"], "calendar_previous_date": window["previous"],
        "calendar_next_date": window["next"], "calendar_days": days,
        "calendar_start_epoch": window["start_epoch"], "calendar_end_epoch": window["end_epoch"],
        "creator_day_keys": sorted(creator_day_keys),
        "creator_days_count": len(creator_day_keys),
    }


def _learning_capacity_summary(db, user_id, workspace, reference):
    """Summarize the study week containing the calendar's selected date."""
    if not workspace:
        return None
    capacity_start = reference - timedelta(days=reference.weekday())
    capacity_end = capacity_start + timedelta(days=7)
    start_epoch = int(time.mktime(
        datetime.combine(capacity_start, datetime.min.time()).timetuple()
    ))
    end_epoch = int(time.mktime(
        datetime.combine(capacity_end, datetime.min.time()).timetuple()
    ))
    allocated_minutes = int(db.execute(text("""
        SELECT COALESCE(SUM(duration_minutes),0)
        FROM learning_study_plans
        WHERE user_id=:uid AND scheduled_at>=:start AND scheduled_at<:end
          AND status NOT IN ('skipped','cancelled')
    """), {
        "uid": user_id, "start": start_epoch, "end": end_epoch,
    }).scalar() or 0)
    capacity_minutes = int(workspace.get("weekly_capacity_hours") or 0) * 60
    remaining_minutes = capacity_minutes - allocated_minutes
    return {
        "period_label": (
            f"{capacity_start.strftime('%b %-d')} to "
            f"{(capacity_end - timedelta(days=1)).strftime('%b %-d')}"
        ),
        "capacity_hours": capacity_minutes / 60,
        "allocated_hours": allocated_minutes / 60,
        "remaining_hours": max(0, remaining_minutes) / 60,
        "overage_hours": abs(min(0, remaining_minutes)) / 60,
        "is_over": remaining_minutes < 0,
    }


def _creator_day_keys(db, user_id, start_epoch, end_epoch):
    table_count = int(db.execute(text("""
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE()
          AND table_name IN ('creator_streams','creator_projects')
    """)).scalar() or 0)
    if table_count != 2:
        return set()
    timestamps = [row[0] for row in db.execute(text("""
        SELECT scheduled_at FROM creator_streams
        WHERE user_id=:uid AND scheduled_at BETWEEN :start AND :end
          AND status!='cancelled'
        UNION ALL
        SELECT due_at FROM creator_projects
        WHERE user_id=:uid AND due_at BETWEEN :start AND :end
          AND status NOT IN ('published','archived')
    """), {"uid": user_id, "start": start_epoch, "end": end_epoch}).all()]
    return {
        datetime.fromtimestamp(int(value)).date().isoformat()
        for value in timestamps if value
    }


def rotate_calendar_feed(db, user_id):
    now = _now()
    token = secrets.token_urlsafe(36)
    db.execute(text("""
        INSERT INTO learning_calendar_feeds (user_id,token,created_at,updated_at)
        VALUES (:uid,:token,:now,:now)
        ON DUPLICATE KEY UPDATE token=:token,updated_at=:now
    """), {"uid": user_id, "token": token, "now": now})
    return token


def calendar_feed_owner(db, token):
    return db.execute(text(
        "SELECT user_id FROM learning_calendar_feeds WHERE token=:token"
    ), {"token": _clean(token, 96)}).scalar()


def _ics_escape(value):
    return str(value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def render_calendar_feed(db, user_id):
    plans = _rows(db, """
        SELECT * FROM learning_study_plans WHERE user_id=:uid AND status='planned'
        ORDER BY scheduled_at
    """, {"uid": user_id})
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//QuestLog//LearningOS//EN", "CALSCALE:GREGORIAN"]
    for plan in plans:
        start = datetime.fromtimestamp(int(plan["scheduled_at"]), timezone.utc)
        end = start + timedelta(minutes=int(plan["duration_minutes"]))
        lines.extend([
            "BEGIN:VEVENT", f"UID:learning-{plan['public_id']}@questlog.casual-heroes.com",
            f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
            f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}", f"DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}",
            f"SUMMARY:{_ics_escape(plan['title'])}",
            f"DESCRIPTION:{_ics_escape(plan['definition_of_done'] or plan['notes'])}", "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _rows(db, statement, values):
    return [dict(row) for row in db.execute(text(statement), values).mappings().all()]


def load_dashboard(db, user_id, *, calendar_mode="month", calendar_date=None):
    # These are the baseline organization requested for LearningOS, not sample
    # content. Keep the set present for every authorized learner while allowing
    # any number of custom subjects alongside it.
    create_starter_subjects(db, user_id)
    now = _now()
    workspace = db.execute(text(
        "SELECT * FROM learning_workspaces WHERE user_id=:uid"
    ), {"uid": user_id}).mappings().first()
    subjects = _rows(db, """
        SELECT * FROM learning_subjects WHERE user_id=:uid AND status!='archived'
        ORDER BY status='active' DESC,updated_at DESC
    """, {"uid": user_id})
    subject_names = {row["id"]: row["title"] for row in subjects}
    goals = _rows(db, """
        SELECT * FROM learning_goals WHERE user_id=:uid AND status!='archived'
        ORDER BY status='active' DESC,target_date IS NULL,target_date,updated_at DESC
    """, {"uid": user_id})
    notes = _rows(db, """
        SELECT * FROM learning_notes WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 50
    """, {"uid": user_id})
    sessions = _rows(db, """
        SELECT * FROM learning_study_sessions WHERE user_id=:uid ORDER BY studied_at DESC LIMIT 50
    """, {"uid": user_id})
    flashcards = _rows(db, """
        SELECT * FROM learning_flashcards WHERE user_id=:uid ORDER BY due_at,updated_at DESC LIMIT 100
    """, {"uid": user_id})
    questions = _rows(db, """
        SELECT q.*,
          (SELECT COUNT(*) FROM learning_test_attempts a WHERE a.user_id=:uid AND a.question_id=q.id) attempt_count,
          (SELECT COALESCE(SUM(a.self_score),0) FROM learning_test_attempts a WHERE a.user_id=:uid AND a.question_id=q.id) correct_count
        FROM learning_questions q WHERE q.user_id=:uid ORDER BY q.updated_at DESC LIMIT 100
    """, {"uid": user_id})
    reflections = _rows(db, """
        SELECT * FROM learning_reflections WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 50
    """, {"uid": user_id})
    calendar_window = _calendar_window(calendar_mode, calendar_date)
    plans = _rows(db, """
        SELECT * FROM learning_study_plans
        WHERE user_id=:uid AND scheduled_at BETWEEN :start AND :end
        ORDER BY scheduled_at
    """, {"uid": user_id, "start": calendar_window["start_epoch"],
           "end": calendar_window["end_epoch"]})
    upcoming_plans = _rows(db, """
        SELECT * FROM learning_study_plans
        WHERE user_id=:uid AND status='planned' AND scheduled_at>=:now
        ORDER BY scheduled_at LIMIT 8
    """, {"uid": user_id, "now": now})
    calendar_feed = db.execute(text(
        "SELECT token FROM learning_calendar_feeds WHERE user_id=:uid"
    ), {"uid": user_id}).mappings().first()
    for collection in (goals, notes, sessions, flashcards, questions, reflections, plans, upcoming_plans):
        for row in collection:
            row["subject_title"] = subject_names.get(row.get("subject_id"), "General")
    for card in flashcards:
        card["is_due"] = int(card.get("due_at") or 0) <= now
    for plan in upcoming_plans:
        moment = datetime.fromtimestamp(int(plan["scheduled_at"]))
        plan["scheduled_label"] = moment.strftime("%a, %b %-d at %-I:%M %p")
    week_start = now - 7 * 86400
    minutes_week = int(db.execute(text("""
        SELECT COALESCE(SUM(duration_minutes),0) FROM learning_study_sessions
        WHERE user_id=:uid AND studied_at>=:start
    """), {"uid": user_id, "start": week_start}).scalar() or 0)
    attempted = int(db.execute(text("""
        SELECT COUNT(*) FROM learning_test_attempts WHERE user_id=:uid AND attempted_at>=:start
    """), {"uid": user_id, "start": week_start}).scalar() or 0)
    correct = int(db.execute(text("""
        SELECT COALESCE(SUM(self_score),0) FROM learning_test_attempts
        WHERE user_id=:uid AND attempted_at>=:start
    """), {"uid": user_id, "start": week_start}).scalar() or 0)
    creator_day_keys = _creator_day_keys(
        db, user_id, calendar_window["start_epoch"], calendar_window["end_epoch"]
    )
    calendar_data = _calendar_data(plans, calendar_mode, calendar_date, creator_day_keys)
    capacity_summary = _learning_capacity_summary(
        db,
        user_id,
        dict(workspace) if workspace else None,
        calendar_window["reference"],
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "workspace": dict(workspace) if workspace else None,
        "subjects": subjects, "goals": goals, "notes": notes, "sessions": sessions,
        "flashcards": flashcards, "due_flashcards": [card for card in flashcards if card["is_due"]],
        "questions": questions, "reflections": reflections,
        "study_plans": plans, "upcoming_plans": upcoming_plans,
        "calendar_feed": dict(calendar_feed) if calendar_feed else None,
        "capacity_summary": capacity_summary,
        "focus_cycles": load_focus_cycles(db, user_id, domain="learning"),
        **calendar_data,
        "stats": {
            "active_subjects": sum(1 for row in subjects if row["status"] == "active"),
            "active_goals": sum(1 for row in goals if row["status"] == "active"),
            "study_minutes_week": minutes_week,
            "due_flashcards": sum(1 for row in flashcards if row["is_due"]),
            "test_accuracy": round((correct / attempted) * 100) if attempted else None,
            "test_attempts": attempted,
        },
    }


def export_learning_data(db, user_id):
    tables = (
        "learning_workspaces", "learning_subjects", "learning_goals", "learning_notes",
        "learning_study_sessions", "learning_flashcards", "learning_flashcard_reviews",
        "learning_questions", "learning_test_attempts", "learning_reflections",
        "learning_study_plans",
    )
    if cycle_schema_available(db, "learning"):
        tables += (
            "learning_focus_cycles", "learning_focus_checkins", "learning_focus_reviews",
        )
    return {
        "schema_version": SCHEMA_VERSION, "exported_at": _now(),
        "records": {table_name: _rows(
            db, f"SELECT * FROM {table_name} WHERE user_id=:uid", {"uid": user_id}
        ) for table_name in tables},
    }
