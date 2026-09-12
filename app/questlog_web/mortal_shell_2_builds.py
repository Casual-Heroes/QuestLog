"""Saved Mortal Shell II loadouts and immutable player-facing revisions."""

from __future__ import annotations

import json

from sqlalchemy import text

from .mortal_shell_2_reference import (
    TARSTONE_SUPPORT_SLOT_COUNT,
    TARSTONE_WEAPON_SLOT_COLORS,
    build_reference_data,
)


BUILD_TABLE = "ms2_builds"
VERSION_TABLE = "ms2_build_versions"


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
    support = {row["source_id"]: row for row in refs["support_tarstones"]}

    shell_id = str(payload.get("shell_id") or "").strip()[:100]
    primary_id = str(payload.get("primary_weapon_id") or "").strip()[:100]
    sidearm_id = str(payload.get("sidearm_weapon_id") or "").strip()[:100]
    if shell_id and shell_id not in shells:
        raise ValueError("That shell is not available in the current game data.")
    if primary_id and primary_id not in weapons:
        raise ValueError("That primary weapon is not available in the current game data.")
    if sidearm_id and sidearm_id not in weapons:
        raise ValueError("That second weapon is not available in the current game data.")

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
            raise ValueError("A weapon can equip no more than three Tarstones.")
        if not weapon_id:
            raise ValueError("Choose the weapon before adding its Tarstones.")
        valid = {
            row["source_id"]: row
            for row in weapons[weapon_id]["compatible_upgrades"]
        }
        if any(item not in valid for item in chosen):
            raise ValueError("One of those Tarstones does not work with that weapon.")
        colors = [valid[item].get("color") or "blue" for item in chosen]
        if len(colors) != len(set(colors)):
            raise ValueError(
                "Each weapon has one blue, one purple, and one red Tarstone slot."
            )
        if any(
            valid[item].get("category")
            and valid[item].get("category") not in {expected_category, "unknown"}
            for item in chosen
        ):
            raise ValueError("That Tarstone belongs to a different weapon slot.")
        return chosen

    support_ids = _clean_ids(payload.get("support_tarstone_ids"), limit=100)
    if len(support_ids) > TARSTONE_SUPPORT_SLOT_COUNT:
        raise ValueError("A build can equip no more than four Support Tarstones.")
    if any(item not in support for item in support_ids):
        raise ValueError("One of those support Tarstones is not available.")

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
        raise ValueError("Choose a shell before adding its upgrades.")
    valid_shell_upgrades = {
        row["source_id"]: int(row.get("max_level") or 0)
        for row in shells.get(shell_id, {}).get("upgrades", [])
    }
    for upgrade_id, upgrade_level in selected_shell_upgrades.items():
        maximum = valid_shell_upgrades.get(upgrade_id)
        if not maximum:
            raise ValueError("One of those upgrades does not belong to that shell.")
        if upgrade_level > maximum:
            raise ValueError("That shell upgrade level is not available.")

    shell_point_capacity = int(
        shells.get(shell_id, {}).get("shell_point_capacity") or 0
    )
    shell_points_assigned = sum(selected_shell_upgrades.values())
    if shell_point_capacity and shell_points_assigned > shell_point_capacity:
        raise ValueError(
            f"{shells[shell_id]['name']} can assign no more than "
            f"{shell_point_capacity} Shell Points across its abilities."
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
    if required_tier > shell_bond_tier:
        raise ValueError(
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

    return {
        "name": str(payload.get("name") or "Untitled build").strip()[:200]
        or "Untitled build",
        "description": str(payload.get("description") or "").strip()[:1200],
        "shell_id": shell_id,
        "shell_bond_tier": shell_bond_tier,
        "shell_glimpses_invested": shell_glimpses_invested,
        "shell_upgrade_levels": selected_shell_upgrades,
        "primary_weapon_id": primary_id,
        "primary_weapon_level": level("primary_weapon_level"),
        "primary_tarstone_ids": primary_ids,
        "primary_tarstone_levels": selected_levels(
            payload.get("primary_tarstone_levels"), primary_ids, primary_options,
        ),
        "sidearm_weapon_id": sidearm_id,
        "sidearm_weapon_level": level("sidearm_weapon_level"),
        "sidearm_tarstone_ids": sidearm_ids,
        "sidearm_tarstone_levels": selected_levels(
            payload.get("sidearm_tarstone_levels"), sidearm_ids, sidearm_options,
        ),
        "support_tarstone_ids": support_ids,
        "support_tarstone_levels": selected_levels(
            payload.get("support_tarstone_levels"), support_ids, support,
        ),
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


def present_snapshot(snapshot, release=None):
    """Resolve stored source IDs into a compact, useful loadout summary."""
    refs = build_reference_data(release)
    shells = {row["source_id"]: row for row in refs["shells"]}
    weapons = {row["source_id"]: row for row in refs["weapons"]}
    stones = {
        row["source_id"]: row
        for weapon in refs["weapons"]
        for row in weapon["compatible_upgrades"]
    }
    stones.update({row["source_id"]: row for row in refs["support_tarstones"]})

    def weapon_summary(slot):
        weapon_id = snapshot.get(f"{slot}_weapon_id") or ""
        weapon = weapons.get(weapon_id)
        level = int(snapshot.get(f"{slot}_weapon_level") or 0)
        if not weapon:
            return None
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
    selected_shell_upgrades = []
    effective_shell_stats = dict(shell.get("combat_values", {})) if shell else {}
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
    thresholds = refs.get("shell_progression", {}).get("tier_thresholds", [])
    shell_glimpses_invested = int(
        snapshot.get("shell_glimpses_invested")
        or (
            thresholds[shell_bond_tier - 1]
            if shell_bond_tier and len(thresholds) >= shell_bond_tier else 0
        )
    )
    shell_point_capacity = int(
        shell.get("shell_point_capacity") or 0
    ) if shell else 0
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
        "shell_upgrades": selected_shell_upgrades,
        "primary": primary,
        "sidearm": sidearm,
        "support_tarstones": support_tarstones,
        "tarstone_effects": tarstone_effects,
        "calculations": {
            "completeness": completeness,
            "shell_health": shell.get("shell_health") if shell else None,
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
            "shell_ability_cooldown": (
                effective_shell_stats.get("ability_cooldown") if shell else None
            ),
            "shell_base_ability_cooldown": (
                shell.get("combat_values", {}).get("ability_cooldown")
                if shell else None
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
            "shell_point_capacity": shell_point_capacity,
            "shell_points_remaining": max(
                0, shell_point_capacity - shell_points_assigned,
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
