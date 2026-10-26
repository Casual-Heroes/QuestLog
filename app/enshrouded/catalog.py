"""Player-facing projections over the ShroudQuest game-data export."""

from __future__ import annotations

import csv
import html
import json
import math
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path


DATA_ROOT = Path(__file__).with_name("data")
REVISION = "1265863"
ZERO_GUID = "00000000-0000-0000-0000-000000000000"

WEAPON_RARITY_UPGRADES = {
    "Common": 1,
    "Uncommon": 2,
    "Rare": 3,
    "Epic": 4,
    "Legendary": 5,
}
MAX_PLAYER_LEVEL = 50
MAX_EQUIPMENT_LEVEL = 55

# Current ShroudQuest combat multipliers. These are shown beside the vanilla
# template values so players can tell what the campaign server actually uses.
SHROUDQUEST_COMBAT_SETTINGS = {
    "enemy_health": 1.0,
    "enemy_damage": 1.5,
    "enemy_stamina": 1.25,
    "boss_health": 2.25,
    "boss_damage": 2.0,
}

CATEGORY_META = {
    "items": ("All items", "fa-boxes-stacked", "Browse equipment, supplies, collectibles, materials, and building pieces."),
    "weapons": ("Weapons", "fa-khanda", "Melee weapons, bows, staves, wands, and unique finds."),
    "armor": ("Armor", "fa-shield-halved", "Helmets, chest pieces, gloves, trousers, boots, rings, and shields."),
    "spells": ("Spells", "fa-wand-sparkles", "Staff charges, eternal spells, and magical ammunition."),
    "ammo": ("Ammunition", "fa-bullseye", "Arrows and other non-spell ammunition."),
    "materials": ("Materials", "fa-gem", "Ores, plants, creature parts, terrain resources, and components."),
    "consumables": ("Consumables", "fa-flask", "Food, drink, potions, bandages, and usable supplies."),
    "building": ("Building & blocks", "fa-hammer", "Building pieces, blocks, furniture, decoration, and blueprints."),
    "crafting": ("Crafting", "fa-fire-burner", "Recipes with direct inputs, outputs, level, and workshop identifiers."),
    "npcs": ("NPCs", "fa-people-group", "Craftspeople, assistants, and villagers you can rescue for your settlements."),
    "quests": ("Quests", "fa-scroll", "Main quests, survivor requests, objectives, rewards, and crafting unlocks."),
    "enemies": ("Enemies", "fa-dragon", "Creatures and hostile encounters found throughout Embervale."),
    "bosses": ("Bosses", "fa-skull", "Major encounters, including their known forms and phases."),
    "dungeons": ("Dungeons", "fa-dungeon", "Vaults, crypts, caves, temples, and other enclosed adventures."),
    "locations": ("Locations", "fa-map-location-dot", "Towns, camps, shrines, mines, farms, towers, and other places to explore."),
    "skills": ("Skills", "fa-diagram-project", "Search skill effects, point costs, ranks, paths, and active abilities."),
}

# Recipe workshop hashes are stable game identifiers. Keep their translation in
# one place so recipe pages say where players actually craft an item instead of
# exposing a number from the game registry.
_WORKSHOP_LABELS = {
    "0": ("Hand crafting", "Anywhere from the player crafting menu"),
    "3185407206": ("Carpenter", "Craft with Cade Hawthorn or Aunt Braelyn"),
    "2308352196": ("Decoration Workbench", "Use a Decoration Workbench"),
    "3087984146": ("Barber", "Visit Elio Ricci to change your appearance"),
    "2216351573": ("Hunter", "Craft with Athalan Skree or Galen Yager"),
    "3362288633": ("Alchemist", "Craft with Balthazar or Lady LeClair"),
    "1103055054": ("Blacksmith", "Craft with Oswald Anders or Rochelle Anders"),
    "1302892403": ("Workbench", "Use a Workbench"),
    "2236893082": ("Lunar New Year Trader", "Craft with Mei-Yin Chen"),
    "3651361391": ("Farmer", "Craft with Emily Fray or Fenrig Mills, Jr."),
    "3866275888": ("Bard", "Craft with Valory or Chester Loft"),
    "2906865252": ("Collector", "Craft with Alden Crowley or the Nameless One"),
    "995228565": ("Coloring Station", "Use a Coloring Station"),
    "3127317327": ("Seedbed", "Use a Seedbed"),
    "130966000": ("Kitchen", "Use a Kitchen"),
    "973495664": ("Campfire", "Use a Campfire"),
    "972806543": ("Cooking Station", "Use a Cooking Station"),
    "2107047400": ("Seafood Grill", "Use a Seafood Grill"),
    "3918094922": ("Sparkworks Workbench", "Use a Sparkworks Workbench"),
    "2222893907": ("Kiln", "Use a Kiln"),
    "3299655940": ("Fisher", "Craft with Captain Melville Fontane"),
    "4219574132": ("Ancient Researcher", "Craft with Loraine Crim"),
    "1917968600": ("Mill", "Use a Mill"),
    "91067640": ("Grinding Stones", "Use Grinding Stones"),
    "4247308806": ("Storage upgrade", "Use the matching storage upgrade recipe"),
    "548957216": ("Laboratory", "Use a Laboratory"),
    "1870486831": ("The Flame", "Use the Flame Altar"),
    "1214169756": ("Blast Furnace", "Use a Blast Furnace"),
    "448736551": ("Ectoplasm Press", "Use an Ectoplasm Press"),
    "1804983347": ("Drying Rack", "Use a Drying Rack"),
    "4121605386": ("Smelter", "Use a Smelter"),
    "3005669442": ("Flame Altar", "Use a Flame Altar"),
    "3564727450": ("Spinning Machine", "Use a Spinning Machine"),
    "1803700182": ("Coffee Brewery", "Use a Coffee Brewery"),
    "625389129": ("Charcoal Kiln", "Use a Charcoal Kiln"),
    "3798021301": ("Spinning Wheel", "Use a Spinning Wheel"),
    "1792040910": ("Butter Churn", "Use a Butter Churn"),
    "647636903": ("Beehive", "Use a Beehive"),
    "518647999": ("Oven", "Use an Oven"),
    "3498808064": ("Alchemy Station", "Use an Alchemy Station"),
    "448758083": ("Table Saw", "Use a Table Saw"),
    "2800471523": ("Coffee Drum Roaster", "Use a Coffee Drum Roaster"),
    "2253424106": ("Infusion Altar", "Use an Infusion Altar"),
    "977061672": ("Loom", "Use a Loom"),
    "2763647653": ("Tanning Station", "Use a Tanning Station"),
    "1932552551": ("Hand Spindle", "Use a Hand Spindle"),
    "2378837065": ("Forge", "Use a Forge"),
}

ITEM_CATEGORIES = frozenset({
    "items", "weapons", "armor", "spells", "ammo", "materials",
    "consumables", "building",
})
SEARCH_CATEGORY_ORDER = (
    "weapons", "armor", "spells", "ammo", "materials", "consumables",
    "building", "crafting", "quests", "npcs", "enemies", "bosses",
    "dungeons", "locations", "skills", "items",
)

_QUEST_SOURCE_ROLES = {
    "Alchemist": "Alchemist",
    "AncientResearcher": "Ancient Researcher",
    "Barber": "Barber",
    "Bard": "Bard",
    "Blacksmith": "Blacksmith",
    "Carpenter": "Carpenter",
    "ChineseNewYearTrader": "Lunar New Year Trader",
    "CryptKeeper": "Collector",
    "Farmer": "Farmer",
    "Fisher": "Fisher",
    "Huntress": "Hunter",
}

_NPC_ROLE_DATA = {
    "Blacksmith": {
        "workshop_id": "1103055054",
        "services": ("Crafts melee weapons, shields, tools, and melee armor.", "Unlocks metalworking progression and equipment upgrades."),
        "stations": ("Charcoal Kiln", "Forge", "Smelter", "Smithing Tools", "Blast Furnace"),
    },
    "Alchemist": {
        "workshop_id": "3362288633",
        "services": ("Crafts magic armor, spells, potions, flasks, and alchemical materials.", "Provides quests that unlock advanced alchemy."),
        "stations": ("Mortar", "Grinding Stones", "Alchemy Station", "Laboratory", "Mill"),
    },
    "Carpenter": {
        "workshop_id": "3185407206",
        "services": ("Crafts furniture, wooden building pieces, gliders, and grappling-hook upgrades.", "Expands decorative and utility building options."),
        "stations": ("Kiln", "Table Saw", "Masonry Tools", "Carpenter Workbench"),
    },
    "Hunter": {
        "workshop_id": "2216351573",
        "services": ("Crafts ranged armor, survival equipment, backpacks, and hunting supplies.", "Processes hides and fibers into advanced materials."),
        "stations": ("Drying Rack", "Hand Spindle", "Tanning Station", "Spinning Wheel", "Loom", "Spinning Machine"),
    },
    "Farmer": {
        "workshop_id": "3651361391",
        "services": ("Cooks food and unlocks crops, seedlings, animal care, and farming progression.", "Provides food and farming quests for settlement growth."),
        "stations": ("Seedbed", "Cooking Station", "Oven", "Almanac of Plants and Seedlings", "Beehive", "Seafood Grill", "Coffee Roaster", "Coffee Brewery"),
    },
    "Collector": {
        "workshop_id": "2906865252",
        "services": ("Crafts mystical and Hollow-themed furniture.", "Prepares special foods and items tied to the Hollow Halls."),
        "stations": ("Collector workshop",),
    },
    "Bard": {
        "workshop_id": "3866275888",
        "services": ("Crafts musical instruments and Bard-themed equipment and decorations.", "Provides quests and songs connected to Embervale's musical lore."),
        "stations": ("Bard workshop",),
    },
    "Lunar New Year Trader": {
        "workshop_id": "2236893082",
        "services": ("Offers Lunar New Year weapons, clothing, and decorations.", "Provides access to seasonal crafting selections."),
        "stations": ("Lunar New Year workshop",),
    },
    "Barber": {
        "workshop_id": "3087984146",
        "services": ("Lets players change character appearance.", "Unlocks hairstyles, beard styles, mirrors, and barbershop decorations."),
        "stations": ("Barber workshop",),
    },
    "Fisher": {
        "workshop_id": "3299655940",
        "services": ("Crafts fishing rods, improved bait, fish ingredients, and water-exploration gear.", "Supports fishing and seafood progression."),
        "stations": ("Fisher workshop", "Seafood Grill"),
    },
    "Ancient Researcher": {
        "workshop_id": "4219574132",
        "services": ("Researches Ancient technology, gems, magical infusions, and endgame equipment.", "Unlocks the Infusion Altar and advanced Ancient crafting quests."),
        "stations": ("Infusion Altar", "Gem Forge", "Magic Infusion Station"),
    },
}

_NPC_CRAFTSPEOPLE = (
    ("Oswald Anders", "Blacksmith", "Ancient Vault — Blacksmith, Springlands"),
    ("Balthazar", "Alchemist", "Ancient Vault — Alchemist, Springlands"),
    ("Cade Hawthorn", "Carpenter", "Ancient Vault — Carpenter, Springlands"),
    ("Athalan Skree", "Hunter", "Ancient Vault — Hunter, Springlands"),
    ("Emily Fray", "Farmer", "Ancient Vault — Farmer, Springlands"),
    ("Alden Crowley", "Collector", "Hollow Halls, Springlands"),
    ("Valory", "Bard", "Sunken Ancient City, Revelwood"),
    ("Mei-Yin Chen", "Lunar New Year Trader", "Springlands"),
    ("Elio Ricci", "Barber", "Night Sanctum, Revelwood"),
    ("Captain Melville Fontane", "Fisher", "Ol' Captain's Rest, Veilwater Basin"),
    ("Loraine Crim", "Ancient Researcher", "Cinder's Ascent, Cinder's Cradle"),
)

_NPC_ASSISTANTS = (
    ("Rochelle Anders", "Blacksmith", "Fanning Ranch, Nomad Highlands", "Oswald Anders"),
    ("Lady LeClair", "Alchemist", "Glennwood's End, Revelwood", "Balthazar"),
    ("Aunt Braelyn", "Carpenter", "Hidden Temple, Revelwood", "Cade Hawthorn"),
    ("Galen Yager", "Hunter", "Draconian Vulture Nest, Kindlewastes", "Athalan Skree"),
    ("Fenrig Mills, Jr.", "Farmer", "Wolf Cave, Springlands", "Emily Fray"),
    ("Nameless One", "Collector", "Drak'Dal Temple, Veilwater Basin", "Alden Crowley"),
    ("Chester Loft", "Bard", "Cromville, Veilwater Basin", "Valory"),
)

_NPC_VILLAGERS = (
    "Anton Godwin", "Gabrielle Fairburn", "Gunther Galeforth", "Hannah Reed",
    "Hugo Vanderhall", "Kaori Conway", "Marianne Reed", "Oscar Godwin",
    "Ramone Jones", "Robert Gibson",
)

_DROP_WORDS = frozenset({
    "ammo", "armor", "blueprint", "consumable", "material", "prop",
    "recipe", "tool", "visuals", "weapon",
})
_TOKEN_RE = re.compile(r"[_\-]+")
_CAMEL_RE = re.compile(r"(?<=[a-z])(?=[A-Z])")
_TIER_RE = re.compile(r"^(?:t\d+|lvl\d+|level\d+|\d+h)$", re.I)
_RARITY_CODE_RE = re.compile(
    r"^\d{1,3}(?:common|uncommon|rare|epic|legendary)$", re.I,
)
_GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f-]{27}$", re.I)

_ITEM_TIER_REGIONS = {
    "1": "Springlands",
    "2": "Revelwood",
    "3": "Nomad Highlands",
    "4": "Kindlewastes",
    "5": "Albaneve Summits",
    "6": "Blackmire",
    "7": "Cinder's Cradle",
}

_DISPLAY_TYPES = {
    "Ammunition": "Ammunition",
    "Blueprints": "Building blueprint",
    "BuildTools": "Building piece",
    "ColorPalette": "Building color",
    "Consumables": "Consumable",
    "Equipment": "Equipment",
    "Materials": "Material",
    "Weapons": "Weapon",
    "WeaponGem": "Weapon upgrade",
}

_INTERNAL_ITEM_PREFIXES = (
    "ability_", "icon_", "npcsummoner_", "ecs_test", "_test_",
    "_weapon_unarmed_", "building_decay_", "zz_",
)
_INTERNAL_ITEM_MARKERS = (
    "_hasbugs", "_old_norecipe", "_unused_", "_whitebox_",
    "_no_blueprint_flag_", "_deprecated_", "_depricated_", "_test_",
    "_projectile_", "_raw_bad_", "_npc_only_", "_lvlxx_",
)

_ENEMY_INTERNAL_MARKERS = (
    "collider", "colldier", "corpse", "weakspot", "signalreceiver",
    "spawntube", "spawninbox", "projectile", "propkiller", "guardparent",
    "guardgroup", "phasechange", "prefight",
    "mainappearance", "killorgans", "appearance", "knowledge_trigger",
    "knowledgetrigger", "debug", "deprecated", "terraform", "targetpoint",
    "quickattack", "_attack_", "_vfx_", "_zone_", "_base_", "_test_",
    "guardturn", "bossadd", "baseplate", "_shoulder", "_chest",
    "hookpte", "paw_block", "cryptkeeper_hint",
    "_marker_", "_weapon_", "_protection_", "_revive_", "_utility_",
    "_spawner_", "sendvariable", "automatedtesting", "prototype", "_old",
    "showcase", "spawnanim", "spawncalcified", "lore_questentity",
    "nocom bat", "nocombat", "summonstone", "_summon_", "start_cave",
    "bonepile", "afterdeath", "vorgothorgan", "_organ_", "_transformer_",
    "_test", "_blind", "_stare", "_size_", "_patrol", "night_patrol",
    "guard_parent", "_ag2", "_hook_", "reapbonus", "stunrecovery",
)

_LOCATION_INTERNAL_MARKERS = (
    "searcharea", "searchmarker", "areahint", "nonmodalhint", "logictool",
    "noui", "placeholder", "knowlegetest", "knowledgetest", "trigger",
    "loretext", "deprecated", "_test_", "spawnpoint", "bossunlock",
    "biomeentry", "soul_location", "gemstation", "weaponlocation",
    "eyecolor", "credits",
)

_ACQUISITION_INTERNAL_MARKERS = (
    "cheat", "deprecated", "depricated", "placement_helper", "test_",
    "_test", "whitebox", "debug",
)

_ACQUISITION_REGIONS = (
    (("greenhill", "grassland"), "Springlands"),
    (("deepforest", "deepwoods", "tall_trees"), "Revelwood"),
    (("steppes",), "Nomad Highlands"),
    (("desert",), "Kindlewastes"),
    (("wetland",), "Blackmire"),
    (("coldheights",), "Albaneve Summits"),
    (("ancientland",), "Cinder's Cradle"),
)

_LOCATION_TYPES = (
    ("hollowhall", "Hollow Hall"), ("nighttemple", "Night Temple"),
    ("ancientdungeon", "Ancient Vault"), ("dungeon", "Dungeon"),
    ("catacomb", "Catacomb"), ("crypt", "Crypt"), ("cave", "Cave"),
    ("suntemple", "Sun Temple"), ("flametemple", "Flame Temple"),
    ("hiddentemple", "Hidden Temple"), ("temple", "Temple"),
    ("elixirwell", "Elixir Well"), ("flameshrine", "Flame Shrine"),
    ("enemycamp", "Enemy Camp"),
    ("camp", "Camp"), ("mine", "Mine"), ("tower", "Tower"),
    ("town", "Town"), ("village", "Village"), ("farm", "Farm"),
    ("outpost", "Outpost"), ("ruin", "Ruins"), ("well", "Well"),
)

_DUNGEON_TYPES = frozenset({
    "Hollow Hall", "Night Temple", "Ancient Vault", "Dungeon", "Catacomb",
    "Crypt", "Cave", "Sun Temple", "Hidden Temple",
})


def _rows(name: str) -> list[dict]:
    with (DATA_ROOT / name).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _optional_rows(name: str) -> list[dict]:
    path = DATA_ROOT / name
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _pipe_values(value: str) -> list[str]:
    return [part.strip() for part in str(value or "").split("|") if part.strip()]


def _skill_value(value: str, value_format: str) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value or "")
    shown = str(int(number)) if number.is_integer() else f"{number:g}"
    if value_format == "Percentage":
        return f"{shown}%"
    if value_format in {"Duration", "DurationMilliseconds"}:
        return f"{shown} seconds"
    return shown


@lru_cache(maxsize=1)
def _skill_value_facts() -> dict[str, list]:
    """Return verified values for the opaque mapped variants in this export."""
    return {
        row["skill_id"]: json.loads(row["replacements_json"])
        for row in _rows("skill-value-facts.csv")
    }


def _skill_replacement(value, prefix: str) -> tuple[str, list[str]]:
    rank_values = [str(part) for part in value] if isinstance(value, list) else []
    shown = rank_values[0] if rank_values else str(value)
    # The game stores reductions as negative modifiers, but its localized
    # sentence already says "reduced by". Showing both signs reverses the
    # player-facing meaning ("reduced by -10%").
    if re.search(r"reduced by\s*$", prefix, flags=re.I):
        shown = shown.removeprefix("-")
        rank_values = [part.removeprefix("-") for part in rank_values]
    return shown, rank_values


_SKILL_RANK_VALUE_LABELS = {
    "3242233909": ("Trigger chance", "Reflected damage"),
    "3005573120": ("Critical Strike chance", "Critical Strike damage"),
    "1813568515": ("Aura radius", "Fire damage per Intelligence per second"),
    "521283386": ("Dexterity and Endurance", "Stamina regeneration"),
    "882997635": ("Sprint speed", "Stamina-cost reduction"),
    "220208207": ("Effect radius", "Mana restored"),
    "3901216476": ("Trigger chance", "Maximum Mana restored"),
}


def _skill_description(raw: dict) -> str:
    # The full game description explains what the skill affects.  The old
    # implementation preferred the terse per-level label, which reduced
    # Opportunity to the meaningless "... damage per level" fragment.
    text = raw.get("description") or raw.get("per_level_description") or ""
    headings = (
        "Block Breaker", "Blood Rage", "Charge", "Focus", "Overpower",
        "Parry", "Rested", "Skillshot", "Time in the Shroud",
    )
    text = re.sub(
        rf"<b>\s*({'|'.join(headings)})\s*</b>\s*<br\s*/?>",
        r"\1: ", text, flags=re.I,
    )
    text = re.sub(
        rf"\s{{2,}}<b>\s*({'|'.join(headings)})\s*</b>\s+",
        lambda match: f". {match.group(1)}: ",
        text,
        flags=re.I,
    )
    text = re.sub(r"<br\s*/?>", ". ", text, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    exported = _pipe_values(raw.get("ui_values", ""))
    formats = _pipe_values(raw.get("ui_value_formats", ""))
    facts = _skill_value_facts().get(raw.get("skill_id", ""), [])
    values = exported or facts
    rank_summaries = []
    for index, value in enumerate(values):
        marker = text.find("%k")
        if marker < 0:
            break
        if exported:
            replacement = _skill_value(
                value, formats[index] if index < len(formats) else "",
            )
            ranks = []
        else:
            replacement, ranks = _skill_replacement(value, text[:marker])
            unit_match = re.match(
                r"\s*(seconds?|minutes?|meters?|Mana|Stamina|Health|"
                r"durability|Experience Points|Fishing Endurance)\b",
                text[marker + 2:], flags=re.I,
            )
            unit = unit_match.group(1) if unit_match else ""
        text = text[:marker] + replacement + text[marker + 2:]
        if ranks:
            rank_summaries.append((ranks, unit))
    text = text.replace("%%", "%")
    text = re.sub(r"\bthe (\[[^\]]+\])", r"\1", text, flags=re.I)
    text = re.sub(r"\ba (8(?:\.\d+)?%)", r"an \1", text, flags=re.I)
    text = re.sub(r"(?<=\d)\s+-\s+(?=\d)", "–", text)
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(
        r"(?<![\d.])\b1 (seconds|minutes|meters)\b",
        lambda match: f"1 {match.group(1)[:-1]}",
        text,
    )
    # A future game update can introduce a new mapped variant before our next
    # value-data refresh. State that gap plainly instead of manufacturing the
    # old "listed rank value" filler.
    text = text.replace("%k", "[value unavailable]")
    if rank_summaries:
        rank_count = max(len(values) for values, _ in rank_summaries)
        if len(rank_summaries) == 1:
            values, unit = rank_summaries[0]
            summary = " / ".join(values) + (f" {unit}" if unit else "")
        else:
            labels = _SKILL_RANK_VALUE_LABELS.get(raw.get("skill_id", ""), ())
            summary = "; ".join(
                f"{labels[index - 1] if index <= len(labels) else f'Effect {index}'}: "
                f"{' / '.join(values)}{f' {unit}' if unit else ''}"
                for index, (values, unit) in enumerate(rank_summaries, start=1)
            )
        text = f"{text} Ranks 1–{rank_count}: {summary}."
    return " ".join(text.split())


def _humanize(value: str) -> str:
    value = _CAMEL_RE.sub(" ", str(value or "").strip("_"))
    tokens = [part for part in _TOKEN_RE.split(value) if part]
    while tokens and tokens[0].casefold() in _DROP_WORDS:
        tokens.pop(0)
    filtered = [
        part for part in tokens
        if not _TIER_RE.match(part) and not _RARITY_CODE_RE.match(part)
    ]
    if not filtered:
        filtered = tokens
    if filtered and filtered[-1].casefold() == "improved":
        filtered.insert(0, filtered.pop())
    text = " ".join(filtered).strip()
    text = re.sub(r"\b(\d+) h\b", r"\1H", text, flags=re.I)
    text = text.title() if text else "Unknown record"
    text = re.sub(r"^(?:8K\s+)?Lore Text\s+", "", text, flags=re.I)
    map_piece = re.fullmatch(
        r"Map Piece Community Quest (\d{4}) \d+ (.+)", text, flags=re.I,
    )
    if map_piece:
        text = f"Community Quest Map Piece — {map_piece.group(2)} ({map_piece.group(1)})"
    bard_song = re.fullmatch(r"Scroll Bard Song 0*(\d+)", text, flags=re.I)
    if bard_song:
        text = f"Bard Song {bard_song.group(1)}"
    bard_unlock = re.fullmatch(
        r"Scroll Bard Song (.+) Unlocked", text, flags=re.I,
    )
    if bard_unlock:
        text = f"Bard Song — {bard_unlock.group(1)}"
    text = re.sub(r"^Open Book Item$", "Open Book", text, flags=re.I)
    text = re.sub(
        r"^Treasure Map Completed Community Quest (\d{4})$",
        r"Completed Community Quest Treasure Map (\1)", text, flags=re.I,
    )
    for source, replacement in (
        ("Aoe", "AoE"), ("Cny", "CNY"), ("Npc", "NPC"),
        ("Ui", "UI"), ("Vfx", "VFX"), ("Fibre", "Fiber"),
    ):
        text = re.sub(rf"\b{source}\b", replacement, text)
    return text


def _display_label(localized_name: str, source_name: str) -> str:
    """Prefer exported game localization; safely humanize server identifiers."""
    localized = html.unescape(re.sub(
        r"<[^>]+>", "", str(localized_name or ""), flags=re.I,
    ))
    localized = " ".join(localized.split())
    source = str(source_name or "").strip()
    if localized and localized.casefold() != source.casefold() and "_" not in localized:
        return localized
    return _humanize(source or localized)


def _clean_game_text(value: str) -> str:
    """Turn localized game markup into readable, safe player-facing text."""
    # Some exports contain literal game tags while others contain the same
    # tags entity-encoded. Decode first, remove markup, then decode ordinary
    # entities such as apostrophes and ampersands.
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", "", text, flags=re.I)
    text = html.unescape(text)
    return " ".join(text.split())


def _display_type(value: str) -> str:
    return _DISPLAY_TYPES.get(value, _humanize(value))


def _item_display_label(row: dict) -> str:
    """Keep unlocalized equipment variants distinct without engine jargon."""
    localized = " ".join(str(row.get("name") or "").split())
    source = str(row.get("debug_name") or "").strip()
    label = _display_label(localized, source)
    has_real_localization = (
        bool(localized)
        and localized.casefold() != source.casefold()
        and "_" not in localized
    )
    if row.get("category") == "Weapons" and not has_real_localization:
        tier = re.search(r"(?:^|_)T([1-7])(?:-|_|$)", source, flags=re.I)
        region = _ITEM_TIER_REGIONS.get(tier.group(1)) if tier else None
        if region:
            label = f"{label} — {region}"
    return label


def _disambiguate_weapon_labels(items: list[dict]) -> None:
    """Give same-named crafted tiers and scaling drops distinct public names."""
    groups = defaultdict(list)
    for item in items:
        if item.get("category") == "Weapons" and item.get("is_player_facing"):
            groups[item["label"].casefold()].append(item)

    for variants in groups.values():
        if len(variants) < 2:
            continue
        for item in variants:
            original_route_key = item["route_key"]
            source = item.get("debug_name", "")
            tier = re.search(r"(?:^|_)T([1-7])(?:-|_|$)", source, flags=re.I)
            region = _ITEM_TIER_REGIONS.get(tier.group(1)) if tier else None
            if source.casefold().startswith("craft_"):
                qualifier = f"{region} craft" if region else "Crafted"
            elif _int(item.get("min_level")) != _int(item.get("max_level")):
                qualifier = "Scaling loot"
            elif region:
                qualifier = region
            else:
                qualifier = " ".join(filter(None, (
                    item.get("rarity"),
                    f"level {item.get('max_level')}" if item.get("max_level") else "",
                ))) or item["stable_id"][:8]
            item["label"] = f"{item['label']} — {qualifier}"
            item["route_key"] = _route_key(item["label"], item["stable_id"])
            item.setdefault("route_aliases", []).append(original_route_key)


def _disambiguate_equipment_labels(items: list[dict]) -> None:
    """Distinguish fixed armor pieces from their selectable scaling versions."""
    groups = defaultdict(list)
    for item in items:
        if item.get("equipment_profile") and item.get("is_player_facing"):
            groups[item["label"].casefold()].append(item)
    for variants in groups.values():
        if len(variants) < 2:
            continue
        for item in variants:
            original_route_key = item["route_key"]
            source = item.get("debug_name", "")
            tier = re.search(r"(?:^|_)T([1-7])(?:-|_|$)", source, flags=re.I)
            region = _ITEM_TIER_REGIONS.get(tier.group(1)) if tier else None
            if (item.get("loot_profile") or {}).get("is_random_roll"):
                qualifier = "Scaling loot"
            elif source.casefold().startswith("craft_"):
                qualifier = f"{region} craft" if region else "Crafted"
            elif region:
                qualifier = region
            else:
                qualifier = " ".join(filter(None, (
                    item.get("rarity"),
                    f"level {item.get('max_level')}" if item.get("max_level") else "",
                ))) or item["stable_id"][:8]
            item["label"] = f"{item['label']} — {qualifier}"
            item["route_key"] = _route_key(item["label"], item["stable_id"])
            item.setdefault("route_aliases", []).append(original_route_key)


def _is_player_facing_item(row: dict) -> bool:
    """Exclude confirmed engine helpers and broken/deprecated registry entries."""
    name = str(row.get("debug_name") or "").strip().casefold()
    if row.get("category") == "Customization":
        return False
    if name.startswith(_INTERNAL_ITEM_PREFIXES):
        return False
    padded = f"_{name.strip('_')}_"
    return not any(marker in padded for marker in _INTERNAL_ITEM_MARKERS)


def _route_key(label: str, stable_id: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", label.casefold()).strip("-")[:80]
    suffix = re.sub(r"[^a-z0-9]", "", stable_id.casefold())[:10]
    return f"{slug or 'record'}-{suffix}"


def _int(value, default=0):
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default


def _float(value, default=0.0):
    try:
        return float(value or default)
    except (TypeError, ValueError):
        return default


def _json(value, default=None):
    try:
        return json.loads(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _json_scalar(value, default=0):
    decoded = _json(value, default)
    if isinstance(decoded, dict):
        decoded = decoded.get("value", default)
    return decoded


def _bool(value):
    return str(value or "").strip().casefold() in {"1", "true", "yes"}


def _number_list(value: str) -> list[float]:
    values = []
    for part in str(value or "").split("|"):
        try:
            values.append(float(part))
        except (TypeError, ValueError):
            pass
    return values


def _display_number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}".rstrip("0").rstrip(".")


def _armor_distribution_display(values: dict) -> list[dict]:
    """Format exported armor shares without exposing binary float noise."""
    result = []
    for damage_type, raw_value in (values or {}).items():
        try:
            share = float(raw_value)
        except (TypeError, ValueError):
            continue
        result.append({
            "damage_type": damage_type,
            "value": share,
            "display": f"{_display_number(share * 100)}%",
        })
    return result


_PERK_DAMAGE_LABELS = {
    "Blunt": "Blunt Damage",
    "Cut": "Cutting Damage",
    "Fire": "Fire Damage",
    "Fog": "Shroud Damage",
    "Ice": "Ice Damage",
    "Lightning": "Lightning Damage",
    "Pierce": "Piercing Damage",
    "Poison": "Poison Damage",
}

_PERK_ARMOR_LABELS = {
    "Blunt": "blunt",
    "Cut": "cutting",
    "Fire": "fire",
    "Fog": "Shroud",
    "Ice": "ice",
    "Lightning": "lightning",
    "Pierce": "piercing",
    "Poison": "poison",
}


def _perk_record(raw: dict) -> dict:
    """Project one exported weapon perk without inventing missing values."""
    debug_name = str(raw.get("debug_name") or "")
    damage_match = re.fullmatch(r"Perk_Damage_([A-Za-z]+)", debug_name)
    damage_label = _PERK_DAMAGE_LABELS.get(damage_match.group(1), "") if damage_match else ""
    armor_match = re.fullmatch(r"Perk_Armor_([A-Za-z]+)", debug_name)
    armor_channel = _PERK_ARMOR_LABELS.get(armor_match.group(1), "") if armor_match else ""
    label = damage_label or _display_label(raw.get("name", ""), debug_name)
    description = _clean_game_text(raw.get("description", ""))
    values = _pipe_values(raw.get("ui_values", ""))
    formats = _pipe_values(raw.get("ui_value_formats", ""))
    shown_values = []
    for index, value in enumerate(values):
        try:
            number = float(value)
        except (TypeError, ValueError):
            shown_values.append(value)
            continue
        shown = _display_number(abs(number))
        suffix = "%" if index < len(formats) and formats[index] == "Percentage" else ""
        sign = "+" if number > 0 else ("−" if number < 0 else "")
        shown_values.append(f"{sign}{shown}{suffix}")
    if description:
        effect = description
        if shown_values and not any(value.lstrip("+−") in description for value in shown_values):
            effect = f"{effect} ({', '.join(shown_values)})"
    elif damage_label:
        # Export 117 identifies the damage channel but does not expose its
        # numeric distribution. Keep the useful fact and do not guess a value.
        effect = f"Adds {damage_label.casefold()}."
    elif armor_channel:
        effect = f"Increases armor against {armor_channel} damage."
    elif shown_values:
        effect = f"{', '.join(shown_values)} {label}."
    else:
        effect = f"Grants {label}."
    return {
        "perk_ref": raw.get("perk_ref", ""),
        "label": label,
        "effect": effect,
        "description": description,
        "values": shown_values,
        "icon_ref": raw.get("icon_ref", ""),
        "debug_name": debug_name,
    }


def _weapon_perks_by_item() -> dict[tuple[str, str], list[dict]]:
    perks = {
        (row.get("perk_ref", ""), row.get("part", "0")): _perk_record(row)
        for row in _optional_rows("perks.csv")
    }
    result = defaultdict(list)
    for assignment in _optional_rows("item-perks.csv"):
        key = (assignment.get("perk_ref", ""), "0")
        perk = perks.get(key)
        if not perk:
            continue
        record = dict(perk)
        record["position"] = _int(assignment.get("upgrade_position"), 0)
        result[(assignment.get("item_guid", ""), assignment.get("item_part", "0"))].append(record)
    for chain in result.values():
        chain.sort(key=lambda row: row["position"])
    return dict(result)


def _equipment_perks_by_item() -> dict[tuple[str, str], list[dict]]:
    """Resolve the five exported equipment perk references for each item."""
    perks = {
        (row.get("perk_ref", ""), row.get("part", "0")): _perk_record(row)
        for row in _optional_rows("perks.csv")
    }
    result = {}
    for assignment in _optional_rows("equipment-perk-values.csv"):
        if assignment.get("status") != "exported":
            continue
        if assignment.get("field_name") != "perkReferences":
            continue
        item_key = (
            assignment.get("item_guid", ""),
            assignment.get("item_part", "0"),
        )
        chain = []
        references = _json(assignment.get("field_value", ""), [])
        if not isinstance(references, list):
            references = []
        for position, perk_ref in enumerate(references, start=1):
            if perk_ref in (None, "", "00000000-0000-0000-0000-000000000000"):
                continue
            perk = perks.get((str(perk_ref), "0"))
            if not perk:
                continue
            record = dict(perk)
            record["position"] = position
            chain.append(record)
        result[item_key] = chain
    return result


def _weapon_family(source: str, fallback: str = "Weapon") -> str:
    """Return the player-facing weapon family encoded in the item name."""
    value = str(source or "").casefold()
    for token, label in (
        ("greataxe", "Two-handed axe"), ("greatsword", "Greatsword"),
        ("dagger", "Daggers"), ("bow", "Bow"), ("wand", "Wand"),
        ("staff", "Staff"), ("sword", "One-handed sword"),
        ("axe", "One-handed axe"), ("mace", "One-handed club"),
        ("hammer", "One-handed club"), ("torch", "Torch"),
        ("grenade", "Throwable"), ("bomb", "Throwable"),
        ("pheromone", "Throwable"), ("snowball", "Throwable"),
        ("summoning_vessel", "Throwable"),
    ):
        if token in value:
            return label
    return fallback


def _weapon_damage(level: int, damage_modifier: float, speed_modifier: float) -> int:
    """Calculate the vanilla tooltip's pre-perk base weapon damage."""
    return math.floor(
        math.floor(10 + 1.5 * max(0, level))
        * max(0, speed_modifier)
        * max(0, damage_modifier)
    )


def _random_equipment_profile(row: dict, random_loot: dict | None) -> dict | None:
    """Return selectable drop ranges for real equipment shuffle bags."""
    shufflebag_type = str((random_loot or {}).get("shufflebag_type") or "")
    if shufflebag_type not in {"Weapon", "Shield", "Armor", "Ring"}:
        return None
    rarity_order = list(WEAPON_RARITY_UPGRADES)
    rarities = [
        value for value in _json((random_loot or {}).get("rarities"), [])
        if value in WEAPON_RARITY_UPGRADES
    ]
    # Several non-weapon shuffle bags export the base rarity separately from
    # their override list. Merge it back so Rare armor/shields are not omitted.
    base_rarity = row.get("rarity") or "Common"
    if base_rarity in WEAPON_RARITY_UPGRADES:
        rarities.append(base_rarity)
    rarities = [value for value in rarity_order if value in set(rarities)]
    minimum = max(1, _int(row.get("min_level"), 1))
    exported_maximum = max(minimum, _int(row.get("max_level"), minimum))
    maximum = min(exported_maximum, MAX_PLAYER_LEVEL)
    return {
        "kind": shufflebag_type,
        "rarities": rarities or [base_rarity],
        "level_min": minimum,
        "level_max": maximum,
        "is_random_roll": True,
    }


def _weapon_profile(row: dict, random_loot: dict | None) -> dict | None:
    if row.get("category") != "Weapons" or row.get("equipment_slot") not in {
        "MeleeWeapon", "MidRangeWeapon", "RangeWeapon",
    }:
        return None
    minimum = max(1, _int(row.get("min_level"), 1))
    exported_maximum = max(minimum, _int(row.get("max_level"), minimum))
    damage_modifier = max(0, _float(row.get("damage_modifier"), 1))
    speed_modifier = max(0, _float(row.get("speed_modifier"), 1))
    is_random_roll = bool(random_loot and random_loot.get("shufflebag_type") == "Weapon")
    # Scaling loot drops at the player/world level. In 1.0 that stops at 50;
    # the exported level-55 ceiling is reached through up to five weapon
    # enhancements, not by finding an unupgraded level-55 weapon.
    maximum = min(exported_maximum, MAX_PLAYER_LEVEL) if is_random_roll else exported_maximum
    rarities = _json((random_loot or {}).get("rarities"), []) if is_random_roll else []
    rarities = [value for value in rarities if value in WEAPON_RARITY_UPGRADES]
    if is_random_roll and row.get("rarity") in WEAPON_RARITY_UPGRADES:
        rarities.append(row["rarity"])
        rarities = [
            value for value in WEAPON_RARITY_UPGRADES
            if value in set(rarities)
        ]
    if not rarities:
        rarities = [row.get("rarity") or "Common"]
    family = _weapon_family(
        row.get("debug_name"),
        _display_type((random_loot or {}).get("weapon_category") or "Weapon"),
    )
    if speed_modifier < .85:
        tempo = "Fast"
    elif speed_modifier > 1.05:
        tempo = "Deliberate"
    else:
        tempo = "Standard"
    return {
        "family": family,
        "is_random_roll": is_random_roll,
        "rarities": rarities,
        "rarity_options": [
            {"value": value, "upgrade_cap": WEAPON_RARITY_UPGRADES[value]}
            for value in rarities
        ],
        "rarity_display": f"{rarities[0]}–{rarities[-1]}" if len(rarities) > 1 else rarities[0],
        "level_min": minimum,
        "level_max": maximum,
        "level_options": list(range(minimum, maximum + 1)),
        "damage_modifier": damage_modifier,
        "damage_modifier_display": f"{_display_number(damage_modifier)}×",
        "speed_modifier": speed_modifier,
        "speed_modifier_display": f"{_display_number(speed_modifier)}×",
        "tempo": tempo,
        "base_damage_min": _weapon_damage(minimum, damage_modifier, speed_modifier),
        "base_damage_max": _weapon_damage(maximum, damage_modifier, speed_modifier),
        "base_damage_range_display": (
            str(_weapon_damage(minimum, damage_modifier, speed_modifier))
            if minimum == maximum else
            f"{_weapon_damage(minimum, damage_modifier, speed_modifier)}–{_weapon_damage(maximum, damage_modifier, speed_modifier)}"
        ),
        "class_alignment": (
            (random_loot or {}).get("class_alignment")
            if (random_loot or {}).get("class_alignment") not in (None, "", "None")
            else ""
        ),
    }


_EQUIPMENT_SLOT_LABELS = {
    "Shield": "Shield",
    "Armour_Head": "Head armor",
    "Armour_UpperBody": "Chest armor",
    "Armour_Arms": "Gloves",
    "Armour_LowerBody": "Trousers",
    "Armour_Feet": "Boots",
    "Armour_Ring": "Ring",
}


def _equipment_profile(row: dict, loot_profile: dict | None) -> dict | None:
    """Expose selectable armor, shield, and ring versions without guessing perks."""
    slot = row.get("equipment_slot") or ""
    if slot not in _EQUIPMENT_SLOT_LABELS:
        return None
    minimum = max(1, _int((loot_profile or {}).get("level_min") or row.get("min_level"), 1))
    exported_maximum = max(minimum, _int((loot_profile or {}).get("level_max") or row.get("max_level"), minimum))
    maximum = min(exported_maximum, MAX_PLAYER_LEVEL) if (loot_profile or {}).get("is_random_roll") else exported_maximum
    rarities = list((loot_profile or {}).get("rarities") or [row.get("rarity") or "Common"])
    rarities = [value for value in WEAPON_RARITY_UPGRADES if value in set(rarities)] or [row.get("rarity") or "Common"]
    return {
        "slot": slot,
        "slot_label": _EQUIPMENT_SLOT_LABELS[slot],
        "kind": (loot_profile or {}).get("kind") or ("Shield" if slot == "Shield" else "Ring" if slot == "Armour_Ring" else "Armor"),
        "is_random_roll": bool((loot_profile or {}).get("is_random_roll")),
        "rarities": rarities,
        "rarity_options": [
            {"value": value, "upgrade_cap": WEAPON_RARITY_UPGRADES[value]}
            for value in rarities
        ],
        "rarity_display": f"{rarities[0]}–{rarities[-1]}" if len(rarities) > 1 else rarities[0],
        "level_min": minimum,
        "level_max": maximum,
        "level_options": list(range(minimum, maximum + 1)),
        "armor_values": dict(row.get("armor_values") or {}),
        "armor_distribution": _armor_distribution_display(row.get("armor_values") or {}),
        "block_quality": _float(row.get("block_quality")) if row.get("has_block") else 0,
        "class_alignment": row.get("class_alignment") or "",
    }


def select_weapon_roll(record: dict, *, level=None, rarity="", upgrade=None) -> dict:
    """Resolve a bounded player-selected roll for a weapon detail page."""
    profile = record.get("weapon_profile") or {}
    minimum = int(profile.get("level_min") or 1)
    maximum = int(profile.get("level_max") or minimum)
    try:
        selected_level = int(level)
    except (TypeError, ValueError):
        selected_level = minimum
    selected_level = max(minimum, min(maximum, selected_level))
    rarities = profile.get("rarities") or [record.get("rarity") or "Common"]
    selected_rarity = rarity if rarity in rarities else (
        record.get("rarity") if record.get("rarity") in rarities else rarities[0]
    )
    rarity_cap = WEAPON_RARITY_UPGRADES.get(selected_rarity, 0)
    level_ceiling = MAX_EQUIPMENT_LEVEL
    available_upgrades = max(0, min(rarity_cap, level_ceiling - selected_level))
    try:
        selected_upgrade = int(upgrade)
    except (TypeError, ValueError):
        selected_upgrade = 0
    selected_upgrade = max(0, min(available_upgrades, selected_upgrade))
    effective_level = selected_level + selected_upgrade
    damage = _weapon_damage(
        effective_level,
        float(profile.get("damage_modifier") or 0),
        float(profile.get("speed_modifier") or 0),
    )
    starting_damage = _weapon_damage(
        selected_level,
        float(profile.get("damage_modifier") or 0),
        float(profile.get("speed_modifier") or 0),
    )
    perk_slots = []
    for perk in record.get("weapon_perks") or ():
        slot = dict(perk)
        slot["is_available"] = slot["position"] <= rarity_cap
        slot["is_unlocked"] = slot["position"] <= selected_upgrade
        perk_slots.append(slot)
    return {
        "level": selected_level,
        "rarity": selected_rarity,
        "upgrade": selected_upgrade,
        "upgrade_cap": rarity_cap,
        "available_upgrades": available_upgrades,
        "upgrade_options": list(range(available_upgrades + 1)),
        "upgrade_choices": list(range(max(WEAPON_RARITY_UPGRADES.values()) + 1)),
        "effective_level": effective_level,
        "base_damage": damage,
        "starting_damage": starting_damage,
        "upgrade_damage_gain": damage - starting_damage,
        "capped_by_item_range": available_upgrades < rarity_cap,
        "perk_slots": perk_slots,
    }


def select_equipment_roll(record: dict, *, level=None, rarity="", upgrade=None) -> dict:
    """Resolve a bounded armor/shield/ring selection from exported ranges."""
    profile = record.get("equipment_profile") or {}
    minimum = int(profile.get("level_min") or 1)
    maximum = int(profile.get("level_max") or minimum)
    try:
        selected_level = int(level)
    except (TypeError, ValueError):
        selected_level = minimum
    selected_level = max(minimum, min(maximum, selected_level))
    rarities = profile.get("rarities") or [record.get("rarity") or "Common"]
    selected_rarity = rarity if rarity in rarities else (
        record.get("rarity") if record.get("rarity") in rarities else rarities[0]
    )
    rarity_cap = WEAPON_RARITY_UPGRADES.get(selected_rarity, 0)
    available_upgrades = max(0, min(rarity_cap, MAX_EQUIPMENT_LEVEL - selected_level))
    try:
        selected_upgrade = int(upgrade)
    except (TypeError, ValueError):
        selected_upgrade = 0
    selected_upgrade = max(0, min(available_upgrades, selected_upgrade))
    perk_slots = []
    for perk in record.get("equipment_perks") or ():
        slot = dict(perk)
        slot["is_available"] = slot["position"] <= rarity_cap
        slot["is_unlocked"] = slot["position"] <= selected_upgrade
        perk_slots.append(slot)
    return {
        "level": selected_level,
        "rarity": selected_rarity,
        "upgrade": selected_upgrade,
        "upgrade_cap": rarity_cap,
        "available_upgrades": available_upgrades,
        "upgrade_choices": list(range(max(WEAPON_RARITY_UPGRADES.values()) + 1)),
        "effective_level": selected_level + selected_upgrade,
        "armor_values": profile.get("armor_values") or {},
        "armor_distribution": profile.get("armor_distribution") or [],
        "block_quality": profile.get("block_quality") or 0,
        "perk_slots": perk_slots,
        "perk_data_exported": bool(record.get("equipment_perk_data_exported")),
    }


def _enemy_combat_profile(raw: dict, is_boss: bool) -> dict:
    levels = _number_list(raw.get("level_values"))
    health = _number_list(raw.get("health_values"))
    stamina = _number_list(raw.get("stamina_values"))
    damage = _number_list(raw.get("damage_modifier_values"))
    susceptibility = _number_list(raw.get("susceptibility_values"))

    damage_types = (
        (2, "Cutting"), (3, "Piercing"), (4, "Blunt"),
        (8, "Poison"), (15, "Fire"), (16, "Shroud"),
        (17, "Ice"), (18, "Lightning"),
    )
    multipliers = []
    for index, label in damage_types:
        if index >= len(susceptibility):
            continue
        value = susceptibility[index]
        multipliers.append({
            "name": label,
            "value": value,
            "display": "Immune" if value == 0 else f"{_display_number(value)}×",
        })

    damage_modifier = damage[1] if len(damage) > 1 else None
    level_min = int(levels[0]) if levels else None
    level_max = int(levels[1]) if len(levels) > 1 else level_min
    stamina_base = max((stamina[index] for index in (0, 6) if index < len(stamina)), default=0)
    health_is_runtime_scaled = bool(health) and not any(health)
    server_health = SHROUDQUEST_COMBAT_SETTINGS["boss_health" if is_boss else "enemy_health"]
    server_damage = SHROUDQUEST_COMBAT_SETTINGS["boss_damage" if is_boss else "enemy_damage"]
    server_stamina = 1.0 if is_boss else SHROUDQUEST_COMBAT_SETTINGS["enemy_stamina"]
    health_per_player = float(raw.get("health_per_extra_player") or 0)
    damage_per_player = float(raw.get("damage_per_extra_player") or 0)

    return {
        "faction": raw.get("faction") or "",
        "level_min": level_min,
        "level_max": level_max,
        "level_display": (
            f"{level_min}–{level_max}" if level_min is not None and level_max != level_min
            else str(level_min or "Varies")
        ),
        "health_display": "Scales with level" if health_is_runtime_scaled else (
            _display_number(max(health)) if health else "Varies by level"
        ),
        "damage_modifier": damage_modifier,
        "damage_display": (
            f"{_display_number(damage_modifier)}× base" if damage_modifier is not None
            else "Attack-specific"
        ),
        "stamina": stamina_base or None,
        "susceptibilities": multipliers,
        "weaknesses": [value for value in multipliers if value["value"] > 1],
        "resistances": [value for value in multipliers if value["value"] < 1],
        "server_health_factor": server_health,
        "server_health_display": f"{_display_number(server_health * 100)}%",
        "server_damage_factor": server_damage,
        "server_damage_display": f"{_display_number(server_damage * 100)}%",
        "server_stamina_factor": server_stamina,
        "server_stamina_display": f"{_display_number(server_stamina * 100)}%",
        "health_per_extra_player": health_per_player,
        "health_per_extra_player_display": (
            f"+{_display_number(health_per_player * 100)}% per additional player"
            if health_per_player else "No additional party scaling"
        ),
        "damage_per_extra_player": damage_per_player,
        "damage_per_extra_player_display": (
            f"+{_display_number(damage_per_player * 100)}% per additional player"
            if damage_per_player else "No additional party scaling"
        ),
        "minimum_players": _int(raw.get("minimum_players")),
        "health_per_level": float(raw.get("health_per_level") or 0),
        "stamina_per_level": float(raw.get("stamina_per_level") or 0),
    }


def _item_bucket(row: dict) -> set[str]:
    debug = row["debug_name"].casefold()
    category = row["category"]
    result = {"items"}
    if category == "Weapons" and not debug.startswith(("testitem_", "philipp_")) and row.get("equipment_slot") in {
        "MeleeWeapon", "MidRangeWeapon", "RangeWeapon",
    }:
        result.add("weapons")
    if category == "Equipment" and (
        debug.startswith("armor_") or any(word in debug for word in ("shield", "ring"))
    ):
        result.add("armor")
    if category == "Ammunition":
        result.add("spells" if "spell" in debug else "ammo")
    if category == "Materials":
        result.add("materials")
    if category == "Consumables":
        result.add("consumables")
    if category in {"BuildTools", "Blueprints", "ColorPalette"}:
        result.add("building")
    return result


def _duration_display(nanoseconds: int) -> str:
    """Render the engine's nanosecond duration as a player-facing time."""
    if nanoseconds <= 0:
        return "Immediate"
    seconds = nanoseconds / 1_000_000_000
    if seconds < 60:
        return f"{seconds:g} seconds"
    minutes = seconds / 60
    if minutes < 60:
        return f"{minutes:g} minutes"
    hours = minutes / 60
    return f"{hours:g} hours"


def _recipe_purpose(recipe: dict) -> str:
    outputs = [value.get("item") for value in recipe.get("outputs", ())]
    outputs = [item for item in outputs if item]
    if not outputs:
        return "Produces the listed result for use in crafting or progression."

    primary = outputs[0]
    description = _clean_game_text(primary.get("description", ""))
    display_type = primary.get("display_type", "item").casefold()
    downstream = len(recipe.get("output_uses", ()))
    if "spells" in primary.get("buckets", ()):
        lead = f"Craft {primary['label']} to use this spell with a Staff."
    elif display_type in {"building piece", "building blueprint", "building color"}:
        lead = f"Craft this to place or use {primary['label']} in your base."
    elif display_type == "material":
        lead = (
            f"Craft this component for {downstream} later recipes."
            if downstream else "Craft this material for building or later recipes."
        )
    elif display_type == "consumable":
        lead = f"Craft {primary['label']} as a usable supply."
    elif display_type in {"weapon", "equipment", "weapon upgrade"}:
        lead = f"Craft {primary['label']} to equip or improve your loadout."
    else:
        lead = f"Craft {primary['label']} for its listed gameplay use."
    return f"{lead} {description}".strip()


def _acquisition_source(template_name: str):
    """Describe an item-bearing entity without exposing its engine name."""
    lowered = str(template_name or "").casefold()
    if not lowered or any(marker in lowered for marker in _ACQUISITION_INTERNAL_MARKERS):
        return None
    regions = {
        label for tokens, label in _ACQUISITION_REGIONS
        if any(token in lowered for token in tokens)
    }
    if "plant_growth" in lowered or "seedling" in lowered:
        if "plantfibre_bush" in lowered or "berrybush" in lowered:
            description = "Grow Shrub or Berry Bush Seedlings and harvest the bushes."
        else:
            description = "Grow the matching seedling and harvest the mature plant."
        return "farming", "Farming", description, regions
    if lowered.startswith("scatter_loot_"):
        return (
            "gathering", "Gathering",
            "Harvest wild plants, shrubs, and other gatherable vegetation.",
            regions,
        )
    if lowered.startswith("lootcontainer_enemy_"):
        if "fogger_banshee" in lowered:
            return (
                "enemy_drop", "Fell Banshee drop",
                "Defeat and loot Fell Banshees. Elite Fell Banshees drop the larger amount.",
                regions,
            )
        if "scavenger" in lowered and "earlygame" in lowered:
            enemy_label = "early-game Scavengers"
        else:
            enemy_name = re.sub(
                r"^(?:lootcontainer_)?enemy_", "Enemy_", template_name,
                flags=re.I,
            )
            enemy_label = _enemy_label(enemy_name)
        return (
            "enemy_drop", "Enemy drop",
            f"Defeat and loot {enemy_label}.", regions,
        )
    if lowered.startswith("lootchest_"):
        return (
            "container", "Containers",
            "Search matching chests and material containers.", regions,
        )
    if lowered.startswith("lootpickup_"):
        if any(token in lowered for token in ("plantfiber", "plantfibre", "bush", "moss")):
            return (
                "gathering", "Gathering",
                "Harvest wild plants, shrubs, and other gatherable vegetation.",
                regions,
            )
        return (
            "world_pickup", "World pickup",
            "Collect it from matching resource pickups in the world.", regions,
        )
    if "bush" in lowered or "plant" in lowered:
        return (
            "gathering", "Gathering",
            "Harvest wild plants, shrubs, and other gatherable vegetation.",
            regions,
        )
    return (
        "world_source", "World source",
        "Collect it from an object or renewable source in the world.", regions,
    )


def _acquisition_methods() -> dict[str, list[dict]]:
    inventory_items = defaultdict(list)
    for row in _rows("acquisition-inventories.csv"):
        inventory_items[row["inventory_guid"]].append(row)

    methods = defaultdict(dict)

    def add(item_ref: str, source: dict, minimum, maximum):
        if not item_ref or item_ref == ZERO_GUID:
            return
        descriptor = _acquisition_source(source.get("template_name", ""))
        if not descriptor:
            return
        key, title, description, regions = descriptor
        entry = methods[item_ref].setdefault(key, {
            "kind": key,
            "title": title,
            "description": description,
            "regions": set(),
            "minimum": None,
            "maximum": None,
            "source_count": 0,
        })
        entry["regions"].update(regions)
        low, high = _int(minimum), _int(maximum)
        if low:
            entry["minimum"] = low if entry["minimum"] is None else min(entry["minimum"], low)
        if high:
            entry["maximum"] = high if entry["maximum"] is None else max(entry["maximum"], high)
        entry["source_count"] += 1

    for source in _rows("acquisition-sources.csv"):
        if source["source_type"] == "default_inventory":
            for item in inventory_items.get(source["inventory_ref"], []):
                add(item["item_ref"], source, item["count_min"], item["count_max"])
        elif source["source_type"] == "interaction_refill":
            add(source["item_ref"], source, source["count_min"], source["count_max"])

    quest_sources = defaultdict(set)
    for reward in _rows("quest-item-rewards.csv"):
        if reward["item_ref"] and reward["item_ref"] != ZERO_GUID:
            quest_sources[reward["item_ref"]].add(
                _humanize(reward["quest_source"] or "Quest")
            )
    for item_ref, sources in quest_sources.items():
        names = sorted(sources)
        methods[item_ref]["quest_reward"] = {
            "kind": "quest_reward",
            "title": "Quest reward",
            "description": f"Complete a quest from {', '.join(names)}.",
            "regions": set(),
            "minimum": None,
            "maximum": None,
            "source_count": len(names),
        }

    for source in _rows("terraforming-items.csv"):
        source_type = source["source_type"]
        if source_type == "terrain":
            key, title = "mining", "Mining"
            description = "Mine the matching terrain deposit with a pickaxe."
        else:
            key, title = "building_recovery", "Building material"
            description = "Mine or dismantle matching placed building blocks."
        entry = methods[source["item_ref"]].setdefault(key, {
            "kind": key,
            "title": title,
            "description": description,
            "regions": set(),
            "minimum": None,
            "maximum": None,
            "source_count": 0,
            "amount_override": "Yield depends on material",
        })
        entry["source_count"] += 1

    result = {}
    order = {value: index for index, value in enumerate((
        "gathering", "farming", "mining", "enemy_drop", "container",
        "world_pickup", "quest_reward", "building_recovery", "world_source",
    ))}
    for item_ref, grouped in methods.items():
        values = []
        for entry in grouped.values():
            entry["regions"] = sorted(entry["regions"])
            minimum, maximum = entry["minimum"], entry["maximum"]
            entry["amount_display"] = entry.get("amount_override") or (
                f"{minimum} each" if minimum and minimum == maximum
                else f"{minimum}–{maximum} each" if minimum and maximum
                else "Amount varies"
            )
            values.append(entry)
        result[item_ref] = sorted(values, key=lambda value: order[value["kind"]])
    return result


def _fallback_acquisition_method(item: dict) -> dict:
    """Give every public item an honest, player-facing acquisition answer."""
    hint = " ".join(str(item.get("acquisition_hint") or "").split())
    source = str(item.get("debug_name") or "")
    lowered = source.casefold()
    category = item.get("category") or ""

    if hint:
        hint_lower = hint.casefold()
        if "fishing" in hint_lower:
            title = "Fishing"
            description = "Catch it while fishing."
        elif "crafting" in hint_lower or any(profession in hint_lower for profession in (
            "alchemist", "ancient researcher", "blacksmith", "carpenter",
            "farmer", "hunter",
        )):
            title = "Crafting unlock"
            description = f"Unlock or craft it through: {hint}."
        elif "nighttime" in hint_lower:
            title = "Nighttime exploration"
            description = "Search for it while exploring Embervale at night."
        elif any(enemy in hint_lower for enemy in (
            "banshee", "boar", "construct", "critter", "cyclops", "enemy",
            "monstrosity", "scavenger", "stalker", "vukah",
        )):
            title = "Enemy drop"
            description = f"Defeat and loot the listed enemies: {hint}."
        else:
            title = "Exploration"
            description = f"Gather or find it while exploring {hint}."
        return {
            "kind": "game_hint",
            "title": title,
            "description": description,
            "regions": [],
            "minimum": None,
            "maximum": None,
            "source_count": 1,
            "amount_display": "Amount varies",
        }

    if "twitchdrop" in lowered or lowered.endswith("_twitch"):
        title = "Twitch Drop"
        description = (
            "This cosmetic was distributed through an Enshrouded Twitch Drops "
            "campaign and may not currently be available."
        )
    elif lowered.startswith("collection_"):
        title = "World collectible"
        description = "Find this collectible while exploring Embervale."
    elif lowered.startswith("animal_baby_"):
        title = "Animal breeding"
        description = "Raise matching livestock to obtain and place the baby animal."
    elif "trophy" in lowered and "prop_decoration" in lowered:
        title = "Trophy crafting"
        description = "Craft it using trophy materials looted from the matching enemy."
    elif "trophy" in lowered or lowered.endswith("_head"):
        title = "Enemy trophy"
        description = "Defeat the matching creature and loot its trophy."
    elif "enemy_" in lowered:
        title = "Enemy drop"
        description = "Defeat and loot the matching enemy that carries this equipment."
    elif any(marker in lowered for marker in ("_lore_", "ministory", "_unique_")):
        title = "Unique world loot"
        description = "Find it as unique loot while exploring its matching region or quest area."
    elif category in {"Weapons", "Equipment", "WeaponGem"}:
        title = "Equipment loot"
        description = "Find it in loot, a quest reward, or its matching equipment source."
    elif category == "Collectibles":
        title = "World collectible"
        description = "Find this collectible while exploring Embervale."
    elif category in {"Blueprints", "BuildTools", "ColorPalette"}:
        title = "Building unlock"
        description = "Unlock it through building progression, quests, or the matching craftsperson."
    elif category == "Materials":
        title = "Gathering"
        description = "Gather it from its matching resource, creature, or region."
    elif category == "Consumables" and "fish" in lowered:
        title = "Fishing"
        description = "Catch it while fishing in its matching region."
    elif category == "Consumables":
        title = "Crafting or loot"
        description = "Craft it after unlocking its recipe or find it as loot."
    elif category == "Ammunition":
        title = "Ammunition source"
        description = "Craft it after unlocking its recipe or obtain it from matching loot."
    else:
        title = "World unlock"
        description = "Obtain it through exploration, progression, or its matching activity."

    return {
        "kind": "availability",
        "title": title,
        "description": description,
        "regions": [],
        "minimum": None,
        "maximum": None,
        "source_count": 1,
        "amount_display": "Availability varies",
    }


def _is_enemy_template(name: str) -> bool:
    lowered = name.casefold()
    if not (lowered.startswith("enemy_") or lowered.startswith("boss_enemy_")):
        return False
    if lowered.startswith(("enemy_wildlife_", "enemy_companion_")):
        return False
    if any(value in lowered for value in _ENEMY_INTERNAL_MARKERS):
        return False
    return not lowered.endswith(("_add", "_sleep", "_hook"))


def _is_boss_template(name: str) -> bool:
    lowered = name.casefold()
    return (
        lowered.startswith("enemy_boss_")
        or lowered.startswith("boss_enemy_")
        or re.search(r"(?:^|_)boss(?:_|$)", lowered) is not None
        or "bosshealthbar" in lowered
        or lowered.endswith("_healthbar")
        or "_healthbar_" in lowered
    )


def _enemy_label(name: str) -> str:
    """Turn an entity template into the encounter name a player expects."""
    lowered = name.casefold()
    if "vorgoth" in lowered:
        return "Vorgoth"
    if "vukah_bigfoot" in lowered:
        return "Vukah Brawler"
    if "scavenger_heavy_mage_acid" in lowered or "scavenger_heavymage_hounds" in lowered:
        return "Scavenger Matron"
    if "scavenger_coldheights" in lowered and ("tyron" in lowered or "tyrant" in lowered):
        return "Scavenger Tyrant"
    if "heavy_fogger_monstrosity" in lowered:
        return "Fell Monstrosity"
    if "fogger_heavy" in lowered:
        return "Fell Thunderbrute"
    if "fog_predator" in lowered:
        return "Fell Sicklescythe"
    if "fog_critterqueen" in lowered:
        return "Fell Critter Queen"
    if "skeleton_heavy_cyclops" in lowered:
        return "Hollow Cyclops"
    if "wildbeast_wolf_heavy" in lowered:
        return "Direwolf"
    if "lizardpeopledrak" in lowered and "heavy" in lowered:
        return "Hydrak'Dal"
    if "fog_dragon" in lowered or "fogdragon" in lowered:
        return "Fog Dragon"
    if "skeletongiantlizard" in lowered or "skeleton_giantlizard" in lowered:
        return "Skeleton Giant Lizard"
    if "giantlizard" in lowered or "giant_lizard" in lowered:
        return "Giant Lizard"

    text = _CAMEL_RE.sub(" ", str(name or "").strip("_"))
    tokens = [token for token in re.split(r"[_\-\s]+", text) if token]
    tokens = [re.sub(r"(?<=[A-Za-z])0*\d+$", "", token) for token in tokens]
    ignored = {
        "enemy", "boss", "bossenemy", "critter", "wildlife", "animal",
        "modular", "phase1", "phase2", "phase3", "humanoid", "monstrosity",
        "midboss", "bosshealthbar", "healthbar", "variant", "hero",
    }
    tokens = [token for token in tokens if token.casefold() not in ignored]
    tokens = [token for token in tokens if token]
    return _humanize("_".join(tokens))


def _is_location_template(name: str) -> bool:
    lowered = name.casefold()
    label = "maplabel" in lowered or lowered.startswith("location_zone_")
    excluded = lowered.startswith("_npc_") or any(
        value in lowered for value in _LOCATION_INTERNAL_MARKERS
    )
    return label and not excluded


def _location_type(name: str) -> str:
    compact = re.sub(r"[^a-z]", "", name.casefold())
    return next(
        (label for token, label in _LOCATION_TYPES if token.replace(" ", "") in compact),
        "Location",
    )


def _location_label(name: str, location_type: str) -> str:
    """Remove map-script vocabulary while retaining useful place context."""
    public_name = re.sub(
        r"^(?:8k)?maplabel_|^location_zone_", "", str(name or ""), flags=re.I,
    )
    text = _CAMEL_RE.sub(" ", public_name.strip("_"))
    tokens = [token for token in re.split(r"[_\-\s]+", text) if token]
    ignored = {
        "8k", "map", "label", "location", "zone", "general", "generic",
        "building", "area", "found", "reward", "hint", "lore", "new",
        "for", "below", "above", "entry", "outlook", "locationzone", "name",
    }
    tokens = [token for token in tokens if token.casefold() not in ignored]
    tokens = [token for token in tokens if not token.isdigit()]
    if not tokens:
        return location_type
    label = _humanize("_".join(tokens))
    replacements = (
        (r"\bAncient Lands\b", "Cinder's Cradle"),
        (r"\bCold Heights\b", "Albaneve Summits"),
        (r"\bDeep ?Forest\b", "Revelwood"),
        (r"\bGrassland\b", "Springlands"),
        (r"\bSteppes\b", "Nomad Highlands"),
        (r"\bDesert\b", "Kindlewastes"),
        (r"\bWetlands\b", "Blackmire"),
        (r"\bEnemy Camp\b", "Camp"),
        (r"\bAncient Dungeon\b", "Ancient Vault"),
        (r"\bLibrabry\b", "Library"),
        (r"\bTwinf Flame\b", "Twin Flame"),
    )
    for pattern, replacement in replacements:
        label = re.sub(pattern, replacement, label, flags=re.I)
    return re.sub(r"\s+", " ", label).strip()


def _deduplicate_public_records(rows: list[dict]) -> list[dict]:
    """Collapse phases and duplicate markers into one public entry."""
    result = {}
    for row in rows:
        key = (row["label"].casefold(), row.get("location_type", ""))
        current = result.get(key)
        if current is None:
            current = dict(row)
            current["variants"] = [row["stable_id"]]
            result[key] = current
        else:
            current["variants"].append(row["stable_id"])
            current["spawns"] = [
                *(current.get("spawns") or []), *(row.get("spawns") or []),
            ]
    return list(result.values())


def _label_recipes_from_outputs(recipes: list[dict]) -> None:
    """Use crafted item names and ingredients instead of recipe identifiers."""
    grouped = defaultdict(list)
    for recipe in recipes:
        output_labels = []
        for value in recipe.get("outputs", ()):
            item = value.get("item")
            if item and item["label"] not in output_labels:
                output_labels.append(item["label"])
        if output_labels:
            recipe["label"] = " + ".join(output_labels[:2])
            if len(output_labels) > 2:
                recipe["label"] += " + more"
        grouped[recipe["label"].casefold()].append(recipe)

    for variants in grouped.values():
        if len(variants) < 2:
            continue
        qualifier_counts = Counter()
        qualifiers = []
        for recipe in variants:
            ingredients = []
            for value in recipe.get("ingredients", ()):
                item = value.get("item")
                label = item and item.get("label")
                if label and label not in ingredients:
                    ingredients.append(label)
            tier = re.search(
                r"(?:^|_)T([1-7])(?:-|_|$)", recipe.get("debug_name", ""), re.I,
            )
            region = _ITEM_TIER_REGIONS.get(tier.group(1)) if tier else None
            qualifier = " + ".join(ingredients[:2]) or region or "Alternate recipe"
            qualifier_counts[qualifier.casefold()] += 1
            qualifiers.append(qualifier)

        used = Counter()
        for recipe, qualifier in zip(variants, qualifiers):
            key = qualifier.casefold()
            used[key] += 1
            if qualifier_counts[key] > 1:
                qualifier = f"{qualifier} · method {used[key]}"
            recipe["label"] = f"{recipe['label']} — {qualifier}"

    for recipe in recipes:
        recipe["route_key"] = _route_key(recipe["label"], recipe["stable_id"])


def _base_record(
    kind: str, stable_id: str, source_name: str, localized_name: str = "",
) -> dict:
    label = _display_label(localized_name, source_name)
    return {
        "kind": kind,
        "stable_id": stable_id,
        "label": label,
        "source_name": source_name,
        "route_key": _route_key(label, stable_id),
    }


def _npc_records(recipes: list[dict]) -> list[dict]:
    recipes_by_workshop = defaultdict(list)
    for recipe in recipes:
        recipes_by_workshop[str(recipe.get("workshop_id") or "")].append(recipe)

    records = []

    def add(name, role, npc_type, location, assistant_for=""):
        role_data = _NPC_ROLE_DATA.get(role, {})
        stable_id = f"npc:{re.sub(r'[^a-z0-9]+', '-', name.casefold()).strip('-')}"
        record = _base_record("npc", stable_id, name, name)
        record["label"] = name
        record["route_key"] = _route_key(name, stable_id)
        record.update({
            "category": npc_type,
            "display_type": npc_type,
            "role": role,
            "location": location,
            "assistant_for": assistant_for,
            "services": list(role_data.get("services", ())),
            "stations": list(role_data.get("stations", ())),
            "recipes": list(recipes_by_workshop.get(role_data.get("workshop_id", ""), ())),
        })
        if npc_type == "Assistant":
            record["summary"] = (
                f"A {role.lower()} assistant who provides a second copy of "
                f"{assistant_for}'s crafting workshop for another base."
            )
        elif npc_type == "Villager":
            record["summary"] = (
                "A recruitable villager who helps populate a settlement and may "
                "offer personal quests, but does not provide a crafting workshop."
            )
            record["services"] = [
                "Adds another resident to your settlement.",
                "May provide personal quests and cosmetic rewards.",
                "Does not automate gathering, farming, or crafting.",
            ]
        else:
            record["summary"] = (
                f"Recruitable {role.lower()} who unlocks crafting, quests, and "
                "progression for your settlement."
            )
        records.append(record)

    for name, role, location in _NPC_CRAFTSPEOPLE:
        add(name, role, "Craftsperson", location)
    for name, role, location, assistant_for in _NPC_ASSISTANTS:
        add(name, role, "Assistant", location, assistant_for)
    for name in _NPC_VILLAGERS:
        add(name, "Villager", "Villager", "Rescued while exploring Embervale")
    return records


def _quest_records(
    item_by_guid: dict[str, dict], recipe_by_guid: dict[str, dict],
) -> tuple[list[dict], dict[str, list[dict]]]:
    """Build quest pages and their item/recipe relationships."""
    item_by_id = {row["item_id"]: row for row in item_by_guid.values()}
    recipe_by_id = {row["recipe_id"]: row for row in recipe_by_guid.values()}
    quest_rows = _rows("journal-quests.csv")
    known_quest_keys = {
        (row["registry_guid"], row["quest_id"]) for row in quest_rows
    }

    entries_by_quest = defaultdict(list)
    for raw in _rows("quest-entries.csv"):
        key = (raw["registry_guid"], raw["quest_id"])
        entries_by_quest[key].append({
            "position": _int(raw["position"]),
            "label": _clean_game_text(raw["name"]) or "Quest objective",
            "text": _clean_game_text(raw["text"]),
            "recommended_level": _int(raw["recommended_level"]),
        })
    for values in entries_by_quest.values():
        values.sort(key=lambda row: row["position"])

    rewards_by_quest = defaultdict(list)
    for raw in _rows("quest-item-rewards.csv"):
        item = item_by_guid.get(raw["item_ref"])
        if item and item not in rewards_by_quest[(raw["registry_guid"], raw["quest_id"])]:
            rewards_by_quest[(raw["registry_guid"], raw["quest_id"])].append(item)

    sets = {
        (raw["registry_guid"], raw["set_id"]): raw
        for raw in _rows("journal-item-sets.csv")
    }
    set_entries = defaultdict(list)
    for raw in _rows("journal-item-set-entries.csv"):
        set_entries[(raw["registry_guid"], raw["set_id"])].append(raw)
    set_reward_recipes = defaultdict(list)
    for raw in _rows("quest-recipe-rewards.csv"):
        recipe = recipe_by_id.get(raw["recipe_id"])
        if recipe:
            set_reward_recipes[(raw["registry_guid"], raw["set_id"])].append(recipe)

    unlocks_by_quest = defaultdict(list)
    collection_quests = {}
    for set_key, raw_set in sets.items():
        entries = set_entries.get(set_key, [])
        quest_ids = {row["quest_id"] for row in entries if row["quest_id"] not in ("", "0")}
        if not quest_ids:
            continue
        items = []
        recipes = list(set_reward_recipes.get(set_key, ()))
        for entry in entries:
            item = item_by_id.get(entry["item_id"])
            if item and item not in items:
                items.append(item)
            recipe = recipe_by_id.get(entry["recipe_id"])
            if recipe and recipe not in recipes:
                recipes.append(recipe)
        unlock = {
            "label": _clean_game_text(raw_set["set_name"]) or "Quest unlocks",
            "category": _clean_game_text(raw_set["category_name"]),
            "items": items,
            "recipes": recipes,
        }
        for quest_id in quest_ids:
            quest_key = (set_key[0], quest_id)
            unlocks_by_quest[quest_key].append(unlock)
            if quest_key not in known_quest_keys and set_reward_recipes.get(set_key):
                collection_quests[quest_key] = (raw_set, unlock)

    type_labels = {
        "Auto": "Automatic quest",
        "PlayerQuest": "Survivor quest",
        "WorldQuest": "World quest",
    }
    source_labels = {
        "AncientLands": "Cinder's Cradle",
        "ColdHeights": "Albaneve Summits",
        "Deepforest": "Revelwood",
        "Desert": "Kindlewastes",
        "Grassland": "Springlands",
        "None": "Embervale",
        "Steppes": "Nomad Highlands",
        "Wetlands": "Blackmire",
    }
    quests = []
    for raw in quest_rows:
        key = (raw["registry_guid"], raw["quest_id"])
        objectives = entries_by_quest.get(key, [])
        source_role = _QUEST_SOURCE_ROLES.get(raw["source_ref"], "")
        source_label = source_role or source_labels.get(
            raw["source_ref"], _humanize(raw["source_ref"]),
        )
        label = (
            _clean_game_text(raw["name"])
            or _clean_game_text(raw["referenced_document_name"])
            or (objectives[0]["label"] if objectives else f"{source_label} quest")
        )
        stable_id = f"quest:{raw['quest_id']}:{raw['registry_guid']}"
        record = _base_record("quest", stable_id, label, label)
        unlock_sets = unlocks_by_quest.get(key, [])
        recipe_unlocks = []
        for unlock in unlock_sets:
            for recipe in unlock["recipes"]:
                if recipe not in recipe_unlocks:
                    recipe_unlocks.append(recipe)
        quest_type = type_labels.get(raw["quest_type"], _humanize(raw["quest_type"]))
        record.update(raw)
        record.update({
            "label": label,
            "route_key": _route_key(label, stable_id),
            "display_type": "Quest",
            "category": "Main quest" if _bool(raw["is_main_quest"]) else quest_type,
            "quest_type_label": quest_type,
            "is_main_quest_value": _bool(raw["is_main_quest"]),
            "unlock_for_all_value": _bool(raw["unlock_for_all"]),
            "source_label": source_label,
            "source_role": source_role,
            "objectives": objectives,
            "reward_items": rewards_by_quest.get(key, []),
            "unlock_sets": unlock_sets,
            "recipe_unlocks": recipe_unlocks,
            "level_value": max(
                (row["recommended_level"] for row in objectives), default=0,
            ),
            "description": next(
                (row["text"] for row in objectives if row["text"]), "",
            ),
            "summary": (
                f"A {quest_type.lower()} connected to {source_label}."
                if source_label != "Embervale" else f"A {quest_type.lower()} in Embervale."
            ),
            "related_npcs": [],
        })
        quests.append(record)

    # Collection journal entries use quest IDs that are not repeated in the
    # normal quest registry. Publish those collection journeys from their
    # localized set names and concrete item/recipe relationships.
    for (registry_guid, quest_id), (raw_set, unlock) in collection_quests.items():
        label = f"{_clean_game_text(raw_set['set_name'])} Collection"
        stable_id = f"quest:{quest_id}:{registry_guid}"
        objectives = [
            {
                "position": index,
                "label": f"Find {item['label']}",
                "text": f"Find {item['label']} for the {label}.",
                "recommended_level": 0,
            }
            for index, item in enumerate(unlock["items"], start=1)
        ]
        record = _base_record("quest", stable_id, label, label)
        record.update({
            "registry_guid": registry_guid,
            "quest_id": quest_id,
            "label": label,
            "route_key": _route_key(label, stable_id),
            "display_type": "Quest",
            "category": "Collection quest",
            "quest_type_label": "Collection quest",
            "is_main_quest_value": False,
            "unlock_for_all_value": False,
            "source_label": "Embervale",
            "source_role": "",
            "objectives": objectives,
            "reward_items": [],
            "unlock_sets": [unlock],
            "recipe_unlocks": list(unlock["recipes"]),
            "level_value": 0,
            "description": (
                f"Complete the {label} to unlock its associated recipes."
            ),
            "summary": f"A collection quest in Embervale.",
            "related_npcs": [],
        })
        quests.append(record)

    # Some game registries contain a short notification record and a complete
    # quest with the same public title. Keep the complete journey and merge the
    # relationships so the wiki does not show duplicate rows.
    consolidated = {}
    for quest in quests:
        identity = (
            quest["label"].casefold(), quest["source_label"].casefold(),
            quest["quest_type_label"], quest["is_main_quest_value"],
        )
        existing = consolidated.get(identity)
        if not existing:
            consolidated[identity] = quest
            continue
        existing_steps = {
            (row["label"].casefold(), row["text"].casefold())
            for row in existing["objectives"]
        }
        quest_steps = {
            (row["label"].casefold(), row["text"].casefold())
            for row in quest["objectives"]
        }
        if not (existing_steps <= quest_steps or quest_steps <= existing_steps):
            consolidated[(*identity, quest["stable_id"])] = quest
            continue
        primary, secondary = sorted(
            (existing, quest), key=lambda row: len(row["objectives"]), reverse=True,
        )
        for field in ("reward_items", "unlock_sets", "recipe_unlocks"):
            for value in secondary[field]:
                if value not in primary[field]:
                    primary[field].append(value)
        consolidated[identity] = primary
    quests = list(consolidated.values())

    remaining_labels = Counter(row["label"].casefold() for row in quests)
    for quest in quests:
        recommended_level = _int(quest.get("level_value"))
        quest["recommended_level_display"] = (
            f"Level {recommended_level}"
            if recommended_level
            else "No recommended level"
        )
        if remaining_labels[quest["label"].casefold()] > 1:
            qualifier = next(
                (row["label"] for row in quest["objectives"] if row["label"]),
                quest["quest_type_label"],
            )
            quest["label"] = f"{quest['label']} — {qualifier}"
            quest["route_key"] = _route_key(quest["label"], quest["stable_id"])

    quests_by_item = defaultdict(list)
    for quest in quests:
        for item in quest["reward_items"]:
            quests_by_item[item["guid"]].append(quest)
        for recipe in quest["recipe_unlocks"]:
            recipe.setdefault("unlocked_by_quests", []).append(quest)
    return quests, quests_by_item


@lru_cache(maxsize=1)
def catalog() -> dict:
    icon_paths_by_item = {
        raw["sample_item_guid"]: f"enshrouded/{raw['path']}"
        for raw in _rows("icon-manifest.csv")
        if raw.get("status") == "exported_png"
        and raw.get("sample_item_guid")
        and re.fullmatch(r"icons/[0-9a-f-]+\.png", raw.get("path", ""))
    }
    icon_paths_by_ref = {
        raw["icon_ref"]: f"enshrouded/{raw['path']}"
        for raw in _rows("icon-manifest.csv")
        if raw.get("status") == "exported_png"
        and raw.get("icon_ref")
        and re.fullmatch(r"icons/[0-9a-f-]+\.png", raw.get("path", ""))
    }
    items = []
    item_by_guid = {}
    acquisition_by_item = _acquisition_methods()
    random_loot_by_id = {
        row["item_id"]: row for row in _rows("random-loot-items.csv")
    }
    weapon_perks_by_item = _weapon_perks_by_item()
    equipment_perks_by_item = _equipment_perks_by_item()
    for raw in _rows("items.csv"):
        record = _base_record(
            "item", raw["guid"], raw["debug_name"], raw.get("name", ""),
        )
        record.update(raw)
        for field in ("caption", "description", "lore", "acquisition_hint"):
            record[field] = _clean_game_text(raw.get(field, ""))
        record["label"] = _item_display_label(raw)
        record["route_key"] = _route_key(record["label"], record["stable_id"])
        record["display_type"] = _display_type(raw["category"])
        record["icon_path"] = (
            icon_paths_by_ref.get(raw.get("icon_ref", ""), "")
            or icon_paths_by_item.get(record["guid"], "")
        )
        record["is_player_facing"] = _is_player_facing_item(raw)
        record["buckets"] = _item_bucket(record)
        record["level"] = _int(raw["max_level"])
        minimum_level = _int(raw["min_level"])
        maximum_level = _int(raw["max_level"])
        record["level_display"] = (
            f"{minimum_level}–{maximum_level}"
            if minimum_level and maximum_level and minimum_level != maximum_level
            else str(maximum_level or minimum_level or "—")
        )
        record["max_stack_value"] = _int(raw["max_stack"])
        record["armor_values"] = {
            key: amount for key, amount in (_json(raw["armor_distribution"], {}) or {}).items()
            if amount not in (None, 0, 0.0, "")
        }
        for field in ("generate_rarity", "has_damage", "has_armor", "has_block"):
            record[field] = _bool(raw[field])
        random_loot = random_loot_by_id.get(raw.get("item_id", ""))
        record["loot_profile"] = _random_equipment_profile(record, random_loot)
        record["weapon_profile"] = _weapon_profile(record, random_loot)
        record["equipment_profile"] = _equipment_profile(record, record["loot_profile"])
        equipment_key = (record["guid"], record.get("part", "0"))
        record["equipment_perk_data_exported"] = equipment_key in equipment_perks_by_item
        record["equipment_perks"] = equipment_perks_by_item.get(equipment_key, [])
        if record["weapon_profile"]:
            record["weapon_perks"] = weapon_perks_by_item.get(
                (record["guid"], record.get("part", "0")), []
            )
            record["filter_type"] = record["weapon_profile"]["family"]
            record["rarity_display"] = record["weapon_profile"]["rarity_display"]
            record["level"] = record["weapon_profile"]["level_max"]
            record["level_value"] = record["level"]
            record["level_display"] = (
                str(record["weapon_profile"]["level_min"])
                if record["weapon_profile"]["level_min"] == record["weapon_profile"]["level_max"]
                else f"{record['weapon_profile']['level_min']}–{record['weapon_profile']['level_max']}"
            )
        elif record["equipment_profile"]:
            profile = record["equipment_profile"]
            record["filter_type"] = profile["slot_label"]
            record["display_type"] = profile["slot_label"]
            record["rarity_display"] = profile["rarity_display"]
            record["level"] = profile["level_max"]
            record["level_value"] = record["level"]
            record["level_display"] = (
                str(profile["level_min"])
                if profile["level_min"] == profile["level_max"]
                else f"{profile['level_min']}–{profile['level_max']}"
            )
        if random_loot and random_loot.get("shufflebag_type") not in ("", "None"):
            acquisition_by_item.setdefault(record["guid"], []).append({
                "kind": "random_loot",
                "title": "Random loot",
                "description": (
                    "Search level-appropriate chests and loot containers. "
                    "The item's level and rarity follow the container."
                ),
                "regions": [],
                "minimum": _int(random_loot["stack_min"]),
                "maximum": _int(random_loot["stack_max"]),
                "amount_display": (
                    f"{random_loot['stack_min']} each"
                    if random_loot["stack_min"] == random_loot["stack_max"]
                    else f"{random_loot['stack_min']}–{random_loot['stack_max']} each"
                ),
                "source_count": 1,
            })
        items.append(record)
        item_by_guid[record["guid"]] = record

    _disambiguate_weapon_labels(items)
    _disambiguate_equipment_labels(items)

    # Connect crafted tiers and scaling drops that share the same localized
    # weapon name. Each stays independently addressable while detail pages can
    # switch between the real versions exported by the game.
    weapon_versions = defaultdict(list)
    for item in items:
        if item.get("weapon_profile") and item.get("is_player_facing"):
            base_label = _display_label(item.get("name", ""), item["debug_name"])
            weapon_versions[base_label.casefold()].append(item)
    for variants in weapon_versions.values():
        variants.sort(key=lambda row: (
            row["weapon_profile"]["level_min"],
            row["weapon_profile"]["level_max"],
            row["label"].casefold(),
        ))
        version_options = [{
            "stable_id": variant["stable_id"],
            "route_key": variant["route_key"],
            "label": variant["label"],
            "level_display": variant["level_display"],
            "rarity_display": variant["weapon_profile"]["rarity_display"],
            "is_random_roll": variant["weapon_profile"]["is_random_roll"],
        } for variant in variants]
        for item in variants:
            item["weapon_versions"] = version_options

    recipes = []
    recipe_by_guid = {}
    quest_rewards_by_item = defaultdict(set)
    for reward in _rows("quest-item-rewards.csv"):
        if reward.get("item_ref") and reward.get("quest_id"):
            quest_rewards_by_item[reward["item_ref"]].add(reward["quest_id"])
    for raw in _rows("recipes.csv"):
        record = _base_record(
            "recipe", raw["recipe_guid"], raw["debug_name"], raw.get("name", ""),
        )
        record.update(raw)
        record["label"] = _display_label(raw.get("name", ""), raw["debug_name"])
        record["route_key"] = _route_key(record["label"], record["stable_id"])
        record["display_type"] = "Recipe"
        record["level_value"] = _int(raw["level"])
        record["comfort_level_value"] = _int(raw["comfort_level"])
        record["server_progress_level_value"] = _int(raw["server_progress_level"])
        record["required_happy_npcs_value"] = _int(raw["required_happy_npcs"])
        record["required_energy_value"] = _int(raw["required_energy"])
        record["water_amount_value"] = _int(raw["water_amount"])
        record["water_charges_value"] = _int(raw["water_charges"])
        record["crafting_duration_value"] = _int(
            _json_scalar(raw["crafting_duration"], 0),
        )
        record["crafting_duration_display"] = _duration_display(
            record["crafting_duration_value"],
        )
        record["is_cooking_value"] = _bool(raw["is_cooking"])
        record["is_upgrade_value"] = _bool(raw["is_upgrade"])
        record["requires_sheltered_value"] = _bool(raw["requires_sheltered"])
        workshop_id = str(raw.get("workshop_id") or "0")
        workshop_label, workshop_instruction = _WORKSHOP_LABELS.get(
            workshop_id,
            ("Special crafting station", "Use the recipe's required special station"),
        )
        record["workshop_label"] = workshop_label
        record["workshop_instruction"] = workshop_instruction
        record["ingredients"] = []
        record["outputs"] = []
        recipes.append(record)
        recipe_by_guid[record["recipe_guid"]] = record

    item_recipe_refs = defaultdict(lambda: {"crafted_by": [], "used_by": []})
    for raw in _rows("recipe-items.csv"):
        recipe = recipe_by_guid.get(raw["recipe_guid"])
        if not recipe:
            continue
        item = item_by_guid.get(raw["item_ref"])
        value = {
            "count": _int(raw["count"] or raw["category_count"]),
            "item": item,
            "item_ref": raw["item_ref"],
            "category_ref": raw["category_ref"],
            "category_id": raw["category_id"],
        }
        target = recipe["outputs" if raw["direction"] == "output" else "ingredients"]
        target.append(value)
        if item:
            relation = "crafted_by" if raw["direction"] == "output" else "used_by"
            item_recipe_refs[item["guid"]][relation].append(recipe)

    _label_recipes_from_outputs(recipes)

    for recipe in recipes:
        output_items = [
            value["item"] for value in recipe["outputs"] if value.get("item")
        ]
        output_uses = []
        for item in output_items:
            for downstream in item_recipe_refs[item["guid"]]["used_by"]:
                if downstream is not recipe and downstream not in output_uses:
                    output_uses.append(downstream)
        recipe["output_uses"] = output_uses
        quest_ids = {
            quest_id for item in output_items
            for quest_id in quest_rewards_by_item.get(item["guid"], ())
        }
        recipe["quest_reward_count"] = len(quest_ids)
        recipe["is_quest_reward"] = bool(quest_ids)
        recipe["purpose"] = _recipe_purpose(recipe)
        requirements = []
        if recipe["level_value"]:
            requirements.append(("Recipe level", str(recipe["level_value"])))
        if recipe["server_progress_level_value"]:
            requirements.append(("World progression", str(recipe["server_progress_level_value"])))
        if recipe["comfort_level_value"]:
            requirements.append(("Comfort", str(recipe["comfort_level_value"])))
        if recipe["required_happy_npcs_value"]:
            requirements.append(("Happy NPCs", str(recipe["required_happy_npcs_value"])))
        if recipe["required_energy_value"]:
            requirements.append(("Energy", str(recipe["required_energy_value"])))
        if recipe["water_amount_value"]:
            requirements.append(("Water", str(recipe["water_amount_value"])))
        if recipe["water_charges_value"]:
            requirements.append(("Water charges", str(recipe["water_charges_value"])))
        if recipe["requires_sheltered_value"]:
            requirements.append(("Placement", "Must be sheltered"))
        if recipe["is_cooking_value"]:
            requirements.append(("Method", "Cooking"))
        if recipe["is_upgrade_value"]:
            requirements.append(("Recipe type", "Upgrade"))
        recipe["requirements"] = requirements

    quests, quests_by_item = _quest_records(item_by_guid, recipe_by_guid)
    for item_guid, item_quests in quests_by_item.items():
        for recipe in item_recipe_refs[item_guid]["crafted_by"]:
            values = recipe.setdefault("rewarded_by_quests", [])
            for quest in item_quests:
                if quest not in values:
                    values.append(quest)

    templates = _rows("entity-templates.csv")
    enemy_stats_by_guid = {
        row["template_guid"]: row for row in _rows("enemy-stats.csv")
    }
    spawn_by_template = defaultdict(list)
    for spawn in _rows("spawns.csv"):
        spawn_by_template[spawn["template_ref"]].append(spawn)

    enemies = []
    bosses = []
    locations = []
    for raw in templates:
        name = raw["name"]
        if _is_enemy_template(name):
            stat_row = enemy_stats_by_guid.get(raw["guid"])
            spawns = spawn_by_template.get(raw["guid"], [])
            localized_name = (
                (stat_row or {}).get("boss_name", "")
                or next((spawn.get("name", "") for spawn in spawns if spawn.get("name")), "")
            )
            record = _base_record("enemy", raw["guid"], name, localized_name)
            record.update(raw)
            record["label"] = (
                _display_label(localized_name, name)
                if localized_name else _enemy_label(name)
            )
            record["route_key"] = _route_key(record["label"], record["stable_id"])
            record["predicted"] = _bool(raw["predicted"])
            record["far_culling"] = _bool(raw["far_culling"])
            record["spawns"] = spawns
            record["is_boss"] = bool((stat_row or {}).get("boss_name")) or _is_boss_template(name)
            record["combat"] = (
                _enemy_combat_profile(stat_row, record["is_boss"])
                if stat_row else None
            )
            (bosses if record["is_boss"] else enemies).append(record)
        if _is_location_template(name):
            record = _base_record("location", raw["guid"], name)
            record.update(raw)
            record["location_type"] = _location_type(name)
            record["label"] = _location_label(name, record["location_type"])
            record["route_key"] = _route_key(record["label"], record["stable_id"])
            locations.append(record)

    enemies = _deduplicate_public_records(enemies)
    bosses = _deduplicate_public_records(bosses)
    locations = _deduplicate_public_records(locations)
    dungeons = [row for row in locations if row["location_type"] in _DUNGEON_TYPES]
    world_locations = [row for row in locations if row["location_type"] not in _DUNGEON_TYPES]

    for row in (*enemies, *bosses):
        source = row["source_name"].casefold()
        row["encounter_group"] = next((label for token, label in (
            ("ancientconstruct", "Ancient Construct"),
            ("scavenger", "Scavenger"), ("vukah", "Vukah"),
            ("lizardpeopledrak", "Drak"), ("drak", "Drak"),
            ("skeleton", "Hollow"), ("fog", "Fell"),
            ("bug", "Creature"), ("wolf", "Wild beast"),
        ) if token in source), "Enemy")
        row["variant_count"] = len(row.get("variants") or ())
        row["spawn_count"] = len(row.get("spawns") or ())
        row["summary"] = (
            f"A major {row['encounter_group'].lower()} encounter in Embervale."
            if row["is_boss"] else
            f"A hostile {row['encounter_group'].lower()} enemy found in Embervale."
        )

    blueprint_by_item_id = {
        row["item_id"]: {
            **row,
            "size": " × ".join((row["size_x"], row["size_y"], row["size_z"])),
            "compressed": _bool(row["compressed"]),
        }
        for row in _rows("building-blueprints.csv")
    }
    for item in items:
        item["blueprint"] = blueprint_by_item_id.get(item["item_id"])

    icon_path_by_ref = {
        raw.get("icon_ref", ""): f"enshrouded/{raw['path']}"
        for raw in _rows("icon-manifest.csv")
        if raw.get("status") == "exported_png"
        and raw.get("icon_ref")
        and re.fullmatch(r"icons/[0-9a-f-]+\.png", raw.get("path", ""))
    }
    skill_nodes = []
    for index, raw in enumerate(_rows("skills.csv"), start=1):
        stable_id = raw["skill_id"] or f"{raw['tree_guid']}:{index}"
        source = raw["name"] or f"Skill {raw['skill_id'] or index}"
        record = _base_record("skill", stable_id, source)
        record.update(raw)
        record["description"] = _skill_description(raw)
        record["cost_value"] = _int(raw["cost"])
        record["max_level_value"] = _int(raw["max_level"])
        record["level_index_value"] = _int(raw.get("level_index"))
        record["position_x_value"] = _float(raw.get("position_x"))
        record["position_y_value"] = _float(raw.get("position_y"))
        record["display_type"] = _display_type(raw.get("node_type") or "Skill")
        record["tree_label"] = _display_type(raw.get("class_type") or "")
        record["icon_path"] = icon_path_by_ref.get(
            raw.get("active_icon_ref") or raw.get("inactive_icon_ref") or "", "",
        )
        record["active_item"] = item_by_guid.get(raw["active_item_ref"])
        skill_nodes.append(record)

    # The KFC stores repeated attribute/root nodes at several physical places
    # in the constellation. They are one player-facing skill, not eleven wiki
    # pages named Constitution. Preserve every node for the builder while
    # grouping identical player-facing entries in the searchable catalog.
    grouped_skills = {}
    for node in skill_nodes:
        identity = (node["label"].casefold(), node["description"].casefold())
        if identity not in grouped_skills:
            grouped_skills[identity] = {**node, "nodes": [], "route_aliases": []}
        group = grouped_skills[identity]
        group["nodes"].append(node)
        group["route_aliases"].append(node["route_key"])
        if not group.get("icon_path") and node.get("icon_path"):
            group["icon_path"] = node["icon_path"]
    skills = list(grouped_skills.values())
    for skill in skills:
        skill["node_count"] = len(skill["nodes"])
        skill["cost_values"] = sorted({
            node["cost_value"] for node in skill["nodes"] if node["cost_value"]
        })
        skill["max_level_values"] = sorted({
            node["max_level_value"] for node in skill["nodes"]
            if node["max_level_value"]
        })
        skill["class_types"] = sorted({
            node.get("class_type") for node in skill["nodes"]
            if node.get("class_type")
        })
        skill["node_types"] = sorted({
            node.get("node_type") for node in skill["nodes"]
            if node.get("node_type")
        })
        skill["tree_label"] = ", ".join(
            _display_type(value) for value in skill["class_types"]
        )
        skill["display_type"] = ", ".join(
            _display_type(value) for value in skill["node_types"]
        ) or "Skill"
        skill["cost_display"] = ", ".join(map(str, skill["cost_values"])) or "—"
        skill["rank_display"] = (
            ", ".join(map(str, skill["max_level_values"]))
            if skill["max_level_values"] else "—"
        )

    skill_links = _optional_rows("skill-links.csv")

    npcs = _npc_records(recipes)
    npcs_by_role = defaultdict(list)
    for npc in npcs:
        if npc["category"] != "Villager":
            npcs_by_role[npc["role"]].append(npc)
    for recipe in recipes:
        recipe["related_npcs"] = list(npcs_by_role.get(recipe["workshop_label"], ()))
    for quest in quests:
        quest["related_npcs"] = list(npcs_by_role.get(quest["source_role"], ()))
    for npc in npcs:
        npc["quests"] = [
            quest for quest in quests if quest["source_role"] == npc["role"]
        ]

    by_kind = {
        "crafting": recipes,
        "quests": quests,
        "enemies": enemies,
        "bosses": bosses,
        "dungeons": dungeons,
        "locations": world_locations,
        "npcs": npcs,
        "skills": skills,
    }
    for key in CATEGORY_META:
        if key not in ITEM_CATEGORIES:
            continue
        by_kind[key] = [
            row for row in items
            if row["is_player_facing"] and key in row["buckets"]
        ]
    for values in by_kind.values():
        values.sort(key=lambda row: (row["label"].casefold(), row["stable_id"]))

    route_index = {
        category: {row["route_key"]: row for row in rows}
        for category, rows in by_kind.items()
    }
    for category, rows in by_kind.items():
        for row in rows:
            for alias in row.get("route_aliases", ()):
                route_index[category].setdefault(alias, row)
    for skill in skills:
        for alias in skill.get("route_aliases", ()):
            route_index["skills"].setdefault(alias, skill)
    legacy_route_index = {
        category: {
            _route_key(_humanize(row["source_name"]), row["stable_id"]): row
            for row in rows
        }
        for category, rows in by_kind.items()
    }
    return {
        "revision": REVISION,
        "items": items,
        "item_by_guid": item_by_guid,
        "item_recipe_refs": item_recipe_refs,
        "quests_by_item": quests_by_item,
        "acquisition_by_item": acquisition_by_item,
        "recipes": recipes,
        "skill_nodes": skill_nodes,
        "skill_links": skill_links,
        "npcs": npcs,
        "locations": locations,
        "by_category": by_kind,
        "route_index": route_index,
        "legacy_route_index": legacy_route_index,
        "counts": {key: len(rows) for key, rows in by_kind.items()},
        "item_category_counts": Counter(row["category"] for row in items),
    }


def categories() -> list[dict]:
    data = catalog()
    return [
        {"key": key, "label": meta[0], "icon": meta[1], "description": meta[2],
         "count": data["counts"].get(key, 0)}
        for key, meta in CATEGORY_META.items()
    ]


def category_page(
    category: str, *, query: str = "", page: int = 1, page_size: int = 60,
    record_type: str = "", rarity: str = "", sort: str = "name",
):
    rows = catalog()["by_category"].get(category)
    if rows is None:
        return None
    all_rows = rows
    terms = [term.casefold() for term in query.split() if term]
    if terms:
        rows = [row for row in rows if all(
            term in (
                f"{row['label']} {row['source_name']} {row.get('category', '')} "
                f"{row.get('role', '')} {row.get('location', '')} {row.get('summary', '')} "
                f"{row.get('source_label', '')} {row.get('description', '')} "
                f"{' '.join(perk.get('label', '') + ' ' + perk.get('effect', '') for perk in row.get('weapon_perks', []))} "
                f"{' '.join(perk.get('label', '') + ' ' + perk.get('effect', '') for perk in row.get('equipment_perks', []))} "
                f"{' '.join(value.get('label', '') + ' ' + value.get('text', '') for value in row.get('objectives', []))}"
            ).casefold()
            for term in terms
        )]
    if record_type:
        rows = [row for row in rows if record_type in {
            row.get("category", ""), row.get("location_type", ""),
            row.get("node_type", ""), row.get("class_type", ""), row.get("role", ""),
            row.get("filter_type", ""),
        }]
    if rarity:
        rows = [row for row in rows if (
            rarity in (row.get("weapon_profile") or {}).get("rarities", [])
            if category == "weapons" else
            rarity in (row.get("equipment_profile") or {}).get("rarities", [])
            if category == "armor" else row.get("rarity") == rarity
        )]
    if sort == "level":
        rows = sorted(rows, key=lambda row: (
            row.get("level") or row.get("level_value") or 0,
            row["label"].casefold(), row["stable_id"],
        ))
    elif sort == "level-desc":
        rows = sorted(rows, key=lambda row: (
            -(row.get("level") or row.get("level_value") or 0),
            row["label"].casefold(), row["stable_id"],
        ))
    total = len(rows)
    max_page = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(page, max_page))
    start = (page - 1) * page_size
    if category in {"weapons", "armor"}:
        type_values = sorted({row.get("filter_type") for row in all_rows if row.get("filter_type")})
        rarity_values = [
            value for value in WEAPON_RARITY_UPGRADES
            if any(value in (
                (row.get("weapon_profile") or {}).get("rarities", [])
                if category == "weapons" else
                (row.get("equipment_profile") or {}).get("rarities", [])
            ) for row in all_rows)
        ]
    else:
        type_values = sorted({
            value for row in all_rows for value in (
                row.get("category"), row.get("location_type"),
                row.get("node_type"), row.get("class_type"),
                row.get("filter_type"),
            ) if value
        })
        rarity_values = sorted({row.get("rarity") for row in all_rows if row.get("rarity")})
    return {
        "rows": rows[start:start + page_size], "total": total, "page": page,
        "max_page": max_page, "has_previous": page > 1, "has_next": page < max_page,
        "type_values": type_values,
        "type_options": [
            {"value": value, "label": _display_type(value)} for value in type_values
        ],
        "rarity_values": rarity_values,
    }


def record_detail(category: str, route_key: str):
    row = catalog()["route_index"].get(category, {}).get(route_key)
    if not row:
        row = catalog()["legacy_route_index"].get(category, {}).get(route_key)
    canonical_category = category
    if not row and category == "enemies":
        row = catalog()["legacy_route_index"].get("bosses", {}).get(route_key)
        canonical_category = "bosses"
    if not row:
        return None
    value = dict(row)
    value["canonical_category"] = canonical_category
    if row["kind"] == "item":
        recipe_refs = catalog()["item_recipe_refs"].get(
            row["guid"], {"crafted_by": [], "used_by": []},
        )
        value.update(recipe_refs)
        value["quest_rewards"] = catalog()["quests_by_item"].get(row["guid"], [])
        methods = [dict(method) for method in catalog()["acquisition_by_item"].get(
            row["guid"], []
        )]
        if recipe_refs["crafted_by"]:
            recipe_count = len(recipe_refs["crafted_by"])
            methods.insert(0, {
                "kind": "crafting",
                "title": "Crafting",
                "description": (
                    "Craft it from the recipe shown below."
                    if recipe_count == 1
                    else f"Craft it using one of {recipe_count} known recipes."
                ),
                "regions": [],
                "amount_display": "See recipe",
                "source_count": recipe_count,
            })
        if not methods:
            methods.append(_fallback_acquisition_method(row))
        value["acquisition_methods"] = methods
    return value


_SEARCH_HAYSTACKS = (None, {})  # (catalog object, {bucket: ((row, text), ...)})


def _search_text(row: dict) -> str:
    return (
        f"{row['label']} {row['source_name']} {row.get('category', '')} "
        f"{row.get('role', '')} {row.get('location', '')} {row.get('summary', '')} "
        f"{row.get('source_label', '')} {row.get('description', '')} "
        f"{' '.join(value.get('label', '') + ' ' + value.get('text', '') for value in row.get('objectives', []))}"
    ).casefold()


def _bucket_haystacks(bucket: str):
    """Casefolded search text per record, built once per loaded catalog.

    ``catalog()`` is cached for the life of the process, so its object identity
    is the version marker: if the catalog is rebuilt the haystacks are too.
    """
    global _SEARCH_HAYSTACKS
    data = catalog()
    owner, buckets = _SEARCH_HAYSTACKS
    if owner is not data:
        owner, buckets = data, {}
        _SEARCH_HAYSTACKS = (owner, buckets)
    cached = buckets.get(bucket)
    if cached is None:
        cached = tuple(
            (row, _search_text(row))
            for row in data["by_category"].get(bucket, [])
        )
        buckets[bucket] = cached
    return cached


def search(query: str, *, category: str = "", limit: int = 20) -> list[dict]:
    terms = [term.casefold() for term in query.split() if term]
    if not terms:
        return []
    buckets = (
        (category,) if category in CATEGORY_META else SEARCH_CATEGORY_ORDER
    )
    hits = []
    seen = set()
    for bucket in buckets:
        for row, haystack in _bucket_haystacks(bucket):
            identity = (row["kind"], row["stable_id"])
            if identity in seen:
                continue
            if all(term in haystack for term in terms):
                seen.add(identity)
                hits.append((bucket, row))
    needle = query.casefold()
    hits.sort(key=lambda hit: (
        0 if hit[1]["label"].casefold() == needle else 1,
        0 if hit[1]["label"].casefold().startswith(needle) else 1,
        hit[1]["label"].casefold(),
    ))
    return [
        {**row, "category_key": bucket}
        for bucket, row in hits[:max(1, min(limit, 50))]
    ]
