"""Transactional, authoritative encounter processing for verified chat actions."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid

from sqlalchemy import text

from app.public_errors import PublicInputError
from .catalog import (
    ARENA_EVENT_CATALOG,
    ENCOUNTER_CATALOG,
    HORROR_ACTION_CATALOG,
    HORROR_COMMANDS,
    ITEM_CATALOG,
    StreamArenaValidationError,
    deterministic_combat_result,
    encounter_reward_plan,
    validate_action_mode,
)
from .chaos import record_chaos_event
from .rewards import settle_stream_reward


COMBAT_COOLDOWNS = {"attack": 3, "cast": 5, "dodge": 2}
TELEGRAPH_WINDOW_SECONDS = 5
MAX_SCALING_PARTY_SIZE = 25
AUTOMATION_INTERVAL_MIN = 300
AUTOMATION_INTERVAL_MAX = 7200
AUTOMATION_ENCOUNTER_TYPES = {"mixed", "enemy", "boss"}
AUTOMATION_TARGET_TYPES = {"encounter", "event"}
MAX_AUTOMATION_RULES = 12


def cooldown_command_filter(command):
    """Keep offense throttling from consuming a time-critical dodge."""
    return ("dodge",) if command == "dodge" else ("attack", "cast")


def scaled_encounter_hp(base_hp, party_size, is_boss=False):
    """Scale HP for unique participants while preserving one-player balance."""
    base = max(1, int(base_hp or 1))
    size = min(MAX_SCALING_PARTY_SIZE, max(1, int(party_size or 1)))
    per_extra_player = 0.80 if is_boss else 0.65
    return int(round(base * (1 + (size - 1) * per_extra_player)))


def apply_chat_damage_scaling(damage, multiplier):
    """Apply a catalog-controlled damage curve using positive half-up rounding."""
    base = max(0, int(damage or 0))
    factor = min(3.0, max(0.5, float(multiplier or 1.0)))
    return int((base * factor) + 0.5)


def defense_outcome(joined, felled, armor_equipped, reserve_armor_count,
                    dodged_cycle, impact_cycle):
    """Return the authoritative state transition for one attack wave."""
    state = {
        "felled": bool(felled),
        "armor_equipped": bool(armor_equipped),
        "reserve_armor_count": min(1, max(0, int(reserve_armor_count or 0))),
    }
    if not joined or state["felled"]:
        return None, state
    if dodged_cycle is not None and int(dodged_cycle) == int(impact_cycle):
        return "DODGED", state
    if state["armor_equipped"] and state["reserve_armor_count"]:
        state["reserve_armor_count"] -= 1
        return "ARMOR_BROKE_RESERVE_EQUIPPED", state
    if state["armor_equipped"]:
        state["armor_equipped"] = False
        return "ARMOR_SHATTERED", state
    state["felled"] = True
    return "FELLED", state


def choose_encounter_key(secret, session_id, event_id, requested=""):
    requested = str(requested or "").strip().lower()
    if requested in ENCOUNTER_CATALOG:
        return requested
    if requested:
        matches = [
            key for key, encounter in ENCOUNTER_CATALOG.items()
            if requested in encounter["name"].lower()
        ]
        if matches:
            return sorted(matches)[0]
    keys = sorted(ENCOUNTER_CATALOG)
    digest = hmac.new(
        str(secret).encode("utf-8"),
        f"stream-arena:spawn:{session_id}:{event_id}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return keys[int.from_bytes(digest[:4], "big") % len(keys)]


def choose_automated_encounter_key(secret, session_id, scheduled_at,
                                   encounter_type="mixed", game_filter="",
                                   last_encounter_key=""):
    """Choose from broadcaster filters deterministically and avoid a repeat."""
    encounter_type = str(encounter_type or "mixed").strip().lower()
    game_filter = str(game_filter or "").strip()
    keys = [
        key for key, definition in ENCOUNTER_CATALOG.items()
        if (not game_filter or definition["game"] == game_filter)
        and (encounter_type == "mixed"
             or (encounter_type == "boss" and definition["is_boss"])
             or (encounter_type == "enemy" and not definition["is_boss"]))
    ]
    keys = sorted(keys)
    if len(keys) > 1 and last_encounter_key in keys:
        keys.remove(last_encounter_key)
    if not keys:
        return None
    digest = hmac.new(
        str(secret).encode("utf-8"),
        f"stream-arena:automation:{session_id}:{scheduled_at}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return keys[int.from_bytes(digest[:4], "big") % len(keys)]


def configure_stream_automation(db, session_id, enabled, interval_seconds,
                                encounter_type="mixed", game_filter="", now=None):
    """Persist a broadcaster's timed-random-encounter policy."""
    current = int(now if now is not None else time.time())
    interval = min(
        AUTOMATION_INTERVAL_MAX,
        max(AUTOMATION_INTERVAL_MIN, int(interval_seconds)),
    )
    kind = str(encounter_type or "mixed").strip().lower()
    if kind not in AUTOMATION_ENCOUNTER_TYPES:
        raise PublicInputError("Unknown automated encounter type")
    game = str(game_filter or "").strip()
    known_games = {definition["game"] for definition in ENCOUNTER_CATALOG.values()}
    if game and game not in known_games:
        raise PublicInputError("Unknown automated encounter game")
    next_spawn_at = current + interval if enabled else None
    db.execute(text(
        "INSERT INTO web_stream_automation "
        "(session_id, enabled, interval_seconds, encounter_type, game_filter, "
        "next_spawn_at, created_at, updated_at) VALUES "
        "(:session_id, :enabled, :interval, :encounter_type, :game_filter, "
        ":next_spawn_at, :now, :now) ON DUPLICATE KEY UPDATE "
        "enabled=VALUES(enabled), interval_seconds=VALUES(interval_seconds), "
        "encounter_type=VALUES(encounter_type), game_filter=VALUES(game_filter), "
        "next_spawn_at=VALUES(next_spawn_at), updated_at=VALUES(updated_at)"
    ), {
        "session_id": session_id,
        "enabled": 1 if enabled else 0,
        "interval": interval,
        "encounter_type": kind,
        "game_filter": game or None,
        "next_spawn_at": next_spawn_at,
        "now": current,
    })
    return {
        "enabled": bool(enabled),
        "interval_seconds": interval,
        "encounter_type": kind,
        "game_filter": game,
        "next_spawn_at": next_spawn_at,
    }


def save_stream_automation_rule(db, session_id, *, rule_id=None, rule_name="",
                                enabled=True, target_type="encounter",
                                event_key="", interval_seconds=900,
                                encounter_type="mixed", game_filter="", now=None):
    """Create or update one independent encounter/event timer."""
    current = int(now if now is not None else time.time())
    interval = int(interval_seconds)
    if not AUTOMATION_INTERVAL_MIN <= interval <= AUTOMATION_INTERVAL_MAX:
        raise PublicInputError("Timers must be between 5 and 120 minutes apart")
    target = str(target_type or "encounter").strip().lower()
    if target not in AUTOMATION_TARGET_TYPES:
        raise PublicInputError("Unknown timer activity type")
    event = str(event_key or "").strip().lower()
    if target == "event" and event not in ARENA_EVENT_CATALOG:
        raise PublicInputError("Choose a valid multi-round event")
    kind = str(encounter_type or "mixed").strip().lower()
    if kind not in AUTOMATION_ENCOUNTER_TYPES:
        raise PublicInputError("Unknown automated encounter type")
    game = str(game_filter or "").strip()
    known_games = {definition["game"] for definition in ENCOUNTER_CATALOG.values()}
    if game and game not in known_games:
        raise PublicInputError("Unknown automated encounter game")
    default_name = (
        ARENA_EVENT_CATALOG[event]["short_name"]
        if target == "event" else "Random encounters"
    )
    name = " ".join(str(rule_name or default_name).split())[:80] or default_name
    next_run_at = current + interval if enabled else None

    if rule_id:
        existing = db.execute(text(
            "SELECT id FROM web_stream_automation_rules WHERE id=:rule_id "
            "AND session_id=:session_id FOR UPDATE"
        ), {"rule_id": int(rule_id), "session_id": session_id}).first()
        if not existing:
            raise PublicInputError("Timer was not found")
        db.execute(text(
            "UPDATE web_stream_automation_rules SET rule_name=:rule_name, "
            "enabled=:enabled, target_type=:target_type, event_key=:event_key, "
            "interval_seconds=:interval, encounter_type=:encounter_type, "
            "game_filter=:game_filter, next_run_at=:next_run_at, updated_at=:now "
            "WHERE id=:rule_id AND session_id=:session_id"
        ), {
            "rule_id": int(rule_id), "session_id": session_id,
            "rule_name": name, "enabled": 1 if enabled else 0,
            "target_type": target, "event_key": event if target == "event" else None,
            "interval": interval, "encounter_type": kind,
            "game_filter": game or None, "next_run_at": next_run_at, "now": current,
        })
        saved_id = int(rule_id)
    else:
        count = int(db.execute(text(
            "SELECT COUNT(*) FROM web_stream_automation_rules "
            "WHERE session_id=:session_id"
        ), {"session_id": session_id}).scalar() or 0)
        if count >= MAX_AUTOMATION_RULES:
            raise PublicInputError(f"A session can have at most {MAX_AUTOMATION_RULES} timers")
        inserted = db.execute(text(
            "INSERT INTO web_stream_automation_rules "
            "(session_id, rule_name, enabled, target_type, event_key, "
            "interval_seconds, encounter_type, game_filter, next_run_at, "
            "created_at, updated_at) VALUES "
            "(:session_id, :rule_name, :enabled, :target_type, :event_key, "
            ":interval, :encounter_type, :game_filter, :next_run_at, :now, :now)"
        ), {
            "session_id": session_id, "rule_name": name,
            "enabled": 1 if enabled else 0, "target_type": target,
            "event_key": event if target == "event" else None,
            "interval": interval, "encounter_type": kind,
            "game_filter": game or None, "next_run_at": next_run_at, "now": current,
        })
        saved_id = int(inserted.lastrowid)
    return {
        "id": saved_id, "rule_name": name, "enabled": bool(enabled),
        "target_type": target, "event_key": event if target == "event" else "",
        "interval_seconds": interval, "encounter_type": kind,
        "game_filter": game, "next_run_at": next_run_at,
        "last_run_at": None, "last_encounter_key": None,
    }


def _ranked_encounter_keys(secret, seed, keys):
    """Return a deterministic shuffle without relying on process RNG state."""
    return sorted(keys, key=lambda key: hmac.new(
        str(secret).encode("utf-8"),
        f"stream-arena:event:{seed}:{key}".encode("utf-8"),
        hashlib.sha256,
    ).digest())


def build_event_plan(secret, session_id, event_key, nonce, requested_encounter=""):
    """Build an authoritative ordered event plan from a reusable preset."""
    if event_key not in ARENA_EVENT_CATALOG:
        raise ValueError("Unknown arena event preset")
    seed = f"{session_id}:{event_key}:{nonce}"
    regular = _ranked_encounter_keys(
        secret, seed + ":regular",
        [key for key, item in ENCOUNTER_CATALOG.items() if not item["is_boss"]],
    )
    bosses = _ranked_encounter_keys(
        secret, seed + ":boss",
        [key for key, item in ENCOUNTER_CATALOG.items() if item["is_boss"]],
    )
    requested = str(requested_encounter or "").strip().lower()

    if event_key == "gauntlet":
        keys = regular[:3] + bosses[:1]
        hp = (1.00, 1.15, 1.30, 1.35)
        duration = (1.00, 1.00, 1.05, 1.15)
    elif event_key == "boss_rush":
        keys = bosses[:4]
        hp = (1.00, 1.15, 1.30, 1.50)
        duration = (1.00, 1.05, 1.10, 1.20)
    elif event_key == "community_raid":
        boss = requested if requested in bosses else bosses[0]
        keys = [boss]
        hp = (3.00,)
        duration = (1.75,)
    elif event_key == "elite_hunt":
        elite_pool = sorted(
            regular,
            key=lambda key: (-int(ENCOUNTER_CATALOG[key]["max_hp"]), regular.index(key)),
        )
        keys = elite_pool[:3]
        hp = (1.15, 1.30, 1.50)
        duration = (1.05, 1.10, 1.15)
    else:  # chaos_marathon
        keys = [regular[0], regular[1], bosses[0], regular[2], regular[3], bosses[1]]
        hp = (1.00, 1.10, 1.05, 1.25, 1.40, 1.65)
        duration = (1.00, 1.00, 1.05, 1.10, 1.15, 1.25)

    return [
        {
            "round_number": index + 1,
            "encounter_key": key,
            "hp_multiplier": hp[index],
            "duration_multiplier": duration[index],
        }
        for index, key in enumerate(keys)
    ]


def cooldown_remaining(previous_command, occurred_at, previous_occurred_at):
    cooldown = COMBAT_COOLDOWNS.get(previous_command, 0)
    if not cooldown or previous_occurred_at is None:
        return 0
    return max(0, cooldown - (int(occurred_at) - int(previous_occurred_at)))


def telegraph_delay(secret, encounter_id, cycle):
    digest = hmac.new(
        str(secret).encode("utf-8"),
        f"stream-arena:telegraph:{encounter_id}:{cycle}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return 12 + digest[0] % 9


def _overlay_event(db, session_id, encounter_id, event_type, payload, now):
    db.execute(text(
        "INSERT INTO web_stream_overlay_events "
        "(session_id, encounter_id, event_type, payload_json, created_at) "
        "VALUES (:session_id, :encounter_id, :event_type, :payload_json, :now)"
    ), {
        "session_id": session_id,
        "encounter_id": encounter_id,
        "event_type": event_type,
        "payload_json": json.dumps(payload, separators=(",", ":")),
        "now": now,
    })


def _store_action_result(db, action_id, status, result, now, encounter_id=None):
    db.execute(text(
        "UPDATE web_stream_actions SET encounter_id=:encounter_id, "
        "verification_status=:status, result_json=:result_json, verified_at=:now "
        "WHERE id=:action_id"
    ), {
        "action_id": action_id,
        "encounter_id": encounter_id,
        "status": status,
        "result_json": json.dumps(result, separators=(",", ":")),
        "now": now,
    })


def _identity_row(db, platform, platform_user_id):
    return db.execute(text(
        "SELECT id, web_user_id FROM web_stream_viewer_identities "
        "WHERE platform=:platform AND platform_user_id=:platform_user_id LIMIT 1"
    ), {
        "platform": platform,
        "platform_user_id": platform_user_id,
    }).mappings().first()


def _process_horror_action(db, session, action_id, event, now):
    """Apply one scene-locked Horror redemption without touching Souls state."""
    command = event["command"]
    identity = _identity_row(db, event["platform"], event["platform_user_id"])
    if not identity:
        result = {
            "status": "rejected", "reason": "identity_required",
            "command": command,
        }
        _store_action_result(db, action_id, "rejected", result, now)
        return result
    definition = HORROR_ACTION_CATALOG[command]
    web_user_id = identity["web_user_id"]
    if web_user_id is None:
        result = {
            "status": "rejected", "reason": "linked_account_required",
            "message": "Link this streaming identity to QuestLog before spending Hero Points.",
            "command": command,
        }
        _store_action_result(db, action_id, "rejected", result, now)
        return result

    previous = db.execute(text(
        "SELECT a.occurred_at FROM web_stream_actions a "
        "JOIN web_stream_viewer_identities vi ON vi.platform=a.platform "
        "AND vi.platform_user_id=a.platform_user_id "
        "WHERE a.session_id=:session_id AND vi.web_user_id=:web_user_id "
        "AND a.command=:command AND a.verification_status='applied' "
        "AND a.id<>:action_id ORDER BY a.occurred_at DESC LIMIT 1"
    ), {
        "session_id": session["id"], "web_user_id": web_user_id,
        "command": command, "action_id": action_id,
    }).first()
    cooldown = int(definition["cooldown_seconds"])
    remaining = max(0, cooldown - (int(event["occurred_at"]) - int(previous[0]))) \
        if previous else 0
    if remaining:
        result = {
            "status": "ignored", "reason": "cooldown",
            "retry_after": remaining, "command": command,
        }
        _store_action_result(db, action_id, "ignored", result, now)
        return result

    user = db.execute(text(
        "SELECT id, COALESCE(hero_points, 0) FROM web_users "
        "WHERE id=:user_id FOR UPDATE"
    ), {"user_id": web_user_id}).first()
    if not user:
        result = {
            "status": "rejected", "reason": "account_not_found",
            "command": command,
        }
        _store_action_result(db, action_id, "rejected", result, now)
        return result
    preview = session["status"] == "testing"
    cost = 0 if preview else int(definition["cost"])
    balance = int(user[1] or 0)
    if balance < cost:
        result = {
            "status": "rejected", "reason": "insufficient_hero_points",
            "message": f"You need {definition['cost']} Hero Points but only have {balance}.",
            "command": command, "hero_points": balance,
        }
        _store_action_result(db, action_id, "rejected", result, now)
        return result
    if cost:
        db.execute(text(
            "UPDATE web_users SET hero_points=hero_points-:cost WHERE id=:user_id"
        ), {"cost": cost, "user_id": web_user_id})
        db.execute(text(
            "INSERT INTO web_hero_point_events "
            "(user_id, action_type, points, source, ref_id, created_at) VALUES "
            "(:user_id, 'horror_live_action', :points, 'stream', :ref_id, :now)"
        ), {
            "user_id": web_user_id, "points": -cost,
            "ref_id": event["event_id"], "now": now,
        })
    result = {
        "schema_version": 1, "status": "applied", "command": command,
        "execution_id": event["event_id"],
        "capability_id": definition["capability_id"],
        "category": definition["category"],
        "renderer_targets": list(definition["renderer_targets"]),
        "action_name": definition["name"], "effect": definition["effect"],
        "duration_ms": int(definition["duration_ms"]),
        "expires_at": now + max(1, (int(definition["duration_ms"]) + 999) // 1000),
        "display_name": event["display_name"], "hero_points_cost": cost,
        "hero_points": balance - cost, "test_only": preview,
        "cooldown_seconds": cooldown, "active_mode": "horror",
    }
    if cost and int(definition["chaos_points"]):
        result["chaos"] = record_chaos_event(
            db, int(session["id"]), mode="horror",
            source_type="hero_point_action", source_ref=event["event_id"],
            action_key=command, base_points=int(definition["chaos_points"]),
            metadata={
                "web_user_id": int(web_user_id), "hero_points_cost": cost,
                "platform": event["platform"],
            }, now=now,
        )
    _store_action_result(db, action_id, "applied", result, now)
    _overlay_event(db, int(session["id"]), None, "horror_action", result, now)
    return result


def _equipment_power(db, web_user_id):
    if web_user_id is None:
        return 0, 0
    state = db.execute(text(
        "SELECT equipped_weapon_key, equipped_spell_key, equipped_talisman_key "
        "FROM web_stream_player_state WHERE web_user_id=:web_user_id LIMIT 1"
    ), {"web_user_id": web_user_id}).mappings().first()
    if not state:
        return 0, 0
    weapon = ITEM_CATALOG.get(state["equipped_weapon_key"], {})
    spell = ITEM_CATALOG.get(state["equipped_spell_key"], {})
    talisman = ITEM_CATALOG.get(state["equipped_talisman_key"], {})
    talisman_power = int(talisman.get("power") or 0)
    return (
        int(weapon.get("power") or 0) + talisman_power,
        int(spell.get("power") or 0) + talisman_power,
    )


def _armor_loadout(db, web_user_id):
    """Read equipped and reserve armor from QuestLog, capped at one reserve."""
    if web_user_id is None:
        return False, 0
    state = db.execute(text(
        "SELECT equipped_armor_key FROM web_stream_player_state "
        "WHERE web_user_id=:web_user_id LIMIT 1"
    ), {"web_user_id": web_user_id}).mappings().first()
    equipped_key = state["equipped_armor_key"] if state else None
    equipped = bool(
        equipped_key and ITEM_CATALOG.get(equipped_key, {}).get("type") == "armor"
    )
    owned = db.execute(text(
        "SELECT item_key FROM web_stream_player_items "
        "WHERE web_user_id=:web_user_id"
    ), {"web_user_id": web_user_id}).all()
    reserve = any(
        row[0] != equipped_key
        and ITEM_CATALOG.get(row[0], {}).get("type") == "armor"
        for row in owned
    )
    return equipped, 1 if reserve else 0


def _party_member(db, encounter_id, viewer_identity_id, web_user_id=None, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return db.execute(text(
        "SELECT id, viewer_identity_id, web_user_id, display_name, joined, felled, "
        "armor_equipped, reserve_armor_count, dodged_cycle "
        "FROM web_stream_party_members WHERE encounter_id=:encounter_id "
        "AND (viewer_identity_id=:viewer_identity_id OR "
        "(:web_user_id IS NOT NULL AND web_user_id=:web_user_id)) "
        "ORDER BY (viewer_identity_id=:viewer_identity_id) DESC LIMIT 1" + suffix
    ), {
        "encounter_id": encounter_id,
        "viewer_identity_id": viewer_identity_id,
        "web_user_id": web_user_id,
    }).mappings().first()


def _scale_encounter_for_party(db, encounter, now):
    """Increase current/max HP after a new unique member joins."""
    party_size = int(db.execute(text(
        "SELECT COUNT(*) FROM web_stream_party_members "
        "WHERE encounter_id=:encounter_id"
    ), {"encounter_id": encounter["id"]}).scalar() or 0)
    definition = ENCOUNTER_CATALOG.get(encounter["encounter_key"], {})
    event_multiplier = db.execute(text(
        "SELECT hp_multiplier FROM web_stream_event_rounds "
        "WHERE encounter_id=:encounter_id LIMIT 1"
    ), {"encounter_id": encounter["id"]}).scalar()
    base_hp = int(round(
        int(definition.get("max_hp") or encounter["max_hp"] or 1)
        * float(event_multiplier or 1)
    ))
    target_max = scaled_encounter_hp(
        base_hp,
        party_size,
        bool(encounter["is_boss"]),
    )
    previous_max = int(encounter["max_hp"] or base_hp)
    previous_current = int(encounter["current_hp"] or 0)
    hp_added = max(0, target_max - previous_max)
    current_hp = previous_current + hp_added
    if hp_added:
        db.execute(text(
            "UPDATE web_stream_encounters SET max_hp=:max_hp, "
            "current_hp=:current_hp, version=version+1 WHERE id=:encounter_id"
        ), {
            "max_hp": target_max,
            "current_hp": current_hp,
            "encounter_id": encounter["id"],
        })
    return {
        "party_size": party_size,
        "base_hp": base_hp,
        "max_hp": max(previous_max, target_max),
        "current_hp": current_hp,
        "hp_added": hp_added,
        "scale_multiplier": round(max(previous_max, target_max) / base_hp, 2),
        "scaled_at": now,
    }


def _resolve_party_defense(db, session_id, encounter_id, telegraph, now):
    members = db.execute(text(
        "SELECT id, viewer_identity_id, display_name, joined, felled, "
        "armor_equipped, reserve_armor_count, dodged_cycle "
        "FROM web_stream_party_members WHERE encounter_id=:encounter_id FOR UPDATE"
    ), {"encounter_id": encounter_id}).mappings().all()
    resolutions = []
    for member in members:
        outcome, state = defense_outcome(
            member["joined"], member["felled"], member["armor_equipped"],
            member["reserve_armor_count"], member["dodged_cycle"],
            telegraph["cycle"],
        )
        if not outcome:
            continue
        db.execute(text(
            "UPDATE web_stream_party_members SET felled=:felled, "
            "armor_equipped=:armor_equipped, reserve_armor_count=:reserve, "
            "updated_at=:now WHERE id=:member_id"
        ), {
            "felled": 1 if state["felled"] else 0,
            "armor_equipped": 1 if state["armor_equipped"] else 0,
            "reserve": state["reserve_armor_count"],
            "now": now,
            "member_id": member["id"],
        })
        resolutions.append({
            "viewer_identity_id": int(member["viewer_identity_id"]),
            "display_name": member["display_name"],
            "outcome": outcome,
            "attack_name": telegraph["attack_name"],
            "cycle": int(telegraph["cycle"]),
            **state,
        })
    if resolutions:
        _overlay_event(db, session_id, encounter_id, "defense_resolved", {
            "encounter_id": int(encounter_id),
            "attack_name": telegraph["attack_name"],
            "cycle": int(telegraph["cycle"]),
            "members": resolutions,
        }, now)
    return resolutions


def _participants(db, encounter_id):
    rows = db.execute(text(
        "SELECT a.platform_user_id, a.display_name, a.result_json, "
        "i.id AS viewer_identity_id, i.web_user_id "
        "FROM web_stream_actions a JOIN web_stream_viewer_identities i "
        "ON i.platform=a.platform AND i.platform_user_id=a.platform_user_id "
        "WHERE a.encounter_id=:encounter_id AND a.verification_status='applied' "
        "AND a.command IN ('attack','cast','dodge') ORDER BY a.id"
    ), {"encounter_id": encounter_id}).mappings().all()
    participants = {}
    for row in rows:
        try:
            result = json.loads(row["result_json"] or "{}")
        except (TypeError, ValueError):
            result = {}
        identity_id = int(row["viewer_identity_id"])
        participant = participants.setdefault(identity_id, {
            "viewer_identity_id": identity_id,
            "web_user_id": int(row["web_user_id"]) if row["web_user_id"] is not None else None,
            "display_name": row["display_name"],
            "damage": 0,
            "dodges": 0,
        })
        participant["damage"] += max(0, int(result.get("damage") or 0))
        participant["dodges"] += 1 if result.get("dodged") else 0
    return list(participants.values())


def _spawn_encounter(db, session_id, encounter_key, secret, now,
                     hp_multiplier=1.0, duration_multiplier=1.0,
                     event_id=None, event_round_id=None, round_number=None,
                     rounds_total=None, carry_from_encounter_id=None):
    """Create one encounter and optionally carry an event party forward."""
    definition = ENCOUNTER_CATALOG[encounter_key]
    carried = []
    if carry_from_encounter_id:
        carried = db.execute(text(
            "SELECT viewer_identity_id, web_user_id, display_name "
            "FROM web_stream_party_members WHERE encounter_id=:encounter_id "
            "AND joined=1 ORDER BY id"
        ), {"encounter_id": carry_from_encounter_id}).mappings().all()
    base_hp = max(1, int(round(definition["max_hp"] * float(hp_multiplier))))
    maximum_hp = scaled_encounter_hp(base_hp, len(carried), definition["is_boss"])
    duration_seconds = max(
        30,
        int(round(definition["duration_seconds"] * float(duration_multiplier))),
    )
    inserted = db.execute(text(
        "INSERT INTO web_stream_encounters "
        "(session_id, encounter_key, encounter_name, game_name, tier, is_boss, "
        "status, max_hp, current_hp, version, started_at, expires_at, created_at) "
        "VALUES (:session_id, :key, :name, :game, :tier, :is_boss, 'active', "
        ":max_hp, :max_hp, 1, :now, :expires_at, :now)"
    ), {
        "session_id": session_id,
        "key": encounter_key,
        "name": definition["name"],
        "game": definition["game"],
        "tier": definition["tier"],
        "is_boss": 1 if definition["is_boss"] else 0,
        "max_hp": maximum_hp,
        "now": now,
        "expires_at": now + duration_seconds,
    })
    encounter_id = int(inserted.lastrowid)
    db.execute(text(
        "UPDATE web_stream_sessions SET active_encounter_id=:encounter_id, "
        "updated_at=:now WHERE id=:session_id"
    ), {"encounter_id": encounter_id, "now": now, "session_id": session_id})

    for member in carried:
        armor_equipped, reserve_count = _armor_loadout(db, member["web_user_id"])
        db.execute(text(
            "INSERT INTO web_stream_party_members "
            "(session_id, encounter_id, viewer_identity_id, web_user_id, "
            "display_name, joined, felled, armor_equipped, reserve_armor_count, "
            "created_at, updated_at) VALUES "
            "(:session_id, :encounter_id, :viewer_identity_id, :web_user_id, "
            ":display_name, 1, 0, :armor_equipped, :reserve, :now, :now)"
        ), {
            "session_id": session_id,
            "encounter_id": encounter_id,
            "viewer_identity_id": member["viewer_identity_id"],
            "web_user_id": member["web_user_id"],
            "display_name": member["display_name"],
            "armor_equipped": 1 if armor_equipped else 0,
            "reserve": reserve_count,
            "now": now,
        })

    opens_at = now + telegraph_delay(secret, encounter_id, 1)
    db.execute(text(
        "INSERT INTO web_stream_telegraphs "
        "(session_id, encounter_id, attack_name, state, cycle, opens_at, "
        "closes_at, created_at, updated_at) VALUES "
        "(:session_id, :encounter_id, :attack_name, 'scheduled', 1, "
        ":opens_at, :closes_at, :now, :now)"
    ), {
        "session_id": session_id,
        "encounter_id": encounter_id,
        "attack_name": definition["attack_telegraph"],
        "opens_at": opens_at,
        "closes_at": opens_at + TELEGRAPH_WINDOW_SECONDS,
        "now": now,
    })
    if event_round_id:
        db.execute(text(
            "UPDATE web_stream_event_rounds SET encounter_id=:encounter_id, "
            "status='active', started_at=:now, updated_at=:now "
            "WHERE id=:round_id AND status='queued'"
        ), {
            "encounter_id": encounter_id,
            "now": now,
            "round_id": event_round_id,
        })
        db.execute(text(
            "UPDATE web_stream_events SET current_round=:round_number, "
            "next_round_at=NULL, updated_at=:now WHERE id=:event_id"
        ), {
            "round_number": round_number,
            "now": now,
            "event_id": event_id,
        })

    rendered_definition = {
        **definition,
        "max_hp": maximum_hp,
        "duration_seconds": duration_seconds,
    }
    result = {
        "status": "applied",
        "command": "spawn",
        "encounter_id": encounter_id,
        "encounter_key": encounter_key,
        "encounter": rendered_definition,
        "current_hp": maximum_hp,
        "max_hp": maximum_hp,
        "party_size": len(carried),
    }
    if event_id:
        result["event"] = {
            "id": int(event_id),
            "round": int(round_number),
            "rounds_total": int(rounds_total),
        }
    _overlay_event(db, session_id, encounter_id, "encounter_started", result, now)
    return result


def _start_due_event_round(db, session_id, secret, now, carry_from_encounter_id=None):
    event = db.execute(text(
        "SELECT id, public_id, event_key, event_name, rounds_total, current_round, "
        "wins, losses, next_round_at FROM web_stream_events "
        "WHERE session_id=:session_id AND status='active' "
        "ORDER BY id DESC LIMIT 1 FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    if not event or event["next_round_at"] is None or int(event["next_round_at"]) > now:
        return None
    round_row = db.execute(text(
        "SELECT id, round_number, encounter_key, hp_multiplier, duration_multiplier "
        "FROM web_stream_event_rounds WHERE event_id=:event_id AND status='queued' "
        "ORDER BY round_number LIMIT 1 FOR UPDATE"
    ), {"event_id": event["id"]}).mappings().first()
    if not round_row:
        db.execute(text(
            "UPDATE web_stream_events SET status='completed', ended_at=:now, "
            "next_round_at=NULL, updated_at=:now WHERE id=:event_id"
        ), {"now": now, "event_id": event["id"]})
        return None
    if carry_from_encounter_id is None:
        carry_from_encounter_id = db.execute(text(
            "SELECT encounter_id FROM web_stream_event_rounds "
            "WHERE event_id=:event_id AND status='victory' "
            "ORDER BY round_number DESC LIMIT 1"
        ), {"event_id": event["id"]}).scalar()
    result = _spawn_encounter(
        db, session_id, round_row["encounter_key"], secret, now,
        hp_multiplier=float(round_row["hp_multiplier"]),
        duration_multiplier=float(round_row["duration_multiplier"]),
        event_id=event["id"], event_round_id=round_row["id"],
        round_number=round_row["round_number"], rounds_total=event["rounds_total"],
        carry_from_encounter_id=carry_from_encounter_id,
    )
    _overlay_event(db, session_id, result["encounter_id"], "event_round_started", {
        "event_id": int(event["id"]),
        "event_key": event["event_key"],
        "event_name": event["event_name"],
        "round": int(round_row["round_number"]),
        "rounds_total": int(event["rounds_total"]),
        "encounter_id": result["encounter_id"],
    }, now)
    return result


def _start_due_random_encounter(db, session_id, secret, now):
    """Start one due automated encounter when the arena is otherwise idle."""
    active_event = db.execute(text(
        "SELECT id FROM web_stream_events WHERE session_id=:session_id "
        "AND status='active' ORDER BY id DESC LIMIT 1"
    ), {"session_id": session_id}).first()
    if active_event:
        return None
    automation = db.execute(text(
        "SELECT enabled, interval_seconds, encounter_type, game_filter, "
        "next_spawn_at, last_encounter_key FROM web_stream_automation "
        "WHERE session_id=:session_id FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    if (not automation or not automation["enabled"]
            or automation["next_spawn_at"] is None
            or int(automation["next_spawn_at"]) > now):
        return None

    # Preserve a short results window after every encounter, including the final
    # round of an event, before an overdue automated battle can begin.
    last_ended_at = db.execute(text(
        "SELECT ended_at FROM web_stream_encounters WHERE session_id=:session_id "
        "AND ended_at IS NOT NULL ORDER BY ended_at DESC, id DESC LIMIT 1"
    ), {"session_id": session_id}).scalar()
    if last_ended_at is not None and int(last_ended_at) + 9 > now:
        return None

    encounter_key = choose_automated_encounter_key(
        secret,
        session_id,
        int(automation["next_spawn_at"]),
        automation["encounter_type"],
        automation["game_filter"],
        automation["last_encounter_key"],
    )
    if not encounter_key:
        # A valid saved configuration should always have candidates, but avoid
        # hammering the clock if catalog data ever changes underneath it.
        db.execute(text(
            "UPDATE web_stream_automation SET enabled=0, next_spawn_at=NULL, "
            "updated_at=:now WHERE session_id=:session_id"
        ), {"now": now, "session_id": session_id})
        return None

    result = _spawn_encounter(db, session_id, encounter_key, secret, now)
    next_spawn_at = now + min(
        AUTOMATION_INTERVAL_MAX,
        max(AUTOMATION_INTERVAL_MIN, int(automation["interval_seconds"])),
    )
    db.execute(text(
        "UPDATE web_stream_automation SET last_spawned_at=:now, "
        "last_encounter_key=:encounter_key, next_spawn_at=:next_spawn_at, "
        "updated_at=:now WHERE session_id=:session_id"
    ), {
        "now": now,
        "encounter_key": encounter_key,
        "next_spawn_at": next_spawn_at,
        "session_id": session_id,
    })
    result["automation"] = {
        "scheduled": True,
        "next_spawn_at": next_spawn_at,
    }
    _overlay_event(
        db, session_id, result["encounter_id"],
        "automated_encounter_started", result["automation"], now,
    )
    return result


def _start_due_automation_rule(db, session_id, secret, now):
    """Run the oldest due timer; later due timers wait for the arena to idle."""
    active_event = db.execute(text(
        "SELECT id FROM web_stream_events WHERE session_id=:session_id "
        "AND status='active' ORDER BY id DESC LIMIT 1"
    ), {"session_id": session_id}).first()
    if active_event:
        return None
    rule = db.execute(text(
        "SELECT id, rule_name, target_type, event_key, interval_seconds, "
        "encounter_type, game_filter, next_run_at, last_encounter_key "
        "FROM web_stream_automation_rules WHERE session_id=:session_id "
        "AND enabled=1 AND next_run_at IS NOT NULL AND next_run_at<=:now "
        "ORDER BY next_run_at, id LIMIT 1 FOR UPDATE"
    ), {"session_id": session_id, "now": now}).mappings().first()
    if not rule:
        return None
    last_ended_at = db.execute(text(
        "SELECT ended_at FROM web_stream_encounters WHERE session_id=:session_id "
        "AND ended_at IS NOT NULL ORDER BY ended_at DESC, id DESC LIMIT 1"
    ), {"session_id": session_id}).scalar()
    if last_ended_at is not None and int(last_ended_at) + 9 > now:
        return None

    last_encounter_key = None
    if rule["target_type"] == "event":
        result = start_stream_event(
            db, session_id, rule["event_key"], secret, now=now
        )
        if result.get("status") != "applied":
            return None
        encounter_result = result.get("encounter") or {}
        encounter_id = encounter_result.get("encounter_id")
        last_encounter_key = encounter_result.get("encounter_key")
    else:
        encounter_key = choose_automated_encounter_key(
            secret, session_id, int(rule["next_run_at"]),
            rule["encounter_type"], rule["game_filter"],
            rule["last_encounter_key"],
        )
        if not encounter_key:
            db.execute(text(
                "UPDATE web_stream_automation_rules SET enabled=0, "
                "next_run_at=NULL, updated_at=:now WHERE id=:rule_id"
            ), {"now": now, "rule_id": rule["id"]})
            return None
        result = _spawn_encounter(db, session_id, encounter_key, secret, now)
        encounter_id = result["encounter_id"]
        last_encounter_key = encounter_key

    interval = min(
        AUTOMATION_INTERVAL_MAX,
        max(AUTOMATION_INTERVAL_MIN, int(rule["interval_seconds"])),
    )
    next_run_at = now + interval
    db.execute(text(
        "UPDATE web_stream_automation_rules SET last_run_at=:now, "
        "last_encounter_key=:encounter_key, next_run_at=:next_run_at, "
        "updated_at=:now WHERE id=:rule_id"
    ), {
        "now": now, "encounter_key": last_encounter_key,
        "next_run_at": next_run_at, "rule_id": rule["id"],
    })
    automation = {
        "rule_id": int(rule["id"]), "rule_name": rule["rule_name"],
        "target_type": rule["target_type"], "scheduled": True,
        "next_run_at": next_run_at,
    }
    result["automation"] = automation
    _overlay_event(
        db, session_id, encounter_id, "automation_rule_started", automation, now
    )
    return result


def start_stream_event(db, session_id, event_key, secret, now=None,
                       requested_encounter=""):
    """Start a persisted broadcaster event and its first round."""
    current = int(now if now is not None else time.time())
    definition = ARENA_EVENT_CATALOG.get(event_key)
    if not definition:
        return {"status": "rejected", "reason": "unknown_event"}
    session = db.execute(text(
        "SELECT id, active_encounter_id, status FROM web_stream_sessions "
        "WHERE id=:session_id FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    if not session or session["status"] not in {"testing", "active"}:
        return {"status": "rejected", "reason": "session_unavailable"}
    if session["active_encounter_id"]:
        return {"status": "ignored", "reason": "encounter_active"}
    active = db.execute(text(
        "SELECT id FROM web_stream_events WHERE session_id=:session_id "
        "AND status='active' ORDER BY id DESC LIMIT 1 FOR UPDATE"
    ), {"session_id": session_id}).first()
    if active:
        return {"status": "ignored", "reason": "event_active"}

    public_id = uuid.uuid4().hex
    plan = build_event_plan(
        secret, session_id, event_key, public_id,
        requested_encounter=requested_encounter,
    )
    inserted = db.execute(text(
        "INSERT INTO web_stream_events "
        "(public_id, session_id, event_key, event_name, status, rounds_total, "
        "current_round, wins, losses, next_round_at, started_at, created_at, updated_at) "
        "VALUES (:public_id, :session_id, :event_key, :event_name, 'active', "
        ":rounds_total, 0, 0, 0, :now, :now, :now, :now)"
    ), {
        "public_id": public_id,
        "session_id": session_id,
        "event_key": event_key,
        "event_name": definition["name"],
        "rounds_total": len(plan),
        "now": current,
    })
    event_id = int(inserted.lastrowid)
    for round_item in plan:
        db.execute(text(
            "INSERT INTO web_stream_event_rounds "
            "(event_id, round_number, encounter_key, hp_multiplier, "
            "duration_multiplier, status, created_at, updated_at) VALUES "
            "(:event_id, :round_number, :encounter_key, :hp_multiplier, "
            ":duration_multiplier, 'queued', :now, :now)"
        ), {**round_item, "event_id": event_id, "now": current})
    _overlay_event(db, session_id, None, "event_started", {
        "event_id": event_id,
        "public_id": public_id,
        "event_key": event_key,
        "event_name": definition["name"],
        "rounds_total": len(plan),
    }, current)
    encounter = _start_due_event_round(db, session_id, secret, current)
    return {
        "status": "applied",
        "event_id": event_id,
        "public_id": public_id,
        "event_key": event_key,
        "event_name": definition["name"],
        "rounds_total": len(plan),
        "encounter": encounter,
    }


def cancel_stream_event(db, session_id, now=None):
    """Stop an active event without settling combat rewards."""
    current = int(now if now is not None else time.time())
    session = db.execute(text(
        "SELECT id, active_encounter_id FROM web_stream_sessions "
        "WHERE id=:session_id FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    event = db.execute(text(
        "SELECT id, event_key, event_name, current_round, rounds_total, wins, losses "
        "FROM web_stream_events WHERE session_id=:session_id AND status='active' "
        "ORDER BY id DESC LIMIT 1 FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    if not session or not event:
        return {"status": "ignored", "reason": "no_active_event"}
    encounter_id = session["active_encounter_id"]
    if encounter_id:
        db.execute(text(
            "UPDATE web_stream_encounters SET status='cancelled', ended_at=:now, "
            "version=version+1 WHERE id=:encounter_id AND status='active'"
        ), {"now": current, "encounter_id": encounter_id})
        db.execute(text(
            "UPDATE web_stream_telegraphs SET state='closed', resolved_at=:now, "
            "updated_at=:now WHERE encounter_id=:encounter_id AND state<>'closed'"
        ), {"now": current, "encounter_id": encounter_id})
        db.execute(text(
            "UPDATE web_stream_event_rounds SET status='cancelled', ended_at=:now, "
            "updated_at=:now WHERE event_id=:event_id AND encounter_id=:encounter_id"
        ), {
            "now": current,
            "event_id": event["id"],
            "encounter_id": encounter_id,
        })
    db.execute(text(
        "UPDATE web_stream_sessions SET active_encounter_id=NULL, updated_at=:now "
        "WHERE id=:session_id"
    ), {"now": current, "session_id": session_id})
    db.execute(text(
        "UPDATE web_stream_events SET status='cancelled', next_round_at=NULL, "
        "ended_at=:now, updated_at=:now WHERE id=:event_id"
    ), {"now": current, "event_id": event["id"]})
    payload = {
        "status": "cancelled",
        "event_id": int(event["id"]),
        "event_key": event["event_key"],
        "event_name": event["event_name"],
        "round": int(event["current_round"]),
        "rounds_total": int(event["rounds_total"]),
        "wins": int(event["wins"]),
        "losses": int(event["losses"]),
    }
    _overlay_event(db, session_id, encounter_id, "event_ended", payload, current)
    return payload


def _progress_event_after_encounter(db, session_id, encounter_id, victory, now):
    round_row = db.execute(text(
        "SELECT r.id, r.event_id, r.round_number, e.event_key, e.event_name, "
        "e.rounds_total, e.wins, e.losses FROM web_stream_event_rounds r "
        "JOIN web_stream_events e ON e.id=r.event_id "
        "WHERE r.encounter_id=:encounter_id AND e.session_id=:session_id "
        "AND e.status='active' LIMIT 1 FOR UPDATE"
    ), {"encounter_id": encounter_id, "session_id": session_id}).mappings().first()
    if not round_row:
        return None
    round_status = "victory" if victory else "expired"
    wins = int(round_row["wins"] or 0) + (1 if victory else 0)
    losses = int(round_row["losses"] or 0) + (0 if victory else 1)
    db.execute(text(
        "UPDATE web_stream_event_rounds SET status=:status, ended_at=:now, "
        "updated_at=:now WHERE id=:round_id"
    ), {"status": round_status, "now": now, "round_id": round_row["id"]})

    is_last = int(round_row["round_number"]) >= int(round_row["rounds_total"])
    if not victory:
        event_status = "failed"
        next_round_at = None
        ended_at = now
    elif is_last:
        event_status = "completed"
        next_round_at = None
        ended_at = now
    else:
        event_status = "active"
        next_round_at = now + 9
        ended_at = None
    db.execute(text(
        "UPDATE web_stream_events SET status=:status, current_round=:round_number, "
        "wins=:wins, losses=:losses, next_round_at=:next_round_at, "
        "ended_at=:ended_at, updated_at=:now WHERE id=:event_id"
    ), {
        "status": event_status,
        "round_number": round_row["round_number"],
        "wins": wins,
        "losses": losses,
        "next_round_at": next_round_at,
        "ended_at": ended_at,
        "now": now,
        "event_id": round_row["event_id"],
    })
    payload = {
        "event_id": int(round_row["event_id"]),
        "event_key": round_row["event_key"],
        "event_name": round_row["event_name"],
        "status": event_status,
        "round": int(round_row["round_number"]),
        "rounds_total": int(round_row["rounds_total"]),
        "wins": wins,
        "losses": losses,
        "next_round_at": next_round_at,
    }
    event_type = "event_round_complete" if event_status == "active" else "event_ended"
    _overlay_event(db, session_id, encounter_id, event_type, payload, now)
    return payload


def _finish_encounter(db, session, encounter, victory, now):
    encounter_id = int(encounter["id"])
    status = "victory" if victory else "expired"
    db.execute(text(
        "UPDATE web_stream_encounters SET status=:status, ended_at=:now, "
        "version=version+1 WHERE id=:encounter_id AND status='active'"
    ), {"status": status, "now": now, "encounter_id": encounter_id})
    db.execute(text(
        "UPDATE web_stream_sessions SET active_encounter_id=NULL, updated_at=:now "
        "WHERE id=:session_id AND active_encounter_id=:encounter_id"
    ), {"now": now, "session_id": session["id"], "encounter_id": encounter_id})
    db.execute(text(
        "UPDATE web_stream_telegraphs SET state='closed', resolved_at=:now, "
        "updated_at=:now WHERE encounter_id=:encounter_id AND state<>'closed'"
    ), {"now": now, "encounter_id": encounter_id})

    participants = _participants(db, encounter_id)
    rewards = encounter_reward_plan(participants, victory)
    prepared = []
    for reward in rewards:
        ledger_ref = f"stream:{session['id']}:{encounter_id}:{reward['viewer_identity_id']}"
        reward_status = reward["status"] if bool(session["rewards_enabled"]) else "test_only"
        db.execute(text(
            "INSERT IGNORE INTO web_stream_rewards "
            "(session_id, encounter_id, viewer_identity_id, web_user_id, "
            "hero_points, is_mvp, status, ledger_ref, created_at) VALUES "
            "(:session_id, :encounter_id, :viewer_identity_id, :web_user_id, "
            ":hero_points, :is_mvp, :status, :ledger_ref, :now)"
        ), {
            **reward,
            "status": reward_status,
            "session_id": session["id"],
            "encounter_id": encounter_id,
            "ledger_ref": ledger_ref,
            "now": now,
        })
        reward_row = db.execute(text(
            "SELECT id FROM web_stream_rewards WHERE ledger_ref=:ledger_ref LIMIT 1"
        ), {"ledger_ref": ledger_ref}).first()
        settlement = {
            "status": "prepared" if bool(session["rewards_enabled"]) else "test_only",
            "hero_points_awarded": 0,
        }
        if reward_row and bool(session["rewards_enabled"]):
            settlement = settle_stream_reward(db, int(reward_row[0]), now=now)
        prepared.append({**reward, **settlement})

    for participant in participants:
        if participant["web_user_id"] is None:
            continue
        db.execute(text(
            "INSERT INTO web_stream_player_state "
            "(web_user_id, total_damage, boss_kills, created_at, updated_at) "
            "VALUES (:web_user_id, :damage, :boss_kill, :now, :now) "
            "ON DUPLICATE KEY UPDATE total_damage=total_damage+VALUES(total_damage), "
            "boss_kills=boss_kills+VALUES(boss_kills), updated_at=VALUES(updated_at)"
        ), {
            "web_user_id": participant["web_user_id"],
            "damage": participant["damage"],
            "boss_kill": 1 if victory and bool(encounter["is_boss"]) else 0,
            "now": now,
        })

    payload = {
        "encounter_id": encounter_id,
        "encounter_key": encounter["encounter_key"],
        "status": status,
        "victory": bool(victory),
        "participants": participants,
        "rewards": prepared,
    }
    _overlay_event(db, session["id"], encounter_id, "encounter_ended", payload, now)
    event = _progress_event_after_encounter(
        db, session["id"], encounter_id, bool(victory), now
    )
    if event:
        payload["event"] = event
    return payload


def advance_session_clock(db, session_id, secret, now=None):
    """Advance expiry and telegraph state once, safely across many canvases."""
    current = int(now if now is not None else time.time())
    session = db.execute(text(
        "SELECT id, active_encounter_id, rewards_enabled FROM web_stream_sessions "
        "WHERE id=:session_id FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    if not session:
        return None
    if not session["active_encounter_id"]:
        event_result = _start_due_event_round(db, session_id, secret, current)
        if event_result:
            return event_result
        return _start_due_automation_rule(db, session_id, secret, current)
    encounter = db.execute(text(
        "SELECT id, encounter_key, encounter_name, is_boss, status, max_hp, "
        "current_hp, expires_at FROM web_stream_encounters "
        "WHERE id=:encounter_id AND session_id=:session_id FOR UPDATE"
    ), {
        "encounter_id": session["active_encounter_id"],
        "session_id": session_id,
    }).mappings().first()
    if not encounter or encounter["status"] != "active":
        return None
    if int(encounter["expires_at"]) <= current:
        return _finish_encounter(db, session, encounter, False, current)

    telegraph = db.execute(text(
        "SELECT id, attack_name, state, cycle, opens_at, closes_at "
        "FROM web_stream_telegraphs WHERE encounter_id=:encounter_id FOR UPDATE"
    ), {"encounter_id": encounter["id"]}).mappings().first()
    if not telegraph:
        definition = ENCOUNTER_CATALOG.get(encounter["encounter_key"], {})
        opens_at = current + telegraph_delay(secret, encounter["id"], 1)
        db.execute(text(
            "INSERT INTO web_stream_telegraphs "
            "(session_id, encounter_id, attack_name, state, cycle, opens_at, "
            "closes_at, created_at, updated_at) VALUES "
            "(:session_id, :encounter_id, :attack_name, 'scheduled', 1, "
            ":opens_at, :closes_at, :now, :now)"
        ), {
            "session_id": session_id,
            "encounter_id": encounter["id"],
            "attack_name": definition.get("attack_telegraph") or "Heavy Cleave",
            "opens_at": opens_at,
            "closes_at": opens_at + TELEGRAPH_WINDOW_SECONDS,
            "now": current,
        })
        return None

    if telegraph["state"] == "scheduled" and int(telegraph["opens_at"]) <= current < int(telegraph["closes_at"]):
        db.execute(text(
            "UPDATE web_stream_telegraphs SET state='open', updated_at=:now "
            "WHERE id=:telegraph_id AND state='scheduled'"
        ), {"now": current, "telegraph_id": telegraph["id"]})
        payload = {
            "encounter_id": int(encounter["id"]),
            "attack_name": telegraph["attack_name"],
            "opens_at": int(telegraph["opens_at"]),
            "closes_at": int(telegraph["closes_at"]),
            "cycle": int(telegraph["cycle"]),
        }
        _overlay_event(db, session_id, encounter["id"], "telegraph_started", payload, current)
        return payload

    if telegraph["state"] in {"scheduled", "open"} and int(telegraph["closes_at"]) <= current:
        defense = _resolve_party_defense(
            db, session_id, encounter["id"], telegraph, current
        )
        next_cycle = int(telegraph["cycle"]) + 1
        opens_at = current + telegraph_delay(secret, encounter["id"], next_cycle)
        db.execute(text(
            "UPDATE web_stream_telegraphs SET state='scheduled', cycle=:cycle, "
            "opens_at=:opens_at, closes_at=:closes_at, resolved_at=:now, "
            "updated_at=:now WHERE id=:telegraph_id"
        ), {
            "cycle": next_cycle,
            "opens_at": opens_at,
            "closes_at": opens_at + TELEGRAPH_WINDOW_SECONDS,
            "now": current,
            "telegraph_id": telegraph["id"],
        })
        payload = {
            "encounter_id": int(encounter["id"]),
            "attack_name": telegraph["attack_name"],
            "cycle": int(telegraph["cycle"]),
            "defense": defense,
        }
        _overlay_event(db, session_id, encounter["id"], "telegraph_ended", payload, current)
        return payload
    return None


def process_verified_action(db, session_id, action_id, event, secret, now=None):
    """Apply one signed Twitch command once. Caller owns commit/rollback."""
    current = int(now if now is not None else time.time())
    action = db.execute(text(
        "SELECT id, verification_status, result_json FROM web_stream_actions "
        "WHERE id=:action_id AND session_id=:session_id FOR UPDATE"
    ), {"action_id": action_id, "session_id": session_id}).mappings().first()
    if not action:
        raise RuntimeError("Verified stream action was not found")
    if action["verification_status"] in {"applied", "ignored", "rejected"}:
        return json.loads(action["result_json"] or "{}")

    session = db.execute(text(
        "SELECT id, active_encounter_id, rewards_enabled, status, active_mode, "
        "twitch_broadcaster_id FROM web_stream_sessions "
        "WHERE id=:session_id FOR UPDATE"
    ), {"session_id": session_id}).mappings().first()
    if not session:
        raise RuntimeError("Stream session was not found")

    command = event["command"]
    try:
        action_mode = validate_action_mode(
            command,
            session["active_mode"],
            requested_mode=event.get("action_mode"),
        )
    except StreamArenaValidationError as exc:
        details = dict(exc.details)
        result = {
            "status": "rejected",
            "reason": exc.code,
            "message": exc.message,
            "command": command,
            **details,
        }
        db.execute(text(
            "UPDATE web_stream_actions SET action_mode=:action_mode WHERE id=:action_id"
        ), {
            "action_mode": details.get("action_mode") or details.get("required_mode") or "souls",
            "action_id": action_id,
        })
        _store_action_result(db, action_id, "rejected", result, current)
        return result

    db.execute(text(
        "UPDATE web_stream_actions SET action_mode=:action_mode WHERE id=:action_id"
    ), {"action_mode": action_mode, "action_id": action_id})

    if action_mode == "horror" and command in HORROR_COMMANDS:
        return _process_horror_action(db, session, action_id, event, current)
    if action_mode == "horror" and command == "join":
        result = {
            "status": "applied", "command": "join", "joined": True,
            "message": "You entered the nightmare.", "active_mode": "horror",
        }
        _store_action_result(db, action_id, "applied", result, current)
        _overlay_event(db, session_id, None, "horror_participant_joined", {
            **result, "display_name": event["display_name"],
        }, current)
        return result
    if command == "spawn":
        if not event.get("is_broadcaster"):
            result = {"status": "rejected", "reason": "broadcaster_only", "command": command}
            _store_action_result(db, action_id, "rejected", result, current)
            return result
        if session["active_encounter_id"]:
            existing_encounter = db.execute(text(
                "SELECT id, encounter_key, encounter_name, is_boss, status, "
                "max_hp, current_hp, expires_at FROM web_stream_encounters "
                "WHERE id=:encounter_id AND session_id=:session_id FOR UPDATE"
            ), {
                "encounter_id": session["active_encounter_id"],
                "session_id": session_id,
            }).mappings().first()
            if existing_encounter and existing_encounter["status"] == "active" and int(existing_encounter["expires_at"]) <= current:
                _finish_encounter(db, session, existing_encounter, False, current)
            else:
                result = {"status": "ignored", "reason": "encounter_active", "command": command}
                _store_action_result(db, action_id, "ignored", result, current, session["active_encounter_id"])
                return result
        active_event = db.execute(text(
            "SELECT id FROM web_stream_events WHERE session_id=:session_id "
            "AND status='active' ORDER BY id DESC LIMIT 1 FOR UPDATE"
        ), {"session_id": session_id}).first()
        if active_event:
            result = {"status": "ignored", "reason": "event_active", "command": command}
            _store_action_result(db, action_id, "ignored", result, current)
            return result
        key = choose_encounter_key(secret, session_id, event["event_id"], event.get("command_arg"))
        result = _spawn_encounter(db, session_id, key, secret, current)
        _store_action_result(
            db, action_id, "applied", result, current, result["encounter_id"]
        )
        return result

    if command == "points":
        identity = _identity_row(db, event["platform"], event["platform_user_id"])
        balance = None
        if identity and identity["web_user_id"] is not None:
            balance = db.execute(text(
                "SELECT hero_points FROM web_users WHERE id=:user_id LIMIT 1"
            ), {"user_id": identity["web_user_id"]}).scalar()
        result = {
            "status": "applied", "command": command,
            "identity_linked": balance is not None,
            "hero_points": int(balance or 0) if balance is not None else None,
        }
        _store_action_result(
            db, action_id, "applied", result, current,
            session["active_encounter_id"],
        )
        _overlay_event(db, session_id, session["active_encounter_id"], "viewer_command", {
            **result, "display_name": event["display_name"], "event_id": event["event_id"],
        }, current)
        return result

    if command in {"ping", "profile", "shop"}:
        result = {"status": "applied", "command": command}
        _store_action_result(db, action_id, "applied", result, current, session["active_encounter_id"])
        _overlay_event(db, session_id, session["active_encounter_id"], "viewer_command", {
            **result, "display_name": event["display_name"], "event_id": event["event_id"],
        }, current)
        return result

    encounter = None
    if session["active_encounter_id"]:
        encounter = db.execute(text(
            "SELECT id, encounter_key, encounter_name, is_boss, status, max_hp, "
            "current_hp, expires_at FROM web_stream_encounters "
            "WHERE id=:encounter_id AND session_id=:session_id FOR UPDATE"
        ), {
            "encounter_id": session["active_encounter_id"], "session_id": session_id,
        }).mappings().first()
    if not encounter or encounter["status"] != "active":
        result = {"status": "ignored", "reason": "no_active_encounter", "command": command}
        _store_action_result(db, action_id, "ignored", result, current)
        return result
    if int(encounter["expires_at"]) <= current:
        ended = _finish_encounter(db, session, encounter, False, current)
        result = {"status": "ignored", "reason": "encounter_expired", "command": command, "encounter": ended}
        _store_action_result(db, action_id, "ignored", result, current, encounter["id"])
        return result

    identity = _identity_row(db, event["platform"], event["platform_user_id"])
    if not identity:
        result = {"status": "rejected", "reason": "identity_required", "command": command}
        _store_action_result(db, action_id, "rejected", result, current, encounter["id"])
        return result

    member = _party_member(
        db, encounter["id"], identity["id"], identity["web_user_id"], lock=True,
    )
    if command == "join":
        scaling = None
        if member:
            was_felled = bool(member["felled"])
            db.execute(text(
                "UPDATE web_stream_party_members SET joined=1, felled=0, "
                "dodged_cycle=NULL, display_name=:display_name, updated_at=:now "
                "WHERE id=:member_id"
            ), {
                "display_name": event["display_name"], "now": current,
                "member_id": member["id"],
            })
            armor_equipped = bool(member["armor_equipped"])
            reserve_count = int(member["reserve_armor_count"] or 0)
        else:
            was_felled = False
            armor_equipped, reserve_count = _armor_loadout(db, identity["web_user_id"])
            db.execute(text(
                "INSERT INTO web_stream_party_members "
                "(session_id, encounter_id, viewer_identity_id, web_user_id, "
                "display_name, joined, felled, armor_equipped, reserve_armor_count, "
                "created_at, updated_at) VALUES "
                "(:session_id, :encounter_id, :viewer_identity_id, :web_user_id, "
                ":display_name, 1, 0, :armor_equipped, :reserve, :now, :now)"
            ), {
                "session_id": session_id, "encounter_id": encounter["id"],
                "viewer_identity_id": identity["id"],
                "web_user_id": identity["web_user_id"],
                "display_name": event["display_name"],
                "armor_equipped": 1 if armor_equipped else 0,
                "reserve": reserve_count, "now": current,
            })
            scaling = _scale_encounter_for_party(db, encounter, current)
        if scaling is None:
            scaling = _scale_encounter_for_party(db, encounter, current)
        result = {
            "status": "applied", "command": "join",
            "display_name": event["display_name"],
            "encounter_id": int(encounter["id"]), "revived": was_felled,
            "joined": True, "felled": False,
            "armor_equipped": armor_equipped,
            "reserve_armor_count": reserve_count,
            **scaling,
        }
        _store_action_result(db, action_id, "applied", result, current, encounter["id"])
        _overlay_event(db, session_id, encounter["id"], "party_member_updated", result, current)
        return result

    if not member or not bool(member["joined"]):
        result = {
            "status": "ignored", "reason": "join_required", "command": command,
            "message": "Type !join first to enter battle!",
        }
        _store_action_result(db, action_id, "ignored", result, current, encounter["id"])
        _overlay_event(db, session_id, encounter["id"], "combat_blocked", {
            **result, "display_name": event["display_name"],
            "encounter_id": int(encounter["id"]),
        }, current)
        return result
    if bool(member["felled"]):
        result = {
            "status": "ignored", "reason": "player_felled", "command": command,
            "message": "FELLED! Type !join or !revive to return!",
        }
        _store_action_result(db, action_id, "ignored", result, current, encounter["id"])
        _overlay_event(db, session_id, encounter["id"], "combat_blocked", {
            **result, "display_name": event["display_name"],
            "encounter_id": int(encounter["id"]),
        }, current)
        return result

    cooldown_filter = (
        "command='dodge'" if cooldown_command_filter(command) == ("dodge",)
        else "command IN ('attack','cast')"
    )
    if identity["web_user_id"] is not None:
        previous = db.execute(text(
            "SELECT a.command, a.occurred_at FROM web_stream_actions a "
            "JOIN web_stream_viewer_identities vi ON vi.platform=a.platform "
            "AND vi.platform_user_id=a.platform_user_id "
            "WHERE a.session_id=:session_id AND vi.web_user_id=:web_user_id "
            f"AND a.{cooldown_filter} "
            "AND a.verification_status='applied' AND a.id<>:action_id "
            "ORDER BY a.occurred_at DESC LIMIT 1"
        ), {
            "session_id": session_id, "web_user_id": identity["web_user_id"],
            "action_id": action_id,
        }).first()
    else:
        previous = db.execute(text(
            "SELECT command, occurred_at FROM web_stream_actions WHERE session_id=:session_id "
            "AND platform=:platform AND platform_user_id=:platform_user_id "
            f"AND {cooldown_filter} "
            "AND verification_status='applied' AND id<>:action_id "
            "ORDER BY occurred_at DESC LIMIT 1"
        ), {
            "session_id": session_id, "platform": event["platform"],
            "platform_user_id": event["platform_user_id"],
            "action_id": action_id,
        }).first()
    remaining = cooldown_remaining(
        previous[0] if previous else "",
        event["occurred_at"],
        previous[1] if previous else None,
    )
    if remaining:
        result = {"status": "ignored", "reason": "cooldown", "retry_after": remaining, "command": command}
        _store_action_result(db, action_id, "ignored", result, current, encounter["id"])
        return result

    weapon_power, spell_power = _equipment_power(
        db, identity["web_user_id"] if identity else None
    )
    roll = deterministic_combat_result(
        secret, encounter["id"], event["event_id"], command,
        weapon_power=weapon_power, spell_power=spell_power,
    )
    definition = ENCOUNTER_CATALOG.get(encounter["encounter_key"], {})
    damage_multiplier = float(definition.get("chat_damage_multiplier") or 1.0)
    roll["damage"] = apply_chat_damage_scaling(roll["damage"], damage_multiplier)
    roll["damage_multiplier"] = damage_multiplier
    dodged = False
    if command == "dodge":
        telegraph = db.execute(text(
            "SELECT state, cycle, opens_at, closes_at FROM web_stream_telegraphs "
            "WHERE encounter_id=:encounter_id LIMIT 1"
        ), {"encounter_id": encounter["id"]}).mappings().first()
        dodged = bool(
            telegraph
            and int(telegraph["opens_at"]) <= current
            and current <= int(telegraph["closes_at"])
        )
        if dodged:
            db.execute(text(
                "UPDATE web_stream_party_members SET dodged_cycle=:cycle, "
                "updated_at=:now WHERE id=:member_id"
            ), {
                "cycle": telegraph["cycle"], "now": current,
                "member_id": member["id"],
            })
    result = {
        "status": "applied", **roll, "event_id": event["event_id"],
        "display_name": event["display_name"], "encounter_id": int(encounter["id"]),
        "dodged": dodged,
    }
    damage = min(int(roll["damage"]), int(encounter["current_hp"]))
    result["damage"] = damage
    new_hp = max(0, int(encounter["current_hp"]) - damage)
    result["current_hp"] = new_hp
    result["max_hp"] = int(encounter["max_hp"])
    db.execute(text(
        "UPDATE web_stream_encounters SET current_hp=:current_hp, version=version+1 "
        "WHERE id=:encounter_id"
    ), {"current_hp": new_hp, "encounter_id": encounter["id"]})
    _store_action_result(db, action_id, "applied", result, current, encounter["id"])
    _overlay_event(db, session_id, encounter["id"], "combat_action", result, current)
    if new_hp == 0:
        result["encounter"] = _finish_encounter(db, session, encounter, True, current)
        _store_action_result(db, action_id, "applied", result, current, encounter["id"])
    return result
