"""Canonical, versioned LFG configuration owned by QuestLog.

The important distinction is deliberate:

* ``member_fields`` describe one player's setup (job, platform, experience).
* ``group_fields`` describe the LFG itself (activity, server, run notes).
* ``roster_slots`` describe capacity buckets, when a game actually uses them.

Community overrides are stored separately from global defaults, and every new
group receives a frozen snapshot. Editing a template therefore never changes an
existing roster or makes an old Discord control mean something different.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import bindparam, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from app.public_errors import PublicInputError


SCHEMA_VERSION = 1
FIELD_INPUTS = {"select", "multi_select", "text", "number", "ffxiv_job"}
FIELD_SCOPES = {"member", "group"}


class LFGSchemaError(PublicInputError):
    pass


@dataclass(frozen=True)
class ResolvedLFGSchema:
    game_key: str
    schema: dict
    checksum: str
    resolved_from: str
    source_schema_id: int | None = None


def _has_table(db, table_name):
    try:
        return inspect(db.get_bind()).has_table(table_name)
    except (AttributeError, SQLAlchemyError):
        return False


ALIASES = {
    "world of warcraft": "wow",
    "wow": "wow",
    "final fantasy xiv": "ffxiv",
    "final fantasy xiv online": "ffxiv",
    "final fantasy 14": "ffxiv",
    "ffxiv": "ffxiv",
    "the elder scrolls online": "eso",
    "elder scrolls online": "eso",
    "eso": "eso",
    "guild wars 2": "gw2",
    "palworld": "palworld",
    "v rising": "vrising",
    "vrising": "vrising",
    "enshrouded": "enshrouded",
    "valheim": "valheim",
    "rust": "rust",
    "no rest for the wicked": "nrftw",
    "elden ring reforged": "elden-ring-reforged",
    "elden ring nightreign": "elden-ring-nightreign",
    "nioh 3": "nioh-3",
    "borderlands 4": "borderlands-4",
    "remnant ii": "remnant-2",
    "remnant 2": "remnant-2",
}

FFXIV_GAME_NAMES = tuple(name for name, key in ALIASES.items() if key == "ffxiv")


def normalize_game_key(value: Any) -> str:
    name = re.sub(r"\s+", " ", str(value or "").strip()).casefold()
    if name in ALIASES:
        return ALIASES[name]
    for alias in sorted(ALIASES, key=len, reverse=True):
        if len(alias) >= 5 and alias in name:
            return ALIASES[alias]
    return re.sub(r"[^a-z0-9]+", "-", name).strip("-")[:120] or "unknown"


def _choice(value, *, role=None, label=None):
    item = {"value": value, "label": label or value}
    if role:
        item["role"] = role
    return item


def _field(key, label, input_type="select", *, scope="member", choices=None,
           required=False, depends_on=None, exclude_same_as=None,
           max_selections=None, placeholder=None, help_text=None):
    field = {
        "key": key,
        "legacy_key": label,
        "label": label,
        "scope": scope,
        "input": input_type,
        "required": bool(required),
    }
    if choices is not None:
        field["choices"] = choices
    if depends_on:
        field["depends_on"] = depends_on
    if exclude_same_as:
        field["exclude_same_as"] = exclude_same_as
    if max_selections:
        field["max_selections"] = int(max_selections)
    if placeholder:
        field["placeholder"] = placeholder
    if help_text:
        field["help_text"] = help_text
    return field


GENERIC_ROSTER = [
    {"slot": "tank", "label": "Tank", "color": "blue", "icon": "shield-alt", "capacity": 1},
    {"slot": "healer", "label": "Healer", "color": "green", "icon": "heart", "capacity": 1},
    {"slot": "dps", "label": "DPS", "color": "red", "icon": "bolt", "capacity": 3},
    {"slot": "support", "label": "Support", "color": "yellow", "icon": "music", "capacity": 0},
]

PALWORLD_ROSTER = [
    {"slot": "combat", "legacy_slot": "tank", "label": "Combat", "color": "orange", "icon": "fist-raised", "capacity": 2},
    {"slot": "gatherer", "legacy_slot": "dps", "label": "Gatherer", "color": "yellow", "icon": "leaf", "capacity": 2},
    {"slot": "breeder", "legacy_slot": "healer", "label": "Breeder", "color": "pink", "icon": "dove", "capacity": 1},
    {"slot": "builder", "legacy_slot": "support", "label": "Builder", "color": "cyan", "icon": "hammer", "capacity": 1},
]

SURVIVAL_SERVER_TYPES = [
    "PvE", "PvP", "PvE-C", "Modded", "Official", "Private", "Hardcore",
    "Community/Social", "Roleplay", "Boosted Rates", "Open Join", "Vanilla",
    "No Wipe", "Seasonal Wipe",
]
EXPERIENCE = ["New/Learning", "Casual", "Experienced", "Hardcore"]
GENERIC_PLATFORMS = ["PC", "PlayStation", "Xbox", "Nintendo", "Cross-platform"]


def _survival_schema(name, platforms, *, roster=None):
    return {
        "version": SCHEMA_VERSION,
        "game_name": name,
        "member_fields": [
            _field("platform", "Platform", choices=platforms),
            _field("experience", "Experience", choices=EXPERIENCE),
        ],
        "group_fields": [
            _field("server_type", "Server Type", "multi_select", scope="group",
                   choices=SURVIVAL_SERVER_TYPES, max_selections=5),
            _field("server_info", "Server Info", "text", scope="group",
                   placeholder="Server, region, rates, wipe, or connection details"),
        ],
        "roster_slots": roster or [],
        "rank_requirement": {"enabled": False, "label": "Rank", "min": 1, "max": 999},
        "group_size": {"default": 4, "maximum": 40, "activity_presets": {}},
    }


WOW_CLASSES = {
    "Death Knight": ["Blood", "Frost", "Unholy"],
    "Demon Hunter": ["Havoc", "Vengeance"],
    "Druid": ["Balance", "Feral", "Guardian", "Restoration"],
    "Evoker": ["Devastation", "Preservation", "Augmentation"],
    "Hunter": ["Beast Mastery", "Marksmanship", "Survival"],
    "Mage": ["Arcane", "Fire", "Frost"],
    "Monk": ["Brewmaster", "Mistweaver", "Windwalker"],
    "Paladin": ["Holy", "Protection", "Retribution"],
    "Priest": ["Discipline", "Holy", "Shadow"],
    "Rogue": ["Assassination", "Outlaw", "Subtlety"],
    "Shaman": ["Elemental", "Enhancement", "Restoration"],
    "Warlock": ["Affliction", "Demonology", "Destruction"],
    "Warrior": ["Arms", "Fury", "Protection"],
}

ESO_CLASSES = ["Dragonknight", "Sorcerer", "Nightblade", "Templar", "Warden", "Necromancer", "Arcanist"]

FFXIV_DATA_CENTERS = {
    "Aether": ["Adamantoise", "Cactuar", "Faerie", "Gilgamesh", "Jenova", "Midgardsormr", "Sargatanas", "Siren"],
    "Crystal": ["Balmung", "Brynhildr", "Coeurl", "Diabolos", "Goblin", "Malboro", "Mateus", "Zalera"],
    "Dynamis": ["Cuchulainn", "Golem", "Halicarnassus", "Kraken", "Maduin", "Marilith", "Rafflesia", "Seraph"],
    "Primal": ["Behemoth", "Excalibur", "Exodus", "Famfrit", "Hyperion", "Lamia", "Leviathan", "Ultros"],
    "Chaos": ["Cerberus", "Louisoix", "Moogle", "Omega", "Phantom", "Ragnarok", "Sagittarius", "Spriggan"],
    "Light": ["Alpha", "Lich", "Odin", "Phoenix", "Raiden", "Shiva", "Twintania", "Zodiark"],
    "Elemental": ["Aegis", "Atomos", "Carbuncle", "Garuda", "Gungnir", "Kujata", "Tonberry", "Typhon"],
    "Gaia": ["Alexander", "Bahamut", "Durandal", "Fenrir", "Ifrit", "Ridill", "Tiamat", "Ultima"],
    "Mana": ["Anima", "Asura", "Chocobo", "Hades", "Ixion", "Masamune", "Pandaemonium", "Titan"],
    "Meteor": ["Belias", "Mandragora", "Ramuh", "Shinryu", "Unicorn", "Valefor", "Yojimbo", "Zeromus"],
    "Materia": ["Bismarck", "Ravana", "Sephirot", "Sophia", "Zurvan"],
}

FFXIV_JOBS = [
    _choice("Paladin", role="tank"), _choice("Warrior", role="tank"),
    _choice("Dark Knight", role="tank"), _choice("Gunbreaker", role="tank"),
    _choice("White Mage", role="healer"), _choice("Scholar", role="healer"),
    _choice("Astrologian", role="healer"), _choice("Sage", role="healer"),
    _choice("Monk", role="dps"), _choice("Dragoon", role="dps"),
    _choice("Ninja", role="dps"), _choice("Samurai", role="dps"),
    _choice("Reaper", role="dps"), _choice("Viper", role="dps"),
    _choice("Bard", role="dps"), _choice("Machinist", role="dps"),
    _choice("Dancer", role="dps"), _choice("Black Mage", role="dps"),
    _choice("Summoner", role="dps"), _choice("Red Mage", role="dps"),
    _choice("Pictomancer", role="dps"), _choice("Blue Mage", role="dps"),
    _choice("Beast Master", role="dps"),
]

REMNANT_2_ARCHETYPES = [
    "Alchemist", "Archon", "Challenger", "Engineer", "Explorer",
    "Gunslinger", "Handler", "Hunter", "Invoker", "Invader", "Medic",
    "Ritualist", "Summoner", "Warden",
]

REMNANT_2_ROSTER = [
    {"slot": "damage", "legacy_slot": "dps", "label": "Damage", "color": "red", "icon": "bolt", "capacity": 1},
    {"slot": "support", "legacy_slot": "healer", "label": "Support", "color": "green", "icon": "heart", "capacity": 1},
    {"slot": "flex", "legacy_slot": "support", "label": "Flexible", "color": "purple", "icon": "random", "capacity": 1},
]


BUILTIN_SCHEMAS = {
    "wow": {
        "version": 1, "game_name": "World of Warcraft",
        "member_fields": [
            _field("class", "Class", choices=list(WOW_CLASSES)),
            _field("specialization", "Specialization", choices=WOW_CLASSES, depends_on="class"),
        ],
        "group_fields": [_field("activity", "Activity", scope="group", choices=[
            "Raid", "Dungeon", "Mythic+", "PvP", "Arena", "Battleground", "World Boss",
            "Open World", "Story/Questing", "Crafting", "Achievement Hunting", "Hardcore", "Social/Chill",
        ])],
        "roster_slots": GENERIC_ROSTER, "rank_requirement": {"enabled": False, "label": "Item level", "min": 1, "max": 9999},
        "group_size": {"default": 5, "maximum": 40, "activity_presets": {}},
    },
    "ffxiv": {
        "version": 2, "game_name": "Final Fantasy XIV Online",
        "member_fields": [
            _field("data_center", "Data Center", choices=list(FFXIV_DATA_CENTERS)),
            _field("world", "World", choices=FFXIV_DATA_CENTERS, depends_on="data_center"),
            _field("job", "Job", "ffxiv_job", choices=FFXIV_JOBS),
            _field("min_item_level", "Min Item Level", "number", placeholder="e.g. 710 (optional)"),
        ],
        "group_fields": [_field("pf_description", "PF Description", "text", scope="group", placeholder="Fresh prog, farm, no echo, or other details")],
        "roster_slots": GENERIC_ROSTER, "rank_requirement": {"enabled": False, "label": "Item level", "min": 1, "max": 9999},
        "group_size": {"default": 8, "maximum": 48, "activity_presets": {
            "Raid - Alliance (24-person)": 24, "Raid - Savage": 8, "Raid - Ultimate": 8,
            "Dungeon": 4, "Criterion Dungeon": 3, "PvP - Frontline": 24, "Treasure Hunt": 8,
        }},
    },
    "eso": {
        "version": 1, "game_name": "The Elder Scrolls Online",
        "member_fields": [
            _field("class", "Class", choices=ESO_CLASSES),
            _field("subclass", "Subclass", choices=ESO_CLASSES, exclude_same_as="class"),
            _field("role", "Role", choices=[_choice("Tank", role="tank"), _choice("Healer", role="healer"), _choice("DPS", role="dps"), _choice("Support", role="support")]),
            _field("alliance", "Alliance", choices=["Aldmeri Dominion", "Daggerfall Covenant", "Ebonheart Pact", "Any"]),
            _field("min_cp", "Min CP", "number", placeholder="e.g. 160 (optional)"),
        ],
        "group_fields": [_field("build_notes", "Build Notes", "text", scope="group")],
        "roster_slots": GENERIC_ROSTER, "rank_requirement": {"enabled": False, "label": "Champion Points", "min": 1, "max": 9999},
        "group_size": {"default": 4, "maximum": 12, "activity_presets": {"Trial - Normal": 12, "Dungeon - Normal": 4, "Battlegrounds": 4}},
    },
    "gw2": {
        "version": 1, "game_name": "Guild Wars 2",
        "member_fields": [
            _field("class", "Class", choices=["Warrior", "Guardian", "Revenant", "Ranger", "Thief", "Engineer", "Necromancer", "Elementalist", "Mesmer"]),
            _field("role", "Role", choices=[_choice("Tank", role="tank"), _choice("Healer", role="healer"), _choice("DPS", role="dps"), _choice("Support", role="support")]),
        ],
        "group_fields": [], "roster_slots": GENERIC_ROSTER,
        "rank_requirement": {"enabled": False, "label": "Rank", "min": 1, "max": 999},
        "group_size": {"default": 5, "maximum": 50, "activity_presets": {}},
    },
    "remnant-2": {
        "version": 1,
        "game_name": "Remnant II",
        "member_fields": [
            _field("primary_archetype", "Primary Archetype", choices=REMNANT_2_ARCHETYPES),
            _field(
                "secondary_archetype", "Secondary Archetype",
                choices=REMNANT_2_ARCHETYPES,
                exclude_same_as="primary_archetype",
                help_text="Optional. Cannot match your primary archetype.",
            ),
            _field(
                "platform", "Platform",
                choices=["PC", "PlayStation 5", "Xbox Series X|S", "Cross-platform"],
            ),
        ],
        "group_fields": [
            _field(
                "activity", "Activity", "multi_select", scope="group",
                choices=[
                    "Campaign", "Adventure Mode", "Boss Help", "Farming / Grinding",
                    "Archetype or Item Unlock", "Hardcore", "Casual Exploration",
                ],
                max_selections=3,
            ),
            _field(
                "difficulty", "Difficulty", scope="group",
                choices=["Survivor", "Veteran", "Nightmare", "Apocalypse"],
            ),
            _field(
                "session_details", "Session Details", "text", scope="group",
                placeholder="World, boss, item, or goal for this session",
            ),
        ],
        "roster_slots": REMNANT_2_ROSTER,
        "rank_requirement": {"enabled": False, "label": "Power level", "min": 1, "max": 20},
        "group_size": {
            "default": 3,
            "maximum": 3,
            "activity_presets": {
                "Campaign": 3,
                "Adventure Mode": 3,
                "Boss Help": 3,
                "Farming / Grinding": 3,
                "Hardcore": 3,
            },
        },
    },
    "palworld": _survival_schema("Palworld", ["PC", "Xbox", "PlayStation", "Cross-platform"], roster=PALWORLD_ROSTER),
    "vrising": _survival_schema("V Rising", ["PC", "PlayStation", "Cross-platform"]),
    "enshrouded": _survival_schema("Enshrouded", ["PC", "Xbox", "PlayStation", "Cross-platform"]),
    "valheim": _survival_schema("Valheim", ["PC", "Xbox", "Cross-platform"]),
    "rust": _survival_schema("Rust", ["PC", "Xbox", "PlayStation", "Cross-platform"]),
}


def _normalized_choice(choice):
    if isinstance(choice, str):
        return _choice(choice)
    if isinstance(choice, dict) and choice.get("value"):
        result = {"value": str(choice["value"])[:200], "label": str(choice.get("label") or choice["value"])[:200]}
        if choice.get("role"):
            result["role"] = normalize_game_key(choice["role"]).replace("-", "_")[:40]
        return result
    raise LFGSchemaError("Every choice must be text or an object with a value")


def validate_schema(value: dict) -> dict:
    if not isinstance(value, dict):
        raise LFGSchemaError("Schema must be an object")
    schema = deepcopy(value)
    schema["version"] = int(schema.get("version") or SCHEMA_VERSION)
    schema["game_name"] = str(schema.get("game_name") or "Unknown game")[:200]
    seen = set()
    for section, expected_scope in (("member_fields", "member"), ("group_fields", "group")):
        fields = schema.get(section) or []
        if not isinstance(fields, list):
            raise LFGSchemaError(f"{section} must be a list")
        cleaned = []
        for position, field in enumerate(fields):
            if not isinstance(field, dict):
                raise LFGSchemaError(f"{section}[{position}] must be an object")
            key = normalize_game_key(field.get("key") or field.get("label"))
            if key in seen:
                raise LFGSchemaError(f"Field key {key!r} is duplicated")
            seen.add(key)
            input_type = field.get("input", "select")
            if input_type not in FIELD_INPUTS:
                raise LFGSchemaError(f"Unsupported input type {input_type!r}")
            cleaned_field = {
                "key": key, "legacy_key": str(field.get("legacy_key") or field.get("label") or key)[:80],
                "label": str(field.get("label") or key)[:80], "scope": expected_scope,
                "input": input_type, "required": bool(field.get("required", False)),
            }
            choices = field.get("choices")
            if isinstance(choices, dict):
                cleaned_field["choices"] = {
                    str(parent)[:200]: [_normalized_choice(choice) for choice in child_choices]
                    for parent, child_choices in choices.items() if isinstance(child_choices, list)
                }
            elif isinstance(choices, list):
                cleaned_field["choices"] = [_normalized_choice(choice) for choice in choices]
            for ref_name in ("depends_on", "exclude_same_as"):
                if field.get(ref_name):
                    cleaned_field[ref_name] = normalize_game_key(field[ref_name])
            if field.get("max_selections"):
                cleaned_field["max_selections"] = max(1, min(20, int(field["max_selections"])))
            for text_name in ("placeholder", "help_text"):
                if field.get(text_name):
                    cleaned_field[text_name] = str(field[text_name])[:300]
            cleaned.append(cleaned_field)
        schema[section] = cleaned
    for field in schema["member_fields"] + schema["group_fields"]:
        for ref_name in ("depends_on", "exclude_same_as"):
            if field.get(ref_name) and field[ref_name] not in seen:
                raise LFGSchemaError(f"{field['key']} references missing field {field[ref_name]}")
    slots = []
    slot_keys = set()
    for slot in schema.get("roster_slots") or []:
        key = normalize_game_key(slot.get("slot")).replace("-", "_")
        if not key or key in slot_keys:
            raise LFGSchemaError("Roster slot keys must be unique")
        slot_keys.add(key)
        item = {
            "slot": key, "label": str(slot.get("label") or key)[:60],
            "color": str(slot.get("color") or "gray")[:30], "icon": str(slot.get("icon") or "user")[:50],
            "capacity": max(0, min(40, int(slot.get("capacity") or 0))),
        }
        if slot.get("legacy_slot"):
            item["legacy_slot"] = str(slot["legacy_slot"])[:40]
        slots.append(item)
    schema["roster_slots"] = slots
    rank = schema.get("rank_requirement") or {}
    schema["rank_requirement"] = {
        "enabled": bool(rank.get("enabled", False)), "label": str(rank.get("label") or "Rank")[:80],
        "min": int(rank.get("min") or 1), "max": int(rank.get("max") or 999),
    }
    size = schema.get("group_size") or {}
    schema["group_size"] = {
        "default": max(2, min(40, int(size.get("default") or 4))),
        "maximum": max(2, min(100, int(size.get("maximum") or 40))),
        "activity_presets": {str(k)[:200]: int(v) for k, v in (size.get("activity_presets") or {}).items()},
    }
    raw_metadata = schema.get("game_metadata")
    if isinstance(raw_metadata, dict):
        igdb_id = str(raw_metadata.get("igdb_id") or "").strip()
        steam_app_id = str(raw_metadata.get("steam_app_id") or "").strip()
        slug = str(raw_metadata.get("igdb_slug") or "").strip().lower()
        cover_url = str(raw_metadata.get("cover_url") or "").strip()[:500]
        parsed_cover = urlparse(cover_url) if cover_url else None
        if parsed_cover and (parsed_cover.scheme != "https" or not parsed_cover.netloc):
            cover_url = ""
        raw_platforms = raw_metadata.get("platforms") or []
        if isinstance(raw_platforms, str):
            raw_platforms = raw_platforms.split(",")
        raw_modes = raw_metadata.get("game_modes") or []
        if not isinstance(raw_modes, list):
            raw_modes = []
        try:
            release_year = int(raw_metadata.get("release_year") or 0)
        except (TypeError, ValueError):
            release_year = 0
        schema["game_metadata"] = {
            "source": "igdb" if igdb_id.isdigit() else "custom",
            "igdb_id": igdb_id[:20] if igdb_id.isdigit() else None,
            "igdb_slug": slug[:200] if re.fullmatch(r"[a-z0-9-]+", slug) else "",
            "cover_url": cover_url,
            "platforms": [str(item).strip()[:80] for item in raw_platforms if str(item).strip()][:20],
            "release_year": release_year if 1900 <= release_year <= 2200 else None,
            "steam_app_id": steam_app_id[:20] if steam_app_id.isdigit() else None,
            "game_modes": [str(item).strip()[:80] for item in raw_modes if str(item).strip()][:20],
        }
    return schema


def canonical_json(schema: dict) -> str:
    return json.dumps(validate_schema(schema), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def schema_checksum(schema: dict) -> str:
    return hashlib.sha256(canonical_json(schema).encode("utf-8")).hexdigest()


def validate_field_values(schema: dict, values: Any, *, include_group=True, strict=False):
    """Validate selections while preserving unknown legacy keys during rollout."""
    clean_schema = validate_schema(schema)
    incoming = values if isinstance(values, dict) else {}
    fields = {field["key"]: field for field in clean_schema["member_fields"] + clean_schema["group_fields"]}
    aliases = {field["legacy_key"].casefold(): field["key"] for field in fields.values()}
    member_values, group_values, unknown = {}, {}, {}
    normalized_so_far = {}
    for raw_key, raw_value in incoming.items():
        key = normalize_game_key(raw_key)
        if key not in fields:
            key = aliases.get(str(raw_key).casefold(), key)
        field = fields.get(key)
        if not field:
            if strict:
                raise LFGSchemaError(f"Unknown LFG field {raw_key!r}")
            unknown[str(raw_key)[:80]] = raw_value
            continue
        if field["scope"] == "group" and not include_group:
            continue
        allowed = field.get("choices")
        if isinstance(allowed, dict):
            parent = normalized_so_far.get(field.get("depends_on"))
            allowed = allowed.get(str(parent), [])
        allowed_values = {str(choice["value"]) for choice in (allowed or [])}
        if field["input"] == "multi_select":
            raw_items = raw_value if isinstance(raw_value, list) else [raw_value]
            value = [str(item)[:200] for item in raw_items if str(item).strip()]
            value = value[:field.get("max_selections", 20)]
            if allowed_values and any(item not in allowed_values for item in value):
                raise LFGSchemaError(f"{field['label']} contains an unavailable choice")
        else:
            value = str(raw_value).strip()[:300]
            if allowed_values and value and value not in allowed_values:
                raise LFGSchemaError(f"{field['label']} contains an unavailable choice")
        if field.get("exclude_same_as") and value == normalized_so_far.get(field["exclude_same_as"]):
            raise LFGSchemaError(f"{field['label']} cannot match {field['exclude_same_as']}")
        normalized_so_far[key] = value
        target = group_values if field["scope"] == "group" else member_values
        target[key] = value
    for field in fields.values():
        if strict and field["required"] and field["key"] not in normalized_so_far:
            raise LFGSchemaError(f"{field['label']} is required")
    # Unknown legacy answers remain visible and round-trippable until their source
    # configuration is migrated; they are never silently discarded.
    member_values.update(unknown)
    return member_values, group_values


def builtin_schema(game_name: str) -> dict:
    key = normalize_game_key(game_name)
    value = BUILTIN_SCHEMAS.get(key)
    if value:
        return validate_schema(value)
    return validate_schema({
        "version": 1, "game_name": str(game_name or "Unknown game")[:200],
        "member_fields": [
            _field("platform", "Platform", choices=GENERIC_PLATFORMS),
            _field("experience", "Experience", choices=EXPERIENCE),
        ],
        "group_fields": [
            _field(
                "activity", "Activity", "text", scope="group",
                placeholder="What are you planning to do?",
            ),
        ],
        "roster_slots": [],
        "rank_requirement": {"enabled": False, "label": "Rank", "min": 1, "max": 999},
        "group_size": {"default": 4, "maximum": 40, "activity_presets": {}},
    })


def resolve_lfg_schema(db, game_name: str, community_id=None) -> ResolvedLFGSchema:
    key = normalize_game_key(game_name)
    queries = []
    if community_id:
        queries.append(("community", text(
            "SELECT id,schema_json,schema_checksum FROM web_lfg_community_game_schemas "
            "WHERE community_id IN ("
            "SELECT sibling.id FROM web_communities selected "
            "JOIN web_communities sibling ON sibling.community_group_id="
            "COALESCE(selected.community_group_id,selected.id) "
            "OR (selected.community_group_id IS NULL AND sibling.id=selected.id) "
            "WHERE selected.id=:community_id"
            ") AND game_key=:game_key AND is_active=1 ORDER BY id LIMIT 1"
        ), {"community_id": int(community_id), "game_key": key}))
    queries.append(("global", text(
        "SELECT id,schema_json,schema_checksum FROM web_lfg_game_schemas "
        "WHERE game_key=:game_key AND is_active=1 LIMIT 1"
    ), {"game_key": key}))
    if not _has_table(db, "web_lfg_game_schemas"):
        schema = builtin_schema(game_name)
        return ResolvedLFGSchema(key, schema, schema_checksum(schema), "builtin")
    for source, statement, params in queries:
        if source == "community" and not _has_table(db, "web_lfg_community_game_schemas"):
            continue
        try:
            row = db.execute(statement, params).fetchone()
        except SQLAlchemyError:
            row = None
        if row:
            try:
                schema = validate_schema(json.loads(row[1]))
            except (TypeError, ValueError, json.JSONDecodeError, LFGSchemaError):
                continue
            return ResolvedLFGSchema(key, schema, schema_checksum(schema), source, int(row[0]))
    schema = builtin_schema(game_name)
    return ResolvedLFGSchema(key, schema, schema_checksum(schema), "builtin")


def save_group_schema_snapshot(db, group_id: int, resolved: ResolvedLFGSchema, group_values=None) -> bool:
    if not _has_table(db, "web_lfg_group_schema_snapshots"):
        return False
    now = int(time.time())
    try:
        db.execute(text(
            "INSERT INTO web_lfg_group_schema_snapshots "
            "(group_id,game_key,schema_version,schema_json,schema_checksum,resolved_from,source_schema_id,group_values_json,created_at) "
            "VALUES (:group_id,:game_key,:version,:schema_json,:checksum,:resolved_from,:source_id,:group_values,:now)"
        ), {
            "group_id": int(group_id), "game_key": resolved.game_key,
            "version": int(resolved.schema.get("version") or 1),
            "schema_json": canonical_json(resolved.schema), "checksum": resolved.checksum,
            "resolved_from": resolved.resolved_from, "source_id": resolved.source_schema_id, "now": now,
            "group_values": json.dumps(group_values or {}, sort_keys=True, separators=(",", ":")),
        })
        return True
    except SQLAlchemyError:
        return False


def load_group_schema_snapshot(db, group_id: int):
    if not _has_table(db, "web_lfg_group_schema_snapshots"):
        return None
    try:
        row = db.execute(text(
            "SELECT game_key,schema_version,schema_json,schema_checksum,resolved_from,source_schema_id,group_values_json "
            "FROM web_lfg_group_schema_snapshots WHERE group_id=:group_id LIMIT 1"
        ), {"group_id": int(group_id)}).fetchone()
    except SQLAlchemyError:
        return None
    if not row:
        return None
    try:
        schema = validate_schema(json.loads(row[2]))
    except (TypeError, ValueError, json.JSONDecodeError, LFGSchemaError):
        return None
    return {
        "game_key": row[0], "version": int(row[1]), "schema": schema,
        "checksum": row[3], "resolved_from": row[4], "source_schema_id": row[5],
        "group_values": json.loads(row[6] or "{}"), "frozen": True,
    }


def load_group_schema_snapshots(db, group_ids):
    """Load frozen group configuration in one query for list surfaces."""
    ids = sorted({int(group_id) for group_id in group_ids if group_id})
    if not ids or not _has_table(db, "web_lfg_group_schema_snapshots"):
        return {}
    statement = text(
        "SELECT group_id,game_key,schema_version,schema_json,schema_checksum,"
        "resolved_from,source_schema_id,group_values_json "
        "FROM web_lfg_group_schema_snapshots WHERE group_id IN :group_ids"
    ).bindparams(bindparam("group_ids", expanding=True))
    try:
        rows = db.execute(statement, {"group_ids": ids}).fetchall()
    except SQLAlchemyError:
        return {}
    snapshots = {}
    for row in rows:
        try:
            schema = validate_schema(json.loads(row[3]))
            group_values = json.loads(row[7] or "{}")
        except (TypeError, ValueError, json.JSONDecodeError, LFGSchemaError):
            continue
        snapshots[int(row[0])] = {
            "game_key": row[1], "version": int(row[2]), "schema": schema,
            "checksum": row[4], "resolved_from": row[5],
            "source_schema_id": row[6], "group_values": group_values,
            "frozen": True,
        }
    return snapshots


def legacy_warden_schema(game_name: str, payload: dict) -> dict:
    """Losslessly map Warden's custom_options/rank/role settings.

    The original payload is stored alongside the override by the migration
    command. Unknown properties are not discarded from that legacy payload.
    """
    base = builtin_schema(game_name)
    fields = []
    raw_fields = payload.get("custom_options") or []
    if isinstance(raw_fields, str):
        raw_fields = json.loads(raw_fields or "[]")
    if isinstance(raw_fields, dict):
        raw_fields = raw_fields.get("options") or []
    for raw in raw_fields if isinstance(raw_fields, list) else []:
        label = str(raw.get("name") or raw.get("label") or "Field")[:80]
        key = normalize_game_key(label)
        choices = raw.get("choices") or []
        input_type = "text" if raw.get("freetext") else "multi_select" if raw.get("multi") else "select"
        scope = "group" if key in {"activity", "server-info", "server-type", "build-notes", "pf-description"} else "member"
        field = _field(
            key, label, input_type, scope=scope, choices=choices if not raw.get("freetext") else None,
            depends_on=normalize_game_key(raw.get("depends_on")) if raw.get("depends_on") else None,
            exclude_same_as=normalize_game_key(raw.get("exclude_same_as")) if raw.get("exclude_same_as") else None,
            max_selections=raw.get("maxSelections") or raw.get("max_selections"),
            placeholder=raw.get("placeholder"),
        )
        fields.append(field)
    if fields:
        for section, scope in (("member_fields", "member"), ("group_fields", "group")):
            imported = [field for field in fields if field["scope"] == scope]
            imported_by_key = {field["key"]: field for field in imported}
            merged = [imported_by_key.pop(field["key"], field) for field in base.get(section, [])]
            merged.extend(imported_by_key.values())
            base[section] = merged
    role_mode = str(payload.get("role_detection_mode") or "generic").casefold()
    if role_mode in {"none", "off", "disabled"}:
        base["roster_slots"] = []
    elif role_mode in {"generic", "custom"}:
        base["roster_slots"] = deepcopy(GENERIC_ROSTER)
    base["legacy"] = {"source": "warden", "role_detection_mode": role_mode}
    base["rank_requirement"] = {
        "enabled": bool(payload.get("rank_required") or payload.get("require_rank")),
        "label": str(payload.get("rank_label") or "Rank")[:80],
        "min": int(payload.get("rank_min") or 1), "max": int(payload.get("rank_max") or 999),
    }
    if payload.get("max_group_size"):
        base["group_size"]["maximum"] = int(payload["max_group_size"])
    return validate_schema(base)
