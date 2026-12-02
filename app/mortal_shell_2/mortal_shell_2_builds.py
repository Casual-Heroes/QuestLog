"""Saved Mortal Shell II loadouts and immutable player-facing revisions."""

from __future__ import annotations

import json
from copy import deepcopy

from sqlalchemy import text

from app.public_errors import PublicInputError
from .mortal_shell_2_reference import (
    TARSTONE_SUPPORT_SLOT_COUNT,
    TARSTONE_WEAPON_SLOT_COLORS,
    build_reference_data,
)


BUILD_TABLE = "ms2_builds"
VERSION_TABLE = "ms2_build_versions"


def _character_progression_at_level(contract, level):
    minimum = int(contract.get("minimum_level") or 1)
    maximum = int(contract.get("maximum_level") or minimum)
    level = max(minimum, min(maximum, int(level or minimum)))
    purchases = level - minimum
    totals = {}
    gains = []
    for track in contract.get("tracks") or []:
        initial = [float(value or 0) for value in track.get("initial_sequence") or []]
        repeating = [
            float(value or 0) for value in track.get("repeating_sequence") or []
        ]
        values = []
        for index in range(purchases):
            if index < len(initial):
                value = initial[index]
            elif repeating:
                value = repeating[(index - len(initial)) % len(repeating)]
            else:
                value = 0.0
            values.append(value)
        total = sum(values)
        key = track.get("key") or ""
        totals[key] = total
        next_value = 0.0 if level >= maximum else (
            initial[purchases] if purchases < len(initial)
            else repeating[(purchases - len(initial)) % len(repeating)]
            if repeating else 0.0
        )
        gains.append({**track, "total": total, "next_value": next_value})
    base = contract.get("base_stats") or {}
    level_costs = deepcopy(contract.get("level_costs") or {})
    cost_row = next((
        row for row in level_costs.get("rows") or []
        if int(row.get("level") or 0) == level
    ), {})
    level_costs.update({
        "current_level": level,
        "cost_from_previous": int(cost_row.get("cost_from_previous") or 0),
        "cost_from_previous_display": (
            f"{int(cost_row.get('cost_from_previous') or 0):,}"
        ),
        "cost_to_next": (
            int(cost_row["cost_to_next"])
            if cost_row.get("cost_to_next") is not None else None
        ),
        "cost_to_next_display": (
            f"{int(cost_row['cost_to_next']):,}"
            if cost_row.get("cost_to_next") is not None else ""
        ),
        "cumulative_from_level_1": int(
            cost_row.get("cumulative_from_level_1") or 0
        ),
        "cumulative_from_level_1_display": (
            f"{int(cost_row.get('cumulative_from_level_1') or 0):,}"
        ),
        "total_to_max_display": f"{int(level_costs.get('total_gloom_level_1_to_160') or 0):,}",
    })
    return {
        "level": level,
        "maximum_level": maximum,
        "purchases": purchases,
        "health": float(base.get("health") or 0) + totals.get("health", 0),
        "shell_health_percent": totals.get("shell_health_percent", 0),
        "shell_health_multiplier": (
            float(base.get("shell_health_multiplier") or 1)
            + totals.get("shell_health_percent", 0) / 100
        ),
        "base_damage_bonus": totals.get("base_damage_bonus", 0),
        "shell_ability_damage_multiplier": (
            float(base.get("shell_ability_damage_multiplier") or 1)
            + totals.get("shell_ability_damage_percent", 0)
        ),
        "critical_chance": (
            float(base.get("critical_chance") or 0)
            + totals.get("critical_chance", 0)
        ),
        "critical_damage_multiplier": (
            float(base.get("critical_damage_multiplier") or 0)
            + totals.get("critical_damage_bonus", 0)
        ),
        "shell_points": int(
            float(base.get("shell_points") or 0) + totals.get("shell_points", 0)
        ),
        "tracks": gains,
        "level_costs": level_costs,
    }


def canonical_snapshot(snapshot):
    return json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )


def _clean_ids(value, limit=8):
    if not isinstance(value, list):
        value = [value] if value else []
    cleaned = []
    for item in value:
        item = str(item or "").strip()[:160]
        if item and item not in cleaned:
            cleaned.append(item)
    return cleaned[:limit]


def normalize_snapshot(payload, release=None):
    """Validate a browser loadout against the active, build-scoped catalog."""
    refs = build_reference_data(release)
    shells = {row["source_id"]: row for row in refs["shells"]}
    weapons = {row["source_id"]: row for row in refs["weapons"]}
    weapon_aliases = {
        alias: row["source_id"]
        for row in refs["weapons"]
        for alias in row.get("legacy_source_ids", [])
    }
    support = {row["source_id"]: row for row in refs["support_tarstones"]}
    seals = {
        row["seal_id"]: row
        for row in (refs.get("seals") or {}).get("seals") or []
    }
    pickup_rows = (refs.get("permanent_pickups") or {}).get("items") or []
    pickups = {row["item_id"]: row for row in pickup_rows}
    familiarity_pickups = {
        key: row for key, row in pickups.items()
        if row.get("familiarity_applicable")
    }
    character_contract = refs.get("character_progression") or {}

    def pickup_counts(raw, valid, limit):
        if isinstance(raw, dict):
            pairs = raw.items()
        else:
            values = raw if isinstance(raw, list) else ([raw] if raw else [])
            pairs = (str(value or "").rpartition(":")[::2] for value in values)
        result = {}
        for item_id, raw_count in pairs:
            item_id = str(item_id or "").strip()
            if item_id not in valid:
                continue
            try:
                count = max(0, min(limit, int(raw_count or 0)))
            except (TypeError, ValueError):
                continue
            if count:
                result[item_id] = count
        return result

    pickup_owned_counts = pickup_counts(
        payload.get("permanent_pickup_owned_counts"), pickups, 999999,
    )
    pickup_found_counts = pickup_counts(
        payload.get("permanent_pickup_found_counts"), familiarity_pickups,
        999999,
    )
    active_pickup_id = str(
        payload.get("active_permanent_pickup_id") or ""
    ).strip()[:100]
    passive_pickup_id = str(
        payload.get("passive_permanent_pickup_id") or ""
    ).strip()[:100]
    if active_pickup_id and active_pickup_id not in familiarity_pickups:
        raise PublicInputError("That active permanent pickup is not available.")
    if passive_pickup_id and passive_pickup_id not in familiarity_pickups:
        raise PublicInputError("That passive permanent pickup is not available.")
    if active_pickup_id and active_pickup_id == passive_pickup_id:
        raise PublicInputError(
            "Choose different permanent pickups for the Active and Passive slots."
        )

    seal_id = str(payload.get("seal_id") or "").strip()[:100]
    if seal_id and seal_id not in seals:
        raise PublicInputError("That Seal is not available in the current game data.")

    shell_id = str(payload.get("shell_id") or "").strip()[:100]
    primary_id = str(payload.get("primary_weapon_id") or "").strip()[:100]
    sidearm_id = str(payload.get("sidearm_weapon_id") or "").strip()[:100]
    primary_id = weapon_aliases.get(primary_id, primary_id)
    sidearm_id = weapon_aliases.get(sidearm_id, sidearm_id)
    if shell_id and shell_id not in shells:
        raise PublicInputError("That shell is not available in the current game data.")
    if primary_id and primary_id not in weapons:
        raise PublicInputError("That primary weapon is not available in the current game data.")
    if sidearm_id and sidearm_id not in weapons:
        raise PublicInputError("That second weapon is not available in the current game data.")
    if primary_id and weapons[primary_id].get("kind") != "melee":
        raise PublicInputError("Primary accepts main weapons only; equip that item as your second weapon.")
    if sidearm_id and weapons[sidearm_id].get("kind") not in {"sidearm", "support"}:
        raise PublicInputError("Second weapon accepts sidearms and support weapons only.")

    def level(key):
        try:
            return max(0, min(20, int(payload.get(key) or 0)))
        except (TypeError, ValueError):
            return 0

    def compatible(weapon_id, key, expected_category):
        chosen = _clean_ids(payload.get(key), limit=100)
        if not chosen:
            return []
        if len(chosen) > len(TARSTONE_WEAPON_SLOT_COLORS):
            raise PublicInputError("A weapon can equip no more than three Tarstones.")
        if not weapon_id:
            raise PublicInputError("Choose the weapon before adding its Tarstones.")
        valid = {
            row["source_id"]: row
            for row in weapons[weapon_id]["compatible_upgrades"]
        }
        if any(item not in valid for item in chosen):
            raise PublicInputError("One of those Tarstones does not work with that weapon.")
        colors = [valid[item].get("color") or "blue" for item in chosen]
        if len(colors) != len(set(colors)):
            raise PublicInputError(
                "Each weapon has one blue, one purple, and one red Tarstone slot."
            )
        if any(
            valid[item].get("category")
            and valid[item].get("category") not in {expected_category, "unknown"}
            for item in chosen
        ):
            raise PublicInputError("That Tarstone belongs to a different weapon slot.")
        return chosen

    support_ids = _clean_ids(payload.get("support_tarstone_ids"), limit=100)
    if len(support_ids) > TARSTONE_SUPPORT_SLOT_COUNT:
        raise PublicInputError("A build can equip no more than four Support Tarstones.")
    if any(item not in support for item in support_ids):
        raise PublicInputError("One of those support Tarstones is not available.")

    def selected_levels(raw, selected_ids, options):
        if isinstance(raw, dict):
            raw = [f"{item}:{level}" for item, level in raw.items()]
        elif not isinstance(raw, list):
            raw = [raw] if raw else []
        parsed = {}
        for value in raw:
            source_id, separator, raw_level = str(value or "").rpartition(":")
            if not separator or source_id not in selected_ids:
                continue
            try:
                chosen_level = int(raw_level)
            except (TypeError, ValueError):
                continue
            maximum = max(1, int(options[source_id].get("max_level") or 1))
            parsed[source_id] = max(1, min(maximum, chosen_level))
        return {
            source_id: parsed.get(source_id, 1) for source_id in selected_ids
        }

    primary_category = (
        "sidearm" if weapons.get(primary_id, {}).get("kind") in {"sidearm", "support"}
        else "melee"
    )
    sidearm_category = (
        "sidearm" if weapons.get(sidearm_id, {}).get("kind") in {"sidearm", "support"}
        else "melee"
    )
    primary_ids = compatible(
        primary_id, "primary_tarstone_ids", primary_category,
    )
    sidearm_ids = compatible(
        sidearm_id, "sidearm_tarstone_ids", sidearm_category,
    )
    primary_options = {
        row["source_id"]: row
        for row in weapons.get(primary_id, {}).get("compatible_upgrades", [])
    }
    sidearm_options = {
        row["source_id"]: row
        for row in weapons.get(sidearm_id, {}).get("compatible_upgrades", [])
    }

    raw_shell_upgrades = payload.get("shell_upgrade_levels") or {}
    if isinstance(raw_shell_upgrades, dict):
        raw_shell_upgrades = [
            f"{upgrade_id}:{level}"
            for upgrade_id, level in raw_shell_upgrades.items()
        ]
    elif not isinstance(raw_shell_upgrades, list):
        raw_shell_upgrades = [raw_shell_upgrades]
    selected_shell_upgrades = {}
    for raw in raw_shell_upgrades:
        upgrade_id, separator, raw_level = str(raw or "").rpartition(":")
        if not separator or not upgrade_id:
            continue
        try:
            upgrade_level = int(raw_level)
        except (TypeError, ValueError):
            continue
        if upgrade_level <= 0:
            continue
        selected_shell_upgrades[upgrade_id[:160]] = upgrade_level
    if selected_shell_upgrades and not shell_id:
        raise PublicInputError("Choose a shell before adding its upgrades.")
    valid_shell_upgrades = {
        row["source_id"]: int(row.get("max_level") or 0)
        for row in shells.get(shell_id, {}).get("upgrades", [])
    }
    for upgrade_id, upgrade_level in selected_shell_upgrades.items():
        maximum = valid_shell_upgrades.get(upgrade_id)
        if not maximum:
            raise PublicInputError("One of those upgrades does not belong to that shell.")
        if upgrade_level > maximum:
            raise PublicInputError("That shell upgrade level is not available.")

    shell_point_capacity = int(
        shells.get(shell_id, {}).get("shell_point_capacity") or 0
    )
    shell_progression_supported = bool(
        shells.get(shell_id, {}).get("progression_supported", True)
    )
    shell_points_assigned = sum(selected_shell_upgrades.values())
    raw_character_level = payload.get("character_level")
    if raw_character_level in (None, ""):
        raw_character_level = payload.get("shell_gloom_level")
    try:
        character_level = max(1, min(
            int(character_contract.get("maximum_level") or 160),
            int(raw_character_level or 1),
        ))
    except (TypeError, ValueError):
        character_level = 1
    # Harros is the fixed Prologue shell. The extracted Shell Point catalog
    # contains trees for the eight progression shells only, so permitting a
    # Harros level above 1 would imply progression the game data does not have.
    if shell_id and not shell_progression_supported:
        character_level = 1
    character_progression = _character_progression_at_level(
        character_contract, character_level,
    )
    if payload.get("character_level") in (None, "") and shell_points_assigned:
        while (
            character_progression["shell_points"] < shell_points_assigned
            and character_level < character_progression["maximum_level"]
        ):
            character_level += 1
            character_progression = _character_progression_at_level(
                character_contract, character_level,
            )
    if shell_point_capacity and shell_points_assigned > shell_point_capacity:
        raise PublicInputError(
            f"{shells[shell_id]['name']} can assign no more than "
            f"{shell_point_capacity} Shell Points across its abilities."
        )
    if shell_points_assigned > character_progression["shell_points"]:
        raise PublicInputError(
            f"Harbinger level {character_level} has earned "
            f"{character_progression['shell_points']} Shell Points, but this "
            f"build assigns {shell_points_assigned}. Raise the character level "
            "or remove Shell upgrades."
        )

    raw_bond_tier = payload.get("shell_bond_tier")
    try:
        shell_bond_tier = max(0, min(4, int(raw_bond_tier or 0)))
    except (TypeError, ValueError):
        shell_bond_tier = 0
    required_tier = max((
        int(upgrade.get("bond_tier") or 1)
        for upgrade in shells.get(shell_id, {}).get("upgrades", [])
        if upgrade["source_id"] in selected_shell_upgrades
    ), default=0)
    # Old saved/API payloads predate the Glimpse/SP split. Preserve them by
    # inferring the minimum tier that makes their selected abilities legal.
    if raw_bond_tier in (None, ""):
        shell_bond_tier = required_tier
    if not shell_progression_supported:
        shell_bond_tier = 0
    if required_tier > shell_bond_tier:
        raise PublicInputError(
            f"One selected ability requires Bond Tier {required_tier}. "
            "Raise this shell's Bond Tier or remove that ability."
        )
    tier_thresholds = refs.get("shell_progression", {}).get(
        "tier_thresholds", []
    )
    shell_glimpses_invested = (
        int(tier_thresholds[shell_bond_tier - 1])
        if shell_bond_tier and len(tier_thresholds) >= shell_bond_tier else 0
    )
    if not shell_progression_supported:
        shell_glimpses_invested = 0

    return {
        "name": str(payload.get("name") or "Untitled build").strip()[:200]
        or "Untitled build",
        "description": str(payload.get("description") or "").strip()[:1200],
        "character_level": character_level,
        "shell_id": shell_id,
        "shell_bond_tier": shell_bond_tier,
        "shell_glimpses_invested": shell_glimpses_invested,
        "shell_upgrade_levels": selected_shell_upgrades,
        "seal_id": seal_id,
        "primary_weapon_id": primary_id,
        "primary_weapon_level": level("primary_weapon_level") if primary_id else 0,
        "primary_tarstone_ids": primary_ids,
        "primary_tarstone_levels": selected_levels(
            payload.get("primary_tarstone_levels"), primary_ids, primary_options,
        ),
        "sidearm_weapon_id": sidearm_id,
        "sidearm_weapon_level": level("sidearm_weapon_level") if sidearm_id else 0,
        "sidearm_tarstone_ids": sidearm_ids,
        "sidearm_tarstone_levels": selected_levels(
            payload.get("sidearm_tarstone_levels"), sidearm_ids, sidearm_options,
        ),
        "support_tarstone_ids": support_ids,
        "support_tarstone_levels": selected_levels(
            payload.get("support_tarstone_levels"), support_ids, support,
        ),
        "permanent_pickup_owned_counts": pickup_owned_counts,
        "permanent_pickup_found_counts": pickup_found_counts,
        "active_permanent_pickup_id": active_pickup_id,
        "passive_permanent_pickup_id": passive_pickup_id,
        "is_public": bool(payload.get("is_public")),
    }


def snapshot_from_row(row):
    try:
        snapshot = json.loads(row.get("snapshot_json") or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        snapshot = {}
    return snapshot if isinstance(snapshot, dict) else {}


def compare_snapshots(before, after):
    labels = {
        "name": "Build name",
        "description": "Description",
        "shell_id": "Shell",
        "character_level": "Harbinger level",
        "shell_bond_tier": "Shell Bond Tier",
        "shell_glimpses_invested": "Glimpses invested",
        "shell_upgrade_levels": "Shell upgrades",
        "primary_weapon_id": "Primary weapon",
        "primary_weapon_level": "Primary weapon level",
        "primary_tarstone_ids": "Primary Tarstones",
        "primary_tarstone_levels": "Primary Tarstone levels",
        "sidearm_weapon_id": "Second weapon",
        "sidearm_weapon_level": "Second weapon level",
        "sidearm_tarstone_ids": "Second weapon Tarstones",
        "sidearm_tarstone_levels": "Second weapon Tarstone levels",
        "support_tarstone_ids": "Support Tarstones",
        "support_tarstone_levels": "Support Tarstone levels",
        "permanent_pickup_owned_counts": "Permanent pickup inventory",
        "permanent_pickup_found_counts": "Permanent pickup familiarity",
        "active_permanent_pickup_id": "Active permanent pickup",
        "passive_permanent_pickup_id": "Passive permanent pickup",
        "seal_id": "Seal",
        "is_public": "Visibility",
    }
    return [
        {"field": key, "label": labels[key]}
        for key in labels
        if before.get(key) != after.get(key)
    ]


def record_version(db, build_id, snapshot, created_at, reason="save"):
    payload_json = canonical_snapshot(snapshot)
    latest = db.execute(text(f"""
        SELECT version_number, snapshot_json
        FROM {VERSION_TABLE}
        WHERE build_id=:build_id
        ORDER BY version_number DESC LIMIT 1
    """), {"build_id": build_id}).mappings().first()
    if latest and latest["snapshot_json"] == payload_json:
        return int(latest["version_number"]), False
    version = int(latest["version_number"] if latest else 0) + 1
    previous = snapshot_from_row(latest) if latest else {}
    db.execute(text(f"""
        INSERT INTO {VERSION_TABLE}
            (build_id, version_number, snapshot_json, changes_json,
             change_reason, created_at)
        VALUES
            (:build_id, :version, :snapshot, :changes, :reason, :created_at)
    """), {
        "build_id": build_id,
        "version": version,
        "snapshot": payload_json,
        "changes": json.dumps(compare_snapshots(previous, snapshot)),
        "reason": str(reason or "save")[:32],
        "created_at": int(created_at),
    })
    return version, True


def present_snapshot(snapshot, release=None, temporary_state=None):
    """Resolve stored source IDs into a compact, useful loadout summary."""
    refs = build_reference_data(release)
    shells = {row["source_id"]: row for row in refs["shells"]}
    weapons = {row["source_id"]: row for row in refs["weapons"]}
    for row in refs["weapons"]:
        for alias in row.get("legacy_source_ids", []):
            weapons.setdefault(alias, row)
    stones = {
        row["source_id"]: row
        for weapon in refs["weapons"]
        for row in weapon["compatible_upgrades"]
    }
    stones.update({row["source_id"]: row for row in refs["support_tarstones"]})
    seals = {
        row["seal_id"]: row
        for row in (refs.get("seals") or {}).get("seals") or []
    }
    seal = deepcopy(seals.get(snapshot.get("seal_id") or ""))

    def weapon_summary(slot):
        weapon_id = snapshot.get(f"{slot}_weapon_id") or ""
        weapon = weapons.get(weapon_id)
        level = int(snapshot.get(f"{slot}_weapon_level") or 0)
        if not weapon:
            return None
        weapon_id = weapon["source_id"]
        metrics = []
        for metric in weapon.get("enabled_metrics", []):
            values = metric.get("display_levels") or metric.get("levels") or []
            if not values:
                continue
            selected = values[min(level, len(values) - 1)]
            start = values[0]
            gain = None
            if isinstance(start, (int, float)) and start:
                gain = ((selected / start) - 1) * 100
            metrics.append({
                "label": metric["label"],
                "value": selected,
                "source_value": (
                    metric.get("levels") or [None]
                )[min(level, len(metric.get("levels") or [None]) - 1)],
                "suffix": metric.get("suffix") or "",
                "display_mode": metric.get("display_mode") or "multiplier",
                "gain_percent": gain,
            })
        stored_tarstone_levels = snapshot.get(f"{slot}_tarstone_levels")
        if not isinstance(stored_tarstone_levels, dict):
            stored_tarstone_levels = {}
        selected_tarstones = []
        for item in snapshot.get(f"{slot}_tarstone_ids", []):
            if item not in stones:
                continue
            stone = dict(stones[item])
            selected_level = max(1, min(
                int(stone.get("max_level") or 1),
                int(stored_tarstone_levels.get(item) or 1),
            ))
            level_rows = stone.get("levels") or []
            stone["selected_level"] = selected_level
            stone["selected_effect"] = (
                level_rows[selected_level - 1] if len(level_rows) >= selected_level
                else None
            )
            selected_tarstones.append(stone)
        return {
            "source_id": weapon_id,
            "name": weapon["name"],
            "kind": weapon["kind"],
            "level": level,
            "progress_percent": level * 5,
            "compatible_count": len(weapon.get("compatible_upgrades", [])),
            "metrics": metrics,
            "tarstones": selected_tarstones,
        }

    primary = weapon_summary("primary")
    sidearm = weapon_summary("sidearm")
    shell = shells.get(snapshot.get("shell_id"))
    character_progression = _character_progression_at_level(
        refs.get("character_progression") or {},
        snapshot.get("character_level") or snapshot.get("shell_gloom_level") or 1,
    )
    character_level = character_progression["level"]
    shell_progression_supported = bool(
        shell.get("progression_supported", True) if shell else True
    )
    leveled_shell_health = (
        float(shell.get("shell_health"))
        * character_progression["shell_health_multiplier"]
        if shell and shell.get("shell_health") is not None else None
    )
    temporary_state = temporary_state if isinstance(temporary_state, dict) else {}
    leech_rule = refs.get("shell_health_rules", {}).get("leech") or {}
    try:
        temporary_leech_stacks = max(0, min(
            int(leech_rule.get("stack_cap") or 0),
            int(temporary_state.get("leech_stacks") or 0),
        ))
    except (TypeError, ValueError):
        temporary_leech_stacks = 0
    executioner_rule = refs.get("shell_health_rules", {}).get("executioner") or {}
    try:
        temporary_slaughterer_stacks = max(0, min(
            int(executioner_rule.get("stack_cap") or 0),
            int(temporary_state.get("slaughterer_stacks") or 0),
        ))
    except (TypeError, ValueError):
        temporary_slaughterer_stacks = 0
    shell_health = leveled_shell_health
    if shell_health is not None and temporary_leech_stacks:
        shell_health = float(shell_health) * (
            1 + float(leech_rule.get("per_stack_max_health_fraction") or 0)
            * temporary_leech_stacks
        )
    if shell:
        shell = dict(shell)
        shell["shell_base_health"] = shell.get("shell_health")
        shell["shell_health"] = shell_health
        shell["shell_health_display"] = (
            f"{int(round(shell_health)):,}" if shell_health is not None else " - "
        )
    selected_shell_upgrades = []
    effective_shell_stats = dict(shell.get("combat_values", {})) if shell else {}
    if shell and effective_shell_stats.get("ability_damage") is not None:
        effective_shell_stats["ability_damage"] = (
            float(effective_shell_stats["ability_damage"])
            * character_progression["shell_ability_damage_multiplier"]
        )
    calculated_upgrade_effects = 0
    tracked_upgrade_effects = 0
    stored_upgrade_levels = snapshot.get("shell_upgrade_levels")
    if not isinstance(stored_upgrade_levels, dict):
        stored_upgrade_levels = {}
    if shell:
        for upgrade in shell.get("upgrades", []):
            try:
                stored_level = int(
                    stored_upgrade_levels.get(upgrade["source_id"]) or 0
                )
            except (TypeError, ValueError):
                stored_level = 0
            level = max(0, min(
                int(upgrade.get("max_level") or 0),
                stored_level,
            ))
            if not level:
                continue
            unlocked_levels = upgrade.get("levels", [])[:level]
            active_metrics = {}
            for level_row in unlocked_levels:
                for metric in level_row.get("metrics", []):
                    active_metrics[metric["tag"]] = metric
            for metric in active_metrics.values():
                calculation_key = metric.get("calculation_key") or ""
                operation = metric.get("calculation_operation") or "multiply"
                value = float(metric.get("value") or 0)
                current = effective_shell_stats.get(calculation_key)
                if calculation_key and operation == "replace":
                    effective_shell_stats[calculation_key] = max(
                        float(current or 0), value,
                    )
                    calculated_upgrade_effects += 1
                elif calculation_key and operation == "add" and current is not None:
                    effective_shell_stats[calculation_key] = float(current) + value
                    calculated_upgrade_effects += 1
                elif calculation_key and current not in (None, 0):
                    effective_shell_stats[calculation_key] = float(current) * value
                    calculated_upgrade_effects += 1
                else:
                    tracked_upgrade_effects += 1
            selected_shell_upgrades.append({
                **upgrade,
                "selected_level": level,
                "unlocked_levels": unlocked_levels,
                "active_metrics": list(active_metrics.values()),
            })
    shell_points_assigned = sum(
        item["selected_level"] for item in selected_shell_upgrades
    )
    required_bond_tier = max((
        int(item.get("bond_tier") or 1) for item in selected_shell_upgrades
    ), default=0)
    try:
        shell_bond_tier = max(
            0, min(4, int(snapshot.get("shell_bond_tier") or required_bond_tier))
        )
    except (TypeError, ValueError):
        shell_bond_tier = required_bond_tier
    if not shell_progression_supported:
        shell_bond_tier = 0
    thresholds = refs.get("shell_progression", {}).get("tier_thresholds", [])
    shell_glimpses_invested = int(
        snapshot.get("shell_glimpses_invested")
        or (
            thresholds[shell_bond_tier - 1]
            if shell_bond_tier and len(thresholds) >= shell_bond_tier else 0
        )
    )
    if not shell_progression_supported:
        shell_glimpses_invested = 0
    shell_point_capacity = int(
        shell.get("shell_point_capacity") or 0
    ) if shell else 0
    earned_shell_points = character_progression["shell_points"]
    available_shell_points = min(shell_point_capacity, earned_shell_points)
    stored_support_levels = snapshot.get("support_tarstone_levels")
    if not isinstance(stored_support_levels, dict):
        stored_support_levels = {}
    support_tarstones = []
    for item in snapshot.get("support_tarstone_ids", []):
        if item not in stones:
            continue
        stone = dict(stones[item])
        selected_level = max(1, min(
            int(stone.get("max_level") or 1),
            int(stored_support_levels.get(item) or 1),
        ))
        level_rows = stone.get("levels") or []
        stone["selected_level"] = selected_level
        stone["selected_effect"] = (
            level_rows[selected_level - 1] if len(level_rows) >= selected_level
            else None
        )
        support_tarstones.append(stone)

    pickup_contract = refs.get("permanent_pickups") or {}
    pickup_catalog = {
        row["item_id"]: row for row in pickup_contract.get("items") or []
    }
    owned_counts = snapshot.get("permanent_pickup_owned_counts") or {}
    found_counts = snapshot.get("permanent_pickup_found_counts") or {}

    def pickup_metric(tag, value, effect_scope=""):
        value = float(value or 0)
        if "EnemyHP" in tag:
            return {
                "key": "enemy_health_multiplier", "label": "Enemy max health",
                "value": value, "display": f"{(1 - value) * 100:.0f}% lower",
            }
        if "Mitigation" in tag or "DamageReduction" in tag:
            scope_label = str(effect_scope or "").replace("_", " ").title()
            return {
                "key": (
                    "status_mitigation" if "Mitigation" in tag
                    else "damage_reduction"
                ),
                "label": (
                    f"{scope_label} mitigation" if "Mitigation" in tag
                    and scope_label
                    else "Status mitigation" if "Mitigation" in tag
                    else "Damage reduction"
                ),
                "value": value, "display": f"{value * 100:.0f}%",
            }
        if ".Heal." in tag:
            label = "Healing threshold" if "Threshold" in tag else "Healing"
            return {
                "key": "healing_threshold" if "Threshold" in tag else "healing",
                "label": label, "value": value,
                "display": f"{value * 100:.0f}% max health",
            }
        if "Chance" in tag:
            return {
                "key": "chance", "label": "Trigger chance", "value": value,
                "display": f"{value * 100:.0f}%",
            }
        if "Duration" in tag:
            return {
                "key": "duration", "label": "Duration", "value": value,
                "display": f"{value:g} sec",
            }
        if "RestoreResolve" in tag:
            return {
                "key": "resolve_restore", "label": "Resolve restored",
                "value": value, "display": f"{value:g}",
            }
        if "Damage.Active" in tag:
            return {
                "key": "summon_damage_multiplier", "label": "Summon damage",
                "value": value, "display": f"{value:g}×",
            }
        if "Uses" in tag:
            return {
                "key": "additional_uses", "label": "Additional uses per rest",
                "value": value, "display": f"{value:g}",
            }
        return {
            "key": "level", "label": "Effect level", "value": value,
            "display": f"{value:g}",
        }

    def pickup_summary(row):
        item_id = row["item_id"]
        owned = max(0, int(owned_counts.get(item_id) or 0))
        found = max(0, int(found_counts.get(item_id) or 0))
        stages = row.get("stages") or []
        stage = next((
            item for item in reversed(stages)
            if found >= int(item.get("found_count_required") or 0)
        ), None)
        next_stage = next((
            item for item in stages
            if found < int(item.get("found_count_required") or 0)
        ), None)
        active_metrics = [
            pickup_metric(tag, value, row.get("effect_scope"))
            for tag, value in (stage or {}).get("active_stats", {}).items()
        ]
        passive_metrics = [
            pickup_metric(tag, value, row.get("effect_scope"))
            for tag, value in (stage or {}).get("passive_stats", {}).items()
        ]
        healing_fraction = next((
            metric["value"] for metric in active_metrics
            if metric["key"] == "healing"
        ), None)
        return {
            **row,
            "owned_count": owned,
            "found_count": found,
            "familiarity_stage": int((stage or {}).get("stage") or 0),
            "stage": stage,
            "next_stage": next_stage,
            "finds_to_next_stage": (
                int(next_stage["found_count_required"]) - found
                if next_stage else 0
            ),
            "active_metrics": active_metrics,
            "passive_metrics": passive_metrics,
            "active_healing_amount": (
                float(shell_health) * healing_fraction
                if shell_health is not None and healing_fraction is not None
                else None
            ),
        }

    permanent_pickups = [
        pickup_summary(row) for row in pickup_catalog.values()
    ]
    permanent_pickups_by_id = {
        row["item_id"]: row for row in permanent_pickups
    }
    active_pickup = permanent_pickups_by_id.get(
        snapshot.get("active_permanent_pickup_id") or ""
    )
    passive_pickup = permanent_pickups_by_id.get(
        snapshot.get("passive_permanent_pickup_id") or ""
    )
    if active_pickup is passive_pickup:
        passive_pickup = None
    passive_metrics = (passive_pickup or {}).get("passive_metrics") or []
    passive_enemy_health_multiplier = next((
        metric["value"] for metric in passive_metrics
        if metric["key"] == "enemy_health_multiplier"
    ), None)
    passive_damage_reduction = next((
        metric["value"] for metric in passive_metrics
        if metric["key"] == "damage_reduction"
    ), None)
    passive_status_mitigation = next((
        metric["value"] for metric in passive_metrics
        if metric["key"] == "status_mitigation"
    ), None)

    tarstone_effects = []
    for family, equipped in (
        ("Primary weapon", primary.get("tarstones", []) if primary else []),
        ("Second weapon", sidearm.get("tarstones", []) if sidearm else []),
        ("Character-wide", support_tarstones),
    ):
        for stone in equipped:
            selected_effect = stone.get("selected_effect") or {}
            metrics = [
                {
                    "tag": metric.get("tag") or "",
                    "label": metric.get("label") or "Effect value",
                    "display": metric.get("display") or "",
                    "value": metric.get("value"),
                    "impact_key": metric.get("impact_key") or "utility",
                    "impact_label": metric.get("impact_label") or "Utility",
                }
                for metric in selected_effect.get("metrics", [])
            ]
            tarstone_effects.append({
                "family": family,
                "name": stone.get("name") or "Tarstone",
                "level": stone.get("selected_level") or 1,
                "system_class": stone.get("system_class") or "support",
                "system_class_label": (
                    stone.get("system_class_label") or "Tarstone"
                ),
                "is_fragile": bool(stone.get("is_fragile")),
                "fragile": deepcopy(stone.get("fragile")),
                "description": stone.get("description") or "",
                "effect": selected_effect.get("effect") or "",
                "metrics": metrics,
                "impact_keys": sorted({
                    metric["impact_key"] for metric in metrics
                }),
            })
    tarstone_impact_counts = {}
    for effect in tarstone_effects:
        for impact_key in effect["impact_keys"]:
            tarstone_impact_counts[impact_key] = (
                tarstone_impact_counts.get(impact_key, 0) + 1
            )
    equipped_weapons = [weapon for weapon in (primary, sidearm) if weapon]
    equipped_tarstone_count = sum(
        len(weapon["tarstones"]) for weapon in equipped_weapons
    ) + len(support_tarstones)
    possible_levels = len(equipped_weapons) * 20
    invested_levels = sum(weapon["level"] for weapon in equipped_weapons)
    completeness = (
        (25 if shell else 0)
        + (35 if primary else 0)
        + (20 if sidearm else 0)
        + (20 if equipped_tarstone_count else 0)
    )
    checks = [
        {
            "label": "Shell selected" if shell else "Choose a shell",
            "complete": bool(shell),
        },
        {
            "label": "Primary weapon ready" if primary else "Add a primary weapon",
            "complete": bool(primary),
        },
        {
            "label": (
                f"{equipped_tarstone_count} Tarstone"
                f"{'s' if equipped_tarstone_count != 1 else ''} equipped"
                if equipped_tarstone_count else "No Tarstones equipped"
            ),
            "complete": bool(equipped_tarstone_count),
        },
    ]

    return {
        "name": snapshot.get("name") or "Untitled build",
        "description": snapshot.get("description") or "",
        "shell": shell,
        "seal": seal,
        "shell_upgrades": selected_shell_upgrades,
        "primary": primary,
        "sidearm": sidearm,
        "support_tarstones": support_tarstones,
        "tarstone_effects": tarstone_effects,
        "permanent_pickups": permanent_pickups,
        "active_permanent_pickup": active_pickup,
        "passive_permanent_pickup": passive_pickup,
        "calculations": {
            "completeness": completeness,
            "shell_progression_supported": shell_progression_supported,
            "shell_profile_label": (
                shell.get("profile_label") if shell else ""
            ),
            "shell_profile_warning": (
                shell.get("profile_warning") if shell else ""
            ),
            "permanent_pickup_owned_total": sum(
                max(0, int(value or 0)) for value in owned_counts.values()
            ),
            "permanent_pickup_found_total": sum(
                max(0, int(value or 0)) for value in found_counts.values()
            ),
            "permanent_pickup_familiarity_count": sum(
                row["familiarity_stage"] > 0 for row in permanent_pickups
            ),
            "permanent_pickup_passive_enemy_health_multiplier": (
                passive_enemy_health_multiplier
            ),
            "permanent_pickup_passive_damage_reduction": (
                passive_damage_reduction
            ),
            "permanent_pickup_passive_status_mitigation": (
                passive_status_mitigation
            ),
            "shell_health": shell_health,
            "shell_health_at_character_level": leveled_shell_health,
            "shell_base_health": shell.get("shell_health") if shell else None,
            "character_level": character_level,
            "character_maximum_level": character_progression["maximum_level"],
            "character_health": character_progression["health"],
            "character_shell_health_percent": (
                character_progression["shell_health_percent"]
            ),
            "character_shell_health_multiplier": (
                character_progression["shell_health_multiplier"]
            ),
            "character_base_damage_bonus": (
                character_progression["base_damage_bonus"]
            ),
            "character_critical_chance": (
                character_progression["critical_chance"]
            ),
            "character_critical_chance_display": (
                f"{character_progression['critical_chance'] * 100:.0f}%"
            ),
            "character_critical_damage_multiplier": (
                character_progression["critical_damage_multiplier"]
            ),
            "character_critical_damage_display": (
                f"{character_progression['critical_damage_multiplier'] * 100:.0f}%"
            ),
            "character_shell_ability_damage_multiplier": (
                character_progression["shell_ability_damage_multiplier"]
            ),
            "character_progression_tracks": character_progression["tracks"],
            "character_level_costs": character_progression["level_costs"],
            "temporary_leech_stacks": temporary_leech_stacks,
            "leech_stack_cap": int(leech_rule.get("stack_cap") or 0),
            "temporary_slaughterer_stacks": temporary_slaughterer_stacks,
            "slaughterer_stack_cap": int(
                executioner_rule.get("stack_cap") or 0
            ),
            "shell_resistance_average": (
                shell.get("resistance_average") if shell else None
            ),
            "shell_ability_energy": (
                effective_shell_stats.get("ability_energy_cost")
                if shell else None
            ),
            "shell_base_ability_energy": (
                shell.get("combat_values", {}).get("ability_energy_cost")
                if shell else None
            ),
            "shell_ability_damage": (
                effective_shell_stats.get("ability_damage") if shell else None
            ),
            "shell_base_ability_damage": (
                shell.get("combat_values", {}).get("ability_damage")
                if shell else None
            ),
            "shell_ability_poise_damage": (
                effective_shell_stats.get("ability_poise_damage")
                if shell else None
            ),
            "shell_base_ability_poise_damage": (
                shell.get("combat_values", {}).get("ability_poise_damage")
                if shell else None
            ),
            "shell_ability_cooldown": (
                effective_shell_stats.get("ability_cooldown") if shell else None
            ),
            "shell_base_ability_cooldown": (
                shell.get("combat_values", {}).get("ability_cooldown")
                if shell else None
            ),
            "shell_ability_duration": (
                effective_shell_stats.get("ability_duration") if shell else None
            ),
            "shell_base_ability_duration": (
                shell.get("combat_values", {}).get("ability_duration")
                if shell else None
            ),
            "shell_ability_damage_note": (
                (shell.get("ability") or {}).get("damage_note")
                if shell else ""
            ),
            "shell_damage_reduction": (
                effective_shell_stats.get("damage_reduction") if shell else None
            ),
            "shell_base_damage_reduction": (
                shell.get("combat_values", {}).get("damage_reduction")
                if shell else None
            ),
            "shell_secondary_ability_energy": (
                effective_shell_stats.get("secondary_energy_cost")
                if shell else None
            ),
            "shell_base_secondary_ability_energy": (
                shell.get("combat_values", {}).get("secondary_energy_cost")
                if shell else None
            ),
            "shell_status_mitigations": [{
                "key": key.removeprefix("status_mitigation_"),
                "label": (
                    "Poison, Burn, Lightning & Frost"
                    if key == "status_mitigation_common"
                    else (
                        "Bloodcurse"
                        if key == "status_mitigation_bleed"
                        else key.removeprefix("status_mitigation_").replace("_", " ").title()
                    )
                ),
                "value": value,
                "display": f"{value * 100:.0f}%",
            }
                for key, value in effective_shell_stats.items()
                if key.startswith("status_mitigation_") and value
            ],
            "shell_upgrade_options": (
                shell.get("upgrade_count", 0) if shell else 0
            ),
            "shell_upgrades_selected": len(selected_shell_upgrades),
            "shell_points_assigned": shell_points_assigned,
            # Keep the longstanding presentation key aligned with what can
            # actually be assigned at this character level. The Shell's hard
            # ceiling remains available separately for planning/API clients.
            "shell_point_capacity": available_shell_points,
            "shell_point_shell_capacity": shell_point_capacity,
            "shell_points_earned": earned_shell_points,
            "shell_points_available": available_shell_points,
            "shell_points_remaining": max(
                0, available_shell_points - shell_points_assigned,
            ),
            "shell_bond_tier": shell_bond_tier,
            "shell_bond_tier_display": (
                "Bond Tier " + ("I", "II", "III", "IV")[shell_bond_tier - 1]
                if shell_bond_tier else "Unbonded"
            ),
            "shell_glimpses_invested": shell_glimpses_invested,
            "shell_required_bond_tier": required_bond_tier,
            "shell_max_glimpses": int(
                refs.get("shell_progression", {}).get("max_glimpses") or 27
            ),
            "calculated_shell_upgrade_effects": calculated_upgrade_effects,
            "tracked_shell_upgrade_effects": tracked_upgrade_effects,
            "invested_levels": invested_levels,
            "possible_levels": possible_levels,
            "equipped_tarstones": equipped_tarstone_count,
            "tarstone_impact_counts": tarstone_impact_counts,
            "compatible_options": sum(
                weapon["compatible_count"] for weapon in equipped_weapons
            ),
            "checks": checks,
        },
        "is_public": bool(snapshot.get("is_public")),
    }
