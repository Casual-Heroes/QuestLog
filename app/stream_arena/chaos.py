"""Authoritative, mode-isolated Chaos meter rules for Stream Arena."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import time
import uuid

from sqlalchemy import text

from app.public_errors import PublicInputError
from .catalog import StreamArenaValidationError, normalize_arena_mode


DEFAULT_CHAOS_THRESHOLDS = {"souls": 500, "horror": 500}
DIRECT_SUPPORT_MULTIPLIER = Decimal("2.00")
HERO_ACTION_MULTIPLIER = Decimal("1.00")
MYSQL_UNSIGNED_BIGINT_MAX = (1 << 64) - 1

# Provisional server defaults. These remain configuration, not values supplied
# by overlays or viewers. They are deliberately not connected to free combat
# commands until the Hero Point redemption catalog is finalized.
CHAOS_ACTION_WEIGHTS = {
    "souls": {
        "cosmetic": 3,
        "attack": 10,
        "spell": 25,
        "curse": 25,
        "boss_challenge": 40,
    },
    "horror": {
        "cosmetic": 3,
        "sanity": 10,
        "scare": 15,
        "ritual": 25,
        "hunt": 40,
    },
}

CHAOS_WHEEL_CATALOG = {
    "souls": (
        {"key": "no_flask", "label": "No Flask", "duration_seconds": 60},
        {"key": "inverted_controls", "label": "Inverted Controls", "duration_seconds": 90},
        {"key": "chat_picks_weapon", "label": "Chat Picks the Weapon", "duration_seconds": 0},
        {"key": "one_hand_trial", "label": "One-Hand Trial", "duration_seconds": 60},
        {"key": "armorless_duel", "label": "Armorless Duel", "duration_seconds": 0},
        {"key": "boss_challenge", "label": "Boss Challenge", "duration_seconds": 0},
    ),
    "horror": (
        {"key": "lights_out", "label": "Lights Out", "duration_seconds": 60},
        {"key": "no_flashlight", "label": "No Flashlight", "duration_seconds": 90},
        {"key": "no_sprint", "label": "No Sprint", "duration_seconds": 60},
        {"key": "silent_survivor", "label": "Silent Survivor", "duration_seconds": 60},
        {"key": "hunt_begins", "label": "The Hunt Begins", "duration_seconds": 0},
        {"key": "one_hand_darkness", "label": "One Hand in the Dark", "duration_seconds": 60},
    ),
}


def _require_active_chaos_mode(db, session_id, mode):
    """Lock the session and fail if this meter is not the scene on air."""
    event_mode = normalize_arena_mode(mode)
    session = db.execute(text(
        "SELECT active_mode FROM web_stream_sessions WHERE id=:session_id FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    if not session:
        raise RuntimeError("Stream session was not found")
    if session["active_mode"] != event_mode:
        raise StreamArenaValidationError(
            "action_unavailable_in_current_mode",
            "Chaos event unavailable in current mode",
            status=409,
            details={
                "active_mode": session["active_mode"],
                "action_mode": event_mode,
            },
        )
    return event_mode


def calculate_chaos_points(base_points, multiplier=HERO_ACTION_MULTIPLIER):
    """Calculate bounded integer progress using deterministic half-up rounding."""
    try:
        base = int(base_points)
        factor = Decimal(str(multiplier))
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise PublicInputError("Chaos points and multiplier must be numeric") from exc
    if not 0 <= base <= 100000:
        raise PublicInputError("Chaos base points must be between 0 and 100000")
    if not Decimal("0.00") <= factor <= Decimal("10.00"):
        raise PublicInputError("Chaos multiplier must be between 0 and 10")
    return int((Decimal(base) * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def normalize_chaos_threshold(value):
    """Accept any positive whole-number goal supported by meter storage."""
    if isinstance(value, bool):
        raise PublicInputError("Chaos goal must be a positive whole number")
    raw = str(value if value is not None else "").strip()
    if not raw.isdigit():
        raise PublicInputError("Chaos goal must be a positive whole number")
    threshold = int(raw)
    if threshold < 1:
        raise PublicInputError("Chaos goal must be at least 1 point")
    if threshold > MYSQL_UNSIGNED_BIGINT_MAX:
        raise PublicInputError("Chaos goal is too large to store safely")
    return threshold


def choose_chaos_wheel_outcome(mode, session_id, cycle, event_id):
    """Choose one mode-specific outcome from an unpredictable server event ID."""
    event_mode = normalize_arena_mode(mode)
    outcomes = CHAOS_WHEEL_CATALOG[event_mode]
    digest = hashlib.sha256(
        f"{session_id}:{event_mode}:{cycle}:{event_id}".encode("utf-8")
    ).digest()
    return dict(outcomes[int.from_bytes(digest[:8], "big") % len(outcomes)])


def chaos_snapshot(rows, spins=None):
    """Return a stable two-mode public representation, including empty meters."""
    spin_by_mode = {}
    for row in spins or ():
        mode = str(row.get("mode") or "")
        if mode not in DEFAULT_CHAOS_THRESHOLDS:
            continue
        spin = dict(row)
        raw_effect = spin.pop("effect_json", None)
        try:
            spin["effect"] = json.loads(raw_effect or "{}")
        except (TypeError, ValueError):
            spin["effect"] = {}
        spin_by_mode[mode] = spin
    values = {}
    for row in rows or ():
        mode = str(row["mode"])
        if mode not in DEFAULT_CHAOS_THRESHOLDS:
            continue
        threshold = max(1, int(row["threshold_points"] or 1))
        current = min(threshold, max(0, int(row["current_points"] or 0)))
        values[mode] = {
            "mode": mode,
            "current_points": current,
            "current_points_text": str(current),
            "threshold_points": threshold,
            "threshold_points_text": str(threshold),
            "progress_percent": round((current / threshold) * 100, 2),
            "cycle": max(1, int(row["cycle"] or 1)),
            "status": str(row["status"] or "building"),
            "version": max(1, int(row["version"] or 1)),
            "triggered_at": row["triggered_at"],
            "wheel": spin_by_mode.get(mode),
        }
    for mode, threshold in DEFAULT_CHAOS_THRESHOLDS.items():
        values.setdefault(mode, {
            "mode": mode,
            "current_points": 0,
            "current_points_text": "0",
            "threshold_points": threshold,
            "threshold_points_text": str(threshold),
            "progress_percent": 0.0,
            "cycle": 1,
            "status": "building",
            "version": 1,
            "triggered_at": None,
            "wheel": spin_by_mode.get(mode),
        })
    return values


def _create_chaos_spin(db, session_id, mode, cycle, event_id, now):
    outcome = choose_chaos_wheel_outcome(mode, session_id, cycle, event_id)
    spin_id = uuid.uuid4().hex
    db.execute(text(
        "INSERT IGNORE INTO web_stream_chaos_spins "
        "(public_id, session_id, mode, cycle, outcome_key, outcome_label, "
        "effect_json, status, triggered_event_id, created_at) VALUES "
        "(:public_id, :session_id, :mode, :cycle, :outcome_key, :outcome_label, "
        ":effect_json, 'ready', :triggered_event_id, :now)"
    ), {
        "public_id": spin_id, "session_id": session_id, "mode": mode,
        "cycle": cycle, "outcome_key": outcome["key"],
        "outcome_label": outcome["label"],
        "effect_json": json.dumps(outcome, separators=(",", ":")),
        "triggered_event_id": event_id, "now": now,
    })
    row = db.execute(text(
        "SELECT public_id, mode, cycle, outcome_key, outcome_label, effect_json, "
        "status, created_at FROM web_stream_chaos_spins "
        "WHERE session_id=:session_id AND mode=:mode AND cycle=:cycle LIMIT 1"
    ), {"session_id": session_id, "mode": mode, "cycle": cycle}).mappings().first()
    if not row:
        raise RuntimeError("Chaos wheel outcome could not be created")
    result = dict(row)
    try:
        result["effect"] = json.loads(result.pop("effect_json") or "{}")
    except (TypeError, ValueError):
        result["effect"] = outcome
    return result


def record_chaos_event(db, session_id, *, mode, source_type, source_ref,
                       action_key, base_points, multiplier=HERO_ACTION_MULTIPLIER,
                       metadata=None, now=None):
    """Idempotently apply one trusted event to only the currently active mode."""
    current_time = int(now if now is not None else time.time())
    event_mode = _require_active_chaos_mode(db, session_id, mode)

    source = str(source_type or "").strip().lower()[:40]
    reference = str(source_ref or "").strip()[:220]
    action = str(action_key or "").strip().lower()[:80]
    if not source or not reference or not action:
        raise PublicInputError("Chaos source type, source reference, and action are required")
    applied = calculate_chaos_points(base_points, multiplier)
    public_id = uuid.uuid4().hex
    inserted = db.execute(text(
        "INSERT IGNORE INTO web_stream_chaos_events "
        "(public_id, session_id, mode, source_type, source_ref, action_key, "
        "base_points, multiplier, applied_points, metadata_json, created_at) VALUES "
        "(:public_id, :session_id, :mode, :source_type, :source_ref, :action_key, "
        ":base_points, :multiplier, :applied_points, :metadata_json, :now)"
    ), {
        "public_id": public_id,
        "session_id": session_id,
        "mode": event_mode,
        "source_type": source,
        "source_ref": reference,
        "action_key": action,
        "base_points": int(base_points),
        "multiplier": str(Decimal(str(multiplier)).quantize(Decimal("0.01"))),
        "applied_points": applied,
        "metadata_json": json.dumps(metadata or {}, separators=(",", ":")),
        "now": current_time,
    })
    if not inserted.rowcount:
        existing = db.execute(text(
            "SELECT public_id, mode, action_key, applied_points FROM web_stream_chaos_events "
            "WHERE session_id=:session_id AND source_type=:source_type "
            "AND source_ref=:source_ref LIMIT 1"
        ), {
            "session_id": session_id,
            "source_type": source,
            "source_ref": reference,
        }).mappings().first()
        return {"duplicate": True, **dict(existing)}

    threshold = DEFAULT_CHAOS_THRESHOLDS[event_mode]
    db.execute(text(
        "INSERT IGNORE INTO web_stream_chaos_meters "
        "(session_id, mode, current_points, threshold_points, cycle, status, "
        "version, updated_at) VALUES (:session_id, :mode, 0, :threshold, 1, "
        "'building', 1, :now)"
    ), {
        "session_id": session_id,
        "mode": event_mode,
        "threshold": threshold,
        "now": current_time,
    })
    meter = db.execute(text(
        "SELECT current_points, threshold_points, cycle, status, version "
        "FROM web_stream_chaos_meters WHERE session_id=:session_id "
        "AND mode=:mode FOR UPDATE"
    ), {"session_id": session_id, "mode": event_mode}).mappings().first()
    maximum = max(1, int(meter["threshold_points"] or threshold))
    if meter["status"] == "triggered":
        db.execute(text(
            "UPDATE web_stream_chaos_events SET applied_points=0 "
            "WHERE public_id=:public_id"
        ), {"public_id": public_id})
        payload = {
            "mode": event_mode,
            "event_id": public_id,
            "action_key": action,
            "applied_points": 0,
            "current_points": maximum,
            "threshold_points": maximum,
            "cycle": int(meter["cycle"]),
            "status": "triggered",
            "held": True,
        }
        db.execute(text(
            "INSERT INTO web_stream_overlay_events "
            "(session_id, encounter_id, event_type, payload_json, created_at) "
            "VALUES (:session_id, NULL, 'chaos_held', :payload_json, :now)"
        ), {
            "session_id": session_id,
            "payload_json": json.dumps(payload, separators=(",", ":")),
            "now": current_time,
        })
        return {"duplicate": False, **payload}
    points = min(maximum, max(0, int(meter["current_points"] or 0)) + applied)
    triggered = points >= maximum
    status = "triggered" if triggered else "building"
    triggered_at = current_time if triggered and meter["status"] != "triggered" else None
    db.execute(text(
        "UPDATE web_stream_chaos_meters SET current_points=:points, status=:status, "
        "version=version+1, triggered_at=CASE WHEN :triggered=1 "
        "THEN COALESCE(triggered_at, :now) ELSE triggered_at END, updated_at=:now "
        "WHERE session_id=:session_id AND mode=:mode"
    ), {
        "points": points,
        "status": status,
        "triggered": 1 if triggered else 0,
        "now": current_time,
        "session_id": session_id,
        "mode": event_mode,
    })
    payload = {
        "mode": event_mode,
        "event_id": public_id,
        "action_key": action,
        "applied_points": applied,
        "current_points": points,
        "threshold_points": maximum,
        "cycle": int(meter["cycle"]),
        "status": status,
    }
    if triggered:
        payload["wheel"] = _create_chaos_spin(
            db, session_id, event_mode, int(meter["cycle"]), public_id,
            current_time,
        )
    db.execute(text(
        "INSERT INTO web_stream_overlay_events "
        "(session_id, encounter_id, event_type, payload_json, created_at) "
        "VALUES (:session_id, NULL, :event_type, :payload_json, :now)"
    ), {
        "session_id": session_id,
        "event_type": "chaos_triggered" if triggered else "chaos_progress",
        "payload_json": json.dumps(payload, separators=(",", ":")),
        "now": current_time,
    })
    return {"duplicate": False, **payload}


def configure_chaos_meter(db, session_id, mode, threshold_points, now=None):
    """Set one mode's threshold without mixing or silently clearing its cycle."""
    event_mode = _require_active_chaos_mode(db, session_id, mode)
    threshold = normalize_chaos_threshold(threshold_points)
    current_time = int(now if now is not None else time.time())
    db.execute(text(
        "INSERT IGNORE INTO web_stream_chaos_meters "
        "(session_id, mode, current_points, threshold_points, cycle, status, "
        "version, updated_at) VALUES (:session_id, :mode, 0, :threshold, 1, "
        "'building', 1, :now)"
    ), {
        "session_id": session_id, "mode": event_mode,
        "threshold": threshold, "now": current_time,
    })
    meter = db.execute(text(
        "SELECT current_points, threshold_points, cycle, status, version, triggered_at "
        "FROM web_stream_chaos_meters WHERE session_id=:session_id "
        "AND mode=:mode FOR UPDATE"
    ), {"session_id": session_id, "mode": event_mode}).mappings().first()
    if meter["status"] == "triggered":
        raise PublicInputError("Reset the triggered Chaos meter before changing its threshold")
    points = min(threshold, max(0, int(meter["current_points"] or 0)))
    status = "triggered" if points >= threshold else "building"
    db.execute(text(
        "UPDATE web_stream_chaos_meters SET current_points=:points, "
        "threshold_points=:threshold, status=:status, version=version+1, "
        "triggered_at=:triggered_at, updated_at=:now "
        "WHERE session_id=:session_id AND mode=:mode"
    ), {
        "points": points, "threshold": threshold, "status": status,
        "triggered_at": current_time if status == "triggered" else None,
        "now": current_time, "session_id": session_id, "mode": event_mode,
    })
    return {
        "mode": event_mode, "current_points": points,
        "threshold_points": threshold, "cycle": int(meter["cycle"]),
        "status": status, "version": int(meter["version"]) + 1,
        "triggered_at": current_time if status == "triggered" else None,
    }


def reset_chaos_meter(db, session_id, mode, now=None):
    """Acknowledge a wheel trigger and begin a new isolated mode cycle."""
    event_mode = _require_active_chaos_mode(db, session_id, mode)
    current_time = int(now if now is not None else time.time())
    threshold = DEFAULT_CHAOS_THRESHOLDS[event_mode]
    db.execute(text(
        "INSERT IGNORE INTO web_stream_chaos_meters "
        "(session_id, mode, current_points, threshold_points, cycle, status, "
        "version, updated_at) VALUES (:session_id, :mode, 0, :threshold, 1, "
        "'building', 1, :now)"
    ), {
        "session_id": session_id, "mode": event_mode,
        "threshold": threshold, "now": current_time,
    })
    db.execute(text(
        "UPDATE web_stream_chaos_spins SET status='acknowledged', "
        "acknowledged_at=:now WHERE session_id=:session_id AND mode=:mode "
        "AND status='ready'"
    ), {"now": current_time, "session_id": session_id, "mode": event_mode})
    db.execute(text(
        "UPDATE web_stream_chaos_meters SET current_points=0, cycle=cycle+1, "
        "status='building', version=version+1, triggered_at=NULL, updated_at=:now "
        "WHERE session_id=:session_id AND mode=:mode"
    ), {"now": current_time, "session_id": session_id, "mode": event_mode})
    meter = db.execute(text(
        "SELECT mode, current_points, threshold_points, cycle, status, version, "
        "triggered_at FROM web_stream_chaos_meters WHERE session_id=:session_id "
        "AND mode=:mode"
    ), {"session_id": session_id, "mode": event_mode}).mappings().first()
    payload = {**dict(meter), "mode": event_mode}
    db.execute(text(
        "INSERT INTO web_stream_overlay_events "
        "(session_id, encounter_id, event_type, payload_json, created_at) "
        "VALUES (:session_id, NULL, 'chaos_reset', :payload_json, :now)"
    ), {
        "session_id": session_id,
        "payload_json": json.dumps(payload, separators=(",", ":")),
        "now": current_time,
    })
    return payload
