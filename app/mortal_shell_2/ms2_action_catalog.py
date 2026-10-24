"""Validated Mortal Shell II viewer-power catalog.

The JSON contract is the single source for labels, fixed parameters, prices,
rarity, progression, and release state. The browser never supplies any of
those authoritative values.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.questlog_web.ms2_settings_mayhem import SETTINGS_BY_ID


QUESTLINK_CONTRACT_ROOT = Path(__file__).resolve().parents[1] / "questlink/contracts"
CATALOG_PATH = QUESTLINK_CONTRACT_ROOT / "ms2_actions_v1.json"
HELP_ACTIONS_PATH = (
    QUESTLINK_CONTRACT_ROOT / "ms2_help_actions_site_v1.json"
)
RARITIES = ("common", "rare", "epic", "legendary", "mythic")
UNLOCK_TYPES = ("starter", "level_or_hp", "hp_only")


def _default_parameter_values(parameters):
    return {
        key: definition["default"]
        for key, definition in (parameters or {}).items()
    }


def _rarity_for(action):
    price = int(action["price_hp"]["default"])
    risk = str(action.get("risk") or "low")
    if price >= 450 or risk == "extreme":
        return "legendary"
    if price >= 225 or risk == "high":
        return "epic"
    if price >= 100 or risk == "medium":
        return "rare"
    return "common"


def _normalize_native_action(action, position):
    capability_id = action["capability_id"]
    rarity = _rarity_for(action)
    parameter_contracts = dict(action.get("parameters") or {})
    starter_ids = {
        "ms2.second_wind", "ms2.riposte_rally", "ms2.hide_damage_numbers",
    }
    if capability_id in starter_ids:
        unlock = {"type": "starter"}
    elif rarity in {"common", "rare"}:
        unlock = {
            "type": "level_or_hp",
            "level_required": min(50, 5 + position),
            "hp_cost": max(300, int(action["price_hp"]["default"]) * 4),
        }
    else:
        unlock = {
            "type": "hp_only",
            "hp_cost": max(750, int(action["price_hp"]["default"]) * 5),
        }
    duration = action.get("duration_seconds")
    # r25's Windows bridge requires duration_seconds inside the signed ticket
    # for every timed native effect. Older catalog rows kept the same bounded
    # choice outside parameters for presentation. Merge that canonical choice
    # into the ticket contract so the site and bridge agree without accepting
    # viewer-supplied values.
    if isinstance(duration, dict) and "duration_seconds" not in parameter_contracts:
        allowed_durations = duration.get("choices") or [duration.get("default")]
        parameter_contracts["duration_seconds"] = {
            "type": "integer",
            "allowed": allowed_durations,
            "default": duration.get("default"),
        }
    cooldown = action.get("cooldown_seconds") or {}
    duration_is_cleanup_only = (
        isinstance(duration, dict)
        and duration.get("meaning") == "safety_cleanup_timeout_only"
    )
    effect_lifetime_label = (
        "Next 4 connected primary-weapon strikes"
        if capability_id == "ms2.frost_infusion" and duration_is_cleanup_only
        else f"{int(duration.get('default') or 0)}s duration"
        if isinstance(duration, dict) and int(duration.get("default") or 0) > 0
        else "Immediate effect"
    )
    dangerous_ids = {"ms2.shell_eject", "ms2.sheep_shift", "ms2.instant_fate"}
    return {
        **action,
        "label": action["name"],
        "rarity": rarity,
        "release_state": action.get("implementation_status") or "binding_required",
        "parameters": _default_parameter_values(parameter_contracts),
        "parameter_contracts": parameter_contracts,
        "duration_seconds": int(duration.get("default") or 0) if isinstance(duration, dict) else 0,
        "duration_is_cleanup_only": duration_is_cleanup_only,
        "effect_lifetime_label": effect_lifetime_label,
        "cooldown_seconds": int(cooldown.get("default") or 0),
        "activation_hp_cost": int(action["price_hp"]["default"]),
        "unlock": unlock,
        "hard_troll": capability_id in dangerous_ids,
    }


@lru_cache(maxsize=1)
def load_ms2_action_catalog():
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    native_actions = [
        _normalize_native_action(action, index)
        for index, action in enumerate(data.get("actions", []))
    ]
    help_contract = json.loads(HELP_ACTIONS_PATH.read_text(encoding="utf-8"))
    help_ids = {
        action["capability_id"]
        for action in native_actions
        if action.get("alignment") == "help"
    }
    contracted_help_ids = set(help_contract.get("production_verified_now") or []) | set(
        help_contract.get("binding_gated_or_future") or []
    )
    if (
        help_contract.get("schema_version") != 1
        or help_contract.get("contract_id")
        != "questlink.ms2.help-actions-site.v1"
        or help_contract.get("expected_catalog_count") != len(help_ids)
        or help_contract.get("expected_rendered_count") != len(help_ids)
        or contracted_help_ids != help_ids
    ):
        raise RuntimeError("Invalid Mortal Shell II Help-action site contract")
    if not any(action["capability_id"] == "ms2.shell_eject" for action in native_actions):
        native_actions.append(_normalize_native_action({
            "capability_id": "ms2.shell_eject",
            "name": "Knocked From Your Shell",
            "alignment": "hinder",
            "category": "life_state",
            "description": "Sever the streamer from their current Shell while keeping the living player alive.",
            "price_hp": {"default": 650, "min": 400, "max": 1500},
            "duration_seconds": None,
            "cooldown_seconds": {"default": 900, "min": 600, "max": 1800},
            "parameters": {},
            "stacking": "instant",
            "risk": "extreme",
            "implementation_status": "live_verification_pending",
            "native_evidence": [
                "Ability.Shell.Severed.Handler", "GameplayEffect.State.Severed",
            ],
        }, len(native_actions)))
    for action in native_actions:
        if action["capability_id"] == "ms2.instant_fate":
            action["release_state"] = "production_test_native_path_corrected"
            action["hard_troll"] = True
    native_ids = {
        action.get("capability_id") for action in native_actions
        if action.get("capability_id")
    }
    settings_actions = []
    # The native catalog already owns the three free starter slots (Second
    # Wind, Riposte Rally, and Hide the Numbers). Settings Mayhem actions are
    # earned/unlocked additions, not extra freebies.
    starter_ids = set()
    for index, definition in enumerate(SETTINGS_BY_ID.values()):
        rarity = "common" if index < 5 else "rare" if index < 11 else "epic" if index < 19 else "legendary"
        unlock = (
            {"type": "starter"}
            if definition["capability_id"] in starter_ids else
            {"type": "level_or_hp", "level_required": 5 + index, "hp_cost": definition["activation_hp_cost"] * 4}
            if rarity in {"common", "rare"} else
            {"type": "hp_only", "hp_cost": definition["activation_hp_cost"] * 5}
        )
        settings_actions.append({
            **definition, "alignment": "hinder", "rarity": rarity,
            "release_state": "native_confirmed_binding_required",
            "parameters": {"duration_seconds": definition["duration_seconds"]},
            "duration_is_cleanup_only": False,
            "effect_lifetime_label": f"{definition['duration_seconds']}s duration",
            "unlock": unlock,
        })
    # Settings Mayhem is an additional presentation/troll pack. It must never
    # replace the canonical native Help and Hinder catalog. Keep the native
    # action when both contracts use the same capability ID, then append only
    # genuinely new settings actions.
    data["actions"] = [
        *native_actions,
        *(action for action in settings_actions if action["capability_id"] not in native_ids),
    ]
    data["game_key"] = data.get("game_key") or data.get("game_id")
    data["game_name"] = data.get("game_name") or "Mortal Shell II"
    data["catalog_version"] = data.get("catalog_version") or data.get("catalog_id")
    data["supported_build"] = data.get("supported_build") or data.get("supported_game_build")
    data["adapter"] = data.get("adapter") or data.get("adapter_id")
    if data.get("game_key") != "mortal_shell_2":
        raise RuntimeError("Invalid Mortal Shell II action catalog game key")
    actions = data.get("actions")
    if not isinstance(actions, list) or not actions:
        raise RuntimeError("Mortal Shell II action catalog is empty")
    seen = set()
    for action in actions:
        capability_id = str(action.get("capability_id") or "")
        if not capability_id.startswith("ms2.") or capability_id in seen:
            raise RuntimeError("Invalid or duplicate Mortal Shell II capability")
        seen.add(capability_id)
        if action.get("rarity") not in RARITIES:
            raise RuntimeError(f"Invalid rarity for {capability_id}")
        if not isinstance(action.get("release_state"), str) or not action["release_state"]:
            raise RuntimeError(f"Invalid release state for {capability_id}")
        unlock = action.get("unlock") or {}
        if unlock.get("type") not in UNLOCK_TYPES:
            raise RuntimeError(f"Invalid unlock rule for {capability_id}")
        if not isinstance(action.get("parameters"), dict):
            raise RuntimeError(f"Missing fixed parameters for {capability_id}")
        for field in ("activation_hp_cost", "cooldown_seconds", "duration_seconds"):
            if not isinstance(action.get(field), int) or action[field] < 0:
                raise RuntimeError(f"Invalid {field} for {capability_id}")
    return data


def ms2_actions_by_id():
    return {
        action["capability_id"]: action
        for action in load_ms2_action_catalog()["actions"]
    }
