"""Player-authored context attached to existing QuestLog Journey sources.

Tracked game records remain authoritative for observed progress.  This module
stores only the human context a tracker cannot infer: the current goal, the
next intended action, and private notes.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
import unicodedata

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.public_errors import PublicInputError


logger = logging.getLogger(__name__)

TABLE_NAME = "web_journey_states"
SCHEMA_VERSION = "journey-state.v2"
SOURCE_SOULSLIKE = "soulslike_run"
GOAL_MAX_LENGTH = 300
NEXT_ACTION_MAX_LENGTH = 300
PRIVATE_NOTES_MAX_LENGTH = 4000
OBJECTIVE_TITLE_MAX_LENGTH = 300
OBJECTIVE_TYPES = frozenset({"session", "goal", "challenge"})
OBJECTIVE_ACTIONS = frozenset({
    "add", "queue", "complete_current", "complete_named", "make_next",
    "remove_queued",
})
OBJECTIVE_QUEUE_MAX_ITEMS = 50
OBJECTIVE_COMPLETED_MAX_ITEMS = 100
OBJECTIVE_JSON_MAX_BYTES = 64_000

DDL = f"""
CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    user_id INT NOT NULL,
    game_key VARCHAR(64) NOT NULL,
    source_type VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    source_id VARCHAR(100) CHARACTER SET utf8mb4
        COLLATE utf8mb4_bin NOT NULL,
    current_goal VARCHAR(300) NULL,
    next_action VARCHAR(300) NULL,
    current_objective_type VARCHAR(16) NOT NULL DEFAULT 'goal',
    next_objective_type VARCHAR(16) NOT NULL DEFAULT 'goal',
    objective_queue_json MEDIUMTEXT NULL,
    completed_objectives_json MEDIUMTEXT NULL,
    private_notes TEXT NULL,
    share_current_goal TINYINT(1) NOT NULL DEFAULT 0,
    share_next_action TINYINT(1) NOT NULL DEFAULT 0,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_web_journey_state_source (source_type, source_id),
    KEY idx_web_journey_state_owner (user_id, updated_at),
    KEY idx_web_journey_state_game (game_key, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

PLAN_COLUMNS = {
    "current_objective_type": (
        "VARCHAR(16) NOT NULL DEFAULT 'goal' AFTER next_action"
    ),
    "next_objective_type": (
        "VARCHAR(16) NOT NULL DEFAULT 'goal' AFTER current_objective_type"
    ),
    "objective_queue_json": "MEDIUMTEXT NULL AFTER next_objective_type",
    "completed_objectives_json": "MEDIUMTEXT NULL AFTER objective_queue_json",
}


class JourneyStateUnavailable(RuntimeError):
    """Raised when the additive schema is not installed or cannot be used."""


def ensure_schema(connection):
    connection.execute(text(DDL))
    existing = set(connection.execute(text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema=DATABASE() AND table_name=:table_name
    """), {"table_name": TABLE_NAME}).scalars())
    for column_name, definition in PLAN_COLUMNS.items():
        if column_name not in existing:
            connection.execute(text(
                f"ALTER TABLE {TABLE_NAME} ADD COLUMN {column_name} {definition}"
            ))


def journey_state_table_available(db):
    try:
        return bool(db.execute(text("""
            SELECT 1 FROM information_schema.tables
            WHERE table_schema=DATABASE() AND table_name=:table_name
            LIMIT 1
        """), {"table_name": TABLE_NAME}).scalar())
    except SQLAlchemyError:
        logger.warning("Journey-state schema check failed", exc_info=True)
        return False


def journey_plan_columns_available(db):
    try:
        found = set(db.execute(text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema=DATABASE() AND table_name=:table_name
              AND column_name IN (
                'current_objective_type', 'next_objective_type',
                'objective_queue_json', 'completed_objectives_json'
              )
        """), {"table_name": TABLE_NAME}).scalars())
    except SQLAlchemyError:
        logger.warning("Journey-plan schema check failed", exc_info=True)
        return False
    return found == set(PLAN_COLUMNS)


def normalize_plain_text(value, max_length):
    """Normalize bounded plain text while leaving output encoding to callers."""
    if value is None:
        return None
    value = unicodedata.normalize("NFC", str(value)).replace("\r\n", "\n")
    value = value.replace("\r", "\n")
    value = "".join(
        character for character in value
        if character in {"\n", "\t"}
        or not unicodedata.category(character).startswith("C")
    )
    value = value.strip()
    if len(value) > max_length:
        raise PublicInputError(f"Text must be {max_length} characters or fewer.")
    return value or None


def _strict_boolean(payload, key):
    value = payload.get(key, False)
    if not isinstance(value, bool):
        raise PublicInputError(f"{key} must be true or false.")
    return value


def _objective_type(value):
    value = str(value or "goal").strip().lower()
    if value not in OBJECTIVE_TYPES:
        raise PublicInputError("Objective type must be session, goal, or challenge.")
    return value


def _load_objective_list(raw, *, completed=False):
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        logger.warning("Ignoring malformed Journey objective JSON")
        return []
    if not isinstance(data, list):
        return []
    limit = OBJECTIVE_COMPLETED_MAX_ITEMS if completed else OBJECTIVE_QUEUE_MAX_ITEMS
    normalized = []
    for item in data[:limit]:
        if not isinstance(item, dict):
            continue
        try:
            title = normalize_plain_text(
                item.get("title"), OBJECTIVE_TITLE_MAX_LENGTH,
            )
            objective_type = _objective_type(item.get("type"))
        except ValueError:
            continue
        objective_id = str(item.get("id") or "")
        if not title or not objective_id.isascii() or not objective_id.isalnum():
            continue
        record = {
            "id": objective_id[:32],
            "title": title,
            "type": objective_type,
            "is_public": bool(item.get("is_public")),
        }
        if completed:
            try:
                record["completed_at"] = max(0, int(item.get("completed_at") or 0))
            except (TypeError, ValueError):
                record["completed_at"] = 0
        normalized.append(record)
    return normalized


def _dump_objective_list(items):
    encoded = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > OBJECTIVE_JSON_MAX_BYTES:
        raise PublicInputError("Journey objective data is too large.")
    return encoded


def validate_state_payload(payload):
    if not isinstance(payload, dict):
        raise PublicInputError("A JSON object is required.")
    return {
        "current_goal": normalize_plain_text(
            payload.get("current_goal"), GOAL_MAX_LENGTH,
        ),
        "next_action": normalize_plain_text(
            payload.get("next_action"), NEXT_ACTION_MAX_LENGTH,
        ),
        "current_objective_type": _objective_type(
            payload.get("current_objective_type")
        ),
        "next_objective_type": _objective_type(
            payload.get("next_objective_type")
        ),
        "private_notes": normalize_plain_text(
            payload.get("private_notes"), PRIVATE_NOTES_MAX_LENGTH,
        ),
        "share_current_goal": _strict_boolean(payload, "share_current_goal"),
        "share_next_action": _strict_boolean(payload, "share_next_action"),
    }


def _empty_state(*, available=True):
    return {
        "available": available,
        "current_goal": None,
        "next_action": None,
        "current_objective_type": "goal",
        "next_objective_type": "goal",
        "quest_queue": [],
        "completed_objectives": [],
        "private_notes": None,
        "share_current_goal": False,
        "share_next_action": False,
        "updated_at": None,
    }


def load_journey_state(
    db, *, source_type, source_id, owner_user_id, is_owner=False, lock=False,
):
    """Load state with field-level privacy for an already-authorized source."""
    if not journey_state_table_available(db):
        return _empty_state(available=False)
    has_plan = journey_plan_columns_available(db)
    plan_select = """
                   , current_objective_type, next_objective_type,
                   objective_queue_json, completed_objectives_json
    """ if has_plan else ""
    lock_clause = " FOR UPDATE" if lock and db.bind.dialect.name != "sqlite" else ""
    try:
        row = db.execute(text(f"""
            SELECT current_goal, next_action, private_notes,
                   share_current_goal, share_next_action, updated_at
                   {plan_select}
            FROM {TABLE_NAME}
            WHERE source_type=:source_type AND source_id=:source_id
              AND user_id=:owner_user_id
            LIMIT 1{lock_clause}
        """), {
            "source_type": source_type,
            "source_id": source_id,
            "owner_user_id": owner_user_id,
        }).mappings().first()
    except SQLAlchemyError as exc:
        # This query binds an internal run capability. Never log driver SQL,
        # parameters or exception values when surfacing an unavailable read.
        logger.warning("Journey-state read unavailable type=%s", type(exc).__name__)
        return _empty_state(available=False)

    if not row:
        return _empty_state()
    queue = _load_objective_list(
        row.get("objective_queue_json") if has_plan else None,
    )
    completed = _load_objective_list(
        row.get("completed_objectives_json") if has_plan else None,
        completed=True,
    )
    if is_owner:
        return {
            "available": True,
            "current_goal": row.get("current_goal"),
            "next_action": row.get("next_action"),
            "current_objective_type": (
                row.get("current_objective_type") if has_plan else "goal"
            ) or "goal",
            "next_objective_type": (
                row.get("next_objective_type") if has_plan else "goal"
            ) or "goal",
            "quest_queue": queue,
            "completed_objectives": completed,
            "private_notes": row.get("private_notes"),
            "share_current_goal": bool(row.get("share_current_goal")),
            "share_next_action": bool(row.get("share_next_action")),
            "updated_at": row.get("updated_at"),
        }
    return {
        "available": True,
        "current_goal": (
            row.get("current_goal") if row.get("share_current_goal") else None
        ),
        "next_action": (
            row.get("next_action") if row.get("share_next_action") else None
        ),
        "current_objective_type": (
            (row.get("current_objective_type") if has_plan else "goal")
            if row.get("share_current_goal") else "goal"
        ) or "goal",
        "next_objective_type": (
            (row.get("next_objective_type") if has_plan else "goal")
            if row.get("share_next_action") else "goal"
        ) or "goal",
        "quest_queue": [item for item in queue if item["is_public"]],
        "completed_objectives": [
            item for item in completed if item["is_public"]
        ],
        "private_notes": None,
        "share_current_goal": False,
        "share_next_action": False,
        "updated_at": row.get("updated_at"),
    }


def save_owned_soulslike_state(db, *, user_id, token, payload):
    """Verify source ownership and replace the editable state atomically."""
    state = validate_state_payload(payload)
    source = db.execute(text("""
        SELECT id, game, session_token FROM sl_collection_sessions
        WHERE session_token=:token AND user_id=:user_id
          AND COALESCE(is_archived, 0) != 2
        LIMIT 1 FOR UPDATE
    """), {"token": token, "user_id": user_id}).mappings().first()
    if not source:
        return None
    if not journey_state_table_available(db):
        raise JourneyStateUnavailable
    has_plan = journey_plan_columns_available(db)

    now = int(time.time())
    try:
        plan_insert_columns = (
            ", current_objective_type, next_objective_type"
            if has_plan else ""
        )
        plan_insert_values = (
            ", :current_objective_type, :next_objective_type"
            if has_plan else ""
        )
        plan_update = (
            ", current_objective_type=VALUES(current_objective_type), "
            "next_objective_type=VALUES(next_objective_type)"
            if has_plan else ""
        )
        db.execute(text(f"""
            INSERT INTO {TABLE_NAME}
                (user_id, game_key, source_type, source_id, current_goal,
                 next_action, private_notes, share_current_goal,
                 share_next_action, created_at, updated_at
                 {plan_insert_columns})
            VALUES
                (:user_id, :game_key, :source_type, :source_id, :current_goal,
                 :next_action, :private_notes, :share_current_goal,
                 :share_next_action, :created_at, :updated_at
                 {plan_insert_values})
            ON DUPLICATE KEY UPDATE
                user_id=VALUES(user_id), game_key=VALUES(game_key),
                current_goal=VALUES(current_goal),
                next_action=VALUES(next_action),
                private_notes=VALUES(private_notes),
                share_current_goal=VALUES(share_current_goal),
                share_next_action=VALUES(share_next_action),
                {plan_update.lstrip(', ') if plan_update else 'id=id'},
                updated_at=VALUES(updated_at)
        """), {
            "user_id": user_id,
            "game_key": str(source.get("game") or "unknown")[:64],
            "source_type": SOURCE_SOULSLIKE,
            # Preserve the source table's canonical token casing. The legacy
            # source column is case-insensitive, while this table deliberately
            # prevents ambiguous case-variant bindings.
            "source_id": source.get("session_token") or token,
            "created_at": now,
            "updated_at": now,
            **state,
        })
    except SQLAlchemyError as exc:
        raise JourneyStateUnavailable from exc
    return {"available": True, "updated_at": now, **state}


def mutate_owned_soulslike_plan(db, *, user_id, token, payload, allow_visibility_edit=False):
    """Apply one bounded objective transition to an owned Journey."""
    if not isinstance(payload, dict):
        raise PublicInputError("A JSON object is required.")
    action = str(payload.get("action") or "").strip().lower()
    if action not in OBJECTIVE_ACTIONS and not (allow_visibility_edit and action == "set_visibility"):
        raise PublicInputError("Unknown Journey objective action.")

    source = db.execute(text("""
        SELECT id, game, session_token FROM sl_collection_sessions
        WHERE session_token=:token AND user_id=:user_id
          AND COALESCE(is_archived, 0) != 2
        LIMIT 1 FOR UPDATE
    """), {"token": token, "user_id": user_id}).mappings().first()
    if not source:
        return None
    if not journey_state_table_available(db) or not journey_plan_columns_available(db):
        raise JourneyStateUnavailable

    now = int(time.time())
    source_id = source.get("session_token") or token
    try:
        db.execute(text(f"""
            INSERT IGNORE INTO {TABLE_NAME}
                (user_id, game_key, source_type, source_id, created_at, updated_at)
            VALUES
                (:user_id, :game_key, :source_type, :source_id, :now, :now)
        """), {
            "user_id": user_id,
            "game_key": str(source.get("game") or "unknown")[:64],
            "source_type": SOURCE_SOULSLIKE,
            "source_id": source_id,
            "now": now,
        })
        row = db.execute(text(f"""
            SELECT current_goal, next_action, current_objective_type,
                   next_objective_type, objective_queue_json,
                   completed_objectives_json, private_notes,
                   share_current_goal, share_next_action
            FROM {TABLE_NAME}
            WHERE source_type=:source_type AND source_id=:source_id
              AND user_id=:user_id
            LIMIT 1 FOR UPDATE
        """), {
            "source_type": SOURCE_SOULSLIKE,
            "source_id": source_id,
            "user_id": user_id,
        }).mappings().first()
    except SQLAlchemyError as exc:
        raise JourneyStateUnavailable from exc
    if not row:
        raise JourneyStateUnavailable

    current_goal = row.get("current_goal")
    next_action = row.get("next_action")
    current_type = row.get("current_objective_type") or "goal"
    next_type = row.get("next_objective_type") or "goal"
    share_current = bool(row.get("share_current_goal"))
    share_next = bool(row.get("share_next_action"))
    queue = _load_objective_list(row.get("objective_queue_json"))
    completed = _load_objective_list(
        row.get("completed_objectives_json"), completed=True,
    )

    if action in {"add", "queue"}:
        title = normalize_plain_text(
            payload.get("title"), OBJECTIVE_TITLE_MAX_LENGTH,
        )
        if not title:
            raise PublicInputError("Objective title is required.")
        objective_type = _objective_type(payload.get("objective_type"))
        is_public = _strict_boolean(payload, "is_public")
        if action == "queue":
            already_planned = (
                title in {current_goal, next_action}
                or any(item["title"] == title for item in queue)
            )
            if not already_planned and len(queue) >= OBJECTIVE_QUEUE_MAX_ITEMS:
                raise PublicInputError("Quest Queue can contain at most 50 objectives.")
            if not already_planned:
                queue.append({
                    "id": secrets.token_hex(8),
                    "title": title,
                    "type": objective_type,
                    "is_public": is_public,
                })
        elif not current_goal:
            current_goal, current_type, share_current = (
                title, objective_type, is_public,
            )
        elif not next_action:
            next_action, next_type, share_next = title, objective_type, is_public
        else:
            if len(queue) >= OBJECTIVE_QUEUE_MAX_ITEMS:
                raise PublicInputError("Quest Queue can contain at most 50 objectives.")
            queue.append({
                "id": secrets.token_hex(8),
                "title": title,
                "type": objective_type,
                "is_public": is_public,
            })
    elif action == "complete_current":
        if not current_goal:
            raise PublicInputError("There is no Current Objective to complete.")
        completed.insert(0, {
            "id": secrets.token_hex(8),
            "title": current_goal,
            "type": _objective_type(current_type),
            "is_public": share_current,
            "completed_at": now,
        })
        completed = completed[:OBJECTIVE_COMPLETED_MAX_ITEMS]
        current_goal, current_type, share_current = (
            next_action, next_type, share_next,
        )
        if queue:
            promoted = queue.pop(0)
            next_action = promoted["title"]
            next_type = promoted["type"]
            share_next = promoted["is_public"]
        else:
            next_action, next_type, share_next = None, "goal", False
        if not current_goal:
            current_type, share_current = "goal", False
    elif action == "complete_named":
        title = normalize_plain_text(
            payload.get("title"), OBJECTIVE_TITLE_MAX_LENGTH,
        )
        if not title:
            raise PublicInputError("Objective title is required.")
        objective_type = _objective_type(payload.get("objective_type"))
        is_public = _strict_boolean(payload, "is_public")
        if current_goal == title:
            objective_type, is_public = current_type, share_current
            current_goal, current_type, share_current = (
                next_action, next_type, share_next,
            )
            if queue:
                promoted = queue.pop(0)
                next_action = promoted["title"]
                next_type = promoted["type"]
                share_next = promoted["is_public"]
            else:
                next_action, next_type, share_next = None, "goal", False
        elif next_action == title:
            objective_type, is_public = next_type, share_next
            if queue:
                promoted = queue.pop(0)
                next_action = promoted["title"]
                next_type = promoted["type"]
                share_next = promoted["is_public"]
            else:
                next_action, next_type, share_next = None, "goal", False
        else:
            queued_index = next((
                index for index, item in enumerate(queue)
                if item["title"] == title
            ), None)
            if queued_index is not None:
                selected = queue.pop(queued_index)
                objective_type = selected["type"]
                is_public = selected["is_public"]
        if not any(item["title"] == title for item in completed):
            completed.insert(0, {
                "id": secrets.token_hex(8), "title": title,
                "type": _objective_type(objective_type),
                "is_public": bool(is_public), "completed_at": now,
            })
        completed = completed[:OBJECTIVE_COMPLETED_MAX_ITEMS]
        if not current_goal:
            current_type, share_current = "goal", False
    elif action == "set_visibility":
        objective_id = payload.get("objective_id")
        item = next((entry for entry in (*queue, *completed) if entry["id"] == objective_id), None)
        if item is None:
            raise PublicInputError("Objective was not found.")
        item["is_public"] = _strict_boolean(payload, "is_public")
    else:
        objective_id = str(payload.get("objective_id") or "")
        if not objective_id or not objective_id.isascii() or not objective_id.isalnum():
            raise PublicInputError("A valid queued objective is required.")
        index = next((
            idx for idx, item in enumerate(queue)
            if item["id"] == objective_id
        ), None)
        if index is None:
            raise PublicInputError("Queued objective was not found.")
        selected = queue.pop(index)
        if action == "make_next":
            if next_action:
                queue.insert(0, {
                    "id": secrets.token_hex(8),
                    "title": next_action,
                    "type": _objective_type(next_type),
                    "is_public": share_next,
                })
            next_action = selected["title"]
            next_type = selected["type"]
            share_next = selected["is_public"]

    try:
        db.execute(text(f"""
            UPDATE {TABLE_NAME}
            SET current_goal=:current_goal, next_action=:next_action,
                current_objective_type=:current_type,
                next_objective_type=:next_type,
                objective_queue_json=:queue_json,
                completed_objectives_json=:completed_json,
                share_current_goal=:share_current,
                share_next_action=:share_next,
                updated_at=:updated_at
            WHERE source_type=:source_type AND source_id=:source_id
              AND user_id=:user_id
        """), {
            "current_goal": current_goal,
            "next_action": next_action,
            "current_type": current_type,
            "next_type": next_type,
            "queue_json": _dump_objective_list(queue),
            "completed_json": _dump_objective_list(completed),
            "share_current": int(share_current),
            "share_next": int(share_next),
            "updated_at": now,
            "source_type": SOURCE_SOULSLIKE,
            "source_id": source_id,
            "user_id": user_id,
        })
    except SQLAlchemyError as exc:
        raise JourneyStateUnavailable from exc

    return {
        "available": True,
        "current_goal": current_goal,
        "next_action": next_action,
        "current_objective_type": current_type,
        "next_objective_type": next_type,
        "quest_queue": queue,
        "completed_objectives": completed,
        "private_notes": row.get("private_notes"),
        "share_current_goal": share_current,
        "share_next_action": share_next,
        "updated_at": now,
    }


def delete_owned_journey_state(db, *, user_id, source_type, source_id):
    """Delete private/player-authored state without touching tracker evidence."""
    if not journey_state_table_available(db):
        return False
    result = db.execute(text(f"""
        DELETE FROM {TABLE_NAME}
        WHERE user_id=:user_id AND source_type=:source_type
          AND source_id=:source_id
    """), {
        "user_id": user_id,
        "source_type": source_type,
        "source_id": source_id,
    })
    return bool(result.rowcount)
