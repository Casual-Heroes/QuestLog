"""Version-pinned Remnant II build 16320528 catalog adapter.

The handoff is deliberately kept separate from every other Soulslike data
source.  It exposes installed-build facts and never fills missing Remnant II
values with community, Elden Ring, or legacy QuestLog data.
"""

import json
import re
import zlib
from functools import lru_cache
from pathlib import Path
from app.public_errors import PublicInputError


BUILD_ID = "16320528"
# Remnant II limits freely allocated Trait Points to 85. Starting Trait ranks
# and ranks granted by the two equipped Archetypes are automatic and do not
# consume this pool.
TRAIT_POINT_CAP = 85
DATA_DIR = Path(__file__).resolve().parent / "data" / f"remnant_2_build_{BUILD_ID}"
ICON_URL_ROOT = f"/static/questlog_web/remnant_2/build_{BUILD_ID}/icons/"
BOSS_URL_ROOT = f"/static/questlog_web/remnant_2/build_{BUILD_ID}/bosses/"

CATEGORIES = {
    "weapons": ("Weapons", "weapons.json"),
    "armor": ("Armor", "armor.json"),
    "rings": ("Rings", "rings.json"),
    "amulets": ("Amulets", "amulets.json"),
    "archetypes": ("Archetypes", "archetypes.json"),
    "skills": ("Skills", "skills.json"),
    "perks": ("Perks", "perks.json"),
    "traits": ("Traits", "traits.json"),
    "mods_mutators": ("Mods & Mutators", "mods_mutators.json"),
    "relics": ("Relics", "relics.json"),
    "relic_fragments": ("Relic Fragments", "relic_fragments.json"),
    "engrams": ("Engrams", "engrams.json"),
    "consumables": ("Consumables", "full/item_catalog.json"),
    "materials": ("Materials", "full/item_catalog.json"),
    "quest_items": ("Quest Items", "full/item_catalog.json"),
    "bosses": ("Bosses", "bosses.json"),
    "difficulties": ("Difficulties", "systems/difficulty_scaling.json"),
    "aberrations": ("Aberrations", "full/characters.jsonl"),
    "affixes": ("Affixes", "systems/affix_pools.json"),
    "boss_rush": ("Boss Rush", "systems/boss_rush.json"),
    "prisms": ("Prisms", "systems/prism_planner.json"),
}

_FULL_CATALOG_CATEGORIES = {"consumables", "materials", "quest_items"}

_PLAYER_FIELD_LABELS = {
    "DefaultWeaponMode.RateOfFire": "Rate of fire",
    "DefaultWeaponMode.Range": "Range",
    "DefaultWeaponMode.PrimaryFalloff": "First falloff",
    "DefaultWeaponMode.SecondaryFalloff": "Final falloff",
    "ReloadTime": "Reload time",
    "ReloadLoopTime": "Reload loop",
    "ReloadSpeed": "Reload speed",
    "StaminaCost": "Stamina cost",
    "PowerBasis": "Mod power",
    "Damage": "Damage",
    "ImpactDamage": "Impact damage",
    "BlastDamage": "Blast damage",
    "FireDamage": "Fire damage",
    "BleedDamage": "Bleed damage",
    "ShockDamage": "Shock damage",
    "AcidDamage": "Acid damage",
    "Duration": "Duration",
    "BuffDuration": "Buff duration",
    "CooldownTime": "Cooldown",
    "MaxCharges": "Charges",
    "DamageMod": "Damage modifier",
    "WeaponDamage": "Weapon damage",
    "AllDamageMod": "All damage modifier",
    "RangedDamageMod": "Ranged damage modifier",
    "MeleeDamageMod": "Melee damage modifier",
    "ModDamageMod": "Mod damage modifier",
    "SkillDamageBuff": "Skill damage modifier",
    "CritChance": "Critical chance",
    "CriticalChance": "Critical chance",
    "CritChanceMod": "Critical chance modifier",
    "CritDamageMod": "Critical damage modifier",
    "WeakSpotMod": "Weakspot modifier",
    "HealthThreshold": "Health threshold",
    "ShieldAmount": "Shield amount",
    "ShieldDuration": "Shield duration",
    "MaxValue": "Maximum value",
    "MinValue": "Minimum value",
    "CustomMaxValue": "Mythic value",
}


def _read_json(filename):
    with (DATA_DIR / filename).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_jsonl(filename):
    with (DATA_DIR / filename).open("r", encoding="utf-8") as handle:
        return tuple(json.loads(line) for line in handle if line.strip())


@lru_cache(maxsize=None)
def system_dataset(name):
    """Load one version-pinned, site-ready Remnant II system dataset."""
    allowed = {
        "readiness", "difficulty_scaling", "world_and_player_scaling",
        "archetype_progression", "player_traits", "aberration_profiles",
        "boss_rush", "affix_pools", "prism_planner",
    }
    if name not in allowed:
        raise KeyError(name)
    filename = "systems_readiness" if name == "readiness" else name
    result = _read_json(f"systems/{filename}.json")
    if str(result.get("game_id")) != "remnant-2" or str(result.get("steam_build_id")) != BUILD_ID:
        raise ValueError(f"Remnant II system dataset {name} is not pinned to build {BUILD_ID}")
    return result


@lru_cache(maxsize=1)
def _full_item_catalog():
    return tuple(_read_json("full/item_catalog.json"))


@lru_cache(maxsize=1)
def _asset_records():
    return tuple(_read_jsonl("assets.jsonl"))


@lru_cache(maxsize=1)
def _asset_by_package():
    return {
        str(row.get("package") or ""): row
        for row in _asset_records() if row.get("package")
    }


@lru_cache(maxsize=1)
def _data_table_index():
    return {
        str(row.get("package") or ""): row
        for row in _read_json("full/data_tables.json") if row.get("package")
    }


@lru_cache(maxsize=1)
def _stat_tables():
    return _read_json("stat_tables.json")


def _row_handle_stats(record, fallback_table=""):
    for handle in record.get("row_handles") or ():
        row_name = str(handle.get("row_name") or "")
        table_path = str(handle.get("data_table") or "")
        table_name = table_path.rsplit("/", 1)[-1] or fallback_table
        row = ((_stat_tables().get(table_name) or {}).get("rows") or {}).get(row_name)
        if isinstance(row, dict):
            return row
    return {}


def _trait_rank_stats(props):
    regen_map = props.get("LevelToRegenMap") or ()
    regen_rows = [
        row for row in regen_map
        if isinstance(row, dict) and isinstance(row.get("Value"), (int, float))
    ]
    if regen_rows:
        maximum = max(regen_rows, key=lambda row: int(row.get("Key") or 0))
        return [{
            "key": "HealthRegen", "label": f"Rank {maximum['Key']} · Health regeneration",
            "value": maximum["Value"], "suffix": " / sec",
        }]
    table_path = _object_path(props.get("StatTable")).rsplit(".", 1)[0]
    table = _data_table_index().get(table_path) or {}
    levels = [
        row for row in (table.get("rows") or {}).values()
        if isinstance(row, dict) and isinstance(row.get("Level"), (int, float))
    ]
    if not levels:
        return []
    maximum = max(levels, key=lambda row: row["Level"])
    stat = str(maximum.get("StatName") or "Trait bonus")
    value = maximum.get("StatBonus")
    if not isinstance(value, (int, float)):
        return []
    suffix = "×" if "Scalar" in stat else "%" if any(
        token in stat for token in ("Mod", "Absorb", "Reduction", "Shield")
    ) else ""
    return [{
        "key": stat,
        "label": f"Rank {int(maximum['Level'])} · {_effect_label(stat)}",
        "value": value,
        "suffix": suffix,
    }]


def _localized_property_text(value):
    if isinstance(value, dict):
        # FText values arrive in more than one casing depending on which
        # Unreal export produced the record.  Never stringify the wrapper: a
        # null CultureInvariantString was leaking into the Prism catalog as a
        # Python dictionary literal.
        text = (
            value.get("LocalizedString") or value.get("localized_string")
            or value.get("SourceString") or value.get("source_string")
            or value.get("CultureInvariantString")
            or value.get("culture_invariant_string")
        )
        return _clean_text(text) if isinstance(text, str) else ""
    return ""


def _display_number(value, *, places=3):
    """Human display text without changing the numeric calculation input."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return value
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.{places}f}".rstrip("0").rstrip(".")


def _with_display_values(stats):
    return [
        {**row, "display_value": _display_number(row.get("value"))}
        for row in stats
    ]


def _linked_effect_fields(record):
    """Join calculation inputs explicitly referenced by one gameplay record."""
    fields = dict(record.get("calculation_fields") or {})
    assets = _asset_by_package()
    for reference in record.get("references") or ():
        linked = assets.get(str(reference))
        if not linked:
            continue
        for key, value in (linked.get("calculation_fields") or {}).items():
            fields.setdefault(key, value)
    # Many trinkets and relics keep their persistent effect in a sibling
    # Action_* asset without an explicit reference on the inventory item.
    prefix = str(record.get("package") or "").rsplit("/", 1)[0] + "/"
    for package, linked in assets.items():
        if package.startswith(prefix) and str(linked.get("internal_name") or "").startswith("Action_"):
            for key, value in (linked.get("calculation_fields") or {}).items():
                fields.setdefault(key, value)
    if not fields:
        ignored = {"Level", "MaxLevel", "Cost", "UpgradeLevel"}
        for key, value in (record.get("properties") or {}).items():
            if key in ignored or isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            fields[key] = value
    return fields


def _effect_label(key):
    known = {
        "DamageMod": "Damage bonus", "DamageModPerLevel": "Damage bonus",
        "RangedDamageMod": "Ranged damage", "MeleeDamageMod": "Melee damage",
        "SkillDamageBuff": "Skill damage", "ElementalDamageBuff": "Elemental damage",
        "CritChance": "Critical chance", "CritChanceMod": "Critical chance",
        "CritChanceBonus": "Critical chance", "WeakSpotMod": "Weakspot damage",
        "WeakspotDamageMod": "Weakspot damage", "ReloadSpeedMod": "Reload speed",
        "FireSpeedMod": "Fire rate", "MoveSpeedMod": "Movement speed",
        "MovementSpeedMod": "Movement speed", "DamageReduction": "Damage reduction",
        "DamageReductionMod": "Damage reduction", "LifeStealMod": "Lifesteal",
        "LifestealMod": "Lifesteal", "PowerBasis": "Mod power required",
        "MaxCharges": "Charges", "Charges": "Charges", "Duration": "Duration",
        "EffectDuration": "Duration", "BuffDuration": "Buff duration",
        "ModDuration": "Mod duration", "CooldownTime": "Cooldown",
        "CoolDown": "Cooldown", "Cooldown": "Cooldown", "Damage": "Damage",
        "ProjectileDamage": "Projectile damage", "BlastDamage": "Blast damage",
        "ImpactDamage": "Impact damage", "FireDamage": "Fire damage",
        "BleedDamage": "Bleed damage", "ShockDamage": "Shock damage",
        "AcidDamage": "Acid damage", "BleedDuration": "Bleed duration",
        "FireDuration": "Burn duration", "ShockDuration": "Shock duration",
        "AcidDuration": "Corroded duration", "ShieldDuration": "Shield duration",
        "HealthRegen": "Health regeneration", "HealthMax": "Maximum health",
        "MaxHealth": "Maximum health", "RelicUseSpeedMod": "Relic use speed",
        "RelicHealingMod": "Relic healing", "StaggerReduction": "Stagger reduction",
    }
    if key in known:
        return known[key]
    label = key.replace("_", " ").replace(".", " ")
    label = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", label)
    label = re.sub(r"\[[0-9]+\]", "", label)
    return re.sub(r"\s+", " ", label).strip().capitalize()


def _effect_rows(fields, limit=6):
    ignored = {
        "AllowCooldownWhileActive", "HasActiveCooldown", "FireRateClock",
        "bShouldUseChargesDuringWeaponMode", "bUseAllChargesOnConsume",
        "NumChargesConsumedOnUse", "NumChargesConsumedOnAllConsume",
        "InfuserMaxDurationScalar",
    }
    rows = []
    for key, value in fields.items():
        if key in ignored or isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        suffix = ""
        lowered = key.casefold()
        if "duration" in lowered or "cooldown" in lowered:
            suffix = " sec"
        elif any(token in lowered for token in (
            "chance", "damagemod", "speedmod", "reduction", "lifesteal",
            "weakspot", "healingmod", "critchance", "critdamage",
        )):
            suffix = "%"
        rows.append({"key": key, "label": _effect_label(key), "value": value, "suffix": suffix})
        if len(rows) >= limit:
            break
    return rows


def _effect_summary(record, fields):
    direct = _clean_text(record.get("description"))
    if direct and direct.casefold() not in {"boss rush upgrade", "boss or aberration modifier"}:
        return direct
    rows = _effect_rows(fields, 4)
    if not rows:
        return "Gameplay effect present; this build does not expose a readable numeric description."
    return "; ".join(
        f"{row['label']}: {row['value']:g}{row['suffix']}"
        for row in rows
    ) + "."


def _numeric_effect_summary(fields):
    rows = _effect_rows(fields, 6)
    return "; ".join(
        f"{row['label']}: {row['value']:g}{row['suffix']}"
        for row in rows
    ) + ("." if rows else "")


@lru_cache(maxsize=1)
def _weapon_calculations():
    return {
        str(row.get("asset_id") or ""): row
        for row in _read_json("weapon_calculations.json")
        if row.get("asset_id")
    }


@lru_cache(maxsize=1)
def _acquisition_index():
    result = {}
    for row in _read_jsonl("full/acquisitions.jsonl"):
        package = str(row.get("item_package") or "")
        if package:
            result.setdefault(package, []).append(row)
    return result


def _context_name(package):
    token = str(package or "").rsplit("/", 1)[-1]
    if not token or "forcecook" in token.casefold():
        return ""
    previous = None
    while previous != token:
        previous = token
        token = re.sub(
            r"^(?:Quest|SpawnTable|POI|Event|Vendor|Boss|Side[A-Z]?|MiniBoss|Overworld)_?",
            "",
            token,
        )
    return _friendly_internal(token)


def _quest_name_from_package(package):
    parts = str(package or "").split("/Quests/", 1)
    if len(parts) != 2:
        return ""
    token = parts[1].split("/", 1)[0]
    token = re.sub(r"^Quest_", "", token)
    token = re.sub(r"^(Injectable|Boss|MiniBoss|Side[A-Z]?|Overworld)_", "", token)
    return _friendly_internal(token)


def _related_contexts(acquisitions):
    values = []
    for acquisition in acquisitions:
        for package in (*tuple(acquisition.get("context_packages") or ()), acquisition.get("source_package")):
            name = _context_name(package)
            if name and name not in values:
                values.append(name)
    return tuple(values[:6])


@lru_cache(maxsize=1)
def _builder_graph_index():
    return {
        str(row.get("item_id") or ""): row
        for row in _read_jsonl("full/builder_calculation_graph.jsonl")
        if row.get("item_id")
    }


@lru_cache(maxsize=1)
def release_status():
    readiness = _read_json("full_release_readiness.json")
    contract = _read_json("calculation_contract.json")
    required = (
        "selected_gameplay_package_coverage", "normalization",
        "icon_package_coverage", "static_effect_inputs", "acquisition_graph",
        "core_weapon_display_formulas",
    )
    gates = readiness.get("gates") or {}
    ready = all(gates.get(key) == "pass" for key in required)
    catalog_status = readiness.get("catalog") or {}
    icon_status = readiness.get("icons") or {}
    gameplay_status = readiness.get("gameplay") or {}
    systems = system_dataset("readiness")
    return {
        "ready": ready,
        "build_id": str(readiness.get("build_id") or BUILD_ID),
        "generated_at": readiness.get("generated_at"),
        "record_count": int(catalog_status.get("records") or 0),
        "category_counts": catalog_status.get("categories") or {},
        "icon_count": int(icon_status.get("exported") or 0),
        "gameplay_record_count": int(gameplay_status.get("record_count") or 0),
        "relationship_count": int(gameplay_status.get("relationship_count") or 0),
        "normalization_failures": int(gameplay_status.get("normalization_failures") or 0),
        "formula_status": contract.get("formula_status") or {},
        "runtime_formula_ready": gates.get("upgrade_and_combat_formula_validation") == "pass",
        "boss_matchup_ready": False,
        "boss_base_defenses_ready": contract.get("formula_status", {}).get("boss_base_defenses") == "ready_for_resolved_character rows",
        "boss_matchup_reason": "Boss base defenses are available; post-mitigation ordering still requires runtime validation.",
        "weapon_damage_ready": False,
        "weapon_display_ready": gates.get("core_weapon_display_formulas") == "pass",
        "weapon_damage_reason": "Core display values are validated; exact upgrade rounding and sustained DPS remain runtime-gated.",
        "static_effects_ready": gates.get("static_effect_inputs") == "pass",
        "acquisitions_ready": gates.get("acquisition_graph") == "pass",
        "system_counts": systems.get("counts") or {},
        "systems_ready": tuple(systems.get("ready") or ()),
        "systems_gated": tuple(systems.get("gated") or ()),
    }


def _numeric_id(source_id):
    """Stable positive id for the legacy R2 browser UI.

    The canonical string id is always returned alongside it.  This value is a
    presentation compatibility key, not an alternate source identity.
    """
    return zlib.crc32(source_id.encode("utf-8")) & 0x7FFFFFFF


def _object_path(value):
    if isinstance(value, dict):
        return str(value.get("ObjectPath") or value.get("AssetPathName") or value.get("object_path") or "")
    return ""


@lru_cache(maxsize=1)
def _icon_index():
    return {
        str(row.get("object_path") or ""): Path(str(row.get("file") or "")).name
        for row in _read_json("icon_manifest.json")
        if row.get("object_path") and row.get("file")
    }


def static_icon_url(value):
    path = _object_path(value) or str(value or "")
    filename = _icon_index().get(path)
    return ICON_URL_ROOT + filename if filename else ""


def _friendly_internal(value):
    value = re.sub(r"^(Action|Archetype|Armor|Engram|Gem|Mod|Mutator|Perk|Relic|RelicFragment|Ring|Skill|Trait|Weapon)_", "", value or "")
    value = value.replace("_", " ")
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value).strip()


def _clean_text(value):
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()


def _is_player_facing(record, category):
    name = str(record.get("name") or "").strip()
    internal = str(record.get("internal_name") or "").strip()
    if not name:
        return False
    if record.get("availability") and record.get("availability") != "shipped":
        return False
    lowered = internal.casefold()
    if name == internal or lowered.endswith("_base") or any(
        token in lowered for token in ("animsbp", "computedstats", "visualsets", "placeholder")
    ):
        return False
    if category == "skills" and any(token in lowered for token in (
        "_action", "_buff", "_trait_", "counter", "cloak_action", "aura_action",
        "_selfbuff", "_allybuff", "_notarget",
    )):
        return False
    if category == "traits":
        # SkillTrait_* records are internal skill-support assets, not points the
        # player can buy in the trait screen.  The real trait records identify
        # themselves through AchievementTags in this release.
        props = record.get("properties") or {}
        tags = {str(tag) for tag in (props.get("AchievementTags") or ())}
        if not internal.startswith("Trait_") or internal.endswith("_Stats") or "Trait" not in tags:
            return False
    if category == "weapons" and "/items/archetypes/" in str(record.get("package") or "").casefold():
        return False
    if category == "mods_mutators":
        if internal in {"Gem_Melee", "Gem_Ranged"}:
            # These two generic socket base classes are not selectable mutators.
            return False
        props = record.get("properties") or {}
        icon_path = str(record.get("icon_object_path") or "").casefold()
        is_applied_effect = (
            lowered.endswith(("_buff", "_debuff"))
            and not props.get("EquipmentModAssets")
        ) or "/ui_icons_status/" in icon_path
        if is_applied_effect:
            # Status/buff assets can live beneath a mod package and carry a
            # localized label and icon. They describe an effect applied by the
            # real mod; they are not independently equippable mods.
            return False
    if category == "perks":
        props = record.get("properties") or {}
        if any(token in lowered for token in ("unlockarchetypetrait", "cooldown", "invulnerability", "_action")):
            return False
        if not props.get("Type") and not props.get("MaxLevel"):
            return False
    if record.get("icon"):
        return True
    # A few genuine records have no direct icon but still have localized copy.
    if (record.get("description") or record.get("flavor_text")) and name != internal:
        return True
    if category in {"archetypes", "traits", "skills", "perks"} and name != internal:
        return True
    return False


def _boss_record_view(record):
    source_id = str(record.get("id") or "")
    defenses = record.get("base_defenses") or {}
    stats = []
    for key, label, suffix in (
        ("HealthMax", "Base health", ""),
        ("HealthRegen", "Health regeneration", ""),
        ("AllResistance", "All resistance", "%"),
        ("PhysicalResistance", "Physical resistance", "%"),
        ("FireResistance", "Fire resistance", "%"),
        ("ShockResistance", "Shock resistance", "%"),
        ("AcidResistance", "Acid resistance", "%"),
        ("BleedResistance", "Bleed resistance", "%"),
    ):
        value = defenses.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            stats.append({"key": key, "label": label, "value": value, "suffix": suffix})
    boss_entities = record.get("boss_entities") or []
    primary_entity = next(
        (row for row in boss_entities if row.get("is_boss_body")),
        boss_entities[0] if boss_entities else {},
    )
    entity_package = str(primary_entity.get("package") or "")
    world_token = entity_package.casefold()
    if "/world_fae/" in world_token or "/world_dlc1/" in world_token:
        world = "Losomn"
    elif "/world_jungle/" in world_token or "/world_dlc2/" in world_token:
        world = "Yaesha"
    elif "/world_nerud/" in world_token or "/world_dlc3/" in world_token:
        world = "N'Erud"
    elif "/world_root/" in world_token:
        world = "Root Earth"
    elif "/world_labyrinth/" in world_token:
        world = "Labyrinth"
    else:
        world = "Unknown"
    boss_type = str(record.get("tier") or "boss").replace("_", " ")
    item_names = {
        str(row.get("package") or ""): str(row.get("name") or "")
        for row in _full_item_catalog()
    }
    rewards = [
        item_names.get(str(path), "") or _friendly_internal(str(path).rsplit("/", 1)[-1])
        for path in record.get("rewards") or ()
    ]
    return {
        "id": _numeric_id(source_id),
        "source_id": source_id,
        "name": str(record.get("name") or "").strip(),
        "description": f"{boss_type.title()} encounter in {world}.",
        "flavor_text": "",
        "dlc": str(record.get("dlc") or "base"),
        "dlc_label": _dlc_label(record.get("dlc")),
        "image_path": BOSS_URL_ROOT + Path(str(record.get("image") or "")).name if record.get("image") else "",
        "stats": stats,
        "stats_row": "",
        "category": "bosses",
        "internal_name": "",
        "package": str(record.get("display_name_source_package") or ""),
        "type": boss_type,
        "base_defenses": defenses,
        "rewards": rewards,
        "boss_entities": boss_entities,
        "scaling_profile": (
            record.get("scaling_profile")
            or primary_entity.get("computed_stats_profile")
            or "base"
        ),
        "scaling_profile_resolution": primary_entity.get(
            "computed_stats_profile_resolution", ""
        ),
        "scaling_fixture": record.get("scaling_fixture"),
        "validated_example": record.get("validated_example"),
        "world": world,
        "zone": "",
        "detail_url": f"/soulslike/database/remnant-2/bosses/{_numeric_id(source_id)}/",
        "affixes_by_difficulty": {
            difficulty: affix_options(boss_type, difficulty)
            for difficulty in ("survivor", "veteran", "nightmare", "apocalypse")
        },
    }


def _weapon_type(record):
    package = str(record.get("package") or "").casefold()
    tags = {str(tag).casefold() for tag in (record.get("properties") or {}).get("Tags", [])}
    if "/melee/" in package or "meleeweapon" in tags:
        return "melee"
    if "/handguns/" in package or "handgun" in tags:
        return "hand gun"
    if "/longguns/" in package or "rangedweapon" in tags:
        return "long gun"
    # These installed-build assets sit outside the ordinary weapon-family
    # folders, so their canonical records need an explicit type assignment.
    return {
        "weapon_anguish": "hand gun",
        "weapon_blackgreatsword": "melee",
        "weapon_corruptedsavior": "long gun",
    }.get(str(record.get("internal_name") or "").casefold(), "weapon")


def _armor_slot(record):
    package = str(record.get("package") or "").casefold()
    internal = str(record.get("internal_name") or "").casefold()
    for result, needles in {
        "helm": ("armor_head", "armor_helmet", "/head/", "/helmet/"),
        "torso": ("armor_body", "armor_torso", "/body/", "/torso/"),
        "legs": ("armor_legs", "/legs/"),
        "gloves": ("armor_gloves", "/gloves/"),
    }.items():
        if any(needle in internal or needle in package for needle in needles):
            return result
    return "armor"


def _mod_kind(record):
    package = str(record.get("package") or "").casefold()
    internal = str(record.get("internal_name") or "").casefold()
    if ("mutator" in package or internal.startswith("mutator_")
            or internal.startswith("gem_") or internal.startswith("metagem_")):
        return "mutator"
    return "mod"


def _mutator_type(record):
    haystack = (str(record.get("package") or "") + " " + str(record.get("properties") or {})).casefold()
    return "melee" if "melee" in haystack else "ranged"


def _dlc_label(value):
    return {"base": "Base game", "dlc1": "The Awakened King", "dlc2": "The Forgotten Kingdom", "dlc3": "The Dark Horizon"}.get(str(value), str(value or "Base game").upper())


def _world_from_package(package):
    token = str(package or "").casefold()
    if "/world_fae/" in token or "/world_dlc1/" in token:
        return "Losomn"
    if "/world_jungle/" in token or "/world_dlc2/" in token:
        return "Yaesha"
    if "/world_nerud/" in token or "/world_dlc3/" in token:
        return "N'Erud"
    if "/world_root/" in token:
        return "Root Earth"
    if "/world_labyrinth/" in token:
        return "Labyrinth"
    return "Other"


def _character_stat_table(package):
    token = str(package or "").casefold()
    for path, table in (
        ("/world_dlc1/", "Stats_Character_DLC1"),
        ("/world_dlc2/", "Stats_Character_DLC2"),
        ("/world_dlc3/", "Stats_Character_DLC3"),
        ("/world_fae/", "Stats_Character_Fae"),
        ("/world_jungle/", "Stats_Character_Jungle"),
        ("/world_nerud/", "Stats_Character_Nerud"),
        ("/world_root/", "Stats_Character_Root_World"),
        ("/world_labyrinth/", "Stats_Character_Lab"),
    ):
        if path in token:
            return table
    return "Stats_Character"


def _aberration_name(record):
    handles = [
        str(row.get("row_name") or "")
        for row in record.get("row_handles") or () if row.get("row_name")
    ]
    source = handles[0] if handles else str(record.get("internal_name") or "")
    source = re.sub(r"^(Char|Character)_", "", source)
    source = re.sub(r"_Aberration$", "", source, flags=re.I)
    source = re.sub(r"^(Pan_Root|Pan|Dran|Fae|Nerud|Riot|Lab)_", "", source)
    source = source.replace("DLC1_", "").replace("DLC2_", "").replace("DLC3_", "")
    name = _friendly_internal(source)
    return f"{name} Aberration" if name else "Aberration"


@lru_cache(maxsize=1)
def _aberration_catalog():
    rows = []
    for record in _read_jsonl("full/characters.jsonl"):
        references = " ".join(str(value) for value in record.get("references") or ())
        if "CombatClass_Aberration" not in references:
            continue
        package = str(record.get("package") or "")
        dlc = "dlc1" if "/World_DLC1/" in package else "dlc2" if "/World_DLC2/" in package else "dlc3" if "/World_DLC3/" in package else "base"
        world = _world_from_package(package)
        source_id = str(record.get("id") or "")
        name = _aberration_name(record)
        parent = str(record.get("parent_package") or "").rsplit("/", 1)[-1]
        enemy_base = _friendly_internal(parent) or name.removesuffix(" Aberration")
        enemy_base = re.sub(r"^(Char|Character)\s+", "", enemy_base)
        enemy_base = re.sub(r"\s+Base$", "", enemy_base)
        defenses = _row_handle_stats(record, _character_stat_table(package))
        stat_labels = (
            ("HealthMax", "Base health", ""), ("Damage", "Base damage", ""),
            ("PhysicalResistance", "Physical resistance", "%"),
            ("FireResistance", "Fire resistance", "%"),
            ("ShockResistance", "Shock resistance", "%"),
            ("AcidResistance", "Acid resistance", "%"),
            ("BleedResistance", "Bleed resistance", "%"),
            ("BlightResistance", "Blight resistance", "%"),
        )
        stats = [
            {"key": key, "label": label, "value": defenses[key], "suffix": suffix}
            for key, label, suffix in stat_labels
            if isinstance(defenses.get(key), (int, float)) and not isinstance(defenses.get(key), bool)
        ]
        rows.append({
            "id": _numeric_id(source_id), "source_id": source_id,
            "name": name, "description": f"Aberration variant of {enemy_base}.",
            "flavor_text": "", "dlc": dlc, "dlc_label": _dlc_label(dlc),
            # Individual Aberration character blueprints do not expose unique
            # portraits in this build. Use the shipped character icon instead
            # of an empty/broken image while keeping that limitation honest.
            "image_path": static_icon_url("/Game/UI/UI_Icons/T_Icon_Character"),
            "stats": _with_display_values(stats), "stats_row": "",
            "category": "aberrations", "internal_name": str(record.get("internal_name") or ""),
            "package": package, "availability": "shipped", "builder_eligible": False,
            "tags": tuple(record.get("tags") or ()), "type": "aberration enemy",
            "world": world, "enemy_base": enemy_base,
            "base_defenses": defenses,
            "drop_note": "Corrupted Lumenite Crystal; the Mutator or encounter reward varies by encounter.",
            "detail_url": f"/soulslike/database/remnant-2/aberrations/{_numeric_id(source_id)}/",
            "affix_pool": affix_options("aberration", "nightmare", include_complex=True),
        })
    rows.sort(key=lambda row: (row["world"], row["name"].casefold(), row["source_id"]))
    return tuple(rows)


def _stat_rows(record):
    fields = dict(record.get("calculation_fields") or {})
    for key in _PLAYER_FIELD_LABELS:
        value = (record.get("properties") or {}).get(key)
        if key not in fields and isinstance(value, (int, float)) and not isinstance(value, bool):
            fields[key] = value
    rows = []
    for key, label in _PLAYER_FIELD_LABELS.items():
        if key not in fields:
            continue
        value = fields[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        suffix = ""
        if "Duration" in key or key in {"CooldownTime", "ReloadTime", "ReloadLoopTime"}:
            suffix = " sec"
        rows.append({"key": key, "label": label, "value": value, "suffix": suffix})
    return rows[:8]


def _weapon_display_rows(values):
    labels = (
        ("damage", "Base damage", ""),
        ("rounds_per_second", "Rounds per second", ""),
        ("magazine", "Magazine", ""),
        ("max_ammo", "Max ammo", ""),
        ("critical_hit_chance_percent", "Critical chance", "%"),
        ("weak_spot_damage_bonus_percent", "Weakspot bonus", "%"),
        ("ideal_range_m", "Ideal range", " m"),
        ("falloff_range_m", "Falloff range", " m"),
        ("stagger_modifier_percent_display", "Stagger modifier", "%"),
    )
    return [
        {"key": key, "label": label, "value": values[key], "suffix": suffix}
        for key, label, suffix in labels
        if isinstance(values.get(key), (int, float)) and not isinstance(values.get(key), bool)
    ][:8]


def _armor_display_rows(record):
    values = _row_handle_stats(record, "Stats_Armor")
    if not values:
        row_name = str(((record.get("properties") or {}).get("Stats") or {}).get("RowName") or "")
        values = ((_stat_tables().get("Stats_Armor") or {}).get("rows") or {}).get(row_name) or {}
    labels = (
        ("Armor", "Armor", ""), ("Encumbrance", "Weight", ""),
        ("BleedResistance", "Bleed resistance", ""),
        ("FireResistance", "Fire resistance", ""),
        ("ShockResistance", "Shock resistance", ""),
        ("AcidResistance", "Acid resistance", ""),
        ("BlightResistance", "Blight resistance", ""),
    )
    return [
        {"key": key, "label": label, "value": values[key], "suffix": suffix}
        for key, label, suffix in labels
        if isinstance(values.get(key), (int, float)) and not isinstance(values.get(key), bool)
    ]


def _archetype_ui_record(record):
    package = str(record.get("package") or "")
    direct = _asset_by_package().get(package + "_UI")
    if direct:
        return direct
    return next((
        row for row in _asset_records()
        if str(row.get("package") or "").rsplit("/", 1)[0] == package.rsplit("/", 1)[0]
        and str(row.get("internal_name") or "").endswith("_UI")
        and row.get("name") == record.get("name")
    ), None)


def _system_view(category, key, name, description="", *, image="", stats=(), item_type="system"):
    source_id = f"r2:system:{category}:{key}"
    return {
        "id": _numeric_id(source_id), "source_id": source_id, "name": str(name),
        "description": _clean_text(description), "flavor_text": "", "dlc": "base",
        "dlc_label": "", "image_path": static_icon_url(image),
        "stats": _with_display_values(list(stats)), "stats_row": "", "category": category,
        "internal_name": str(key), "package": "", "availability": "shipped",
        "builder_eligible": True, "tags": (), "type": item_type,
        "acquisition_count": 0, "acquisition_types": (), "calculation_node_count": 0,
    }


_AFFIX_DESCRIPTIONS = {
    "root_enchanter": "Adds an enchantment attack the enemy can trigger during combat.",
    "cloner": "Creates a hostile copy of a player during the fight.",
    "cubes": "Summons damaging cube hazards during the fight.",
    "detonate": "Builds a detonation as the enemy loses health.",
    "displacer": "Teleports a player to a new position during the fight.",
    "empathy": "Restores enemy health when a player uses a Relic.",
    "empower": "Periodically empowers the enemy during combat.",
    "fae_burst": "Fires timed projectile barrages at players.",
    "hexer": "Fires homing projectiles after taking direct damage.",
    "minions": "Summons additional enemies during the fight.",
    "nerudturrets": "Creates slowing hazard pools.",
    "ratswarm": "Summons groups of rats during the fight.",
    "rolltrapper": "Creates a hazard when a player evades.",
    "rootgrab": "Creates Root traps that can restrain players.",
    "sandguards": "Summons an armored guard with reduced incoming damage.",
    "shields": "Periodically grants the enemy a shield.",
    "shocking": "Calls down timed lightning barrages.",
    "stampede": "Sends a stampede hazard through the arena.",
    "teleporter": "Displaces players within the effect range.",
    "toxic": "Creates toxic hazards during combat.",
    "vanguard": "Adds a defensive combat behavior to the enemy.",
    "vortex": "Pulls players toward a periodic vortex.",
    "waller": "Creates temporary walls that restrict movement.",
    "waves": "Sends damaging wave attacks across the arena.",
    "drain": "Restores enemy health from damage dealt.",
    "hearty": "Increases the enemy's maximum health.",
    "regenerate": "Regenerates enemy health during combat.",
    "skullcracker": "Increases the enemy's stagger damage.",
    "spiteful": "Increases enemy damage as its health gets lower.",
    "thickskin": "Reduces damage taken by the enemy.",
    "unstoppable": "Makes the enemy harder to stagger.",
    "vaccinated": "Increases the enemy's resistance to elemental status buildup.",
    "vicious": "Increases damage dealt by the enemy.",
}


_BOSS_RUSH_STAT_LABELS = {
    "MaxAmmoMod": "maximum ammo", "CritDamageMod": "critical damage",
    "DamageReductionMod": "damage reduction", "ExplosiveDamageMod": "explosive damage",
    "FireSpeedMod": "fire rate", "HealingMod": "healing effectiveness",
    "HealthMax": "maximum health", "HealthRegen": "health regeneration",
    "MeleeDamageMod": "melee damage", "TotalMeleeSpeedMod": "melee speed",
    "ModDamageMod": "mod damage", "WeaponPowerBuildUpMod": "mod power generation",
    "RangedDamageMod": "ranged damage", "ReloadSpeedMod": "reload speed",
    "SkillCooldownMod": "skill cooldown", "SkillDamageMod": "skill damage",
    "StaminaMax": "maximum stamina", "TempStatusDamageMod": "status damage",
    "WeakSpotDamageMod": "weakspot damage",
}


def _boss_rush_upgrade_description(row):
    if row.get("description"):
        return _clean_text(row["description"])
    inputs = row.get("inputs") or {}
    stat = _BOSS_RUSH_STAT_LABELS.get(str(inputs.get("stat") or ""))
    value = inputs.get("stat_mod")
    if stat and isinstance(value, (int, float)):
        direction = "Reduces" if value < 0 else "Increases"
        return f"{direction} {stat} by {abs(value):g} per level."
    if stat:
        return f"Increases {stat}."
    if isinstance(inputs.get("increase_percent"), (int, float)):
        return f"Increases movement speed by {inputs['increase_percent']:g}% per stack."
    if isinstance(inputs.get("damage_buff_base"), (int, float)):
        return f"Increases damage by {inputs['damage_buff_base']:g}% per level."
    if isinstance(inputs.get("stat_mod"), (int, float)):
        return f"Increases its combat stat by {inputs['stat_mod']:g} per level."
    return "Boss Rush upgrade effect."


def _system_catalog(category):
    rows = []
    if category == "difficulties":
        for row in system_dataset("difficulty_scaling").get("difficulties") or ():
            m = row.get("multipliers") or {}
            stats = [
                {"label": "World boss health", "value": m.get("world_boss_health_scalar"), "suffix": "×"},
                {"label": "World boss damage", "value": m.get("world_boss_damage_scalar"), "suffix": "×"},
                {"label": "Enemy health", "value": m.get("enemy_health_scalar"), "suffix": "×"},
                {"label": "Enemy damage", "value": m.get("enemy_damage_scalar"), "suffix": "×"},
            ]
            rows.append(_system_view(category, row["id"], row["name"], "How this difficulty changes enemy health and damage.", stats=stats, item_type="difficulty"))
    elif category == "aberrations":
        for row in system_dataset("aberration_profiles").get("variants") or ():
            c = row.get("resolved_coefficients") or {}
            stats = [
                {"label": "Health per player", "value": c.get("health_scalar_per_player"), "suffix": ""},
                {"label": "Damage per player", "value": c.get("damage_scalar_per_player"), "suffix": ""},
                {"label": "Health per level", "value": c.get("health_scalar_per_level"), "suffix": ""},
                {"label": "Damage per level", "value": c.get("damage_scalar_per_level"), "suffix": ""},
            ]
            name = "Super Aberration scaling" if row["id"] == "super_aberration" else "Aberration scaling"
            rows.append(_system_view(
                category, row["id"], name,
                "How this encounter class scales with world level and party size.",
                stats=stats, item_type="scaling rule",
            ))
    elif category == "affixes":
        for row in system_dataset("affix_pools").get("modifiers") or ():
            stats = [
                {"label": str(key).replace("_", " ").title(), "value": value, "suffix": ""}
                for key, value in (row.get("inputs") or {}).items()
                if isinstance(value, (int, float)) and not isinstance(value, bool)
            ][:8]
            rows.append(_system_view(
                category, row["id"], row["name"],
                _AFFIX_DESCRIPTIONS.get(row["id"], "Changes the enemy's combat behavior."),
                stats=stats,
                item_type="simple affix" if "/Stat/" in str(row.get("class") or "") else "complex affix",
            ))
    elif category == "boss_rush":
        data = system_dataset("boss_rush")
        for row in data.get("modes") or ():
            stats = [
                {"label": "Completion XP", "value": row.get("completion_xp"), "suffix": ""},
                {"label": "Boss kill XP", "value": row.get("boss_kill_xp"), "suffix": ""},
            ]
            rows.append(_system_view(category, row["id"], row["name"], row.get("description"), image=row.get("icon"), stats=stats, item_type="mode"))
        for row in data.get("upgrades") or ():
            inputs = row.get("inputs") or {}
            stats = [
                {"label": _effect_label(key), "value": value, "suffix": ""}
                for key, value in inputs.items()
                if isinstance(value, (int, float)) and not isinstance(value, bool)
                and key not in {"duration"}
            ][:4]
            rows.append(_system_view(
                category, "upgrade-" + row["id"], row["name"],
                _boss_rush_upgrade_description(row), image=row.get("icon"),
                stats=stats, item_type="upgrade",
            ))
    elif category == "prisms":
        data = system_dataset("prism_planner")
        recipes = {
            str(row.get("id")): row
            for row in data.get("fusion_recipes") or ()
        }
        requirements = {}
        for restriction in data.get("restrictions") or ():
            rid = str(restriction.get("id") or "")
            if not rid.startswith("PrismConditions_"):
                continue
            required = []
            for export in restriction.get("exports") or ():
                props = export.get("properties") or {}
                segment = props.get("segment_name_i_d")
                if segment:
                    required.append({
                        "name": _friendly_internal(str(segment)),
                        "level": int(props.get("required_level") or 0),
                    })
            if required:
                requirements[rid.removeprefix("PrismConditions_")] = required
        fallback = next((
            row.get("icon") for row in data.get("unique_prisms") or () if row.get("icon")
        ), None) or (data.get("progression") or {}).get("icon")
        for row in data.get("unique_prisms") or ():
            rows.append(_system_view(
                category, row["id"], row["name"],
                "Level this Prism to hold five stat bonuses, form eligible fusions, and unlock one Legendary bonus at level 51.",
                image=row.get("icon") or fallback, item_type="prism",
            ))
        for row in data.get("standard_and_fusion_segments") or ():
            recipe = recipes.get(str(row.get("display_name") or "")) or {}
            level_values = recipe.get("level_values") or {}
            stats = []
            for key, value in ({**level_values, **(row.get("action_inputs") or {})}).items():
                if (not isinstance(value, (int, float)) or isinstance(value, bool)
                        or str(key).endswith("_inc")):
                    continue
                increment = level_values.get(f"{key}_inc")
                stats.append({
                    "label": f"{_effect_label(key)} · level 1",
                    "value": value, "suffix": "%",
                })
                if isinstance(increment, (int, float)):
                    stats.append({
                        "label": f"{_effect_label(key)} · level 10",
                        "value": value + (increment * 9), "suffix": "%",
                    })
            stats = stats[:8]
            description = _localized_property_text(row.get("description"))
            if not description and isinstance(row.get("description"), str):
                description = _clean_text(row.get("description"))
            required = requirements.get(str(row.get("display_name") or ""), [])
            if row.get("combo_segment"):
                if required:
                    names = " + ".join(item["name"] for item in required)
                    level = max(item["level"] for item in required)
                    description = f"Fusion of {names}. Both bonuses must reach level {level}."
                elif not description:
                    description = "Combines two compatible Prism bonuses into one slot."
            rows.append(_system_view(
                category, "segment-" + row["id"], row["display_name"], description,
                image=fallback, stats=stats,
                item_type="fusion" if row.get("combo_segment") else "bonus",
            ))
        for row in data.get("legendary_segments") or ():
            stats = [
                {"label": _effect_label(key), "value": value, "suffix": ""}
                for key, value in (row.get("action_inputs") or {}).items()
                if isinstance(value, (int, float)) and not isinstance(value, bool)
                and key not in {"duration"}
            ][:6]
            rows.append(_system_view(
                category, "legendary-" + row["id"], row["display_name"], row.get("description"),
                image=fallback, stats=stats, item_type="legendary",
            ))
    rows.sort(key=lambda row: (row["name"].casefold(), row["source_id"]))
    return tuple(rows)


def _record_view(record, category):
    props = record.get("properties") or {}
    source_id = str(record.get("id") or "")
    name = str(record.get("name") or "").strip() or _friendly_internal(record.get("internal_name"))
    icon = str(record.get("icon") or "")
    result = {
        "id": _numeric_id(source_id),
        "source_id": source_id,
        "name": name,
        "description": _clean_text(record.get("description")),
        "flavor_text": _clean_text(record.get("flavor_text")),
        "dlc": str(record.get("dlc") or "base"),
        "dlc_label": _dlc_label(record.get("dlc")),
        "image_path": ICON_URL_ROOT + Path(icon).name if icon else "",
        "stats": _stat_rows(record),
        "stats_row": str((props.get("Stats") or {}).get("RowName") or ""),
        "category": category,
        "internal_name": str(record.get("internal_name") or ""),
        "package": str(record.get("package") or ""),
        "availability": str(record.get("availability") or "shipped"),
        "builder_eligible": bool(record.get("builder_eligible", category not in _FULL_CATALOG_CATEGORIES)),
        "tags": tuple(str(tag) for tag in (record.get("tags") or ())),
    }
    acquisitions = _acquisition_index().get(result["package"], ())
    result["acquisition_count"] = len(acquisitions)
    result["acquisition_types"] = tuple(sorted({
        str(row.get("source_type") or "unknown").replace("_", " ")
        for row in acquisitions
    }))
    result["related_contexts"] = _related_contexts(acquisitions)
    graph = _builder_graph_index().get(source_id)
    result["calculation_node_count"] = len((graph or {}).get("calculation_nodes") or ())
    effect_fields = _linked_effect_fields(record)
    if category in {"perks", "skills", "mods_mutators", "rings", "amulets", "relics", "traits"}:
        result["calculation_fields"] = {
            key: value for key, value in effect_fields.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
    if category in {"perks", "skills", "mods_mutators"}:
        result["stats"] = _effect_rows(effect_fields)
        result["description"] = _effect_summary(record, effect_fields)
    if category == "perks" and result["internal_name"] == "Perk_Teamwork":
        # The player-facing perk and its action are separate sibling assets in
        # this build. Keep the exact values tied to the Handler record here.
        result["description"] = (
            "While reviving, grants 15% revive speed per perk rank, reduces "
            "incoming damage by 50%, and increases movement speed by 15%."
        )
        result["stats"] = [
            {"key": "ReviveSpeedModInitial", "label": "Revive speed / rank", "value": 15, "suffix": "%"},
            {"key": "RevivingDamageMod", "label": "Damage while reviving", "value": -50, "suffix": "%"},
            {"key": "MoveSpeedMod", "label": "Movement speed", "value": 15, "suffix": "%"},
        ]
    if category == "perks" and result["internal_name"] == "Perk_Entranced":
        result["description"] = (
            "Each Invoker level grants 3% Skill Damage and 1.5% Elemental Damage "
            "(30% and 15% at level 10). At Invoker level 6, it also grants 5% "
            "Skill and Elemental Critical Chance."
        )
    if category == "perks" and result["internal_name"] == "Perk_Wrath":
        result["description"] = (
            "Each Ritualist level grants 2.5% damage against enemies affected by "
            "a Negative Status Effect (25% at level 10). At Ritualist level 6, "
            "it also grants 5% Critical Chance against those enemies."
        )
    if category == "skills":
        result["type"] = "skill"
    package_parts = [part for part in result["package"].split("/") if part]
    if "Archetypes" in package_parts:
        index = package_parts.index("Archetypes")
        if index + 1 < len(package_parts):
            result["archetype"] = _friendly_internal(package_parts[index + 1])
    if category == "archetypes":
        ui = _archetype_ui_record(record)
        if ui:
            ui_props = ui.get("properties") or {}
            result["brief_description"] = _localized_property_text(ui_props.get("BriefDescription"))
            detail = _clean_text(ui.get("description")).replace("useage", "usage")
            result["description"] = " ".join(
                text for text in (result["brief_description"], detail) if text
            )
            result["flavor_tags"] = tuple(
                _localized_property_text(value)
                for value in ui_props.get("FlavorTags") or ()
                if _localized_property_text(value)
            )
            result["starting_gear_paths"] = tuple(
                _object_path(value) for value in ui_props.get("StartingGear") or ()
                if _object_path(value)
            )
        if result["internal_name"] in {"Archetype_Warden", "Archetype_Invoker"}:
            # Their non-UI class records contain acknowledged TEMP copy.
            result["flavor_text"] = ""
        result["detail_url"] = f"/soulslike/database/remnant-2/archetypes/{result['id']}/"
    elif category == "weapons":
        result["type"] = _weapon_type(record)
        result["mod_path"] = _object_path(props.get("DefaultMod"))
        result["damage_type"] = _friendly_internal(_object_path(props.get("DamageType")).rsplit("/", 1)[-1])
        # DamageType class names can contain engine flags such as
        # ``FriendlyFireEnabled``.  That word is not evidence that the normal
        # weapon shot deals Fire damage, and a fixed mod's lane must never be
        # inherited by the weapon's primary attack.
        lane_text = re.sub(
            r"friendly[\s_-]*fire(?:[\s_-]*enabled)?", " ",
            result["damage_type"].casefold(),
        )
        if re.search(r"(?:^|[^a-z0-9])(acid|corroded|corrosive)(?:$|[^a-z0-9])", lane_text):
            result["damage_lane"] = "acid"
        elif re.search(r"(?:^|[^a-z0-9])(shock|overload)(?:$|[^a-z0-9])", lane_text):
            result["damage_lane"] = "shock"
        elif re.search(r"(?:^|[^a-z0-9])(fire|burn)(?:$|[^a-z0-9])", lane_text):
            result["damage_lane"] = "fire"
        else:
            result["damage_lane"] = "physical"
        result["rate_of_fire"] = (record.get("calculation_fields") or {}).get("DefaultWeaponMode.RateOfFire")
        result["range"] = (record.get("calculation_fields") or {}).get("DefaultWeaponMode.Range")
        calculation = _weapon_calculations().get(source_id) or {}
        result["display_stats"] = calculation.get("display_stats") or {}
        result["base_stats"] = calculation.get("base_stats") or {}
        result["special_effect_inputs"] = calculation.get("special_effect_inputs") or {}
        result["upgrade_model"] = calculation.get("upgrade_model") or None
        if calculation:
            result["calculation_status"] = "Core display formula validated"
            result["stats"] = _weapon_display_rows(result["display_stats"]) or result["stats"]
            levels = (result["upgrade_model"] or {}).get("levels") or ()
            result["max_upgrade_level"] = (result["upgrade_model"] or {}).get("max_level")
            result["max_upgrade_damage"] = levels[-1].get("damage") if levels else None
    elif category == "armor":
        result["slot"] = _armor_slot(record)
        result["stats"] = _armor_display_rows(record)
    elif category in {"rings", "amulets", "relics"}:
        result["lore_text"] = result["description"]
        result["stats"] = _effect_rows(effect_fields, 8)
        effect = _numeric_effect_summary(effect_fields)
        if effect:
            result["description"] = effect
    elif category == "mods_mutators":
        result["kind"] = _mod_kind(record)
        result["type"] = _mutator_type(record)
        if result["internal_name"] == "Mod_Polyactuator":
            result["name"] = "Polygun Firing Mode (77 79 68)"
            result["description"] = "Switches the Polygun to its alternate firing configuration."
    elif category == "relic_fragments":
        result["fragment_type"] = str(props.get("GemType") or "fragment").rsplit("::", 1)[-1]
        result["stat_key"] = str(props.get("Stat") or "")
        result["min_value"] = props.get("MinValue")
        result["max_value"] = props.get("MaxValue")
        result["effect_value"] = props.get("CustomMaxValue", props.get("MaxValue"))
    elif category == "traits":
        result["max_points"] = int(props.get("MaxLevel") or 10)
        tags = {str(tag) for tag in (props.get("AchievementTags") or ())}
        if "StarterTrait" in tags:
            result["trait_type"] = "core"
        elif "ArchetypeTrait" in tags:
            result["trait_type"] = "archetype"
        else:
            result["trait_type"] = "unlockable"
        result["type"] = result["trait_type"] + " trait"
        result["stats"] = _trait_rank_stats(props)
    elif category == "perks":
        sublabel = props.get("SubLabel") or {}
        label = str(sublabel.get("LocalizedString") or sublabel.get("SourceString") or "").casefold()
        for key in ("prime", "damage", "team", "utility", "relic"):
            if key in label:
                result["perk_type"] = key
                result["perk_label"] = label.title()
                break
        if "perk_type" not in result:
            level = int(props.get("Level") or 0)
            upgrade_level = int(props.get("UpgradeLevel") or 0)
            max_level = int(props.get("MaxLevel") or 0)
            if max_level >= 10 and not upgrade_level:
                result["perk_type"] = "prime"
            elif upgrade_level >= 6:
                result["perk_type"] = "damage"
            else:
                result["perk_type"] = {2: "team", 3: "utility", 4: "relic"}.get(level, "mechanic")
            result["perk_label"] = "Archetype mechanic" if result["perk_type"] == "mechanic" else f"{result['perk_type'].title()} Perk"
        result["type"] = result["perk_label"]
    elif category == "materials":
        row_name = next((
            str(row.get("row_name") or "") for row in record.get("row_handles") or ()
            if row.get("row_name")
        ), "")
        result["material_use"] = {
            "Material_WorldBoss": "Boss weapon crafting material",
            "Material_MiniBoss": "Special weapon or mod crafting material",
            "Material_Boss": "Boss weapon crafting material",
            "Material_Upgrade": "Equipment upgrade material",
            "Material_Currency": "Crafting currency",
        }.get(row_name, "Crafting or upgrade material")
        result["type"] = "material"
    elif category == "quest_items":
        quest = _quest_name_from_package(result["package"])
        result["related_quests"] = (quest,) if quest else result["related_contexts"]
        result["type"] = "quest item"
    result["stats"] = _with_display_values(result.get("stats") or [])
    return result


@lru_cache(maxsize=None)
def catalog(category):
    if category not in CATEGORIES:
        return ()
    if category == "bosses":
        visible = [_boss_record_view(row) for row in _read_json("bosses.json") if row.get("name")]
        visible.sort(key=lambda row: (row["name"].casefold(), row["source_id"]))
        return tuple(visible)
    if category == "aberrations":
        return _aberration_catalog()
    if category in {"difficulties", "affixes", "boss_rush", "prisms"}:
        return _system_catalog(category)
    if category in _FULL_CATALOG_CATEGORIES:
        records = [row for row in _full_item_catalog() if row.get("category") == category]
    else:
        records = _read_json(CATEGORIES[category][1])
    candidates = [_record_view(row, category) for row in records if _is_player_facing(row, category)]
    # UI and gameplay classes can both carry the same localized record. Keep
    # the richest player-facing representation while retaining its source id.
    by_name = {}
    for row in candidates:
        key = row["name"].casefold()
        score = (bool(row["image_path"]), bool(row["description"]), len(row["stats"]))
        if key not in by_name or score > by_name[key][0]:
            by_name[key] = (score, row)
    visible = [value[1] for value in by_name.values()]
    visible.sort(key=lambda row: (row["name"].casefold(), row["source_id"]))
    ids = [row["id"] for row in visible]
    if len(ids) != len(set(ids)):
        raise RuntimeError(f"Remnant II {category} compatibility id collision")
    return tuple(visible)


@lru_cache(maxsize=1)
def catalogs():
    return {key: catalog(key) for key in CATEGORIES}


def category_counts():
    return {key: len(catalog(key)) for key in CATEGORIES}


def find_by_numeric_id(category, value):
    try:
        needle = int(value)
    except (TypeError, ValueError):
        return None
    return next((row for row in catalog(category) if row["id"] == needle), None)


def find_by_source_id(category, value):
    """Resolve only a canonical id from this pinned Remnant II release."""
    needle = str(value or "")
    if not needle.startswith("r2:"):
        return None
    return next((row for row in catalog(category) if row["source_id"] == needle), None)


def affix_options(encounter_type, difficulty, *, include_complex=False):
    """Return only affixes present in the extracted pool for this context."""
    difficulty_tag = {
        "survivor": "Normal", "veteran": "Hard",
        "nightmare": "Nightmare", "apocalypse": "Apocalyptic",
    }.get(str(difficulty))
    encounter_tag = {
        "miniboss": "MiniBoss", "world boss": "WorldBoss",
        "aberration": "Aberration", "super_aberration": "Aberration",
    }.get(str(encounter_type))
    if not difficulty_tag or not encounter_tag:
        return {"roll_min": None, "roll_max": None, "chance": None, "modifiers": []}
    data = system_dataset("affix_pools")
    modifier_by_class = {str(row.get("class")): row for row in data.get("modifiers") or ()}
    modifiers = {}
    roll_min = roll_max = chance = None
    for table in data.get("tables") or ():
        table_name = str(table.get("table") or "")
        if "_Stat" not in table_name and not (include_complex and "_Complex" in table_name):
            continue
        for group in table.get("groups") or ():
            tags = set(group.get("tags") or ())
            if difficulty_tag not in tags or encounter_tag not in tags:
                continue
            roll_min = group.get("roll_min") if group.get("roll_min") is not None else roll_min
            roll_max = group.get("roll_max") if group.get("roll_max") is not None else roll_max
            chance = group.get("chance") if group.get("chance") is not None else chance
            for entry in group.get("entries") or ():
                path = _object_path(entry.get("modifier_class"))
                modifier = modifier_by_class.get(path)
                if modifier:
                    modifiers[str(modifier.get("id"))] = {
                        **modifier,
                        "description": _AFFIX_DESCRIPTIONS.get(
                            str(modifier.get("id")),
                            "Changes the enemy's combat behavior.",
                        ),
                    }
    # Player-facing enemy classes use distinct simple-affix counts.  The raw
    # spawn tables expose MiniBoss under their internal tier name; present the
    # actual Boss/World Boss/Aberration rules rather than implying that every
    # class receives the same count at a difficulty.
    simple_counts = {
        "aberration": {"survivor": 1, "veteran": 1, "nightmare": 2, "apocalypse": 2},
        "super_aberration": {"survivor": 1, "veteran": 1, "nightmare": 2, "apocalypse": 2},
        "miniboss": {"survivor": 0, "veteran": 1, "nightmare": 1, "apocalypse": 2},
        "world boss": {"survivor": 0, "veteran": 0, "nightmare": 1, "apocalypse": 2},
        "campaign boss": {"survivor": 0, "veteran": 0, "nightmare": 0, "apocalypse": 0},
    }
    count = (simple_counts.get(str(encounter_type)) or {}).get(str(difficulty))
    if count is not None:
        roll_min = roll_max = count
        if count == 0:
            modifiers = {}
    return {
        "roll_min": roll_min, "roll_max": roll_max, "chance": chance,
        "modifiers": sorted(modifiers.values(), key=lambda row: str(row.get("name") or "").casefold()),
    }


def validate_build_state(value):
    """Return a compact, release-pinned loadout or raise ``ValueError``.

    Saved builds use canonical source ids rather than the numeric compatibility
    ids used by the legacy picker.  This prevents an older Remnant catalog (or
    another game's data) from being silently joined into build 16320528.
    """
    if not isinstance(value, dict):
        raise PublicInputError("Build state must be an object")

    def one(category, source_id, *, kind=None):
        if source_id in (None, ""):
            return None
        row = find_by_source_id(category, source_id)
        if not row or (kind and row.get("kind") != kind):
            raise PublicInputError(f"Unknown {category} selection for build {BUILD_ID}")
        return row["source_id"]

    archetypes = value.get("archetypes") or {}
    skills = value.get("skills") or {}
    armor = value.get("armor") or {}
    weapons = value.get("weapons") or {}
    raw_traits = value.get("traits") or {}
    if not all(isinstance(item, dict) for item in (archetypes, skills, armor, weapons, raw_traits)):
        raise PublicInputError("Invalid build state")

    clean = {
        "schema": "questlog.r2.build.v2",
        "game_build_id": BUILD_ID,
        "archetypes": {slot: one("archetypes", archetypes.get(slot)) for slot in ("primary", "secondary")},
        "skills": {slot: one("skills", skills.get(slot)) for slot in ("primary", "secondary")},
        "armor": {slot: one("armor", armor.get(slot)) for slot in ("helm", "torso", "legs", "gloves")},
        "amulet": one("amulets", value.get("amulet")),
        "relic": one("relics", value.get("relic")),
    }

    raw_levels = value.get("archetype_levels") or {}
    if not isinstance(raw_levels, dict):
        raise PublicInputError("Invalid Archetype levels")
    clean["archetype_levels"] = {}
    for slot in ("primary", "secondary"):
        try:
            level = int(raw_levels.get(slot, 10))
        except (TypeError, ValueError):
            raise PublicInputError("Archetype levels must be integers") from None
        clean["archetype_levels"][slot] = max(0, min(10, level))

    raw_context = value.get("context") or {}
    if not isinstance(raw_context, dict):
        raise PublicInputError("Invalid encounter context")
    difficulty_ids = {row["id"] for row in system_dataset("difficulty_scaling").get("difficulties") or ()}
    party_values = {int(row["players"]) for row in system_dataset("world_and_player_scaling").get("party_rows") or ()}
    boss_rush = system_dataset("boss_rush")
    rush_modes = {row["id"] for row in boss_rush.get("modes") or ()}
    rush_stages = {int(row["stage"]) for row in boss_rush.get("stages") or ()}
    rush_upgrade_ids = {str(row["id"]) for row in boss_rush.get("upgrades") or ()}
    mode = str(raw_context.get("mode") or "campaign")
    difficulty = str(raw_context.get("difficulty") or "survivor")
    rush_mode = str(raw_context.get("boss_rush_mode") or "threepack")
    try:
        players = int(raw_context.get("players", 1))
        world_level = int(raw_context.get("world_level", 1))
        power_level = int(raw_context.get("power_level", 0))
        rush_stage = int(raw_context.get("boss_rush_stage", 1))
    except (TypeError, ValueError):
        raise PublicInputError("Encounter scaling inputs must be integers") from None
    if mode not in {"campaign", "boss_rush"} or difficulty not in difficulty_ids:
        raise PublicInputError("Unknown Remnant II encounter mode or difficulty")
    if players not in party_values or world_level < 1 or power_level < 0 or power_level > 20:
        raise PublicInputError("Invalid Remnant II power level, world level, or party size")
    if rush_mode not in rush_modes or rush_stage not in rush_stages:
        raise PublicInputError("Invalid Boss Rush mode or stage")
    boss_source_id = str(raw_context.get("boss_source_id") or "") or None
    if boss_source_id and not find_by_source_id("bosses", boss_source_id):
        raise PublicInputError(f"Unknown boss selection for build {BUILD_ID}")
    raw_upgrades = raw_context.get("boss_rush_upgrades") or {}
    if not isinstance(raw_upgrades, dict):
        raise PublicInputError("Invalid Boss Rush upgrades")
    clean_upgrades = {}
    for upgrade_id, level in raw_upgrades.items():
        if str(upgrade_id) not in rush_upgrade_ids:
            raise PublicInputError("Unknown Boss Rush upgrade")
        try:
            level = int(level)
        except (TypeError, ValueError):
            raise PublicInputError("Boss Rush upgrade levels must be integers") from None
        if level > 0:
            clean_upgrades[str(upgrade_id)] = level
    clean["context"] = {
        "mode": mode, "difficulty": difficulty, "world_level": world_level, "power_level": power_level,
        "players": players, "boss_source_id": boss_source_id,
        "boss_rush_mode": rush_mode, "boss_rush_stage": rush_stage,
        "boss_rush_upgrades": clean_upgrades,
    }

    raw_damage_effects = value.get("damage_effects") or {}
    if not isinstance(raw_damage_effects, dict):
        raise PublicInputError("Invalid damage scenario")
    clean["damage_effects"] = {
        str(effect_id)[:300]: bool(enabled)
        for effect_id, enabled in list(raw_damage_effects.items())[:200]
        if isinstance(enabled, bool) and enabled
    }

    raw_prism = value.get("prism") or {}
    if not isinstance(raw_prism, dict):
        raise PublicInputError("Invalid Prism state")
    prism_data = system_dataset("prism_planner")
    prism_ids = {str(row.get("id")) for row in prism_data.get("unique_prisms") or ()}
    segment_ids = {str(row.get("id")) for row in prism_data.get("standard_and_fusion_segments") or ()}
    legendary_ids = {str(row.get("id")) for row in prism_data.get("legendary_segments") or ()}
    prism_id = str(raw_prism.get("prism_id") or "") or None
    legendary = str(raw_prism.get("legendary") or "") or None
    if prism_id and prism_id not in prism_ids:
        raise PublicInputError("Unknown Prism selection")
    if legendary and legendary not in legendary_ids:
        raise PublicInputError("Unknown legendary Prism selection")
    try:
        prism_level = int(raw_prism.get("level", 0))
    except (TypeError, ValueError):
        raise PublicInputError("Prism level must be an integer") from None
    raw_segments = raw_prism.get("segments") or []
    if not isinstance(raw_segments, list):
        raise PublicInputError("Invalid Prism segments")
    segments = [str(item) for item in raw_segments[:5] if item]
    if any(item not in segment_ids for item in segments) or len(segments) != len(set(segments)):
        raise PublicInputError("Unknown or duplicate Prism segment")
    raw_segment_levels = raw_prism.get("segment_levels") or {}
    if not isinstance(raw_segment_levels, dict):
        raise PublicInputError("Invalid Prism segment levels")
    segment_levels = {}
    for segment_id in segments:
        try:
            segment_level = int(raw_segment_levels.get(segment_id, 1))
        except (TypeError, ValueError):
            raise PublicInputError("Prism segment levels must be integers") from None
        segment_levels[segment_id] = max(1, min(10, segment_level))
    if legendary and prism_level < 51:
        raise PublicInputError("A legendary Prism bonus requires Prism level 51")
    clean["prism"] = {
        "prism_id": prism_id,
        "level": max(0, min(51, prism_level)),
        "segments": segments,
        "segment_levels": segment_levels,
        "legendary": legendary,
    }

    def sequence(category, raw, limit):
        if not isinstance(raw, list):
            raise PublicInputError("Invalid build state")
        return [one(category, item) for item in raw[:limit]]

    clean["rings"] = sequence("rings", value.get("rings") or [], 4)
    clean["fragments"] = sequence("relic_fragments", value.get("fragments") or [], 3)
    for key in ("rings", "fragments"):
        equipped = [item for item in clean[key] if item]
        if len(equipped) != len(set(equipped)):
            raise PublicInputError(f"Duplicate {key} are not allowed")
    equipped_archetypes = [item for item in clean["archetypes"].values() if item]
    if len(equipped_archetypes) != len(set(equipped_archetypes)):
        raise PublicInputError("Primary and secondary Archetypes must be different")

    for slot, source_id in clean["armor"].items():
        row = find_by_source_id("armor", source_id) if source_id else None
        if row and row.get("slot") != slot:
            raise PublicInputError(f"{row['name']} cannot be equipped in the {slot} slot")

    all_builder_data = builder_payloads()
    for slot in ("primary", "secondary"):
        skill_id = clean["skills"][slot]
        archetype_id = clean["archetypes"][slot]
        if skill_id and not archetype_id:
            raise PublicInputError("A skill requires its Archetype")
        archetype = next((row for row in all_builder_data["archetypes"] if row["source_id"] == archetype_id), None)
        selected_skill = next((row for row in archetype.get("skills", ()) if row["source_id"] == skill_id), None) if archetype else None
        if skill_id and not selected_skill:
            raise PublicInputError("Selected skill does not belong to the equipped Archetype")
        if selected_skill and int(selected_skill.get("unlock_level") or 0) > clean["archetype_levels"][slot]:
            raise PublicInputError("Selected skill is not unlocked at the chosen Archetype level")

    clean["weapons"] = {}
    expected_weapon_type = {"main": "long gun", "secondary": "hand gun", "melee": "melee"}
    for slot in ("main", "secondary", "melee"):
        selected = weapons.get(slot) or {}
        if not isinstance(selected, dict):
            raise PublicInputError("Invalid weapon state")
        clean["weapons"][slot] = {
            "weapon": one("weapons", selected.get("weapon")),
            "mod": one("mods_mutators", selected.get("mod"), kind="mod"),
            "mutator": one("mods_mutators", selected.get("mutator"), kind="mutator"),
        }
        weapon = next((
            row for row in all_builder_data["weapons"]
            if row["source_id"] == clean["weapons"][slot]["weapon"]
        ), None)
        if weapon and weapon.get("type") != expected_weapon_type[slot]:
            raise PublicInputError(f"{weapon['name']} cannot be equipped in the {slot} weapon slot")
        selected_mod = next((
            row for row in all_builder_data["mods_mutators"]
            if row["source_id"] == clean["weapons"][slot]["mod"]
        ), None)
        fixed_mod_source_id = (weapon or {}).get("fixed_mod_source_id")
        if fixed_mod_source_id:
            # A fixed mod is part of its weapon. Ignore stale/client-supplied
            # mod state and restore the build-matched relationship.
            clean["weapons"][slot]["mod"] = fixed_mod_source_id
        elif selected_mod and selected_mod.get("is_fixed"):
            raise PublicInputError(f"{selected_mod['name']} is fixed to its built-in weapon")
        elif selected_mod and not weapon:
            raise PublicInputError("A weapon mod requires an equipped weapon")
        elif selected_mod and slot == "melee":
            raise PublicInputError("Melee weapons cannot equip a ranged weapon mod")
        try:
            upgrade_level = int(selected.get("level", 0))
        except (TypeError, ValueError):
            raise PublicInputError("Weapon upgrade levels must be integers") from None
        max_upgrade = int((weapon or {}).get("max_upgrade_level") or 0)
        clean["weapons"][slot]["level"] = max(0, min(upgrade_level, max_upgrade))
        mutator = find_by_source_id("mods_mutators", clean["weapons"][slot]["mutator"])
        expected_mutator_type = "melee" if slot == "melee" else "ranged"
        if mutator and mutator.get("type") != expected_mutator_type:
            raise PublicInputError(f"{mutator['name']} cannot be equipped in the {slot} weapon slot")

    clean_traits = {}
    for source_id, points in raw_traits.items():
        row = find_by_source_id("traits", source_id)
        if not row:
            raise PublicInputError(f"Unknown trait selection for build {BUILD_ID}")
        try:
            points = int(points)
        except (TypeError, ValueError):
            raise PublicInputError("Trait points must be integers") from None
        clean_traits[row["source_id"]] = max(0, min(points, int(row.get("max_points") or 10)))
    if sum(clean_traits.values()) > TRAIT_POINT_CAP:
        raise PublicInputError(
            f"Remnant II builds can allocate at most {TRAIT_POINT_CAP} Trait Points"
        )
    clean["traits"] = clean_traits
    return clean


def builder_payloads():
    data = catalogs()
    skills = list(data["skills"])
    perks = list(data["perks"])
    traits = list(data["traits"])
    raw_mods = _read_json(CATEGORIES["mods_mutators"][1])
    canonical_mods = {row["source_id"]: row for row in data["mods_mutators"]}
    source_by_package = {
        str(raw.get("package") or ""): canonical_mods.get(str(raw.get("id") or ""))
        for raw in raw_mods
    }
    fixed_weapon_links = {}
    for weapon in data["weapons"]:
        linked = source_by_package.get(str(weapon.get("mod_path") or "").rsplit(".", 1)[0])
        weapon["mod_id"] = linked["id"] if linked else None
        weapon["fixed_mod_source_id"] = linked["source_id"] if linked else None
        weapon["has_fixed_mod"] = bool(linked)
        if linked:
            fixed_weapon_links.setdefault(linked["source_id"], []).append({
                "source_id": weapon["source_id"],
                "name": weapon["name"],
            })
    for item in data["mods_mutators"]:
        if item.get("kind") != "mod":
            continue
        weapons = fixed_weapon_links.get(item["source_id"], [])
        item["is_fixed"] = bool(weapons)
        item["is_equippable"] = not weapons
        item["fixed_weapon_source_ids"] = [row["source_id"] for row in weapons]
        item["fixed_weapon_names"] = [row["name"] for row in weapons]
    progression_by_name = {
        str(row.get("name") or "").casefold(): row
        for row in system_dataset("archetype_progression").get("archetypes") or ()
        if row.get("builder_eligible")
    }
    trait_by_package = {row["package"]: row for row in traits}
    synthetic_prime_descriptions = {
        "Vile": (
            "Infected targets receive 5% more Status Effect damage and spread their "
            "statuses to nearby enemies on death."
        ),
        "Visionary": (
            "Changes Skill charge and cooldown behavior. It does not directly add "
            "weapon-hit damage."
        ),
    }
    for archetype in data["archetypes"]:
        token = archetype["name"].replace(" ", "").casefold()
        archetype["skills"] = [row for row in skills if f"/archetypes/{token}/" in row["package"].replace(" ", "").casefold()]
        archetype["perks"] = [row for row in perks if f"/archetypes/{token}/" in row["package"].replace(" ", "").casefold() and "mastery" not in row["name"].casefold()]
        progression = progression_by_name.get(archetype["name"].casefold()) or {}
        archetype["max_level"] = int(progression.get("max_level") or 10)
        archetype["progression"] = progression.get("progression") or []
        # Vile and Visionary ship as PrimePerk_* progression modifiers rather
        # than ordinary perk catalog assets. Preserve them as Prime Perks in
        # the builder instead of silently dropping both DLC archetypes' core
        # mechanic. Prime Time can then activate the same record in secondary.
        prime_progression = [
            row for row in archetype["progression"]
            if str(row.get("row_name") or "").startswith("PrimePerk_")
        ]
        known_prime_packages = {
            str(row.get("package") or "") for row in archetype["perks"]
            if row.get("perk_type") == "prime"
        }
        for prime_package in dict.fromkeys(
            str(row.get("modifier") or "") for row in prime_progression
            if row.get("modifier")
        ):
            if prime_package in known_prime_packages:
                continue
            internal_name = prime_package.rsplit("/", 1)[-1]
            prime_name = _friendly_internal(internal_name.removeprefix("PrimePerk_"))
            source_id = f"r2:progression:prime-perk:{prime_package}"
            archetype["perks"].append({
                "id": _numeric_id(source_id),
                "source_id": source_id,
                "name": prime_name,
                "description": synthetic_prime_descriptions.get(
                    prime_name,
                    "Active as this Archetype's Prime Perk.",
                ),
                "flavor_text": "",
                "dlc": archetype.get("dlc", "base"),
                "dlc_label": archetype.get("dlc_label", ""),
                "image_path": "",
                "stats": ([{
                    "key": "StatusEffectDamageTaken",
                    "label": "Status Effect damage received by infected targets",
                    "value": 5.0,
                    "suffix": "%",
                }] if prime_name == "Vile" else []),
                "calculation_fields": ({"StatusEffectDamageTaken": 5.0}
                                       if prime_name == "Vile" else {}),
                "category": "perks",
                "internal_name": internal_name,
                "package": prime_package,
                "availability": "shipped",
                "builder_eligible": True,
                "tags": (),
                "type": "Prime Perk",
                "perk_type": "prime",
                "perk_label": "Prime Perk",
                "unlock_level": 0,
                "progression_levels": sorted({
                    int(row.get("archetype_level") or 0)
                    for row in prime_progression
                    if str(row.get("modifier") or "") == prime_package
                }),
            })
        for kind, rows in (("skill", archetype["skills"]), ("perk", archetype["perks"])):
            for item in rows:
                item_package = str(item.get("package") or "").casefold()
                unlocks = []
                for unlock in archetype["progression"]:
                    is_prime_progression = str(unlock.get("row_name") or "").startswith("PrimePerk_")
                    if (unlock.get("unlock_type") not in ({"skill"} if kind == "skill" else {"perk", "prime_perk"})
                            and not (kind == "perk" and is_prime_progression)):
                        continue
                    modifier = str(unlock.get("modifier") or "").casefold()
                    folder = modifier.rsplit("/", 1)[0]
                    if modifier == item_package or (folder and item_package.startswith(folder + "/")):
                        unlocks.append(unlock)
                item["unlock_level"] = min((int(row.get("archetype_level") or 0) for row in unlocks), default=0)
                item["progression_levels"] = sorted({
                    int(row.get("archetype_level") or 0) for row in unlocks
                })
        trait_path = next((
            str(row.get("modifier") or "")
            for row in archetype["progression"]
            if row.get("unlock_type") == "archetype_trait"
        ), "")
        trait = trait_by_package.get(trait_path)
        archetype["trait_name"] = trait["name"] if trait else ""
        archetype["trait_source_id"] = trait["source_id"] if trait else None
        archetype["starting_trait_grants"] = [
            {
                "trait_source_id": trait_by_package[path]["source_id"],
                "level": int(row.get("granted_level") or 0),
            }
            for row in (progression.get("starting_trait_grants") or [])
            for path in (str(row.get("modifier") or ""),)
            if path in trait_by_package and int(row.get("granted_level") or 0) > 0
        ]
    return data
