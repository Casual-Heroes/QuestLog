"""Player-facing adapters for the verified Mortal Shell II reference release."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from collections import Counter
from functools import lru_cache
from pathlib import Path

from .mortal_shell_2_releases import (
    STEAM_BUILD_ID,
    active_release,
    artifact_build_is_compatible,
    load_dataset_envelope,
    load_release_artifact_json,
    load_shell_health_supplement,
    reference_catalog,
)


_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_DISPLAY_KEYS = (
    "displayname", "display_name", "weaponname", "weapon_name",
    "itemname", "item_name", "name",
)
_PROGRESSION_KEYS = (
    "progression", "progressionobject", "progression_object",
    "weaponprogression", "weapon_progression",
)
_GAME_MARKUP = re.compile(r"<[^>]*>")
_UPGRADE_PLACEHOLDER = re.compile(r"\{([A-Z])\}")

_SHELL_DATASETS = {
    "Eredrim": ("attributes_shell_eredrim", "eredrim"),
    "Genessa": ("attributes_genessa", "genessa"),
    "Gragu": ("attributes_gragu", "gragu"),
    "KnightLady": ("attributes_knightlady", "proxima"),
    "Necrophage": ("attributes_necrophage", "necrophage"),
    "Smert": ("attributes_smert", "smert"),
    "Thorn": ("attributes_thorn", "thorn"),
    "Tiel": ("attributes_tiel", "tiel"),
}

_SHELL_PROGRESSION_IDS = {
    "Eredrim": "eredrim",
    "Genessa": "genessa",
    "Gragu": "gragu",
    "KnightLady": "proxima",
    "Necrophage": "lazlo",
    "Smert": "smert",
    "Thorn": "sariel",
    "Tiel": "tiel",
}

_SHELL_RESISTANCES = (
    ("frost", "Frost", "SpartaHealthSet.FrostResistance"),
    ("shock", "Shock", "SpartaHealthSet.ShockResistance"),
    ("curse", "Curse", "SpartaHealthSet.CurseResistance"),
    ("bleed", "Bleed", "SpartaHealthSet.BleedResistance"),
)

_SHELL_COMBAT_STATS = (
    ("ability_energy_cost", "Ability energy", "ShellAbilityAttributeSet.PrimaryEnergyCost", "number"),
    ("secondary_energy_cost", "Second ability energy", "ShellAbilityAttributeSet.SecondaryEnergyCost", "number"),
    ("ability_cooldown", "Ability cooldown", "ShellAbilityAttributeSet.Cooldown", "seconds"),
    ("ability_duration", "Ability duration", "ShellAbilityAttributeSet.Duration", "seconds"),
    ("ability_damage", "Ability damage", "ShellAbilityAttributeSet.Damage", "number"),
    ("ability_max_damage", "Maximum ability damage", "ShellAbilityAttributeSet.MaxDamage", "number"),
    ("ability_poise_damage", "Ability poise damage", "ShellAbilityAttributeSet.PoiseDamage", "number"),
    ("ability_max_poise_damage", "Maximum poise damage", "ShellAbilityAttributeSet.MaxPoiseDamage", "number"),
    ("damage_reduction", "Damage reduction", "ShellAbilityAttributeSet.DamageReduction", "ratio"),
    ("resolve_gain", "Resolve gain", "ShellAbilityAttributeSet.ResolveGainBoost", "multiplier"),
)

# WBP_Tarstones_Slots in the active extracted UI defines one blue, purple,
# and red slot for each weapon plus four independent Support slots.
TARSTONE_WEAPON_SLOT_COLORS = ("blue", "purple", "red")
TARSTONE_SUPPORT_SLOT_COUNT = 4

# BPC_Player_Progression keeps these as two different systems. MaxBondingPoints
# and TierThresholds describe permanent Glimpse investment. StartingMaxShellPoints
# is a per-shell, refundable ability budget and must never be conflated with it.
SHELL_MAX_GLIMPSES = 27
SHELL_BOND_TIER_THRESHOLDS = (1, 5, 15, 27)

_SITE_RUNTIME_PATH = (
    Path(__file__).resolve().parent
    / "data" / f"mortal_shell_2_site_runtime_{STEAM_BUILD_ID}.json"
)
_BASELINE_SITE_RUNTIME_PATH = (
    Path(__file__).resolve().parent
    / "data" / "mortal_shell_2_site_runtime_25478144.json"
)
_HARROS_PROFILE_PATH = (
    Path(__file__).resolve().parent
    / "data" / f"mortal_shell_2_harros_profile_{STEAM_BUILD_ID}.json"
)
_PERMANENT_PICKUPS_PATH = (
    Path(__file__).resolve().parent
    / "data" / f"mortal_shell_2_permanent_pickups_{STEAM_BUILD_ID}.json"
)
_CHARACTER_PROGRESSION_PATH = (
    Path(__file__).resolve().parent
    / "data" / f"mortal_shell_2_character_progression_{STEAM_BUILD_ID}.json"
)
_TARSTONE_SYSTEM_PATH = (
    Path(__file__).resolve().parent
    / "data" / f"mortal_shell_2_tarstone_system_{STEAM_BUILD_ID}.json"
)
_BASELINE_TARSTONE_SYSTEM_PATH = (
    Path(__file__).resolve().parent
    / "data" / "mortal_shell_2_tarstone_system_25478144.json"
)
_SEALS_PATH = (
    Path(__file__).resolve().parent
    / "data" / f"mortal_shell_2_seals_{STEAM_BUILD_ID}.json"
)
_BASELINE_CHARACTER_PROGRESSION_PATH = (
    Path(__file__).resolve().parent
    / "data" / "mortal_shell_2_character_progression_25133113.json"
)
_PREVIOUS_CHARACTER_PROGRESSION_PATH = (
    Path(__file__).resolve().parent
    / "data" / "mortal_shell_2_character_progression_25478144.json"
)
_CHARACTER_PROGRESSION_SOURCE_SHA256 = (
    "1347a36b91635ae5f6767482934f352ef214e7ad47c72bce53a8388f4a14712a"
)


def _release_json(relative_path):
    release = active_release()
    if not release:
        return None
    try:
        return load_release_artifact_json(relative_path, release=release)
    except (KeyError, TypeError, ValueError):
        return None


@lru_cache(maxsize=1)
def seal_reference():
    """Return the compact public Seal equipment and action contract."""
    try:
        payload = json.loads(_SEALS_PATH.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        payload = None
    if not isinstance(payload, dict):
        catalog = _release_json("datasets/seals/seals.json")
        ability_catalog = _release_json("datasets/seals/seal_abilities.json")
        tracking = _release_json("datasets/seals/runtime_tracking_contract.json")
        seals = catalog.get("seals") if isinstance(catalog, dict) else None
        abilities = (
            ability_catalog.get("abilities")
            if isinstance(ability_catalog, dict) else None
        )
        if (
            catalog.get("dataset") != "ms2_seals"
            or not artifact_build_is_compatible(catalog)
            or catalog.get("public_seal_count") != 4
            or not isinstance(seals, list)
            or len(seals) != 4
            or not isinstance(abilities, list)
            or not artifact_build_is_compatible(tracking)
        ):
            return {}
        actions = {}
        for action in abilities:
            if isinstance(action, dict) and action.get("seal_id"):
                actions.setdefault(str(action["seal_id"]), []).append(
                    deepcopy(action)
                )
        payload = {
            "schema": "questlog.ms2.seals.v1",
            "steam_build_id": STEAM_BUILD_ID,
            "seal_count": 4,
            "seals": [
                {
                    **deepcopy(row),
                    "name": str(row.get("display_name") or ""),
                    "actions": actions.get(str(row.get("seal_id") or ""), []),
                }
                for row in seals
            ],
            "tracking_fields": list((tracking or {}).get("fields") or []),
            "save_warning": str((tracking or {}).get("save_warning") or ""),
        }
    seals = payload.get("seals") if isinstance(payload, dict) else None
    if (
        payload.get("schema") != "questlog.ms2.seals.v1"
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
        or payload.get("seal_count") != 4
        or not isinstance(seals, list)
        or len(seals) != 4
    ):
        return {}
    return deepcopy(payload)


@lru_cache(maxsize=1)
def tarstone_system_reference():
    """Return the compact, source-verified Tarstone lifecycle contract."""
    try:
        payload = json.loads(_TARSTONE_SYSTEM_PATH.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        try:
            payload = json.loads(
                _BASELINE_TARSTONE_SYSTEM_PATH.read_text(encoding="utf-8")
            )
            if artifact_build_is_compatible(payload):
                payload["steam_build_id"] = STEAM_BUILD_ID
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            return {}
    if (
        payload.get("schema") != "questlog.ms2.tarstone-system.v1"
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
    ):
        return {}
    return payload


def _with_tarstone_system(rows):
    """Attach class and fragile-state facts without changing decoded effects."""
    contract = tarstone_system_reference()
    classes = contract.get("classes") or {}
    fragile = contract.get("fragile_stones") or {}
    enriched = []
    for source in rows or []:
        row = deepcopy(source)
        class_key = "support" if row.get("category") == "support" else str(
            row.get("color") or "blue"
        ).casefold()
        stone_class = classes.get(class_key) or {}
        row["system_class"] = stone_class.get("key") or "combat"
        row["system_class_label"] = stone_class.get("label") or "Tarstone"
        row["system_class_description"] = stone_class.get("description") or ""
        fragile_contract = fragile.get(str(row.get("asset_id") or ""))
        row["is_fragile"] = bool(fragile_contract)
        row["fragile"] = deepcopy(fragile_contract) if fragile_contract else None
        enriched.append(row)
    return _with_support_tarstone_effects(enriched)


def _support_metric(tag, label, value, display, impact_key, impact_label):
    return {
        "tag": tag,
        "label": label,
        "value": value,
        "display": display,
        "impact_key": impact_key,
        "impact_label": impact_label,
    }


def _with_support_tarstone_effects(rows):
    """Expose fixed and text-encoded support effects as player-facing levels."""
    exact_levels = {
        "Support_BlackFleece": [{
            "level": 1,
            "effect": (
                "Consume 40 Resolve in sheep form to become the black sheep, "
                "unleash a halberd assault, and remain invulnerable during it."
            ),
            "metrics": [_support_metric(
                "Support.BlackFleece.ResolveCost", "Resolve cost", 40, "40",
                "resolve", "Resolve",
            )],
        }],
        "Support_BlackLantern": [
            {
                "level": level,
                "effect": (
                    "After a parry, perfect guard, or perfect harden, the next "
                    f"melee hit restores {amount}% of maximum health."
                ),
                "metrics": [_support_metric(
                    "Support.BlackLantern.MaxHealthRestore",
                    "Maximum health restored", amount / 100, f"{amount}%",
                    "sustain", "Health & sustain",
                )],
            }
            for level, amount in enumerate((10, 20, 30), start=1)
        ],
        "Support_ForsakenVow": [
            {
                "level": level,
                "effect": (
                    f"During Night Mode, gain {amount}% bonus melee attack "
                    "damage; sidearm and shell ability remain disabled."
                ),
                "metrics": [_support_metric(
                    "Support.ForsakenVow.MeleeDamageBonus",
                    "Melee attack damage", amount / 100, f"+{amount}%",
                    "damage", "Damage",
                )],
            }
            for level, amount in enumerate((50, 75, 100), start=1)
        ],
        "Support_Glimpse": [{
            "level": 1,
            "effect": (
                "After 20 defeated enemies consume its durability, the stone "
                "breaks and grants 3 Glimpses."
            ),
            "metrics": [
                _support_metric(
                    "FragileTarstone_Glimpse_Durability",
                    "Enemies defeated before breaking", 20, "20",
                    "utility", "Utility",
                ),
                _support_metric(
                    "UpgradeStat.Tarstone.Support.GlimpseBreak",
                    "Glimpses granted on break", 3, "3",
                    "economy", "Economy",
                ),
            ],
        }],
        "Support_Knowledge": [{
            "level": 1,
            "effect": (
                "While continuously locked on to the same enemy, deal 5% more "
                "damage per second, up to 25%; changing or losing lock-on resets it."
            ),
            "metrics": [
                _support_metric(
                    "Support.Knowledge.DamagePerSecond", "Damage per second",
                    .05, "+5%", "damage", "Damage",
                ),
                _support_metric(
                    "Support.Knowledge.MaximumDamage", "Maximum damage bonus",
                    .25, "+25%", "damage", "Damage",
                ),
            ],
        }],
        "Support_MourningBell": [{
            "level": 1,
            "effect": (
                "During Night Mode, deal increased melee poise damage while "
                "melee attacks are 15% slower; both effects are dormant by day."
            ),
            "metrics": [_support_metric(
                "Support.MourningBell.AttackSpeedPenalty",
                "Melee attack speed", -.15, "-15%", "utility", "Utility",
            )],
        }],
    }
    egon_description = (
        "Upon death inside a Dungeon, revive at its entrance and prevent Gloom "
        "loss for that death. Durability decreases on activation."
    )
    enriched = []
    for source in rows or []:
        row = deepcopy(source)
        if row.get("category") != "support":
            enriched.append(row)
            continue
        source_id = str(row.get("source_id") or "")
        if source_id == "Support_DungeonRespawn":
            row["name"] = "Egon's Stone"
            row["description"] = egon_description
        elif source_id == "Support_Glimpse":
            row["description"] = (
                "Its durability decreases as enemies are defeated; when it "
                "breaks, it grants Glimpses."
            )
        levels = deepcopy(exact_levels.get(source_id) or [])
        if levels:
            row["levels"] = levels
            row["max_level"] = len(levels)
            row["has_exact_values"] = True
            row["impact_keys"] = sorted({
                metric["impact_key"]
                for level in levels for metric in level.get("metrics", [])
            })
        elif not row.get("levels") and row.get("description"):
            row["levels"] = [{
                "level": 1,
                "effect": str(row["description"]),
                "metrics": [],
            }]
            row["max_level"] = max(1, int(row.get("max_level") or 1))
        enriched.append(row)
    return enriched


@lru_cache(maxsize=1)
def character_progression_reference():
    """Return the compact Harbinger level/stat contract."""
    try:
        payload = json.loads(
            _CHARACTER_PROGRESSION_PATH.read_text(encoding="utf-8")
        )
    except (OSError, ValueError, json.JSONDecodeError):
        payload = None
    if not isinstance(payload, dict):
        # The current handoff does not publish a separate compact progression
        # contract. Reuse the reviewed adapter only when its authoritative
        # source asset is byte-identical to the baseline build.
        release = active_release()
        other_path = Path(str((release or {}).get("_directory") or "")) / (
            "asset_catalog/other.jsonl"
        )
        source_hash = ""
        try:
            with other_path.open("r", encoding="utf-8") as source:
                for line in source:
                    if '"asset_id":"BPC_Player_Progression"' not in line:
                        continue
                    source_hash = str(json.loads(line).get("source_sha256") or "")
                    break
            if source_hash == _CHARACTER_PROGRESSION_SOURCE_SHA256:
                payload = json.loads(
                    _BASELINE_CHARACTER_PROGRESSION_PATH.read_text(encoding="utf-8")
                )
                payload["steam_build_id"] = STEAM_BUILD_ID
                payload["source_asset_sha256"] = source_hash
        except (OSError, ValueError, json.JSONDecodeError):
            payload = None
    if (
        not isinstance(payload, dict)
        or not isinstance((payload.get("level_costs") or {}).get("rows"), list)
    ):
        release = active_release()
        if str((release or {}).get("baseline_build_id") or "25478144") == "25478144":
            try:
                payload = json.loads(
                    _PREVIOUS_CHARACTER_PROGRESSION_PATH.read_text(
                        encoding="utf-8"
                    )
                )
                payload["steam_build_id"] = STEAM_BUILD_ID
            except (OSError, ValueError, json.JSONDecodeError):
                payload = None
    tracks = payload.get("tracks") if isinstance(payload, dict) else None
    level_costs = payload.get("level_costs") if isinstance(payload, dict) else None
    level_cost_rows = (
        level_costs.get("rows") if isinstance(level_costs, dict) else None
    )
    if (
        payload.get("schema") != "questlog.ms2.character-progression.v1"
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
        or payload.get("minimum_level") != 1
        or payload.get("maximum_level") != 160
        or not isinstance(tracks, list)
        or len(tracks) != 7
        or not isinstance(level_cost_rows, list)
        or len(level_cost_rows) != 160
        or level_costs.get("ready") is not True
        or level_cost_rows[0].get("level") != 1
        or level_cost_rows[0].get("cost_from_previous") != 0
        or level_cost_rows[1].get("cost_from_previous") != 1132
        or level_cost_rows[-1].get("level") != 160
        or level_cost_rows[-1].get("cost_from_previous") != 70499
        or level_cost_rows[-1].get("cumulative_from_level_1") != 6277882
    ):
        return {}
    return deepcopy(payload)


def _maximum_character_shell_health_multiplier():
    contract = character_progression_reference()
    purchases = max(
        0,
        int(contract.get("maximum_level") or 1)
        - int(contract.get("minimum_level") or 1),
    )
    track = next((
        row for row in contract.get("tracks") or []
        if row.get("key") == "shell_health_percent"
    ), {})
    initial = [float(value or 0) for value in track.get("initial_sequence") or []]
    repeating = [
        float(value or 0) for value in track.get("repeating_sequence") or []
    ]
    total = sum(initial[:purchases])
    remaining = max(0, purchases - len(initial))
    if repeating and remaining:
        cycles, tail = divmod(remaining, len(repeating))
        total += cycles * sum(repeating) + sum(repeating[:tail])
    return float(
        (contract.get("base_stats") or {}).get("shell_health_multiplier") or 1
    ) + total / 100


def _permanent_pickup_display_text(stage, text_key):
    """Resolve authored pickup tokens and remove Unreal rich-text markup."""
    rendered_key = f"rendered_{text_key}_en"
    text = str(stage.get(rendered_key) or stage.get(text_key) or "")
    stats = stage.get(
        "active_stats" if text_key == "active_text" else "passive_stats"
    ) or {}

    def percent(value):
        return f"{_display_number(round(float(value) * 100, 4))}%"

    replacements = {}
    if text_key == "active_text":
        if "UpgradeStat.PPItem.Mitigation.Active" in stats:
            replacements["X"] = percent(
                stats["UpgradeStat.PPItem.Mitigation.Active"]
            )
        elif "UpgradeStat.PPItem.RestoreResolve" in stats:
            replacements["X"] = _display_number(
                stats["UpgradeStat.PPItem.RestoreResolve"]
            )
        elif "UpgradeStat.PPItem.Heal.Active" in stats:
            replacements["X"] = percent(stats["UpgradeStat.PPItem.Heal.Active"])
        if "UpgradeStat.PPItem.Duration" in stats:
            replacements["Y"] = (
                f"{_display_number(stats['UpgradeStat.PPItem.Duration'])}s"
            )
    else:
        if "UpgradeStat.PPItem.Mitigation.Passive" in stats:
            replacements["Z"] = percent(
                stats["UpgradeStat.PPItem.Mitigation.Passive"]
            )
        if "UpgradeStat.PPItem.Heal.Threshold" in stats:
            replacements["Z"] = percent(stats["UpgradeStat.PPItem.Heal.Threshold"])
        if "UpgradeStat.PPItem.Chance" in stats:
            replacements["Y"] = percent(stats["UpgradeStat.PPItem.Chance"])
        elif "UpgradeStat.PPItem.DamageReduction.Passive" in stats:
            replacements["Y"] = percent(
                stats["UpgradeStat.PPItem.DamageReduction.Passive"]
            )
        if "UpgradeStat.PPItem.EnemyHP" in stats:
            replacements["X"] = percent(
                1 - float(stats["UpgradeStat.PPItem.EnemyHP"])
            )

    for token, value in replacements.items():
        text = text.replace(f"{{{token}}}", value)
    return _clean_game_text(text)


@lru_cache(maxsize=1)
def permanent_pickup_reference():
    """Return the compact, player-facing permanent-pickup contract."""
    try:
        payload = json.loads(
            _PERMANENT_PICKUPS_PATH.read_text(encoding="utf-8")
        )
    except (OSError, ValueError, json.JSONDecodeError):
        payload = None
    if not isinstance(payload, dict):
        source = _release_json(
            "datasets/permanent_pickups/permanent_pickups.json"
        )
        locations = _release_json(
            "datasets/permanent_pickups/pickup_locations.json"
        )
        source_items = source.get("items") if isinstance(source, dict) else None
        location_rows = (
            locations.get("locations") if isinstance(locations, dict) else None
        )
        if (
            source.get("dataset") != "ms2_permanent_pickups"
            or int(source.get("schema_version") or 0) != 2
            or not artifact_build_is_compatible(source)
            or not isinstance(source_items, list)
            or len(source_items) != 15
            or not isinstance(location_rows, list)
        ):
            return {}
        by_item = {}
        for location in location_rows:
            if isinstance(location, dict) and location.get("item_id"):
                by_item.setdefault(str(location["item_id"]), []).append(
                    deepcopy(location)
                )
        items = []
        for source_item in source_items:
            item = deepcopy(source_item)
            item_id = str(item.get("item_id") or "")
            item_locations = by_item.get(item_id, [])
            icon = item.get("icon") if isinstance(item.get("icon"), dict) else {}
            item.update({
                "name": str(item.get("display_name") or item_id),
                "icon_reference": str(icon.get("source_reference") or ""),
                "media_ready": icon.get("media_ready") is True,
                "acquisition_locations": item_locations,
                "acquisition_count": len(item_locations),
                "acquisition_mapped": bool(item_locations),
                "acquisition_label": (
                    str(item_locations[0].get("region") or "")
                    if item_locations else ""
                ),
                "calculator_ready": bool(item.get("stages")),
                "calculator_boundary": str(
                    (source.get("publication_rules") or {}).get(
                        "custom_calculation_boundary"
                    ) or ""
                ),
            })
            items.append(item)
        payload = {
            "schema": "questlog.ms2.permanent-pickups.v2",
            "steam_build_id": STEAM_BUILD_ID,
            "item_count": len(items),
            "familiarity_item_count": source.get("familiarity_item_count"),
            "permanent_stat_pickup_count": source.get(
                "permanent_stat_pickup_count"
            ),
            "authored_stage_count": sum(
                len(item.get("stages") or []) for item in items
            ),
            "location_record_count": len(location_rows),
            "items": items,
            "tracking": deepcopy(source.get("runtime_contract") or {}),
            "boundaries": deepcopy(source.get("publication_rules") or {}),
        }
    items = payload.get("items") if isinstance(payload, dict) else None
    if (
        payload.get("schema") not in {
            "questlog.ms2.permanent-pickups.v1",
            "questlog.ms2.permanent-pickups.v2",
        }
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
        or payload.get("item_count") != 15
        or not isinstance(items, list)
        or len(items) != 15
        or sum(len(item.get("stages") or []) for item in items) != 38
    ):
        return {}
    for item in items:
        for stage in item.get("stages") or []:
            stage["display_active_text"] = _permanent_pickup_display_text(
                stage, "active_text"
            )
            stage["display_passive_text"] = _permanent_pickup_display_text(
                stage, "passive_text"
            )
    return deepcopy(payload)


@lru_cache(maxsize=1)
def _harros_profile():
    try:
        payload = json.loads(_HARROS_PROFILE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        payload = None
    if not isinstance(payload, dict):
        source = _release_json("datasets/shell_profiles/harros_profile.json")
        attributes = (
            source.get("base_attributes") if isinstance(source, dict) else None
        )
        ability = source.get("ability") if isinstance(source, dict) else None
        resistances_source = (
            attributes.get("status_resistance")
            if isinstance(attributes, dict) else None
        )
        if (
            source.get("dataset") != "ms2_shell_profile"
            or not artifact_build_is_compatible(source)
            or source.get("shell_id") != "harros"
            or not isinstance(resistances_source, dict)
            or not isinstance(ability, dict)
        ):
            return {}
        resistances = [
            {
                "key": key,
                "label": key.title(),
                "value": float(value),
                "display": _display_number(value),
            }
            for key, value in resistances_source.items()
        ]
        strongest = max(resistances, key=lambda row: row["value"])
        weakest = min(resistances, key=lambda row: row["value"])
        health = float(attributes.get("max_shell_health") or 0)
        energy = float(ability.get("primary_energy_cost") or 0)
        cooldown = float(ability.get("cooldown_seconds") or 0)
        duration = float(ability.get("shell_ability_duration_attribute") or 0)
        site_contract = source.get("site_contract") or {}
        payload = {
            "schema": "questlog.ms2.shell-profile.v1",
            "steam_build_id": STEAM_BUILD_ID,
            "source_id": "Harros",
            "name": str(source.get("display_name") or "Harros"),
            "full_name": str(source.get("full_display_name") or ""),
            "gameplay_tag": "CharacterId.Player.Shell.Harros",
            "data_scope": "verified-prologue-base-profile",
            "profile_label": str(site_contract.get("label") or ""),
            "profile_warning": str(site_contract.get("warning") or ""),
            "builder_selectable": site_contract.get("allow_base_stat_matchups") is True,
            "progression_supported": False,
            "gloom_supported": False,
            "shell_points_supported": False,
            "bond_supported": False,
            "memory_count": 0,
            "total_memory_cost": 0,
            "total_memory_reward": 0,
            "uses_source_label": False,
            "shell_health": health,
            "shell_health_display": _display_number(health),
            "shell_health_levels": [health],
            "maximum_gloom_level": 1,
            "shell_health_max": health,
            "shell_health_max_display": _display_number(health),
            "resistances": resistances,
            "resistance_total": sum(row["value"] for row in resistances),
            "resistance_average": (
                sum(row["value"] for row in resistances) / len(resistances)
            ),
            "strongest_resistance": strongest,
            "weakest_resistance": weakest,
            "combat_stats": [
                {"key": "ability_energy_cost", "label": "Ability energy", "value": energy, "display": _display_number(energy), "mode": "number"},
                {"key": "ability_cooldown", "label": "Ability cooldown", "value": cooldown, "display": f"{_display_number(cooldown)} sec", "mode": "seconds"},
                {"key": "ability_duration", "label": "Ability duration attribute", "value": duration, "display": f"{_display_number(duration)} sec", "mode": "seconds"},
            ],
            "combat_values": {
                "ability_energy_cost": energy,
                "ability_cooldown": cooldown,
                "ability_duration": duration,
            },
            "ability": {
                "name": str(ability.get("display_name") or ""),
                "description": _clean_game_text(ability.get("description")),
                "radius": ability.get("radius"),
                "primary_energy_cost": energy,
                "cooldown_seconds": cooldown,
                "blueprint_duration_seconds": ability.get(
                    "ability_blueprint_duration_seconds"
                ),
                "duration_attribute_seconds": duration,
                "minimum_charges": (ability.get("charges") or {}).get("minimum"),
                "maximum_charges": (ability.get("charges") or {}).get("maximum"),
                "initial_charges": (ability.get("charges") or {}).get("initial"),
                "state_tag": str(ability.get("state_tag") or ""),
                "damage_calculation_supported": False,
                "damage_note": str(ability.get("damage_semantics") or ""),
            },
            "upgrade_count": 0,
            "upgrades": [],
            "shell_point_capacity": 0,
            "stat_edges": [],
        }
    if (
        not isinstance(payload, dict)
        or payload.get("schema") != "questlog.ms2.shell-profile.v1"
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
        or payload.get("source_id") != "Harros"
    ):
        return {}
    return payload


@lru_cache(maxsize=1)
def _solomon_profile():
    """Build Solomon's explicitly base-only current-build profile."""
    source = _release_json(
        "datasets/build_update_26073152/solomon_current_build_profile.json"
    )
    ability = source.get("primary_ability") if isinstance(source, dict) else None
    resistance_source = (
        source.get("status_resistances") if isinstance(source, dict) else None
    )
    if (
        source.get("dataset") != "ms2_solomon_current_build_profile"
        or str(source.get("steam_build_id")) != STEAM_BUILD_ID
        or source.get("shell_id") != "solomon"
        or source.get("progression_controls_enabled") is not False
        or not isinstance(ability, dict)
        or not isinstance(resistance_source, dict)
    ):
        return {}
    resistances = [
        {
            "key": str(key).casefold(),
            "label": str(key),
            "value": float(value),
            "display": _display_number(value),
        }
        for key, value in resistance_source.items()
    ]
    health = float(source.get("base_shell_health") or 0)
    energy = float(ability.get("energy_cost") or 0)
    cooldown = float(ability.get("cooldown_seconds") or 0)
    damage = float(ability.get("base_damage") or 0)
    return {
        "source_id": "Solomon",
        "name": str(source.get("display_name") or "Solomon"),
        "full_name": str(source.get("display_name") or "Solomon"),
        "gameplay_tag": "CharacterId.Player.Shell.Solomon",
        "data_scope": str(source.get("profile_status") or ""),
        "profile_label": "Verified base and ability profile",
        "profile_warning": str(source.get("progression_gate") or ""),
        "builder_selectable": True,
        "progression_supported": False,
        "gloom_supported": False,
        "shell_points_supported": False,
        "bond_supported": False,
        "memory_count": 0,
        "total_memory_cost": 0,
        "total_memory_reward": 0,
        "uses_source_label": False,
        "shell_health": health,
        "shell_health_display": _display_number(health),
        "shell_health_levels": [health],
        "maximum_gloom_level": 1,
        "resistances": resistances,
        "resistance_total": sum(row["value"] for row in resistances),
        "resistance_average": (
            sum(row["value"] for row in resistances) / len(resistances)
        ),
        "strongest_resistance": max(resistances, key=lambda row: row["value"]),
        "weakest_resistance": min(resistances, key=lambda row: row["value"]),
        "combat_stats": [
            {"key": "ability_energy_cost", "label": "Ability energy", "value": energy, "display": _display_number(energy), "mode": "number"},
            {"key": "ability_cooldown", "label": "Ability cooldown", "value": cooldown, "display": f"{_display_number(cooldown)} sec", "mode": "seconds"},
            {"key": "ability_damage", "label": "Ability damage", "value": damage, "display": _display_number(damage), "mode": "number"},
            {"key": "damage_reduction", "label": "Damage reduction", "value": ability.get("damage_reduction"), "display": _display_number(ability.get("damage_reduction")), "mode": "ratio"},
        ],
        "combat_values": {
            "ability_energy_cost": energy,
            "ability_cooldown": cooldown,
            "ability_damage": damage,
            "damage_reduction": ability.get("damage_reduction"),
        },
        "ability": deepcopy(ability),
        "upgrade_count": 0,
        "upgrades": [],
        "shell_point_capacity": 0,
        "stat_edges": [],
    }


def _with_verified_base_profiles(rows):
    """Add base-only Shells without inventing their missing progression math."""
    rows = deepcopy(rows) if isinstance(rows, list) else []
    harros = _harros_profile()
    if harros and not any(row.get("source_id") == "Harros" for row in rows):
        rows.append(deepcopy(harros))
    solomon = _solomon_profile()
    if solomon and not any(row.get("source_id") == "Solomon" for row in rows):
        rows.append(deepcopy(solomon))
    rows.sort(key=lambda row: str(row.get("name") or "").casefold())

    maximum_character_health_multiplier = (
        _maximum_character_shell_health_multiplier()
    )
    for row in rows:
        base_health = row.get("shell_health")
        maximum_health = (
            float(base_health) * maximum_character_health_multiplier
            if base_health is not None else None
        )
        row["shell_health_max"] = maximum_health
        row["shell_health_max_display"] = _display_number(maximum_health)
        row["maximum_character_level"] = 160
    max_health = max((row.get("shell_health") or 0 for row in rows), default=0)
    max_resistance = max(
        (row.get("resistance_average") or 0 for row in rows), default=0,
    )
    positive_costs = [
        row.get("combat_values", {}).get("ability_energy_cost") or 0
        for row in rows
        if row.get("combat_values", {}).get("ability_energy_cost")
    ]
    positive_cooldowns = [
        row.get("combat_values", {}).get("ability_cooldown") or 0
        for row in rows
        if row.get("combat_values", {}).get("ability_cooldown")
    ]
    lowest_cost = min(positive_costs, default=0)
    fastest_cooldown = min(positive_cooldowns, default=0)
    for row in rows:
        row.setdefault("progression_supported", True)
        row.setdefault("gloom_supported", True)
        row.setdefault("shell_points_supported", True)
        row.setdefault("bond_supported", True)
        values = row.get("combat_values", {})
        edges = []
        if max_health and row.get("shell_health") == max_health:
            edges.append("Highest shell health")
        if max_resistance and row.get("resistance_average") == max_resistance:
            edges.append("Strongest average resistance")
        if lowest_cost and values.get("ability_energy_cost") == lowest_cost:
            edges.append("Lowest ability energy cost")
        if fastest_cooldown and values.get("ability_cooldown") == fastest_cooldown:
            edges.append("Fastest listed cooldown")
        row["stat_edges"] = edges
    return rows


@lru_cache(maxsize=1)
def _site_runtime_bundle():
    """Load the compact public runtime model, never the extraction corpus."""
    try:
        payload = json.loads(_SITE_RUNTIME_PATH.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return {}
    if (
        payload.get("schema") != "questlog.ms2.site-runtime.v1"
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
    ):
        return {}
    return payload


@lru_cache(maxsize=1)
def _baseline_site_runtime_bundle():
    """Load only explicitly inherited compact domains from the prior build."""
    release = active_release()
    if str((release or {}).get("baseline_build_id") or "25478144") != "25478144":
        return {}
    try:
        payload = json.loads(_BASELINE_SITE_RUNTIME_PATH.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return {}
    if (
        payload.get("schema") != "questlog.ms2.site-runtime.v1"
        or str(payload.get("steam_build_id")) != "25478144"
    ):
        return {}
    return payload


def _humanize_source_id(value):
    value = str(value or "").strip().replace("_", " ").replace("-", " ")
    return " ".join(_CAMEL_BOUNDARY.sub(" ", value).split()) or "Unknown weapon"


def _clean_game_text(value):
    return " ".join(_GAME_MARKUP.sub("", str(value or "")).split())


def _clean_shell_upgrade_text(value):
    """Fix source-copy rough edges after applying its exact numeric formatting."""
    value = _clean_game_text(value)
    value = re.sub(
        r"\bcost -([\d.]+)% Resolve",
        r"costs \1% less Resolve",
        value,
    )
    value = re.sub(r"\bincreases by \+", "increases by ", value)
    value = re.sub(r"\bup to 1 times\b", "up to 1 time", value)
    return value.replace("surive", "survive")


def _identity_token(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _number(value):
    if value in (None, "", "+0"):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _display_number(value):
    value = float(value or 0)
    return str(int(value)) if value.is_integer() else f"{value:.1f}"


def _display_precise_number(value):
    value = float(value or 0)
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _nested_named_values(value, name):
    """Return scalar values from normalized Unreal properties by field name."""
    found = []
    if isinstance(value, dict):
        if value.get("Name") == name and not isinstance(value.get("Value"), (dict, list)):
            found.append(value.get("Value"))
        for child in value.values():
            found.extend(_nested_named_values(child, name))
    elif isinstance(value, list):
        for child in value:
            found.extend(_nested_named_values(child, name))
    return found


def _nested_prefixed_value(value, prefix, default=None):
    """Read one field from an extracted Unreal struct whose GUID suffix varies."""
    if isinstance(value, dict):
        if str(value.get("Name") or "").startswith(prefix):
            culture_value = value.get("CultureInvariantString")
            return culture_value if culture_value is not None else value.get("Value")
        for child in value.values():
            found = _nested_prefixed_value(child, prefix, None)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _nested_prefixed_value(child, prefix, None)
            if found is not None:
                return found
    return default


def _upgrade_binding_format(binding):
    """Preserve the value presentation encoded in F_StatDisplayData."""
    return {
        "multiplier": float(
            _nested_prefixed_value(binding, "ValueMultiplier_", 1) or 1
        ),
        "denominator": float(
            _nested_prefixed_value(binding, "ValueDenominator_", 1) or 1
        ),
        "delta": float(_nested_prefixed_value(binding, "ValueDelta_", 0) or 0),
        "absolute": bool(_nested_prefixed_value(binding, "AbsValue_", False)),
        "truncate": bool(_nested_prefixed_value(binding, "Truncate_", False)),
        "digits": max(0, int(
            _nested_prefixed_value(binding, "MaximumFloatDigits_", 2) or 0
        )),
        "prefix": str(_nested_prefixed_value(binding, "Prefix_", "") or ""),
        "suffix": str(_nested_prefixed_value(binding, "Suffix_", "") or ""),
    }


def _format_bound_upgrade_value(value, display_format):
    """Render a raw upgrade stat using the same transform stored by the game."""
    display_format = display_format or {}
    denominator = float(display_format.get("denominator") or 1)
    transformed = (
        (float(value or 0) / denominator)
        * float(display_format.get("multiplier") or 1)
        + float(display_format.get("delta") or 0)
    )
    if display_format.get("absolute"):
        transformed = abs(transformed)
    if display_format.get("truncate"):
        rendered = str(int(transformed))
    else:
        digits = max(0, int(display_format.get("digits") or 0))
        rendered = f"{transformed:.{digits}f}".rstrip("0").rstrip(".")
    return (
        f"{display_format.get('prefix') or ''}"
        f"{rendered}"
        f"{display_format.get('suffix') or ''}"
    )


def _numbered_leaf_values(value):
    found = []
    if isinstance(value, dict):
        raw = value.get("Value")
        if (
            isinstance(raw, (int, float))
            and not isinstance(raw, bool)
            and str(value.get("Name") or "").isdigit()
        ):
            found.append(float(raw))
        else:
            for child in value.values():
                found.extend(_numbered_leaf_values(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_numbered_leaf_values(child))
    return found


def _export_property(asset, export_name, property_name):
    for export in asset.get("exports", []) if isinstance(asset, dict) else []:
        if export.get("object_name") != export_name:
            continue
        for prop in export.get("properties", []):
            if prop.get("Name") == property_name:
                return prop.get("Value")
    return None


def _upgrade_stat_label(tag):
    tag = str(tag or "")
    lowered = tag.casefold()
    mitigation_prefix = "UpgradeStat.StatusEffect.Mitigation."
    if tag.startswith(mitigation_prefix):
        condition = _humanize_source_id(tag.removeprefix(mitigation_prefix))
        if condition == "Bleed":
            condition = "Bloodcurse"
        return f"{condition} mitigation"
    pieces = str(tag or "").split(".")
    label = _humanize_source_id(pieces[-1] if pieces else tag)
    aliases = {
        "Energy": "Primary ability energy",
        "Primary": "Primary ability energy",
        "Secondary": "Second ability energy",
        "Crit Chance": "Critical chance",
        "Crit Damage": "Critical damage",
        "Break Damage": "Break damage",
        "Stagger Damage": "Stagger damage",
        "Resolve Cost": "Resolve cost",
    }
    exact_aliases = {
        "UpgradeStat.Shell.Proxima.Fortress": "Mitigation effectiveness",
        "UpgradeStat.Shell.Necrophage.Furnace.Protection": "Damage reduction",
        "UpgradeStat.Shell.Proxima.Biohunter.Delta": "Damage per sample",
        "UpgradeStat.Shell.Proxima.Biohunter.Cap": "Maximum damage bonus",
    }
    if tag in exact_aliases:
        return exact_aliases[tag]
    if lowered.endswith(".gainresolve"):
        return "Resolve generated"
    if "damagereduction" in lowered and lowered.endswith(".reduction"):
        return "Damage reduction"
    if "gloomboost" in lowered and lowered.endswith(".percent"):
        return "Gloom bonus"
    if "goldboost" in lowered and lowered.endswith(".percent"):
        return "Coin bonus"
    if lowered.endswith(".poisedamage"):
        return "Stagger damage"
    if ".crazed.damagebonus.max" in lowered:
        return "Maximum low-health damage"
    if ".crazed.threshold.min" in lowered:
        return "Health threshold"
    if lowered.endswith(".cost") and any(
        token in lowered for token in ("supermove", "holdattack", "secondary")
    ):
        return "Resolve cost"
    return aliases.get(label, label)


def _upgrade_stat_display(tag, value):
    """Format exact extracted values without guessing an unsupported total."""
    tag = str(tag or "")
    value = float(value or 0)
    leaf = tag.rsplit(".", 1)[-1].casefold()
    lowered = tag.casefold()
    if (
        (leaf == "percent" and any(token in lowered for token in ("gloomboost", "goldboost")))
        or ("damagereduction" in lowered and leaf == "reduction")
        or ".crazed.threshold.min" in lowered
    ):
        return f"{_display_precise_number(value * 100)}%"
    if "resolvecost" in tag.casefold() or tag.endswith(".Energy.Primary"):
        return f"{_display_precise_number(value * 100)}% of base cost"
    if (
        ".mitigation." in tag.casefold()
        or any(token in leaf for token in ("chance", "mitigation", "healthratio"))
    ):
        return f"{_display_precise_number(value * 100)}%"
    if leaf in {"duration", "period"}:
        return f"{_display_precise_number(value)}s"
    if leaf in {"damage", "breakdamage", "critdamage", "resolvedboost"} and 0 < value <= 5:
        return f"{_display_precise_number(value)}\u00d7"
    return _display_precise_number(value)


def _tarstone_metric_impact(tag):
    """Classify exact Tarstone values for player-facing build summaries.

    These labels do not turn a conditional move into a permanent character
    stat.  They tell the builder which part of the loadout the extracted value
    affects, while the original effect sentence preserves its condition.
    """
    lowered = str(tag or "").casefold()
    if any(token in lowered for token in ("gloomboost", "goldboost", "glimpsebreak")):
        return "economy", "Economy"
    if "damagereduction" in lowered:
        return "defense", "Defense"
    if "mitigation" in lowered or "resistance" in lowered:
        return "resistance", "Resistance"
    if any(token in lowered for token in ("health", ".heal", "leech")):
        return "sustain", "Health & sustain"
    if "resolve" in lowered or lowered.endswith(".cost"):
        return "resolve", "Resolve"
    if "crit" in lowered:
        return "critical", "Critical"
    if "break" in lowered:
        return "break", "Break"
    if "stagger" in lowered or "poise" in lowered:
        return "stagger", "Stagger"
    if "damage" in lowered:
        return "damage", "Damage"
    if ".buff." in lowered:
        return "infusion", "Infusion"
    return "utility", "Utility"


_SHELL_UPGRADE_CALCULATIONS = {
    # Direct multipliers for the shell's extracted primary ability values.
    "UpgradeStat.Shell.Eredrim.Anguish.Damage": ("ability_damage", "multiply"),
    "UpgradeStat.Shell.Genessa.Affinity.Damage": ("ability_damage", "multiply"),
    "UpgradeStat.Shell.Necrophage.Temperament.Damage": ("ability_damage", "multiply"),
    "UpgradeStat.Shell.Proxima.Biohazard.Damage": ("ability_damage", "multiply"),
    "UpgradeStat.Shell.Thorn.Growth.Damage": ("ability_damage", "multiply"),
    "UpgradeStat.Shell.Genessa.Augmentation.ResolveCost": ("ability_energy_cost", "multiply"),
    "UpgradeStat.Shell.Smert.Tenacity.Cost": ("ability_energy_cost", "multiply"),
    "UpgradeStat.Shell.Thorn.Synthesis.Cooldown": ("ability_cooldown", "multiply"),
    "UpgradeStat.Shell.Proxima.Fortress": ("damage_reduction", "multiply"),
    "UpgradeStat.Shell.Necrophage.Furnace.Protection": ("damage_reduction", "add"),
    # This is one always-on mitigation value covering four named conditions.
    "UpgradeStat.Shell.Smert.Absolution.Mitigation.Default": (
        "status_mitigation_common", "replace",
    ),
}


def _shell_upgrade_calculation(tag):
    """Map only effects whose operation is proven by extracted names/text."""
    tag = str(tag or "")
    mitigation_prefix = "UpgradeStat.StatusEffect.Mitigation."
    if tag.startswith(mitigation_prefix):
        condition = _identity_token(tag.removeprefix(mitigation_prefix))
        return f"status_mitigation_{condition}", "replace"
    if tag.endswith(".Energy.Primary") or tag.endswith(".ResolveCost.Primary"):
        return "ability_energy_cost", "multiply"
    if tag.endswith(".ResolveCost.Secondary"):
        return "secondary_energy_cost", "multiply"
    if tag == "UpgradeStat.Shell.Ability.Damage":
        return "ability_damage", "multiply"
    return _SHELL_UPGRADE_CALCULATIONS.get(tag, ("", ""))


def _upgrade_effect_display(tag, value, effect_template, display_format=None):
    """Format a value for the sentence supplied by the game localization."""
    tag = str(tag or "")
    value = float(value or 0)
    lowered = str(effect_template or "").casefold()
    if "more damage" in lowered and 1 <= value < 5:
        return f"{_display_precise_number((value - 1) * 100)}%"
    if tag == "UpgradeStat.Shell.Proxima.Fortress" and 1 <= value < 5:
        return f"{_display_precise_number((value - 1) * 100)}%"
    if display_format is not None:
        return _format_bound_upgrade_value(value, display_format)
    if "less resolve" in lowered and 0 <= value <= 1:
        return f"{_display_precise_number((1 - value) * 100)}%"
    if "resolvecost" in tag.casefold() or tag.endswith(".Energy.Primary"):
        change = (1 - value) * 100
        if " less " in f" {lowered} ":
            return f"{_display_precise_number(change)}%"
        return f"-{_display_precise_number(change)}%"
    if tag.casefold().endswith("chargespeed"):
        return f"{_display_precise_number(value * 100)}%"
    if "more damage" in lowered and 0 < value < 5:
        return f"{_display_precise_number((value - 1) * 100)}%"
    return _upgrade_stat_display(tag, value)


def _shell_upgrade_asset_ids(pool_name, release):
    try:
        envelope = load_release_artifact_json(
            f"datasets/upgradepool_{pool_name}.json", release,
        )
    except KeyError:
        return []
    rows = envelope.get("rows") if isinstance(envelope, dict) else None
    if not isinstance(rows, list):
        return []
    upgrades = []
    for row in rows:
        fields = row.get("fields") if isinstance(row, dict) else None
        item_class = fields.get("ItemClass") if isinstance(fields, dict) else None
        asset_path = item_class.get("AssetPath") if isinstance(item_class, dict) else None
        asset_name = str(
            asset_path.get("AssetName") if isinstance(asset_path, dict) else ""
        ).strip()
        if not asset_name or "_Tier_" in asset_name:
            continue
        name = re.sub(r"^ID_[^_]+_", "", asset_name).removesuffix("_C")
        asset_id = asset_name.removesuffix("_C")
        if asset_id and all(item["source_id"] != asset_id for item in upgrades):
            upgrades.append({
                "source_id": asset_id,
                "fallback_name": _humanize_source_id(name),
            })
    return upgrades


@lru_cache(maxsize=4)
def _shell_upgrade_assets(release_directory):
    """Read only the shell-upgrade definitions from the verified JSONL catalog."""
    if not release_directory:
        return {}
    release_root = Path(release_directory).resolve()
    path = (release_root / "asset_catalog" / "shells.jsonl").resolve()
    try:
        path.relative_to(release_root)
    except ValueError:
        return {}
    assets = {}
    try:
        with path.open("r", encoding="utf-8") as source:
            for line in source:
                if '"asset_id":"ID_' not in line:
                    continue
                asset = json.loads(line)
                asset_id = str(asset.get("asset_id") or "")
                source_path = str(asset.get("source_path") or "")
                if (
                    asset_id.startswith("ID_")
                    and "_Tier_" not in asset_id
                    and "/Upgrades/Shells/" in source_path
                ):
                    assets[asset_id] = asset
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return assets


@lru_cache(maxsize=4)
def _shell_progression_rules(release_directory):
    """Read Glimpse tiers and per-shell SP capacity from the verified asset."""
    fallback = {
        "max_glimpses": SHELL_MAX_GLIMPSES,
        "tier_thresholds": list(SHELL_BOND_TIER_THRESHOLDS),
        "shell_point_capacities": {},
    }
    if not release_directory:
        return fallback
    release_root = Path(release_directory).resolve()
    path = (release_root / "asset_catalog" / "other.jsonl").resolve()
    try:
        path.relative_to(release_root)
    except ValueError:
        return fallback
    asset = None
    try:
        with path.open("r", encoding="utf-8") as source:
            for line in source:
                if '"asset_id":"BPC_Player_Progression"' in line:
                    asset = json.loads(line)
                    break
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return fallback
    if not asset:
        return fallback

    def progression_property(name):
        return _export_property(
            asset, "Default__BPC_Player_Progression_C", name,
        )

    max_glimpses = int(progression_property("MaxBondingPoints") or 0)
    thresholds = [
        int(value) for value in _numbered_leaf_values(
            progression_property("TierThresholds")
        ) if value > 0
    ]
    capacities = {}
    raw_capacities = progression_property("StartingMaxShellPoints")
    for pair in raw_capacities if isinstance(raw_capacities, list) else []:
        if not isinstance(pair, list) or len(pair) < 2:
            continue
        tag = next((
            str(value) for value in _nested_named_values(pair[0], "TagName")
            if value
        ), "")
        values = _nested_named_values(pair[1], "StartingMaxShellPoints")
        if not tag or not values:
            continue
        source_id = tag.rsplit(".Shell.", 1)[-1].removesuffix(".Default")
        capacities[source_id] = int(values[0] or 0)
    return {
        "max_glimpses": max_glimpses or fallback["max_glimpses"],
        "tier_thresholds": thresholds or fallback["tier_thresholds"],
        "shell_point_capacities": capacities,
    }


@lru_cache(maxsize=4)
def _tarstone_assets(release_directory):
    """Index the source Tarstone definitions used by the retail equipment UI."""
    if not release_directory:
        return {}
    release_root = Path(release_directory).resolve()
    assets = {}
    for filename in ("upgrades_tarstones.jsonl", "weapons.jsonl"):
        path = (release_root / "asset_catalog" / filename).resolve()
        try:
            path.relative_to(release_root)
        except ValueError:
            continue
        try:
            with path.open("r", encoding="utf-8") as source:
                for line in source:
                    if '"asset_id":"ID_' not in line:
                        continue
                    asset = json.loads(line)
                    asset_id = str(asset.get("asset_id") or "")
                    if not asset_id.startswith("ID_"):
                        continue
                    has_tarstone_data = any(
                        str(export.get("object_name") or "").startswith(
                            "ItemFragment_Tarstone"
                        )
                        for export in asset.get("exports", [])
                    )
                    has_levels = any(
                        export.get("object_name")
                        == "SpartaItemFragment_StatLevels_0"
                        for export in asset.get("exports", [])
                    )
                    if has_tarstone_data or has_levels:
                        assets[asset_id] = asset
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return assets


def _tarstone_asset_metadata(asset, localized):
    """Decode slot colour and level effects without inventing runtime totals."""
    if not asset:
        return {}
    asset_id = str(asset.get("asset_id") or "")
    fragment = next((
        export for export in asset.get("exports", [])
        if str(export.get("object_name") or "").startswith(
            "ItemFragment_Tarstone"
        )
    ), {})
    properties = fragment.get("properties", []) if isinstance(fragment, dict) else []
    property_values = {
        str(prop.get("Name") or ""): prop.get("Value")
        for prop in properties if isinstance(prop, dict)
    }
    slot = str(property_values.get("TarstoneSlot") or "").casefold()
    if not slot:
        if asset_id.startswith("ID_Sidearm_"):
            slot = "sidearm"
        elif asset_id.startswith("ID_Support_"):
            slot = "support"
        else:
            slot = "weapon"
    color = str(property_values.get("TarstoneColor") or "Blue").casefold()

    stat_values = {}
    raw_map = _export_property(
        asset, "SpartaItemFragment_StatLevels_0", "UpgradeLevelsMap",
    )
    for pair in raw_map if isinstance(raw_map, list) else []:
        if not isinstance(pair, list) or len(pair) < 2:
            continue
        tag = next((
            str(value) for value in _nested_named_values(pair[0], "TagName")
            if value
        ), "")
        values = _numbered_leaf_values(pair[1])
        if tag and values:
            stat_values[tag] = values

    bindings = {}
    raw_bindings = _export_property(asset, "IF_UpgradeEffects_C_0", "StatBinding")
    for pair in raw_bindings if isinstance(raw_bindings, list) else []:
        if not isinstance(pair, list) or len(pair) < 2:
            continue
        placeholder = next((
            str(value).strip("{}")
            for value in _nested_named_values(pair[0], "StatBinding") if value
        ), "")
        tag = next((
            str(value) for value in _nested_named_values(pair[1], "TagName")
            if value
        ), "")
        if placeholder and tag:
            bindings[placeholder] = tag

    level_fields = ("FirstLevel", "SecondLevel", "ThirdLevel", "FourthLevel")
    maximum = max((len(values) for values in stat_values.values()), default=0)
    effect_keys = [
        _export_property(asset, "IF_UpgradeEffects_C_0", field)
        for field in level_fields
    ]
    maximum = max(maximum, sum(bool(key) for key in effect_keys))
    levels = []
    for index in range(maximum):
        effect_template = localized.get(str(effect_keys[index] or ""), "")
        metrics = []
        tags = []
        if effect_template:
            tags = [
                bindings.get(placeholder, "")
                for placeholder in _UPGRADE_PLACEHOLDER.findall(effect_template)
            ]
        if not any(tags):
            tags = list(stat_values)
        for tag in dict.fromkeys(tag for tag in tags if tag):
            values = stat_values.get(tag, [])
            if not values:
                continue
            value = values[min(index, len(values) - 1)]
            display = _upgrade_stat_display(tag, value)
            impact_key, impact_label = _tarstone_metric_impact(tag)
            metrics.append({
                "tag": tag,
                "label": _upgrade_stat_label(tag),
                "value": value,
                "display": display,
                "impact_key": impact_key,
                "impact_label": impact_label,
            })
            for placeholder, bound_tag in bindings.items():
                if bound_tag == tag:
                    effect_template = effect_template.replace(
                        "{" + placeholder + "}",
                        _upgrade_effect_display(tag, value, effect_template),
                    )
        if not effect_template and metrics:
            effect_template = " · ".join(
                f"{metric['label']}: {metric['display']}" for metric in metrics
            )
        # Tooltip bindings intentionally expose only the values interpolated
        # into the public description. Keep the complete serialized stat map
        # as source mechanics as well: some notify types (notably the
        # Clockwork Chainsaw checks) consume a non-tooltip stagger value.
        source_metrics = []
        for tag, values in stat_values.items():
            if not values:
                continue
            value = values[min(index, len(values) - 1)]
            impact_key, impact_label = _tarstone_metric_impact(tag)
            source_metrics.append({
                "tag": tag,
                "label": _upgrade_stat_label(tag),
                "value": value,
                "display": _upgrade_stat_display(tag, value),
                "impact_key": impact_key,
                "impact_label": impact_label,
            })
        levels.append({
            "level": index + 1,
            "effect": _clean_game_text(effect_template),
            "metrics": metrics,
            "source_metrics": source_metrics,
        })
    display_key = _export_property(asset, "ItemFragment_Display_0", "DisplayName")
    description_key = _export_property(asset, "ItemFragment_Display_0", "Description")
    return {
        "asset_id": asset_id,
        "slot": slot,
        "color": color if color in {"blue", "purple", "red"} else "blue",
        "name": localized.get(str(display_key or ""), ""),
        "description": localized.get(str(description_key or ""), ""),
        "max_level": len(levels),
        "levels": levels,
        "has_exact_values": bool(stat_values),
        "impact_keys": sorted({
            metric["impact_key"]
            for level in levels for metric in level["metrics"]
        }),
    }


def _shell_upgrade_catalog(source_id, pool_name, release):
    upgrades = _shell_upgrade_asset_ids(pool_name, release)
    if not upgrades:
        return []
    try:
        localized = _localization_index(release)
    except KeyError:
        localized = {}
    assets = _shell_upgrade_assets(str(release.get("_directory") or ""))
    level_fields = ("FirstLevel", "SecondLevel", "ThirdLevel", "FourthLevel")
    output = []
    for position, seed in enumerate(upgrades, start=1):
        asset = assets.get(seed["source_id"], {})
        display_key = _export_property(asset, "ItemFragment_Display_0", "DisplayName")
        description_key = _export_property(asset, "ItemFragment_Display_0", "Description")
        name = localized.get(str(display_key or "")) or seed["fallback_name"]
        description = localized.get(str(description_key or ""), "")

        stat_values = {}
        raw_map = _export_property(
            asset, "SpartaItemFragment_StatLevels_0", "UpgradeLevelsMap",
        )
        for pair in raw_map if isinstance(raw_map, list) else []:
            if not isinstance(pair, list) or len(pair) < 2:
                continue
            tag = next((
                str(value) for value in _nested_named_values(pair[0], "TagName")
                if value
            ), "")
            values = _numbered_leaf_values(pair[1])
            if tag and values:
                stat_values[tag] = values

        bindings = {}
        raw_bindings = _export_property(asset, "IF_UpgradeEffects_C_0", "StatBinding")
        for pair in raw_bindings if isinstance(raw_bindings, list) else []:
            if not isinstance(pair, list) or len(pair) < 2:
                continue
            placeholder = next((
                str(value).strip("{}")
                for value in _nested_named_values(pair[0], "StatBinding")
                if value
            ), "")
            tag = next((
                str(value) for value in _nested_named_values(pair[1], "TagName")
                if value
            ), "")
            if placeholder and tag:
                bindings[placeholder] = {
                    "tag": tag,
                    "display_format": _upgrade_binding_format(pair[1]),
                }

        levels = []
        calculated_fields = set()
        for index, field in enumerate(level_fields):
            effect_key = _export_property(asset, "IF_UpgradeEffects_C_0", field)
            if not effect_key:
                continue
            effect_template = localized.get(str(effect_key or ""), "")
            metrics = []
            for placeholder in _UPGRADE_PLACEHOLDER.findall(effect_template):
                binding = bindings.get(placeholder) or {}
                tag = binding.get("tag")
                values = stat_values.get(tag, [])
                if not tag or not values:
                    continue
                value = values[min(index, len(values) - 1)]
                calculation_key, calculation_operation = (
                    _shell_upgrade_calculation(tag)
                )
                if calculation_key:
                    calculated_fields.add(calculation_key)
                display = _format_bound_upgrade_value(
                    value, binding.get("display_format"),
                )
                metrics.append({
                    "tag": tag,
                    "label": _upgrade_stat_label(tag),
                    "value": value,
                    "display": display,
                    "calculation_key": calculation_key,
                    "calculation_operation": calculation_operation,
                })
                effect_template = effect_template.replace(
                    "{" + placeholder + "}",
                    _upgrade_effect_display(
                        tag,
                        value,
                        effect_template,
                        binding.get("display_format"),
                    ),
                )
            if "immunity" in effect_template.casefold() and not metrics:
                mitigation_tag = next((
                    tag for tag in stat_values
                    if tag.startswith("UpgradeStat.StatusEffect.Mitigation.")
                ), "")
                if mitigation_tag:
                    calculation_key, calculation_operation = (
                        _shell_upgrade_calculation(mitigation_tag)
                    )
                    calculated_fields.add(calculation_key)
                    metrics.append({
                        "tag": mitigation_tag,
                        "label": _upgrade_stat_label(mitigation_tag),
                        "value": 1.0,
                        "display": "100%",
                        "calculation_key": calculation_key,
                        "calculation_operation": calculation_operation,
                    })
            levels.append({
                "level": index + 1,
                "effect": _clean_shell_upgrade_text(effect_template)
                or "Effect text is not available in this build.",
                "metrics": metrics,
            })
        bond_tier = min(4, ((position - 1) // 3) + 1)
        output.append({
            "source_id": seed["source_id"],
            "name": name,
            "description": description,
            "position": position,
            # Each verified pool contains 12 abilities followed by four tier
            # markers. The ability rows are three-wide for Bond Tiers I-IV.
            "bond_tier": bond_tier,
            "bond_tier_display": ("I", "II", "III", "IV")[bond_tier - 1],
            "max_level": len(levels),
            "levels": levels,
            "calculation_ready": bool(calculated_fields),
            "calculated_fields": sorted(calculated_fields),
            "has_exact_values": bool(stat_values),
        })
    return output


def _shell_combat_profile(source_id, release):
    dataset = _SHELL_DATASETS.get(source_id)
    if not dataset:
        return {}
    attribute_name, pool_name = dataset
    try:
        envelope = load_release_artifact_json(
            f"datasets/{attribute_name}.json", release,
        )
    except KeyError:
        envelope = {}
    rows = envelope.get("rows") if isinstance(envelope, dict) else None
    if not isinstance(rows, list):
        return {}
    values = {}
    for row in rows:
        fields = row.get("fields") if isinstance(row, dict) else None
        row_id = str(row.get("row_id") or "") if isinstance(row, dict) else ""
        if row_id and isinstance(fields, dict):
            values[row_id] = _number(fields.get("BaseValue"))

    health = values.get("SpartaHealthSet.MaxShellHealth", 0.0)
    resistances = []
    for key, label, field in _SHELL_RESISTANCES:
        value = values.get(field, 0.0)
        resistances.append({
            "key": key,
            "label": label,
            "value": value,
            "display": _display_number(value),
        })
    combat_stats = []
    combat_values = {}
    for key, label, field, mode in _SHELL_COMBAT_STATS:
        value = values.get(field, 0.0)
        combat_values[key] = value
        if not value:
            continue
        if mode == "seconds":
            display = f"{_display_number(value)}s"
        elif mode == "ratio":
            display = f"{_display_number(value * 100)}%"
        elif mode == "multiplier":
            display = f"{_display_number(value)}×"
        else:
            display = _display_number(value)
        combat_stats.append({
            "key": key,
            "label": label,
            "value": value,
            "display": display,
            "mode": mode,
        })
    resistance_total = sum(item["value"] for item in resistances)
    strongest = max(resistances, key=lambda item: item["value"], default=None)
    weakest = min(resistances, key=lambda item: item["value"], default=None)
    upgrades = _shell_upgrade_catalog(source_id, pool_name, release)
    progression = _shell_progression_rules(
        str(release.get("_directory") or "")
    )
    return {
        "shell_health": health,
        "shell_health_display": _display_number(health),
        "resistances": resistances,
        "resistance_total": resistance_total,
        "resistance_average": round(resistance_total / len(resistances), 1),
        "strongest_resistance": strongest,
        "weakest_resistance": weakest,
        "combat_stats": combat_stats,
        "combat_values": combat_values,
        "upgrade_count": len(upgrades),
        "upgrades": upgrades,
        "shell_point_capacity": int(
            progression["shell_point_capacities"].get(source_id) or 0
        ),
    }


def _metric_label(key, label):
    token = _identity_token(label or key)
    aliases = {
        "damage": "Damage",
        "damagemultiplier": "Damage",
        "critdamage": "Critical damage",
        "criticaldamage": "Critical damage",
        "energyconsumption": "Energy use",
        "guardmeterstat": "Guard meter",
        "guardmetermultiplier": "Guard meter",
    }
    return aliases.get(token, _humanize_source_id(label or key))


def _metric_display(metric_key, metric_label, levels):
    """Present decoded multipliers without pretending they are percentages."""
    token = _identity_token(metric_label or metric_key)
    numeric_levels = list(levels or [])
    if token in {"energyconsumption", "energyuse"}:
        return {
            "display_mode": "percent_of_base",
            "display_suffix": "% of base cost",
            "display_levels": [
                value * 100 if isinstance(value, (int, float)) else value
                for value in numeric_levels
            ],
        }
    return {
        "display_mode": "multiplier",
        "display_suffix": "×",
        "display_levels": numeric_levels,
    }


def _localization_index(release):
    payload = load_release_artifact_json("localization/en.json", release)
    entries = payload.get("entries") if isinstance(payload, dict) else None
    if (
        not isinstance(entries, list)
        or payload.get("locale") != "en"
        or payload.get("entry_count") != len(entries)
        or str(payload.get("steam_build_id")) != str(release.get("steam_build_id"))
    ):
        return {}
    localized = {}
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("text"):
            continue
        text = _clean_game_text(entry.get("text"))
        for key in (entry.get("key"), entry.get("source_key")):
            if key:
                localized[str(key)] = text
    return localized


def _localized_text(value, localized):
    if isinstance(value, dict):
        key = str(value.get("text") or "").strip()
        return localized.get(key, "")
    return _clean_game_text(value)


def _plain_text(value):
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, dict):
        return ""
    for key in ("text", "value", "display", "name"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


def _named_field(fields, keys):
    if not isinstance(fields, dict):
        return ""
    by_key = {str(key).casefold(): value for key, value in fields.items()}
    for key in keys:
        value = _plain_text(by_key.get(key.casefold()))
        if value:
            return value
    return ""


def weapon_reference_rows(release=None):
    """Return the canonical retail weapon roster from DT_WeaponProgression.

    This intentionally does not infer damage or scaling. The table establishes
    roster identity and progression-object relationships; curve interpretation
    is a separate adapter and validation gate.
    """
    bundled = _site_runtime_bundle().get("weapon_rows")
    if isinstance(bundled, list):
        return deepcopy(bundled)
    release = release or active_release()
    if not release:
        return []
    progression = load_release_artifact_json(
        "datasets/weapon_progression/weapon_progression.json",
        release=release,
    )
    public_catalog = load_release_artifact_json(
        "datasets/weapon_identity/site_weapon_catalog.json",
        release=release,
    )
    identity_catalog = load_release_artifact_json(
        "datasets/weapon_identity/weapon_identity.json",
        release=release,
    )
    readiness = load_release_artifact_json(
        "datasets/build_update_26073152/weapon_roster_readiness.json",
        release=release,
    )
    readiness_by_id = {}
    if (
        isinstance(readiness, dict)
        and readiness.get("dataset") == "ms2_current_weapon_roster_readiness"
        and str(readiness.get("steam_build_id")) == str(release.get("steam_build_id"))
        and isinstance(readiness.get("weapons"), list)
        and readiness.get("weapon_count") == len(readiness["weapons"])
    ):
        readiness_by_id = {
            str(row.get("weapon_id") or ""): row
            for row in readiness["weapons"] if isinstance(row, dict)
        }
    public_names = {}
    internal_to_public = {}
    public_identities = {}
    if (
        isinstance(public_catalog, dict)
        and public_catalog.get("dataset") == "ms2_site_weapon_catalog"
        and str(public_catalog.get("steam_build_id"))
        == str(release.get("steam_build_id"))
        and isinstance(public_catalog.get("weapons"), list)
        and public_catalog.get("weapon_count") == len(public_catalog["weapons"])
    ):
        public_names = {
            str(row.get("weapon_id") or ""): str(row.get("display_name") or "").strip()
            for row in public_catalog["weapons"] if isinstance(row, dict)
        }
    if (
        isinstance(identity_catalog, dict)
        and identity_catalog.get("dataset") == "ms2_weapon_identity"
        and str(identity_catalog.get("steam_build_id"))
        == str(release.get("steam_build_id"))
        and isinstance(identity_catalog.get("weapons"), list)
        and identity_catalog.get("weapon_count") == len(identity_catalog["weapons"])
    ):
        for identity in identity_catalog["weapons"]:
            if not isinstance(identity, dict):
                continue
            public_id = str(identity.get("weapon_id") or "")
            if public_id not in public_names:
                continue
            public_identities[public_id] = identity
            for internal_id in identity.get("internal_ids") or []:
                internal_to_public[str(internal_id)] = public_id
    if (
        isinstance(progression, dict)
        and progression.get("dataset") == "ms2_weapon_progression"
        and str(progression.get("steam_build_id"))
        == str(release.get("steam_build_id"))
        and isinstance(progression.get("weapons"), list)
        and progression.get("weapon_count") == len(progression["weapons"])
    ):
        weapons = []
        seen = set()
        for raw in progression["weapons"]:
            if not isinstance(raw, dict):
                continue
            source_id = str(raw.get("id") or "").strip()
            metrics = raw.get("metrics") if isinstance(raw.get("metrics"), dict) else {}
            max_level = raw.get("max_level")
            if not source_id or source_id in seen or max_level != 20:
                continue
            public_id = (
                source_id if source_id in public_names
                else internal_to_public.get(source_id, "")
            )
            public_name = public_names.get(public_id, "")
            legacy_source_ids = [
                str(value) for value in (
                    public_identities.get(public_id, {}).get("internal_ids") or []
                ) if str(value) and str(value) != public_id
            ]
            if source_id != public_id and source_id not in legacy_source_ids:
                legacy_source_ids.insert(0, source_id)
            enabled_metrics = []
            missing_metrics = []
            for metric_key, metric in metrics.items():
                if not isinstance(metric, dict):
                    continue
                levels = metric.get("levels")
                if metric.get("enabled") is True:
                    if not isinstance(levels, list) or len(levels) != max_level + 1:
                        missing_metrics.append(str(metric.get("label") or metric_key))
                        continue
                    display = _metric_display(
                        metric_key, metric.get("label"), levels,
                    )
                    enabled_metrics.append({
                        "key": str(metric_key),
                        "label": _metric_label(
                            metric_key, metric.get("label"),
                        ),
                        "suffix": display["display_suffix"],
                        "display_mode": display["display_mode"],
                        "level_0": levels[0],
                        "level_max": levels[-1],
                        "levels": levels,
                        "display_level_0": display["display_levels"][0],
                        "display_level_max": display["display_levels"][-1],
                        "display_levels": display["display_levels"],
                    })
            seen.add(source_id)
            weapon_readiness = readiness_by_id.get(source_id) or {}
            weapons.append({
                "source_id": public_id or source_id,
                "internal_source_id": source_id,
                "name": public_name or _humanize_source_id(source_id),
                **({"public_weapon_id": public_id} if public_id else {}),
                **(
                    {"legacy_source_ids": legacy_source_ids}
                    if legacy_source_ids else {}
                ),
                "uses_source_label": not bool(public_name),
                "gameplay_tag": str(raw.get("gameplay_tag") or ""),
                "progression_reference": str(raw.get("source_object") or ""),
                "source_table": progression.get("source_table"),
                "schema_version": progression.get("schema_version"),
                "max_level": max_level,
                "status": str(raw.get("status") or ""),
                "calculation_ready": (
                    weapon_readiness.get("neutral_damage_ready") is True
                ),
                "target_adjusted_damage_ready": (
                    weapon_readiness.get("target_adjusted_damage_ready") is True
                ),
                "calculation_gate": str(weapon_readiness.get("gate") or ""),
                "enabled_metrics": enabled_metrics,
                "missing_metrics": missing_metrics,
                "field_count": len(metrics),
            })
        weapons.sort(key=lambda row: (row["name"].casefold(), row["source_id"]))
        return weapons

    # Test/legacy fallback for a normalized DT_WeaponProgression envelope. The
    # retail package uses the purpose-built feed above.
    entries = [
        row for row in reference_catalog(release)
        if str(row.get("source_table") or "").casefold()
        == "dt_weaponprogression".casefold()
    ]
    weapons = []
    seen = set()
    for entry in entries:
        envelope = load_dataset_envelope(entry, release=release)
        if not envelope:
            continue
        for raw in envelope.get("rows", []):
            if not isinstance(raw, dict):
                continue
            source_id = str(raw.get("row_id") or "").strip()
            if not source_id or source_id in seen:
                continue
            seen.add(source_id)
            fields = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}
            display_name = _named_field(fields, _DISPLAY_KEYS)
            progression = _named_field(fields, _PROGRESSION_KEYS)
            weapons.append({
                "source_id": source_id,
                "name": display_name or _humanize_source_id(source_id),
                "uses_source_label": not bool(display_name),
                "progression_reference": progression,
                "source_table": envelope.get("source_table"),
                "schema_version": envelope.get("schema_version"),
                "field_count": len(fields),
                "gameplay_tag": "",
                "max_level": None,
                "status": "source",
                "calculation_ready": False,
                "enabled_metrics": [],
            })
    weapons.sort(key=lambda row: (row["name"].casefold(), row["source_id"]))
    return weapons


def weapon_kind(weapon, release=None, upgrades=None):
    """Return the player-facing slot family supported by source relationships."""
    source_id = str((weapon or {}).get("source_id") or "")
    if source_id == "SimpleLute":
        return "support"
    upgrades = (
        weapon_upgrade_options(source_id, release)
        if upgrades is None else upgrades
    )
    categories = Counter(
        option.get("category")
        for option in upgrades
        if option.get("category") in {"melee", "sidearm"}
    )
    if categories:
        return categories.most_common(1)[0][0]
    metric_keys = {
        str(metric.get("key") or "").casefold()
        for metric in (weapon or {}).get("enabled_metrics", [])
    }
    return "sidearm" if "energyconsumption" in metric_keys else "melee"


def build_reference_data(release=None):
    """Return compact, validated reference data used by the MS2 builder."""
    bundled = _site_runtime_bundle().get("reference")
    if isinstance(bundled, dict):
        bundled = deepcopy(bundled)
        bundled["shells"] = _with_verified_base_profiles(
            bundled.get("shells") or []
        )
        for weapon in bundled.get("weapons") or []:
            weapon["compatible_upgrades"] = _with_tarstone_system(
                weapon.get("compatible_upgrades") or []
            )
        bundled["support_tarstones"] = _with_tarstone_system(
            bundled.get("support_tarstones") or []
        )
        bundled["tarstone_system"] = deepcopy(tarstone_system_reference())
        bundled["seals"] = seal_reference()
        bundled["permanent_pickups"] = permanent_pickup_reference()
        bundled["character_progression"] = character_progression_reference()
        return bundled
    release = release or active_release()
    weapons = []
    catalog = reference_catalog(release)
    stones = tarstone_reference_rows(release)
    for row in weapon_reference_rows(release):
        weapon = dict(row)
        upgrades = []
        for lookup_id in [
            weapon["source_id"], *(weapon.get("legacy_source_ids") or []),
        ]:
            upgrades = weapon_upgrade_options(
                lookup_id, release, catalog=catalog, stones=stones,
            )
            if upgrades:
                break
        weapon["kind"] = weapon_kind(weapon, release, upgrades=upgrades)
        for upgrade in upgrades:
            if upgrade.get("category") == "unknown":
                upgrade["category"] = (
                    "sidearm" if weapon["kind"] in {"sidearm", "support"}
                    else "melee"
                )
                upgrade["slot"] = (
                    "sidearm" if weapon["kind"] in {"sidearm", "support"}
                    else "weapon"
                )
        weapon["compatible_upgrades"] = upgrades
        weapons.append(weapon)
    progression = _shell_progression_rules(
        str((release or {}).get("_directory") or "")
    )
    health_supplement = load_shell_health_supplement(release)
    return {
        "shells": shell_reference_rows(release),
        "weapons": weapons,
        "support_tarstones": [
            row for row in stones
            if row["category"] == "support"
        ],
        "tarstone_system": deepcopy(tarstone_system_reference()),
        "seals": seal_reference(),
        "shell_progression": progression,
        "shell_health_rules": health_supplement.get("stacking_rules") or {},
        "permanent_pickups": permanent_pickup_reference(),
        "character_progression": character_progression_reference(),
    }


def weapon_reference_detail(source_id, release=None):
    """Return one source-verified weapon with its exact level-by-level curves."""
    source_id = str(source_id or "").strip()
    if not source_id:
        return None
    bundled = _site_runtime_bundle().get("weapon_details")
    if isinstance(bundled, dict):
        detail = bundled.get(source_id)
        if detail is None:
            detail = next((
                row for row in bundled.values()
                if source_id in (row.get("legacy_source_ids") or [])
            ), None)
        return deepcopy(detail) if isinstance(detail, dict) else None
    weapon = next((
        row for row in weapon_reference_rows(release)
        if row["source_id"] == source_id
        or source_id in (row.get("legacy_source_ids") or [])
    ), None)
    if not weapon:
        return None

    detail = dict(weapon)
    detail["level_rows"] = [
        {
            "level": level,
            "metrics": [
                {
                    "key": metric["key"],
                    "label": metric["label"],
                    "suffix": metric["suffix"],
                    "display_mode": metric["display_mode"],
                    "value": metric["display_levels"][level],
                }
                for metric in weapon["enabled_metrics"]
            ],
        }
        for level in range((weapon.get("max_level") or -1) + 1)
    ]
    detail["compatible_upgrades"] = []
    for lookup_id in [
        detail["source_id"], *(detail.get("legacy_source_ids") or []),
    ]:
        detail["compatible_upgrades"] = weapon_upgrade_options(
            lookup_id, release,
        )
        if detail["compatible_upgrades"]:
            break
    return detail


def shell_reference_rows(release=None):
    """Summarize the retail shell roster from canonical memory ownership."""
    bundled = _site_runtime_bundle().get("shell_rows")
    if not isinstance(bundled, list):
        bundled = _baseline_site_runtime_bundle().get("shell_rows")
    if isinstance(bundled, list):
        return _with_verified_base_profiles(bundled)
    release = release or active_release()
    if not release:
        return []
    envelope = load_release_artifact_json("datasets/shellmemories.json", release)
    rows = envelope.get("rows") if isinstance(envelope, dict) else None
    if (
        not isinstance(rows, list)
        or envelope.get("row_count") != len(rows)
        or str(envelope.get("steam_build_id")) != str(release.get("steam_build_id"))
    ):
        return []
    shells = {}
    for row in rows:
        fields = row.get("fields") if isinstance(row, dict) and isinstance(row.get("fields"), dict) else {}
        shell_name = fields.get("ShellName") if isinstance(fields.get("ShellName"), dict) else {}
        tag = str(shell_name.get("TagName") or "").strip()
        if not tag:
            continue
        source_id = tag.rsplit(".Shell.", 1)[-1].removesuffix(".Default")
        if not source_id:
            continue
        shell = shells.setdefault(source_id, {
            "source_id": source_id,
            "name": _humanize_source_id(source_id),
            "gameplay_tag": tag,
            "memory_count": 0,
            "total_memory_cost": 0,
            "total_memory_reward": 0,
            "uses_source_label": True,
        })
        shell["memory_count"] += 1
        shell["total_memory_cost"] += int(fields.get("Cost") or 0)
        shell["total_memory_reward"] += int(fields.get("Reward") or 0)
    shell_rows = sorted(shells.values(), key=lambda row: row["name"].casefold())
    health_supplement = load_shell_health_supplement(release)
    health_rows = {
        str(row.get("shell_id") or ""): row
        for row in (health_supplement.get("progression") or {}).get("shells", [])
        if isinstance(row, dict)
    }
    for shell in shell_rows:
        shell.update(_shell_combat_profile(shell["source_id"], release))
        health = health_rows.get(_SHELL_PROGRESSION_IDS.get(shell["source_id"], ""))
        if health:
            shell.update({
                "name": str(health.get("display_name") or shell["name"]),
                "full_name": str(health.get("full_display_name") or ""),
            })

    max_health = max((row.get("shell_health") or 0 for row in shell_rows), default=0)
    max_resistance = max(
        (row.get("resistance_average") or 0 for row in shell_rows), default=0,
    )
    positive_costs = [
        row.get("combat_values", {}).get("ability_energy_cost") or 0
        for row in shell_rows
        if row.get("combat_values", {}).get("ability_energy_cost")
    ]
    lowest_cost = min(positive_costs, default=0)
    positive_cooldowns = [
        row.get("combat_values", {}).get("ability_cooldown") or 0
        for row in shell_rows
        if row.get("combat_values", {}).get("ability_cooldown")
    ]
    fastest_cooldown = min(positive_cooldowns, default=0)
    for shell in shell_rows:
        if not shell.get("combat_values") and not shell.get("shell_health"):
            continue
        values = shell.get("combat_values", {})
        edges = []
        if max_health and shell.get("shell_health") == max_health:
            edges.append("Highest shell health")
        if max_resistance and shell.get("resistance_average") == max_resistance:
            edges.append("Strongest average resistance")
        if lowest_cost and values.get("ability_energy_cost") == lowest_cost:
            edges.append("Lowest ability energy cost")
        if fastest_cooldown and values.get("ability_cooldown") == fastest_cooldown:
            edges.append("Fastest listed cooldown")
        shell["stat_edges"] = edges
    return _with_verified_base_profiles(shell_rows)


def tarstone_reference_rows(release=None):
    """Return source-named melee, sidearm, and support Tarstones."""
    bundled = _site_runtime_bundle().get("tarstone_rows")
    if isinstance(bundled, list):
        return _with_tarstone_system(bundled)
    release = release or active_release()
    if not release:
        return []
    try:
        localized = _localization_index(release)
    except KeyError:
        localized = {}
    assets = _tarstone_assets(str(release.get("_directory") or ""))
    stones = []
    seen = set()
    for category in ("melee", "sidearm", "support"):
        envelope = load_release_artifact_json(
            f"datasets/tarstones_{category}.json", release,
        )
        rows = envelope.get("rows") if isinstance(envelope, dict) else None
        if (
            not isinstance(rows, list)
            or envelope.get("row_count") != len(rows)
            or str(envelope.get("steam_build_id")) != str(release.get("steam_build_id"))
        ):
            continue
        for row in rows:
            fields = row.get("fields") if isinstance(row, dict) and isinstance(row.get("fields"), dict) else {}
            source_id = str(row.get("row_id") or "").strip() if isinstance(row, dict) else ""
            item_class = fields.get("ItemClass") if isinstance(fields.get("ItemClass"), dict) else {}
            asset_path = item_class.get("AssetPath") if isinstance(item_class.get("AssetPath"), dict) else {}
            asset_id = str(asset_path.get("AssetName") or "").removesuffix("_C")
            metadata = _tarstone_asset_metadata(assets.get(asset_id), localized)
            display_name = _clean_game_text(fields.get("DisplayName"))
            name = display_name or metadata.get("name") or _humanize_source_id(
                source_id.split("_", 1)[-1]
            )
            identity = (category, source_id)
            if not source_id or identity in seen:
                continue
            seen.add(identity)
            stones.append({
                "source_id": source_id,
                "asset_id": asset_id,
                "name": name,
                "description": (
                    _clean_game_text(fields.get("Description"))
                    or metadata.get("description") or ""
                ),
                "category": category,
                "slot": (
                    "support" if category == "support"
                    else metadata.get("slot")
                    or ("weapon" if category == "melee" else category)
                ),
                "color": metadata.get("color") or "blue",
                "max_level": metadata.get("max_level") or 1,
                "levels": metadata.get("levels") or [],
                "has_exact_values": bool(metadata.get("has_exact_values")),
                "impact_keys": metadata.get("impact_keys") or [],
                "source_table": str(envelope.get("source_table") or ""),
                "uses_source_label": not bool(display_name),
            })
    stones.sort(key=lambda row: (row["category"], row["name"].casefold()))
    return _with_tarstone_system(stones)


def weapon_upgrade_options(source_id, release=None, *, catalog=None, stones=None):
    """Join one weapon's upgrade pool to the canonical Tarstone catalog."""
    release = release or active_release()
    if not release:
        return []
    weapon_token = _identity_token(source_id)
    entries = []
    for row in catalog if catalog is not None else reference_catalog(release):
        source_table = str(row.get("source_table") or "")
        prefix = "DT_UpgradePool_"
        if not source_table.casefold().startswith(prefix.casefold()):
            continue
        pool_token = _identity_token(source_table[len(prefix):])
        if pool_token == weapon_token or pool_token.replace("ss", "s") == weapon_token:
            entries.append(row)
    if len(entries) != 1:
        return []
    envelope = load_dataset_envelope(entries[0], release)
    if not envelope:
        return []
    stones = {
        row["source_id"]: row
        for row in (
            stones if stones is not None else tarstone_reference_rows(release)
        )
    }
    try:
        localized = _localization_index(release)
    except KeyError:
        localized = {}
    assets = _tarstone_assets(str(release.get("_directory") or ""))
    options = []
    seen = set()
    for row in envelope.get("rows", []):
        source_upgrade_id = str(row.get("row_id") or "").strip() if isinstance(row, dict) else ""
        if not source_upgrade_id or source_upgrade_id in seen:
            continue
        seen.add(source_upgrade_id)
        stone = stones.get(source_upgrade_id)
        metadata = _tarstone_asset_metadata(
            assets.get("ID_" + source_upgrade_id), localized,
        )
        options.append({
            "source_id": source_upgrade_id,
            "asset_id": metadata.get("asset_id") or (stone or {}).get("asset_id") or "",
            "name": (
                (stone or {}).get("name") or metadata.get("name")
                or _humanize_source_id(source_upgrade_id)
            ),
            "description": (
                (stone or {}).get("description")
                or metadata.get("description") or ""
            ),
            "category": (
                (stone or {}).get("category")
                or {"weapon": "melee"}.get(metadata.get("slot"), metadata.get("slot"))
                or "unknown"
            ),
            "slot": metadata.get("slot") or (stone or {}).get("slot") or "",
            "color": metadata.get("color") or (stone or {}).get("color") or "blue",
            "max_level": metadata.get("max_level") or (stone or {}).get("max_level") or 1,
            "levels": metadata.get("levels") or (stone or {}).get("levels") or [],
            "has_exact_values": bool(
                metadata.get("has_exact_values")
                or (stone or {}).get("has_exact_values")
            ),
            "uses_source_label": not bool(
                (stone or {}).get("name") or metadata.get("name")
            ),
        })
    return options


def item_reference_rows(release=None):
    """Return shop offerings and potion ingredients with keyed English text."""
    bundled = _site_runtime_bundle().get("item_rows")
    if isinstance(bundled, list):
        return deepcopy(bundled)
    release = release or active_release()
    if not release:
        return []
    localized = _localization_index(release)
    if not localized:
        return []
    items = []
    sources = (
        ("datasets/shopitems.json", "shop"),
        ("datasets/potioningredients.json", "potion_ingredient"),
    )
    for relative_path, category in sources:
        envelope = load_release_artifact_json(relative_path, release)
        rows = envelope.get("rows") if isinstance(envelope, dict) else None
        if (
            not isinstance(rows, list)
            or envelope.get("row_count") != len(rows)
            or str(envelope.get("steam_build_id")) != str(release.get("steam_build_id"))
        ):
            continue
        for row in rows:
            fields = row.get("fields") if isinstance(row, dict) and isinstance(row.get("fields"), dict) else {}
            source_id = str(row.get("row_id") or "").strip() if isinstance(row, dict) else ""
            name = _localized_text(fields.get("Name"), localized)
            if not source_id or not name:
                continue
            item_tag = fields.get("ItemTag") if isinstance(fields.get("ItemTag"), dict) else {}
            items.append({
                "source_id": source_id,
                "name": name,
                "description": _localized_text(fields.get("Description"), localized),
                "effect": _localized_text(fields.get("Effect"), localized),
                "category": category,
                "type": str(fields.get("Type") or ""),
                "item_tag": str(item_tag.get("TagName") or ""),
                "source_table": str(envelope.get("source_table") or ""),
            })
    items.sort(key=lambda row: (row["category"], row["name"].casefold()))
    return items
