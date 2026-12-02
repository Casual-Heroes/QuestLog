"""Verified DD2 player-stat and ordinary-hit calculation adapter."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json

from sqlalchemy import text

from app.public_errors import PublicInputError
from app.db import get_db_session
from .catalog import GAME_ID, select_enemy_family_variant
from .game_wiki import stable_route_key


STATS = (
    "Hitpoint", "Stamina", "Attack", "Defence", "MagicAttack",
    "MagicDefence", "Weight", "Blow", "BlowResistance",
)


def _decimal(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise PublicInputError("A calculation input is not numeric.") from exc
    if not result.is_finite():
        raise PublicInputError("Calculation inputs must be finite.")
    if abs(result) > Decimal("1000000000"):
        raise PublicInputError("A calculation input is outside the supported range.")
    return result


def _json(value):
    try:
        result = json.loads(value or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return result if isinstance(result, dict) else {}


def calculation_documents(db, release_row_id):
    rows = db.execute(text("""
        SELECT stable_id, payload_json FROM sl_wiki_entities
        WHERE release_row_id=:release_id AND entity_type='formula'
    """), {"release_id": release_row_id}).mappings().all()
    return {
        row["stable_id"].rsplit(":", 1)[-1]: _json(row["payload_json"])
        for row in rows
    }


def active_vocation_status_boost(state, formula=None):
    """Return the verified automatic stat bonus for the active vocation.

    The runtime table is keyed by Job.  It is not a pool of points a player
    can distribute, so numeric boost values from browser state are deliberately
    ignored and the authoritative row is selected server-side.
    """
    current_job = int(str(state.get("vocation_id") or "0").rsplit(":", 1)[-1])
    rows = (formula or {}).get("extra_status_boosts") or []
    row = next((value for value in rows if int(value.get("Job") or 0) == current_job), {})
    keys = ("Hp", "Stamina", "Attack", "Defence", "MagicAttack", "MagicDefence")
    return {key: _decimal(row.get(key, 0)) for key in keys}


def player_stats(state, progression, formula=None):
    level = max(1, min(int(state.get("level") or 1), 999))
    current_job = int(str(state.get("vocation_id") or "0").rsplit(":", 1)[-1])
    growth_by_job = {
        int(row["job_id"]): row
        for row in progression.get("vocation_growth_multipliers") or []
    }
    correction_by_job = {
        int(row["job_id"]): row
        for row in progression.get("vocation_equip_corrections") or []
    }
    increments = {
        int(row["level"]): row for row in progression.get("level_increments") or []
    }
    default = progression.get("default_level_1") or {}
    caps = progression.get("level_cap_values") or {}
    raw_path = state.get("leveling_path")
    if raw_path is None:
        growth_job = int(state.get("leveling_vocation_id") or current_job)
        path = [growth_job] * (level - 1)
    else:
        if not isinstance(raw_path, list) or len(raw_path) != level - 1:
            raise PublicInputError("The leveling path must contain one vocation for each gained level.")
        path = [int(value) for value in raw_path]
    accum = {key: Decimal("0") for key in STATS}
    for gained_level, job_id in enumerate(path, 2):
        growth = growth_by_job.get(job_id)
        increment = increments.get(gained_level)
        if not growth or not increment:
            raise PublicInputError("The leveling path contains an unsupported level or vocation.")
        for key in STATS:
            if key not in increment:
                continue
            value = (
                accum[key]
                + _decimal(increment[key])
                * _decimal(growth.get(key, 1))
                * Decimal("10")
            )
            cap = _decimal(caps.get(key, value)) * Decimal("10")
            accum[key] = min(cap, value)
    correction = correction_by_job.get(current_job)
    if not correction:
        raise PublicInputError("The active vocation is not supported.")
    boost = active_vocation_status_boost(state, formula)
    boost_keys = {"Hitpoint": "Hp", "Stamina": "Stamina"}
    return {
        key: _decimal(default.get(key, 0))
        + accum[key] / Decimal("10")
        + _decimal(correction.get(key, 0))
        + _decimal(boost.get(boost_keys.get(key, key), 0))
        for key in STATS
    }


def build_attack_totals(db, release_row_id, state, progression, formula=None):
    totals = player_stats(state, progression, formula)
    selected_slots = list((state.get("slots") or {}).items())
    selected_ids = list(dict.fromkeys(value for _slot, value in selected_slots))
    if not selected_ids:
        return totals
    placeholders = ",".join(f":item_{index}" for index, _ in enumerate(selected_ids))
    params = {"release_id": release_row_id}
    params.update({f"item_{index}": value for index, value in enumerate(selected_ids)})
    rows = db.execute(text(f"""
        SELECT stable_id, payload_json FROM sl_wiki_entities
        WHERE release_row_id=:release_id AND stable_id IN ({placeholders})
    """), params).mappings().all()
    items = {row["stable_id"]: _json(row["payload_json"]) for row in rows}
    active_weapon_slot = state.get("active_weapon_slot")
    if active_weapon_slot not in {"primary_weapon", "secondary_weapon"}:
        active_weapon_slot = next(
            (slot for slot, _item_id in selected_slots if "weapon" in slot),
            None,
        )
    active_weapon_id = (state.get("slots") or {}).get(active_weapon_slot)
    weapon_ids = {
        item_id for slot, item_id in selected_slots if "weapon" in slot
    }
    for stable_id in selected_ids:
        item = items.get(stable_id) or {}
        combat = item.get("combat") or {}
        if stable_id == active_weapon_id or stable_id not in weapon_ids:
            totals["Attack"] += _decimal(combat.get("physical_attack", 0))
            totals["MagicAttack"] += _decimal(combat.get("magick_attack", 0))
        defenses = item.get("defenses") or {}
        totals["Defence"] += _decimal(
            defenses.get("physical_defense", defenses.get("physical", 0))
        )
        totals["MagicDefence"] += _decimal(
            defenses.get("magick_defense", defenses.get("magick", 0))
        )
    paths = state.get("enhancements") or {}
    profile_ids = [
        (items.get(item_id) or {}).get("enhancement_profile_id")
        for item_id in paths
    ]
    profile_ids = [value for value in profile_ids if value]
    if profile_ids:
        placeholders = ",".join(f":profile_{index}" for index, _ in enumerate(profile_ids))
        params = {"release_id": release_row_id}
        params.update({f"profile_{index}": value for index, value in enumerate(profile_ids)})
        profile_rows = db.execute(text(f"""
            SELECT stable_id, payload_json FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND stable_id IN ({placeholders})
        """), params).mappings().all()
        profiles = {row["stable_id"]: _json(row["payload_json"]) for row in profile_rows}
        for item_id, path in paths.items():
            profile_id = (items.get(item_id) or {}).get("enhancement_profile_id")
            profile = profiles.get(profile_id) or {}
            steps = {
                (str(row.get("style_id")), int(row.get("rank") or 0)): row
                for row in profile.get("steps") or []
            }
            for selection in path:
                step = steps.get((str(selection.get("style_id")), int(selection.get("rank") or 0))) or {}
                deltas = step.get("stat_deltas") or {}
                if item_id == active_weapon_id or item_id not in weapon_ids:
                    totals["Attack"] += _decimal(deltas.get("physical_attack", 0))
                    totals["MagicAttack"] += _decimal(deltas.get("magick_attack", 0))
                totals["Defence"] += _decimal(deltas.get("physical_defense", 0))
                totals["MagicDefence"] += _decimal(deltas.get("magick_defense", 0))
    return totals


def ordinary_damage(*, attack_base, enemy_defense, action_rate,
                    damage_rate=1, damage_rate_action=1):
    attack = _decimal(attack_base)
    defense = _decimal(enemy_defense)
    action = _decimal(action_rate)
    rate = _decimal(damage_rate)
    action_damage = _decimal(damage_rate_action)
    if action < 0 or action > 10 or rate < 0 or rate > 10 or action_damage < 0 or action_damage > 10:
        raise PublicInputError("Damage multipliers are outside the supported range.")
    post_defense = attack - defense
    if post_defense <= 0:
        return {
            "available": False,
            "reason": "The verified minimum-damage branch is unavailable for this input.",
        }
    return {
        "available": True,
        "attack_base": str(attack),
        "enemy_defense": str(defense),
        "post_defense": str(post_defense),
        "action_rate": str(action),
        "damage_rate": str(rate),
        "damage_rate_action": str(action_damage),
        "raw_damage": str(post_defense * action * rate * action_damage),
        "display_policy": "Round for presentation only.",
    }


def enemy_matchup_payload(
    db, release_row_id, enemy_id, mode="normal", variant_id="", reveal=False,
):
    row = db.execute(text("""
        SELECT canonical_label, safe_label, spoiler_hidden, payload_json
        FROM sl_wiki_entities
        WHERE release_row_id=:release_id
          AND (stable_id=:enemy_id OR route_key=:enemy_id)
          AND entity_type IN ('enemy', 'boss') AND is_public=1 LIMIT 1
    """), {"release_id": release_row_id, "enemy_id": enemy_id}).mappings().first()
    if not row:
        raise PublicInputError("Enemy or boss not found.")
    payload = _json(row["payload_json"])
    payload = select_enemy_family_variant(payload, variant_id)
    combat_modes = payload.get("combat_modes") or payload.get("combat_profiles") or []
    if payload.get("family_id"):
        combat_modes = [payload.get("default_combat") or {}]
    combat = next((value for value in combat_modes if value.get("mode") == mode), None)
    if not combat:
        raise PublicInputError("The selected combat mode is unavailable.")
    stats = combat.get("combat_stats") or combat.get("status")
    if not stats:
        raise PublicInputError("The selected combat mode has no verified defenses.")
    vitality = combat.get("vitality") or combat.get("hit") or {}
    status_buildup = combat.get("status_buildup") or {}
    if status_buildup.get("availability") not in {"joined", "available"}:
        joined_modes = (payload.get("status_profile") or {}).get("combat_modes") or []
        if payload.get("family_id"):
            joined_modes = [payload.get("default_status") or {}]
        joined = next((value for value in joined_modes if value.get("mode") == mode), None)
        if joined and joined.get("join_status") == "joined":
            status_buildup = {
                "availability": "joined",
                "confidence": joined.get("confidence"),
                "status_matchup_inputs": joined.get("status_matchup_inputs") or [],
                "immunity_profile_hash": joined.get("immunity_profile_hash"),
            }
    hidden = bool(row["spoiler_hidden"]) and not reveal
    return {
        "id": enemy_id,
        "variant_id": (
            stable_route_key(payload.get("selected_variant_id"))
            if payload.get("selected_variant_id") else None
        ),
        "name": (
            row["safe_label"]
            if row["spoiler_hidden"] and not reveal
            else row["canonical_label"]
        ),
        "mode": mode,
        "hp": vitality.get("hp", vitality.get("root_hp_candidate")),
        "hp_semantics": vitality.get("hp_semantics", vitality.get("root_hp_basis")),
        "physical_defense": stats.get("defense"),
        "magick_defense": stats.get("magick_defense"),
        "weaknesses": {} if hidden else combat.get("weaknesses") or {},
        "status_buildup": status_buildup or {
            "availability": "unavailable",
            "reason": "No verified status buildup branch is supplied.",
        },
        "acquisition": {} if hidden else payload.get("acquisition") or {},
        "locations": [] if hidden else payload.get("locations") or payload.get("location_refs") or [],
    }
