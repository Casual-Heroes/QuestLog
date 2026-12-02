"""Reusable player-state bridge between wiki records and QuestLog Journeys."""

from __future__ import annotations

import time

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.public_errors import PublicInputError
from app.journeys.state import (
    JourneyStateUnavailable,
    load_journey_state,
    mutate_owned_soulslike_plan,
    normalize_plain_text,
    save_owned_soulslike_state,
)


PLAYER_RECORD_STATES = frozenset({
    "saved", "planned", "active", "completed", "failed", "skipped",
    "collected",
})
PLAYER_RECORD_ACTIONS = frozenset({
    "save", "current", "up_next", "checklist", "complete", "collected",
    "set_state", "remove",
})


def owned_game_journeys(db, *, user_id, game_id, limit=50):
    """Return active owned Journeys for one game, newest first."""
    try:
        rows = db.execute(text("""
            SELECT session_token, build_name, build_id, started_at
            FROM sl_collection_sessions
            WHERE user_id=:user_id AND game=:game_id
              AND COALESCE(is_archived, 0) != 2 AND ended_at IS NULL
            ORDER BY started_at DESC LIMIT :limit
        """), {
            "user_id": user_id,
            "game_id": game_id,
            "limit": max(1, min(int(limit), 100)),
        }).mappings().all()
    except SQLAlchemyError:
        return []
    return [{
        "token": str(row["session_token"]),
        "name": str(row.get("build_name") or "Untitled Journey"),
        "build_id": row.get("build_id"),
    } for row in rows]


def player_record_rows(db, *, user_id, game_id, stable_id=None, limit=50):
    """Load private record state after the caller has authenticated the owner."""
    stable_clause = "AND p.stable_id=:stable_id" if stable_id else ""
    params = {
        "user_id": user_id,
        "game_id": game_id,
        "stable_id": stable_id,
        "limit": max(1, min(int(limit), 100)),
    }
    try:
        rows = db.execute(text(f"""
            SELECT p.stable_id, p.journey_token, p.record_state, p.purpose,
                   p.personal_note, p.is_current_objective, p.is_up_next,
                   p.is_checklist, p.connected_build_id, p.updated_at,
                   s.build_name AS journey_name
            FROM sl_wiki_player_records p
            LEFT JOIN sl_collection_sessions s
              ON s.session_token=p.journey_token AND s.user_id=p.user_id
            WHERE p.user_id=:user_id AND p.game_id=:game_id
              {stable_clause}
            ORDER BY p.updated_at DESC LIMIT :limit
        """), params).mappings().all()
    except SQLAlchemyError:
        return []
    return [dict(row) for row in rows]


def delete_owned_journey_records(db, *, user_id, journey_token):
    """Delete private wiki context when its owned Journey is deleted."""
    try:
        available = db.execute(text("""
            SELECT 1 FROM information_schema.tables
            WHERE table_schema=DATABASE()
              AND table_name='sl_wiki_player_records' LIMIT 1
        """)).scalar()
        if not available:
            return 0
        result = db.execute(text("""
            DELETE FROM sl_wiki_player_records
            WHERE user_id=:user_id AND journey_token=:journey_token
        """), {
            "user_id": user_id, "journey_token": journey_token,
        })
        return int(result.rowcount or 0)
    except SQLAlchemyError:
        return 0


def _journey_state_payload(state):
    return {
        "current_goal": state.get("current_goal"),
        "next_action": state.get("next_action"),
        "current_objective_type": state.get("current_objective_type") or "goal",
        "next_objective_type": state.get("next_objective_type") or "goal",
        "private_notes": state.get("private_notes"),
        "share_current_goal": bool(state.get("share_current_goal")),
        "share_next_action": bool(state.get("share_next_action")),
    }


def apply_player_record_action(
    db, *, user_id, game_id, stable_id, label, payload,
):
    """Apply one bounded record action and synchronize Journey continuation."""
    if not isinstance(payload, dict):
        raise PublicInputError("A record action is required.")
    action = str(payload.get("action") or "save").strip().casefold()
    if action not in PLAYER_RECORD_ACTIONS:
        raise PublicInputError("That record action is not supported.")
    journey_token = str(payload.get("journey_token") or "").strip()[:100]
    purpose = normalize_plain_text(payload.get("purpose"), 300)
    personal_note = normalize_plain_text(payload.get("personal_note"), 4000)
    connected_build_id = payload.get("connected_build_id")
    if connected_build_id in (None, ""):
        connected_build_id = None
    else:
        try:
            connected_build_id = max(1, min(int(connected_build_id), 2 ** 63 - 1))
        except (TypeError, ValueError) as exc:
            raise PublicInputError("Choose a valid build.") from exc

    needs_journey = action in {"current", "up_next", "checklist"}
    journey = None
    if journey_token:
        journey = db.execute(text("""
            SELECT session_token, build_name FROM sl_collection_sessions
            WHERE session_token=:token AND user_id=:user_id AND game=:game_id
              AND COALESCE(is_archived, 0) != 2 AND ended_at IS NULL
            LIMIT 1 FOR UPDATE
        """), {
            "token": journey_token,
            "user_id": user_id,
            "game_id": game_id,
        }).mappings().first()
        if not journey:
            raise PublicInputError("Choose an active Journey you own.")
    elif needs_journey:
        raise PublicInputError("Choose a Journey for that action.")

    if connected_build_id is not None:
        build_exists = db.execute(text("""
            SELECT 1 FROM sl_wiki_builds
            WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
            LIMIT 1
        """), {
            "build_id": connected_build_id,
            "user_id": user_id,
            "game_id": game_id,
        }).scalar()
        if not build_exists:
            raise PublicInputError("Choose a build you own.")

    if action == "remove":
        db.execute(text("""
            DELETE FROM sl_wiki_player_records
            WHERE user_id=:user_id AND game_id=:game_id
              AND stable_id=:stable_id AND journey_token=:journey_token
        """), {
            "user_id": user_id, "game_id": game_id,
            "stable_id": stable_id, "journey_token": journey_token,
        })
        return {"action": action, "journey_token": journey_token}

    if action == "set_state":
        record_state = str(payload.get("record_state") or "").casefold()
        if record_state not in PLAYER_RECORD_STATES:
            raise PublicInputError("Choose a valid progress state.")
    else:
        record_state = {
            "save": "saved", "current": "active", "up_next": "planned",
            "checklist": "planned", "complete": "completed",
            "collected": "collected",
        }[action]

    is_current = int(action == "current")
    is_up_next = int(action == "up_next")
    is_checklist = int(action == "checklist")
    now = int(time.time())

    if journey_token and is_current:
        db.execute(text("""
            UPDATE sl_wiki_player_records SET is_current_objective=0
            WHERE user_id=:user_id AND game_id=:game_id
              AND journey_token=:journey_token
        """), {
            "user_id": user_id, "game_id": game_id,
            "journey_token": journey_token,
        })
    if journey_token and is_up_next:
        db.execute(text("""
            UPDATE sl_wiki_player_records SET is_up_next=0
            WHERE user_id=:user_id AND game_id=:game_id
              AND journey_token=:journey_token
        """), {
            "user_id": user_id, "game_id": game_id,
            "journey_token": journey_token,
        })

    db.execute(text("""
        INSERT INTO sl_wiki_player_records
            (user_id, game_id, stable_id, journey_token, record_state,
             purpose, personal_note, is_current_objective, is_up_next,
             is_checklist, connected_build_id, created_at, updated_at)
        VALUES
            (:user_id, :game_id, :stable_id, :journey_token, :record_state,
             :purpose, :personal_note, :is_current, :is_up_next,
             :is_checklist, :connected_build_id, :now, :now)
        ON DUPLICATE KEY UPDATE
            record_state=VALUES(record_state), purpose=VALUES(purpose),
            personal_note=VALUES(personal_note),
            is_current_objective=VALUES(is_current_objective),
            is_up_next=VALUES(is_up_next), is_checklist=VALUES(is_checklist),
            connected_build_id=VALUES(connected_build_id),
            updated_at=VALUES(updated_at)
    """), {
        "user_id": user_id, "game_id": game_id, "stable_id": stable_id,
        "journey_token": journey_token, "record_state": record_state,
        "purpose": purpose, "personal_note": personal_note,
        "is_current": is_current, "is_up_next": is_up_next,
        "is_checklist": is_checklist,
        "connected_build_id": connected_build_id, "now": now,
    })

    if journey and action in {"current", "up_next"}:
        state = load_journey_state(
            db, source_type="soulslike_run", source_id=journey_token,
            owner_user_id=user_id, is_owner=True,
        )
        if not state.get("available"):
            raise JourneyStateUnavailable
        state_payload = _journey_state_payload(state)
        if action == "current":
            state_payload["current_goal"] = label
            state_payload["current_objective_type"] = "goal"
            state_payload["share_current_goal"] = False
        else:
            state_payload["next_action"] = label
            state_payload["next_objective_type"] = "goal"
            state_payload["share_next_action"] = False
        saved = save_owned_soulslike_state(
            db, user_id=user_id, token=journey_token, payload=state_payload,
        )
        if saved is None:
            raise PublicInputError("Journey not found.")
    elif journey and action == "checklist":
        mutate_owned_soulslike_plan(
            db, user_id=user_id, token=journey_token,
            payload={
                "action": "queue", "title": label,
                "objective_type": "goal", "is_public": False,
            },
        )
    elif journey and action == "complete":
        mutate_owned_soulslike_plan(
            db, user_id=user_id, token=journey_token,
            payload={
                "action": "complete_named", "title": label,
                "objective_type": "goal", "is_public": False,
            },
        )
        db.execute(text("""
            UPDATE sl_wiki_player_records
            SET is_current_objective=0, is_up_next=0, updated_at=:now
            WHERE user_id=:user_id AND game_id=:game_id
              AND stable_id=:stable_id AND journey_token=:journey_token
        """), {
            "now": now, "user_id": user_id, "game_id": game_id,
            "stable_id": stable_id, "journey_token": journey_token,
        })

    return {
        "action": action, "record_state": record_state,
        "journey_token": journey_token, "updated_at": now,
    }
