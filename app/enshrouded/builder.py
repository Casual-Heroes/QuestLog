from __future__ import annotations

from django.templatetags.static import static
from django.urls import reverse

from .catalog import catalog


SLOT_GROUPS = (
    ("main_hand", "Hotbar weapon", ("MeleeWeapon", "MidRangeWeapon", "RangeWeapon")),
    ("ranged_weapon", "Equipped ranged weapon", ("RangeWeapon",)),
    ("off_hand", "Shield", ("Shield",)),
    ("head", "Head", ("Armour_Head",)),
    ("chest", "Chest", ("Armour_UpperBody",)),
    ("arms", "Gloves", ("Armour_Arms",)),
    ("legs", "Trousers", ("Armour_LowerBody",)),
    ("feet", "Boots", ("Armour_Feet",)),
    ("ring_one", "Ring I", ("Armour_Ring",)),
    ("ring_two", "Ring II", ("Armour_Ring",)),
    ("backpack", "Backpack", ("Backpack",)),
    ("glider", "Glider", ("Glider",)),
    ("grappling_hook", "Grappling hook", ("HookShot",)),
)

# Enshrouded 1.0: 98 points from levels 2-50 and 114 from world sources.
MAX_SKILL_POINTS = 212


_EQUIPMENT_TYPE_LABELS = {
    "Shield": "Shield",
    "Armour_Head": "Head armor",
    "Armour_UpperBody": "Chest armor",
    "Armour_Arms": "Gloves",
    "Armour_LowerBody": "Trousers",
    "Armour_Feet": "Boots",
    "Armour_Ring": "Ring",
    "Backpack": "Backpack",
    "Glider": "Glider",
    "HookShot": "Grappling hook",
}


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0


def _gear_record(row):
    armor = row.get("armor_values") or {}
    weapon = row.get("weapon_profile") or {}
    equipment = row.get("equipment_profile") or {}
    loot = row.get("loot_profile") or {}
    roll = weapon or equipment or loot
    if roll.get("is_random_roll"):
        source = "Scaling loot"
    elif row.get("crafted_by"):
        source = "Crafted"
    else:
        source = "World or quest loot"
    detail_category = "weapons" if weapon else (
        "armor" if row.get("equipment_slot", "").startswith("Armour_")
        or row.get("equipment_slot") == "Shield" else "items"
    )
    equipment_slot = row.get("equipment_slot") or ""
    display_type = (
        weapon.get("family")
        or _EQUIPMENT_TYPE_LABELS.get(equipment_slot)
        or row.get("display_type")
        or "Equipment"
    )
    # Random drops allow level and rarity selection. Fixed weapon versions
    # retain their exported level/rarity but are still enhanceable and must
    # expose their exported perk path in the builder.
    can_configure = bool(roll.get("is_random_roll") or weapon or equipment)
    level_min = roll.get("level_min") or row.get("level") or 1
    level_max = roll.get("level_max") or row.get("level") or 1
    possible_rarities = roll.get("rarities") or [row.get("rarity") or "Common"]
    return {
        "id": row["stable_id"],
        "name": row.get("label") or row.get("name") or display_type,
        "slot": equipment_slot,
        "type": display_type,
        "rarity": row.get("rarity") or "Common",
        "level": row.get("level") or 0,
        "level_display": row.get("level_display") or "—",
        "level_min": level_min,
        "level_max": level_max,
        "description": row.get("description") or row.get("caption") or "",
        "icon_url": static(row["icon_path"]) if row.get("icon_path") else "",
        "detail_url": reverse(
            "enshrouded_catalog_detail",
            kwargs={"category": detail_category, "route_key": row["route_key"]},
        ),
        "damage": _number(row.get("damage_modifier")) if row.get("has_damage") else 0,
        "damage_modifier": _number(weapon.get("damage_modifier")),
        "speed_modifier": _number(weapon.get("speed_modifier")),
        "base_damage_min": weapon.get("base_damage_min") or 0,
        "base_damage_max": weapon.get("base_damage_max") or 0,
        "family": weapon.get("family") or "",
        "tempo": weapon.get("tempo") or "",
        "possible_rarities": possible_rarities,
        "is_random_roll": bool(roll.get("is_random_roll")),
        "can_configure": can_configure,
        "can_select_level": int(level_min) != int(level_max),
        "can_select_rarity": len(possible_rarities) > 1,
        "can_upgrade": bool(weapon or equipment),
        "roll_kind": roll.get("kind") or ("Weapon" if weapon else ""),
        "class_alignment": weapon.get("class_alignment") or row.get("class_alignment") or "",
        "perks": row.get("weapon_perks") or row.get("equipment_perks") or [],
        "perk_data_exported": (
            bool(row.get("weapon_perks"))
            if weapon else bool(row.get("equipment_perk_data_exported"))
        ),
        "source": source,
        "block": _number(row.get("block_quality")) if row.get("has_block") else 0,
        "armor": {
            key: _number(value) for key, value in armor.items()
        },
        "armor_distribution": equipment.get("armor_distribution") or [],
    }


def builder_catalog():
    data = catalog()
    allowed_slots = {
        game_slot for _, _, game_slots in SLOT_GROUPS for game_slot in game_slots
    }
    gear = [
        _gear_record(row) for row in data["items"]
        if row.get("is_player_facing") and row.get("equipment_slot") in allowed_slots
        and (
            row.get("equipment_slot") not in {"MeleeWeapon", "MidRangeWeapon", "RangeWeapon"}
            or "weapons" in row.get("buckets", ())
        )
    ]
    gear.sort(key=lambda row: (row["slot"], row["name"].casefold(), row["id"]))

    skills = []
    public_by_node = {}
    for row in data["by_category"]["skills"]:
        skill = {
            "id": row["stable_id"],
            "name": row["label"],
            "description": row.get("description") or "",
            "type": row.get("display_type") or "Skill",
            "tree": row.get("tree_label") or "",
            "cost": row.get("cost_display") or "—",
            "ranks": row.get("rank_display") or "—",
            "node_count": row.get("node_count") or 1,
            "icon_url": static(row["icon_path"]) if row.get("icon_path") else "",
            "detail_url": reverse(
                "enshrouded_catalog_detail",
                kwargs={"category": "skills", "route_key": row["route_key"]},
            ),
        }
        skills.append(skill)
        for node in row.get("nodes", ()):
            public_by_node[node["stable_id"]] = skill
    skills.sort(key=lambda row: row["name"].casefold())

    nodes = []
    for row in data.get("skill_nodes", ()):
        public = public_by_node.get(row["stable_id"])
        nodes.append({
            "id": row["stable_id"],
            "skill_id": public["id"] if public else row["stable_id"],
            "name": row["label"],
            "x": row.get("position_x_value") or 0,
            "y": row.get("position_y_value") or 0,
            "type": row.get("node_type") or "",
            "tree": row.get("class_type") or "",
            "cost": row.get("cost_value") or 0,
            # The game stores zero for ordinary one-rank nodes.  Presenting
            # that as an unusable rank-zero skill made the first builder a
            # viewer rather than a planner.
            "max_rank": max(1, int(row.get("max_level_value") or 1)),
            "icon_url": static(row["icon_path"]) if row.get("icon_path") else "",
            "detail_url": public["detail_url"] if public else "",
        })
    positioned = sum(1 for row in nodes if row["x"] or row["y"])
    links = [{
        "source": row.get("source_skill_id") or "",
        "target": row.get("target_skill_id") or "",
        "bidirectional": str(row.get("bidirectional") or "").casefold() == "true",
    } for row in data.get("skill_links", ())]
    skill_tree_ready = bool(
        nodes and links and positioned >= max(1, int(len(nodes) * .9))
    )

    return {
        "revision": data["revision"],
        "max_skill_points": MAX_SKILL_POINTS,
        "slots": [
            {"key": key, "label": label, "game_slots": list(game_slots)}
            for key, label, game_slots in SLOT_GROUPS
        ],
        "gear": gear,
        "skills": skills,
        "skill_nodes": nodes,
        "skill_links": links,
        "skill_tree_ready": skill_tree_ready,
    }
