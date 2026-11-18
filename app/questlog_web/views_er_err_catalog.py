"""Source-backed Items & Goods, NPC, and quest-route pages for ER/ERR."""

from __future__ import annotations

from functools import lru_cache
import json
import math
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import quote, urlencode

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.utils.text import slugify
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from app.elden_ring.catalogs import catalog_root

from .er_err_site_release import (
    ROUNDTABLE_HOLD_MAP_ANCHOR,
    ROUNDTABLE_HOLD_MAP_OFFSET,
    item_icon_url,
    map_item_acquisitions,
    map_payload,
)
from .er_err_regulation_release import (
    apply_goods_release, category_payload, item_record_patches,
)
from .er_err_armor_release import armor_records
from .er_err_talisman_release import talisman_records
from .er_err_weapon_release import weapon_record, weapon_records, weapon_release_versions
from .er_err_curios import (
    CURIO_ROUTE_ANCHORS, curio_goods_names, curio_name_for_goods,
)
from .er_err_equipment_locations import (
    LOCATION_LABELS, player_exact_locations, projected_coordinate,
)
from .helpers import add_web_user_context


_GAME_SLUGS = {"elden-ring": "elden_ring", "elden-ring-reforged": "err"}
_ENTITY_FILES = {
    "goods": "goods", "npcs": "npcs", "quests": "quests",
    "locations": "locations", "armor": "armor", "talismans": "talismans",
    "weapons": "weapons",
    "affinities": None, "enkindling": None, "fortunes": None,
    "curios": None, "runeforging": None,
    "ashes": None, "classes": None, "spirits": None, "tears": None,
}
_ENTITY_LABELS = {
    "goods": "Items & Goods", "npcs": "NPCs", "quests": "Quests",
    "locations": "Locations & Dungeons", "armor": "Armor", "talismans": "Talismans",
    "weapons": "Weapons",
    "affinities": "Affinity", "enkindling": "Enkindling",
    "fortunes": "Fortune", "curios": "Curio",
    "runeforging": "Binding Rune",
    "ashes": "Ash of War", "classes": "Starting Class",
    "spirits": "Spirit Ash", "tears": "Crystal Tear",
}
_QUEST_GAME_LABELS = {"elden_ring": "ER", "err": "ERR"}
_QUEST_MAP_LAYERS = {"M00": "lands_between", "M01": "underground", "M10": "shadow_realm"}
_PLAYER_EFFECT_LABELS = {
    "statFlat": "Attributes",
    "hp": "Maximum HP",
    "fp": "Maximum FP",
    "stamina": "Maximum stamina",
    "eqload": "Maximum equip load",
    "poiseMult": "Effective poise",
    "attackPve": "PvE attack power",
    "attackPvp": "PvP attack power",
    "physicalEquipScaling": "Physical attack scaling",
}
_DAMAGE_TYPE_LABELS = {
    "0": "Physical", "1": "Magic", "2": "Fire",
    "3": "Lightning", "4": "Holy",
}
_SYSTEM_DETAIL_ICONS = {
    "affinities": "fa-gem",
    "enkindling": "fa-fire-flame-curved",
    "fortunes": "fa-star",
    "curios": "fa-dice-d20",
    "runeforging": "fa-ring",
    "ashes": "fa-wand-sparkles",
    "classes": "fa-user-shield",
    "spirits": "fa-ghost",
    "tears": "fa-flask",
}

# The imported text alignment attached several Dung Eater steps to unrelated
# source markers. Keep the other community-map placements intact and override
# only these steps with verified markers already present on both ER maps.
_QUEST_STEP_MAP_ANCHORS = {
    "dung-eater:001": {
        "layer": "lands_between", "x": 4464.0, "y": 3401.5,
        "world": "East Capital Rampart",
    },
    "dung-eater:003": {
        "layer": "lands_between", "x": 4349.6, "y": 3487.0,
        "world": "Underground Roadside",
    },
    "dung-eater:004": {
        "layer": "lands_between", "x": 4367.3, "y": 3153.6,
        "world": "Outer Moat",
    },
    "dung-eater:005": {
        "layer": "lands_between", "x": 4349.6, "y": 3487.0,
        "world": "Underground Roadside",
    },
}
_ROUNDTABLE_HOLD_QUEST_STEP_IDS = frozenset({
    "fia:002",
    "d-hunter:005",
    "nepheli:002",
    "corhyn-goldmask:001",
})
_ROUNDTABLE_HOLD_NPC_MARKER_IDS = frozenset(
    f"n{marker_id}" for marker_id in range(1553, 1571)
)
_NPC_CONSEQUENCE_RE = re.compile(
    r"\b(?:attack(?:ing)?|hostil(?:e|ity)|kill(?:ed|ing)?|murder|slay|death|dies?|dead)\b",
    re.I,
)
_QUEST_OUTCOME_OVERRIDES = {
    "alexander": ({
        "title": "Kill Alexander before the final duel",
        "when": "At the first meeting, or at another encounter before his requested duel in Crumbling Farum Azula.",
        "outcome": "Alexander dies and his questline ends for this playthrough.",
        "rewards": ["Warrior Jar Shard"],
        "forfeits": ["Shard of Alexander", "Alexander's Innards", "The remaining Alexander and Jar-Bairn quest rewards"],
    },),
}

# Verified ERR ShopLineupParam rows. Each exchange also consumes one copy of
# the remembrance named by the outer goods ID. Keep this explicit until the
# normalized handoff carries EquipMtrlSetParam relationships directly.
_ERR_REMEMBRANCE_EXCHANGES = {
    2960: (
        {
            "name": "Fortissax's Lightning Spear",
            "goods_id": 6941,
            "rune_cost": 10000,
            "quantity": 1,
            "source_id": 102120,
        },
        {
            "name": "Death Lightning",
            "goods_id": 6980,
            "rune_cost": 10000,
            "quantity": 1,
            "source_id": 102121,
        },
    ),
}


def _player_effect_label(key):
    key = str(key or "")
    if key in _PLAYER_EFFECT_LABELS:
        return _PLAYER_EFFECT_LABELS[key]
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", key)
    return words.replace("_", " ").strip().title()


def _player_effect_value(value, *, signed=False, multiplier=False):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = round(float(value), 6)
        if multiplier:
            change = round((number - 1) * 100, 2)
            change_text = f"{change:+g}%" if change else "no change"
            return f"×{number:g} ({change_text})"
        if signed:
            return f"{number:+g}"
        return f"{number:g}"
    if value is None:
        return "Not exposed"
    if isinstance(value, (list, tuple, set)):
        return ", ".join(
            _player_effect_value(item) for item in value
        ) or "None"
    return str(value).replace("_", " ")


def _player_effect_rows(modifiers):
    """Flatten calculation objects into readable, scalar player-facing rows."""
    if not isinstance(modifiers, dict):
        return ()
    effect_type = str(modifiers.get("type") or "")
    if effect_type == "stat_flat" and modifiers.get("stat"):
        return ({
            "label": _player_effect_label(modifiers["stat"]),
            "value": _player_effect_value(modifiers.get("value"), signed=True),
        },)
    if (
        effect_type == "stat_flat_multi"
        and isinstance(modifiers.get("stats"), dict)
    ):
        return tuple({
            "label": _player_effect_label(stat),
            "value": _player_effect_value(value, signed=True),
        } for stat, value in modifiers["stats"].items())
    if effect_type in {"damage_mult", "damage_mult_vs_enemy_type"}:
        damage = _player_effect_label(modifiers.get("damage_type") or "all")
        target = modifiers.get("enemy_type")
        label = f"{damage} attack power"
        if target:
            label += f" against {_player_effect_label(target)} enemies"
        return ({
            "label": label,
            "value": _player_effect_value(modifiers.get("value"), multiplier=True),
        },)
    scalar_effects = {
        "fp_mult": ("FP cost", "value", True, False),
        "equip_load_mult": ("Maximum equip load", "value", True, False),
        "hp_mult": ("Maximum HP", "value", True, False),
        "stamina_mult": ("Maximum stamina", "value", True, False),
        "poise_flat": ("Poise", "value", False, True),
    }
    if effect_type in scalar_effects:
        label, field, multiplier, signed = scalar_effects[effect_type]
        return ({
            "label": label,
            "value": _player_effect_value(
                modifiers.get(field), multiplier=multiplier, signed=signed,
            ),
        },)
    if effect_type == "hp_fp_stamina_mult":
        return tuple({
            "label": label,
            "value": _player_effect_value(modifiers.get(field), multiplier=True),
        } for field, label in (
            ("hp", "Maximum HP"), ("fp", "Maximum FP"),
            ("stamina", "Maximum stamina"),
        ) if field in modifiers)
    if effect_type == "poise_and_equip_load":
        rows = []
        if "poise" in modifiers:
            rows.append({
                "label": "Poise",
                "value": _player_effect_value(modifiers["poise"], signed=True),
            })
        if "equip_load_mult" in modifiers:
            rows.append({
                "label": "Maximum equip load",
                "value": _player_effect_value(
                    modifiers["equip_load_mult"], multiplier=True,
                ),
            })
        return tuple(rows)
    rows = []
    multiplier_keys = {
        "hp", "fp", "stamina", "eqload", "poiseMult",
        "attackPve", "attackPvp",
    }
    def append_value(root_key, path, value):
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                append_value(root_key, (*path, str(child_key)), child_value)
            return
        if root_key == "statFlat" and path:
            label = " · ".join(_player_effect_label(key) for key in path)
            signed = True
        elif root_key in {"attackPve", "attackPvp"} and path:
            damage = _DAMAGE_TYPE_LABELS.get(
                path[0], _player_effect_label(path[0])
            )
            suffix = [damage, *(_player_effect_label(key) for key in path[1:])]
            label = f"{_player_effect_label(root_key)} · " + " · ".join(suffix)
            signed = False
        else:
            label_parts = [_player_effect_label(root_key)]
            label_parts.extend(_player_effect_label(key) for key in path)
            label = " · ".join(label_parts)
            signed = False
        rows.append({
            "label": label,
            "value": _player_effect_value(
                value,
                signed=signed,
                multiplier=root_key in multiplier_keys,
            ),
        })

    for key, value in modifiers.items():
        append_value(str(key), (), value)
    return tuple(rows)


def _structured_mechanic(value):
    """Turn long Fortune mechanic prose into scannable player sections."""
    text = " ".join(str(value or "").split())
    if not text:
        return {}
    text = re.sub(r"\bx(?=\d)", "×", text, flags=re.I)
    title = "Unique mechanic"
    match = re.match(r"Unique Mechanic\s*-\s*([^:]+):\s*(.*)", text, re.I)
    if match:
        title, text = match.groups()
    minor_note = ""
    if "Minor Fortune Effect:" in text:
        text, minor_note = text.split("Minor Fortune Effect:", 1)
        minor_note = minor_note.strip().rstrip(".")
    points = []
    warnings = []
    tiers = []
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip()):
        sentence = sentence.strip()
        if not sentence:
            continue
        tier_start = re.search(r"\bTier\s+1\b", sentence)
        if tier_start:
            prefix = sentence[:tier_start.start()].strip(" :")
            if prefix:
                points.append(prefix)
            for tier in re.split(
                r";\s*(?=Tier\s+\d)", sentence[tier_start.start():]
            ):
                tier = tier.strip().rstrip(".")
                tier_match = re.match(r"(Tier\s+\d+)\s+(.*)", tier)
                if tier_match:
                    tiers.append({
                        "label": tier_match.group(1),
                        "effect": tier_match.group(2),
                    })
            continue
        target = (
            warnings
            if re.search(r"feedback damage|damage to self", sentence, re.I)
            else points
        )
        target.append(sentence)
    return {
        "title": title.strip(),
        "points": tuple(points),
        "warnings": tuple(warnings),
        "tiers": tuple(tiers),
        "minor_note": minor_note,
    }


def _clean_player_data(value):
    """Remove engine float noise without changing calculation source data."""
    if isinstance(value, dict):
        return {key: _clean_player_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean_player_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_clean_player_data(item) for item in value)
    if isinstance(value, float) and math.isfinite(value):
        return round(value, 2)
    return value


def _duration_label(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(seconds) or seconds <= 0:
        return ""
    nearest_second = round(seconds)
    if abs(seconds - nearest_second) <= 0.15:
        seconds = nearest_second
    else:
        seconds = round(seconds, 1)
    if float(seconds).is_integer():
        total = int(seconds)
        minutes, remainder = divmod(total, 60)
        if minutes and not remainder:
            return f"{minutes} minute{'s' if minutes != 1 else ''}"
        if minutes:
            return (
                f"{minutes} minute{'s' if minutes != 1 else ''} "
                f"{remainder} second{'s' if remainder != 1 else ''}"
            )
        return f"{total} second{'s' if total != 1 else ''}"
    return f"{seconds:g} seconds"


def _text_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


def _phrase_key(value):
    return " " + re.sub(
        r"[^a-z0-9']+", " ", str(value or "").casefold().replace("’", "'")
    ).strip() + " "


@lru_cache(maxsize=6)
def _raw_catalog_rows(game, entity_type):
    if game not in _GAME_SLUGS.values() or entity_type not in _ENTITY_FILES:
        return ()
    filename = _ENTITY_FILES[entity_type]
    if not filename:
        return ()
    try:
        payload = json.loads(
            (catalog_root(game) / f"{game}_{filename}.json").read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ()
    rows = payload.get("records", ()) if isinstance(payload, dict) else payload
    return tuple(row for row in rows if isinstance(row, dict)) if isinstance(rows, list) else ()


def _view_json_payload(view, query=None):
    """Use the public API serializer as the detail-page data authority."""
    response = view(SimpleNamespace(method="GET", GET=query or {}))
    return json.loads(response.content)


_CLASS_LOADOUT_SLOTS = (
    ("weapon", "equip_Wep_Right", "Right hand 1", None),
    ("weapon", "equip_Subwep_Right", "Right hand 2", None),
    ("weapon", "equip_Subwep_Right3", "Right hand 3", None),
    ("weapon", "equip_Wep_Left", "Left hand 1", None),
    ("weapon", "equip_Subwep_Left", "Left hand 2", None),
    ("weapon", "equip_Subwep_Left3", "Left hand 3", None),
    ("weapon", "equip_Arrow", "Arrows", "arrowNum"),
    ("weapon", "equip_SubArrow", "Arrows 2", "subArrowNum"),
    ("weapon", "equip_Bolt", "Bolts", "boltNum"),
    ("weapon", "equip_SubBolt", "Bolts 2", "subBoltNum"),
    ("armor", "equip_Helm", "Head", None),
    ("armor", "equip_Armer", "Chest", None),
    ("armor", "equip_Gaunt", "Arms", None),
    ("armor", "equip_Leg", "Legs", None),
    *(("talisman", f"equip_Accessory0{slot}", f"Talisman {slot}", None)
      for slot in range(1, 5)),
    *(("spell", f"equip_Spell_0{slot}", f"Memory slot {slot}", None)
      for slot in range(1, 8)),
    *(("goods", f"item_{slot:02d}", f"Quick item {slot}", f"itemNum_{slot:02d}")
      for slot in range(1, 11)),
    *(("goods", f"secondaryItem_{slot:02d}", f"Starting item {slot}",
       f"secondaryItemNum_{slot:02d}") for slot in range(1, 7)),
)
_CLASS_LOADOUT_CATEGORY = {
    "weapon": "weapon", "armor": "armor", "talisman": "talisman",
    "spell": "magic", "goods": "goods",
}
_CLASS_LOADOUT_LABEL = {
    "weapon": "Weapon", "armor": "Armor", "talisman": "Talisman",
    "spell": "Spell", "goods": "Item",
}
_CLASS_LOADOUT_ENTITY = {
    "weapon": "weapons", "armor": "armor", "talisman": "talismans",
    "goods": "goods",
}


@lru_cache(maxsize=2)
def _class_regulation_indexes(game):
    regulation_game = "err" if game == "err" else "er"
    indexes = {}
    for kind, category in _CLASS_LOADOUT_CATEGORY.items():
        indexes[kind] = {
            int(row["id"]): str(row.get("name") or "").strip()
            for row in category_payload(regulation_game, category).get("rows") or []
            if row.get("id") is not None and row.get("name")
        }
    classes = {
        int(row["id"]): row
        for row in category_payload(regulation_game, "class").get("rows") or []
        if row.get("id") is not None
    }
    return classes, indexes


def _class_starting_loadout(game, source):
    """Decode every equipped item directly from the version-pinned class row."""
    try:
        class_id = int(source.get("regulation_id"))
    except (TypeError, ValueError):
        return ()
    classes, indexes = _class_regulation_indexes(game)
    fields = (classes.get(class_id) or {}).get("fields") or {}
    slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    rows = []

    def card(kind, name, slot_label, quantity=1):
        entity_type = _CLASS_LOADOUT_ENTITY.get(kind)
        url = catalog_url_for_name(game, entity_type, name) if entity_type else ""
        if kind == "spell":
            url = (
                f"/soulslike/database/{slug}/?"
                + urlencode({"category": "spells", "q": name})
            )
        return {
            "kind": kind,
            "kind_label": _CLASS_LOADOUT_LABEL[kind],
            "name": name,
            "quantity": quantity,
            "slot_label": slot_label,
            "image_url": item_icon_url(
                game, kind if kind != "goods" else "item", name,
            ),
            "url": url,
        }

    for kind, field, slot_label, quantity_field in _CLASS_LOADOUT_SLOTS:
        try:
            regulation_id = int(fields.get(field, -1))
        except (TypeError, ValueError):
            continue
        name = indexes[kind].get(regulation_id, "")
        if regulation_id < 0 or not name:
            continue
        if kind == "spell" and name.startswith("[") and "] " in name:
            name = name.split("] ", 1)[1]
        quantity = 1
        if quantity_field:
            try:
                quantity = max(1, int(fields.get(quantity_field) or 1))
            except (TypeError, ValueError):
                quantity = 1
        rows.append(card(kind, name, slot_label, quantity))

    # A handful of ERR-added equipment rows have no current FMG name in the
    # raw category export. Retain the separately audited class handoff as a
    # name fallback, while the class row remains authoritative for the slots.
    seen = {(row["kind"], _text_key(row["name"])) for row in rows}
    for collection, default_kind in (
        (source.get("starting_equipment") or (), "weapon"),
        (source.get("starting_items") or (), "goods"),
        (source.get("starting_spells") or (), "spell"),
    ):
        for fallback in collection:
            if not isinstance(fallback, dict):
                continue
            kind = str(fallback.get("kind") or default_kind)
            name = str(fallback.get("name") or "").strip()
            identity = (kind, _text_key(name))
            if kind not in _CLASS_LOADOUT_LABEL or not name or identity in seen:
                continue
            slot_label = str(fallback.get("slot") or kind).replace("_", " ").title()
            try:
                quantity = max(1, int(fallback.get("quantity") or 1))
            except (TypeError, ValueError):
                quantity = 1
            rows.append(card(kind, name, slot_label, quantity))
            seen.add(identity)
    return tuple(rows)


@lru_cache(maxsize=18)
def _system_catalog_rows(game, entity_type):
    """Normalize ER/ERR systems that previously existed only as tables."""
    if game not in _GAME_SLUGS.values():
        return ()
    if entity_type == "affinities":
        from .soulslike_database_release import api_sl_affinities
        payload = _view_json_payload(api_sl_affinities, {"game": game})
        rows = payload.get("affinities") or []
    elif entity_type == "enkindling":
        if game != "err":
            return ()
        from .views_pages import api_sl_err_enkindling
        payload = _view_json_payload(api_sl_err_enkindling)
        rows = payload.get("affixes") or []
    elif entity_type == "fortunes":
        if game != "err":
            return ()
        from .views_pages import api_sl_err_fortunes
        payload = _view_json_payload(api_sl_err_fortunes)
        rows = payload.get("fortunes") or []
    elif entity_type == "curios":
        if game != "err":
            return ()
        from .views_pages import api_sl_err_curios
        payload = _view_json_payload(api_sl_err_curios)
        rows = payload.get("curios") or []
    elif entity_type == "runeforging":
        if game != "err":
            return ()
        from .views_pages import api_sl_err_runeforging
        payload = _view_json_payload(api_sl_err_runeforging)
        rows = []
        for category in payload.get("categories") or []:
            for rune in category.get("binding_runes") or []:
                rows.append({
                    **rune,
                    "rune_category": category.get("category") or "",
                    "great_rune": category.get("great_rune") or "",
                    "cost_pieces": category.get("cost_pieces"),
                    "max_forges": category.get("max_forges"),
                    "category_note": category.get("note") or "",
                })
    elif entity_type == "ashes":
        from .views_pages import api_sl_aow
        payload = _view_json_payload(api_sl_aow, {"game": game, "limit": "1000"})
        rows = payload.get("aow") or []
    elif entity_type == "classes":
        from .views_pages import api_sl_classes
        payload = _view_json_payload(api_sl_classes, {"game": game})
        rows = payload.get("classes") or []
    elif entity_type == "spirits":
        from .views_pages import api_sl_spirit_ashes
        payload = _view_json_payload(api_sl_spirit_ashes, {"game": game})
        rows = payload.get("ashes") or []
    elif entity_type == "tears":
        from .views_pages import api_sl_crystal_tears
        payload = _view_json_payload(api_sl_crystal_tears, {"game": game})
        rows = payload.get("tears") or []
    else:
        return ()
    normalized = []
    for source in rows:
        row = dict(source)
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        row.update({
            "route_key": slugify(name),
            "name": name,
            "kind": _ENTITY_LABELS[entity_type],
            "regulation_verified": True,
        })
        if entity_type == "affinities":
            row["description"] = row.get("effect") or ""
        elif entity_type == "enkindling":
            row["description"] = " · ".join(
                str(tier.get("text") or "")
                for tier in row.get("tiers") or [] if tier.get("text")
            )
        elif entity_type == "fortunes":
            row["description"] = row.get("description") or row.get("unique_effects") or ""
        elif entity_type == "curios":
            row["description"] = row.get("trigger") or ""
            base_name, sealed_name = curio_goods_names(name)
            goods_index = _name_index(game, "goods")
            base_goods = goods_index.get(_text_key(base_name)) or {}
            sealed_goods = goods_index.get(_text_key(sealed_name)) or {}
            row.update({
                "base_goods_name": base_name,
                "sealed_goods_name": sealed_name,
                "image_url": item_icon_url(game, "item", base_name),
                "item_description": base_goods.get("description") or "",
                "lore": base_goods.get("caption") or "",
                "goods_url": catalog_detail_url(
                    game, "goods", base_goods["route_key"],
                ) if base_goods else "",
                "sealed_goods_url": catalog_detail_url(
                    game, "goods", sealed_goods["route_key"],
                ) if sealed_goods else "",
            })
        elif entity_type == "runeforging":
            row["description"] = row.get("effect") or ""
        elif entity_type == "ashes":
            row["description"] = row.get("description") or row.get("effect") or ""
        elif entity_type == "classes":
            row["description"] = (
                f"Starts at level {row.get('level', 0)} with regulation-backed attributes."
            )
        elif entity_type == "spirits":
            row["description"] = row.get("passive_behavior") or row.get("enraged_behavior") or ""
        elif entity_type == "tears":
            row["description"] = row.get("effect") or ""
        normalized.append(row)
    return tuple(sorted(normalized, key=lambda row: row["name"].casefold()))


def _quest_coordinate_location(step):
    anchor = _QUEST_STEP_MAP_ANCHORS.get(str(step.get("step_id") or ""))
    if anchor:
        return {
            **anchor,
            "label": step.get("title") or "Quest step",
            "description": step.get("instructions") or "",
            "step_id": step.get("step_id") or "",
        }
    if str(step.get("step_id") or "") in _ROUNDTABLE_HOLD_QUEST_STEP_IDS:
        coordinate = step.get("coordinate") or {}
        return {
            "layer": ROUNDTABLE_HOLD_MAP_ANCHOR["layer"],
            "x": round(float(coordinate.get("x")) + ROUNDTABLE_HOLD_MAP_OFFSET["x"], 2),
            "y": round(float(coordinate.get("y")) + ROUNDTABLE_HOLD_MAP_OFFSET["y"], 2),
            "world": ROUNDTABLE_HOLD_MAP_ANCHOR["world"],
            "label": step.get("title") or "Quest step",
            "description": step.get("instructions") or "",
            "step_id": step.get("step_id") or "",
        }
    coordinate = step.get("coordinate")
    if not isinstance(coordinate, dict):
        return None
    layer = _QUEST_MAP_LAYERS.get(coordinate.get("map_layer"))
    x, y = coordinate.get("x"), coordinate.get("y")
    map_pixel = coordinate.get("map_pixel")
    map_id = str(coordinate.get("map_id") or "").casefold()
    local_xyz = coordinate.get("local_xyz")
    if (
        not layer
        and coordinate.get("space") == "game_map_local"
        and map_id.startswith(("m60_", "m61_"))
        and isinstance(local_xyz, list)
        and len(local_xyz) >= 3
    ):
        parts = map_id.split("_")
        try:
            grid_x, grid_z = int(parts[1]), int(parts[2])
            local_x, local_z = float(local_xyz[0]), float(local_xyz[2])
        except (IndexError, TypeError, ValueError):
            return None
        layer = "shadow_realm" if map_id.startswith("m61_") else "lands_between"
        x = grid_x * 256 + local_x - 32 * 256 + 1152
        y = 64 * 256 - (grid_z * 256 + local_z) + 128
    if not layer and isinstance(map_pixel, list) and len(map_pixel) >= 2:
        layer = "shadow_realm" if map_id.startswith("m61") else (
            "underground" if map_id.startswith("m12") else "lands_between"
        )
        x, y = map_pixel[:2]
    try:
        x, y = float(x), float(y)
    except (TypeError, ValueError):
        return None
    if not layer or not math.isfinite(x) or not math.isfinite(y):
        return None
    location_text = str(step.get("location_text") or "").strip()
    location_text = re.sub(
        r"\s*,?\s*m\d{2}(?:_\d{2}){3}\s*$", "", location_text,
        flags=re.IGNORECASE,
    ).strip()
    if not location_text or "verified" in location_text.casefold():
        location_text = str(step.get("title") or "Quest location").strip()
    return {
        "layer": layer,
        "x": x,
        "y": y,
        "world": location_text,
        "label": step.get("title") or "Quest step",
        "description": step.get("instructions") or "",
        "step_id": step.get("step_id") or "",
    }


def _normalize_quest_row(game, source):
    if source.get("game") != _QUEST_GAME_LABELS[game]:
        return None
    quest_id = str(source.get("quest_id") or "").strip()
    name = str(source.get("name") or "").strip()
    if not quest_id or not name:
        return None
    row = dict(source)
    row["steps"] = [dict(step) for step in source.get("steps") or [] if isinstance(step, dict)]
    row["failure_conditions"] = list(source.get("failure_conditions") or [])
    if quest_id == "alexander":
        row = _correct_alexander_route(row)
    row["route_key"] = f"quest-{slugify(quest_id)}-{slugify(name)}"
    row["kind"] = "DLC quest" if source.get("group") == "dlc" else "Quest"
    row["description"] = source.get("summary") or ""
    row["npc_name"] = source.get("primary_npc") or ""
    row["locations"] = [
        location for location in (
            _quest_coordinate_location(step)
            for step in row.get("steps") or []
            if isinstance(step, dict)
        ) if location
    ]
    failure_conditions = [
        str(value).strip() for value in row.get("failure_conditions") or []
        if str(value or "").strip()
    ]
    row["npc_consequences"] = [
        value for value in failure_conditions if _NPC_CONSEQUENCE_RE.search(value)
    ]
    row["other_failure_conditions"] = [
        value for value in failure_conditions if value not in row["npc_consequences"]
    ]
    row["alternate_outcomes"] = [
        _prepare_quest_outcome(game, value)
        for value in _QUEST_OUTCOME_OVERRIDES.get(quest_id, ())
    ]
    return row


def _correct_alexander_route(row):
    """Correct two documented route outcomes missing or misstated upstream."""
    corrected = []
    for condition in row.get("failure_conditions") or []:
        if str(condition).startswith("THE STEP EVERYONE MISSES:"):
            corrected.append(
                "The Liurnia Oil Pot encounter is optional. Skipping it does not block Alexander's later Mt. Gelmir or Crumbling Farum Azula encounters."
            )
        elif str(condition).startswith("Attacking him early"):
            corrected.append(
                "Attacking Alexander can make him hostile; Absolution can repair hostility while he is alive. Killing him before the final Farum Azula duel ends the quest and awards Warrior Jar Shard instead of Shard of Alexander."
            )
        else:
            corrected.append(condition)
    row["failure_conditions"] = corrected
    for step in row.get("steps") or []:
        if step.get("step_id") == "alexander:003":
            step["optional"] = True
            step["warning_or_failure_condition"] = (
                "Optional encounter. Freeing Alexander here adds dialogue and Exalted Flesh, but skipping it does not block his later quest stages."
            )
        elif step.get("step_id") == "alexander:004":
            step["prerequisites"] = ["alexander:002"]
    return row


def _prepare_quest_outcome(game, source):
    slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    row = dict(source)
    row["reward_links"] = [{
        "name": name,
        "url": f"/soulslike/database/{slug}/?{urlencode({'category': 'talismans', 'q': name})}",
    } for name in source.get("rewards") or []]
    row["forfeit_links"] = [{
        "name": name,
        "url": (
            f"/soulslike/database/{slug}/?{urlencode({'category': 'talismans', 'q': name})}"
            if name in {"Warrior Jar Shard", "Shard of Alexander"} else ""
        ),
    } for name in source.get("forfeits") or []]
    return row


def _quest_npc_names(quest):
    names = [quest.get("primary_npc"), quest.get("name")]
    for step in quest.get("steps") or []:
        if isinstance(step, dict):
            names.extend(step.get("npc_associations") or [])
    return tuple(dict.fromkeys(str(name).strip() for name in names if str(name or "").strip()))


def _npc_name_matches(reference, candidate):
    """Match character aliases without folding custom NPCs into generic mobs."""
    reference_key, candidate_key = _phrase_key(reference).strip(), _phrase_key(candidate).strip()
    if not reference_key or not candidate_key:
        return False
    if reference_key == candidate_key:
        return True
    aliases = [part.strip() for part in re.split(r"\s*/\s*|\s+&\s+", reference_key) if part.strip()]
    candidate_tokens = set(candidate_key.split())
    for alias in aliases:
        tokens = alias.split()
        if len(tokens) == 1 and len(tokens[0]) >= 3 and tokens[0] in candidate_tokens:
            return True
        if tokens and tokens[0] in candidate_tokens and set(tokens).issubset(candidate_tokens):
            return True
    return False


def _normalized_quests(game):
    return tuple(
        row for row in (
            _normalize_quest_row(game, source)
            for source in _raw_catalog_rows(game, "quests")
        ) if row
    )


def _normalize_location_row(game, source):
    row = dict(source)
    if row.get("route_key") == "location-m35_00_00_00-subterranean-shunning-grounds":
        stable_id = (
            "err:goods:2150" if game == "err" else "er:goods:2150"
        )
        patch = item_record_patches().get(stable_id) or {}
        acquisition = patch.get("acquisition") or {}
        row["items"] = [
            {
                **item,
                "placement_count": 1,
                "quantity": acquisition.get("quantity", 1),
                "in_chest": acquisition.get("in_chest", False),
            }
            if item.get("stable_id") == stable_id else dict(item)
            for item in row.get("items") or []
        ]
    wanted = _text_key(source.get("name"))
    matches = [
        marker for marker in (map_payload(game) or {}).get("markers", ())
        if _text_key(marker.get("label")) == wanted
    ]
    if not matches:
        matches = [
            marker for marker in (map_payload(game) or {}).get("markers", ())
            if _text_key(marker.get("label")).startswith(wanted + ":")
        ]
    if matches:
        marker = sorted(matches, key=lambda value: value.get("kind") != "grace")[0]
        row["locations"] = [{
            "layer": marker.get("layer"), "x": marker.get("x"), "y": marker.get("y"),
            "world": marker.get("description") or source.get("name"),
            "label": source.get("name"), "description": marker.get("description") or "",
            "kind": marker.get("kind") or "dungeon",
        }]
    else:
        row["locations"] = []
    return row


@lru_cache(maxsize=2)
def _map_area_name_index(game):
    regulation_game = "err" if game == "err" else "er"
    result = {}
    for row in category_payload(regulation_game, "map_default_info").get("rows", []):
        name = str(row.get("name") or "").strip()
        try:
            map_id = f"m{int(row['id']):08d}"
        except (KeyError, TypeError, ValueError):
            continue
        if name:
            result["_".join((map_id[:3], map_id[3:5], map_id[5:7], map_id[7:9]))] = name
    for row in _raw_catalog_rows(game, "locations"):
        if row.get("map_id") and row.get("name"):
            result[str(row["map_id"])] = str(row["name"])
    return result


def _clean_acquisition_actor_name(value):
    name = str(value or "").strip()
    if not name or name.startswith("["):
        return ""
    name = re.sub(
        r"\s*\((?:Altus|Caelid|Liurnia|Limgrave|Leyndell|"
        r"Stormveil Castle|Unscaled)\)\s*$", "", name,
    ).strip()
    if _text_key(name) in {
        "commoner", "dummy", "enemy", "human", "npc", "player",
        "shop", "unknown",
    }:
        return ""
    return name


@lru_cache(maxsize=2)
def _equipment_npc_name_indexes(game):
    """Index acquisition actors, with ER names as fallback for ERR rows."""
    exact, models = {}, {}
    games = ("er", "err") if game == "err" else ("er",)
    for regulation_game in games:
        for row in category_payload(regulation_game, "npc").get("rows", []):
            name = str(row.get("name") or "").strip()
            try:
                npc_id = int(row["id"])
            except (KeyError, TypeError, ValueError):
                continue
            if not name:
                continue
            exact[npc_id] = name
            models.setdefault(npc_id // 10000, set()).add(name)
    return exact, models


def _equipment_actor_name(game, location, map_name=""):
    if location.get("enemy_display_name"):
        return _clean_acquisition_actor_name(location["enemy_display_name"])
    join_reason = str(location.get("join_reason") or "")
    named_join = re.search(r"\bat\s+([^;]+)\s*$", join_reason, flags=re.I)
    if named_join:
        joined_name = _clean_acquisition_actor_name(named_join.group(1))
        if joined_name:
            return joined_name
    exact, models = _equipment_npc_name_indexes(game)
    try:
        npc_id = int(location.get("npc_param_id"))
    except (TypeError, ValueError):
        npc_id = 0
    if npc_id and exact.get(npc_id):
        return _clean_acquisition_actor_name(exact[npc_id])

    model = str(location.get("model") or "")
    if not model:
        part_name = str(location.get("part_name") or "").split("-")[-1]
        model = part_name.split("_")[0]
    match = re.fullmatch(r"c(\d{4})", model)
    if not match:
        return ""
    candidates = sorted(models.get(int(match.group(1)), ()))
    if not candidates:
        return ""
    area_key = _text_key(map_name)
    contextual = [
        name for name in candidates
        if (suffix := re.search(r"\(([^)]+)\)\s*$", name))
        and _text_key(suffix.group(1)) in area_key
    ]
    if len(contextual) == 1:
        return _clean_acquisition_actor_name(contextual[0])
    cleaned = {_clean_acquisition_actor_name(name) for name in candidates}
    cleaned.discard("")
    return next(iter(cleaned)) if len(cleaned) == 1 else ""


def _equipment_map_url(game, category, item_name, location):
    coordinate = projected_coordinate(location)
    if not coordinate:
        if game == "err" and item_name == "Lizard Greatsword" and location.get("dungeon_anchor_id"):
            return "/soulslike/database/elden-ring-reforged/map/?" + urlencode({
                "layer": location["map_layer"], "q": item_name, "kinds": "weapon",
                "marker": f"err:weapon:3520000:dungeon:{location['map_id']}",
                "focus": 1, "zoom": 6,
            })
        return ""
    game_slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    return (
        f"/soulslike/database/{game_slug}/map/?"
        + urlencode({
            **coordinate, "zoom": 6, "focus": 1,
            "q": item_name, "kinds": category,
        })
    )


def _acquisition_copy(source_type, actor, item_name, area_names, count, mapped):
    area_text = ", ".join(area_names[:3])
    if len(area_names) > 3:
        area_text += f" and {len(area_names) - 3:,} more areas"
    where = f" in {area_text}" if area_text else ""
    if source_type == "event_reward":
        label = f"Defeat {actor}" if actor else "Complete the encounter"
        description = f"{item_name} is awarded for completing this encounter{where}."
    elif source_type == "enemy_drop":
        label = f"Dropped by {actor}" if actor else "Enemy drop"
        description = f"Defeat this enemy{where} for a chance to obtain {item_name}."
    elif source_type == "merchant":
        label = f"Purchase from {actor}" if actor else "Purchase from a merchant"
        description = f"This merchant sells {item_name}{where}."
    elif source_type == "talk_reward":
        label = f"Reward from {actor}" if actor else "NPC quest or dialogue reward"
        description = f"Receive {item_name} through this NPC interaction{where}."
    elif source_type == "npc_map_lot":
        label = f"Reward involving {actor}" if actor else "NPC or invasion reward"
        description = f"Obtain {item_name} from this NPC or invasion encounter{where}."
    elif source_type == "remembrance_shop":
        label = f"Exchange with {actor}" if actor else "Remembrance exchange"
        description = f"Exchange the required Remembrance for {item_name}{where}."
    elif source_type == "treasure":
        label = f"Found in {area_text}" if area_text else "Treasure or fixed pickup"
        description = f"Collect {item_name} from the fixed pickup or chest at this location."
    elif source_type == "existing_site_reference":
        label = f"Verified location for {item_name}"
        description = "Open the existing verified QuestLog location on the interactive map."
    else:
        label = f"Found in {area_text}" if area_text else "Verified acquisition"
        description = f"A verified acquisition source is recorded for {item_name}."
    if count > 1:
        description += f" {count:,} matching placements are recorded."
    if mapped:
        description += (
            f" Open {mapped:,} mapped placement"
            f"{'s' if mapped != 1 else ''} on the interactive map."
        )
    return label, description


def _equipment_location_summary(game, source):
    map_names = _map_area_name_index(game)
    exact_locations = player_exact_locations(source)
    if len(exact_locations) > 1:
        return f"{len(exact_locations):,} exact locations"
    first = next((row for row in exact_locations if row.get("map_id")), None)
    if first:
        if first.get("location_type") == "remembrance_shop":
            return "Roundtable Hold · Finger Reader Enia"
        return (
            map_names.get(str(first.get("map_id")))
            or LOCATION_LABELS.get(first.get("location_type"))
            or str(first.get("map_id"))
        )
    area = next(iter(source.get("map_area_locations") or []), None)
    if area:
        return map_names.get(str(area.get("map_id"))) or str(area.get("map_id"))
    return {
        "alteration_service_no_independent_spawn": "Alteration service",
        "dynamic_quest_or_boss_reward_no_static_spawn": "Dynamic quest or boss reward",
        "internal_or_unused_no_acquisition": "Internal or unused record",
        "loadout_or_utility_only_no_independent_spawn": "Loadout or utility record",
    }.get(source.get("acquisition_resolution"), "Acquisition not yet resolved")


def _equipment_acquisition_rows(game, source, noun):
    map_names = _map_area_name_index(game)
    location_by_map = {
        str(row.get("map_id") or ""): row
        for row in catalog_rows(game, "locations") if row.get("map_id")
    }
    exact_locations = player_exact_locations(source)
    actor_by_evidence = {}
    for location in exact_locations:
        source_type = location.get("location_type") or "verified"
        map_name = location.get("location_name") or map_names.get(str(location.get("map_id") or ""), "")
        actor = _equipment_actor_name(game, location, map_name)
        evidence_id = (
            location.get("lot_id") or location.get("shop_row_id")
            or location.get("event_id")
        )
        if actor and evidence_id:
            actor_by_evidence[(source_type, evidence_id)] = actor

    grouped = {}
    for location in exact_locations:
        source_type = location.get("location_type") or "verified"
        map_name = location.get("location_name") or map_names.get(str(location.get("map_id") or ""), "")
        actor = _equipment_actor_name(game, location, map_name)
        evidence_id = (
            location.get("lot_id") or location.get("shop_row_id")
            or location.get("event_id")
        )
        actor = actor or actor_by_evidence.get((source_type, evidence_id), "")
        grouped.setdefault((source_type, actor), []).append(location)
    rows = []
    for (source_type, actor), locations in grouped.items():
        map_ids = []
        for location in locations:
            map_id = str(location.get("map_id") or "")
            if map_id and map_id not in map_ids:
                map_ids.append(map_id)
        placements = []
        seen_placements = set()
        for exact_location in locations:
            map_id = str(exact_location.get("map_id") or "")
            is_remembrance = source_type == "remembrance_shop"
            location = None if is_remembrance else location_by_map.get(map_id)
            area_label = (
                "Roundtable Hold · Finger Reader Enia"
                if is_remembrance else
                exact_location.get("location_name") or (location.get("name") if location else map_names.get(map_id))
            )
            if area_label == map_id:
                area_label = ""
            label = area_label
            if not label:
                label = "Mapped acquisition location" if projected_coordinate(exact_location) else "Interior acquisition location"
            map_url = _equipment_map_url(
                game, {"armor": "armor", "talisman": "talisman", "weapon": "weapon"}[noun],
                source["name"], exact_location,
            )
            identity = (label, map_url)
            if identity in seen_placements:
                continue
            seen_placements.add(identity)
            placements.append({
                "map_id": map_id,
                "world_area_label": exact_location.get("world_area_label", ""),
                "label": label or "Verified acquisition location",
                "url": map_url or (
                    catalog_detail_url(game, "locations", location["route_key"])
                    if location else ""
                ),
                "map_url": map_url,
                "in_chest": source_type == "treasure",
            })
        mapped = sum(1 for location in locations if projected_coordinate(location))
        label = LOCATION_LABELS.get(source_type, "Verified acquisition")
        area_names = []
        for placement in placements:
            placement_label = placement["label"]
            if placement_label in {"Mapped acquisition location", "Interior acquisition location"}:
                continue
            if placement_label and placement_label not in area_names:
                area_names.append(placement_label)
        acquisition_label, description = _acquisition_copy(
            source_type, actor, source["name"], area_names, len(locations), mapped,
        )
        base_chances = {r.get("base_drop_chance_percent") for r in locations}
        if source_type == "enemy_drop" and len(base_chances) == 1 and None not in base_chances:
            description += f" Base drop chance: {next(iter(base_chances)):g}% before Item Discovery."
        if any(r.get("dungeon_anchor_id") for r in locations):
            description += " " + "; ".join(
                f"{p['label']} — {p['world_area_label']}" for p in placements
                if p.get("world_area_label")
            ) + ". Map links show the dungeon's Site of Grace, not each enemy."
        rows.append({
            "source_type": source_type, "source_label": label,
            "label": acquisition_label,
            "description": description,
            "source_ids": [
                row.get("lot_id") or row.get("shop_row_id") or row.get("event_id")
                for row in locations
            ],
            "placements": placements,
        })
    for area in source.get("map_area_locations") or []:
        map_id = str(area.get("map_id") or "")
        map_label = map_names.get(map_id)
        rows.append({
            "source_type": "event_map", "source_label": "Dynamic event reward",
            "label": map_label or "Quest or boss reward",
            "description": (
                f"The reward is tied to {map_label}, but has no fixed pickup to pin on the map."
                if map_label else
                "This is a dynamic quest or boss reward with no fixed pickup to pin on the map."
            ),
            "source_ids": [area.get("lot_id"), area.get("event_id")],
        })
    represented_shop_rows = {
        source_id
        for row in rows if row.get("source_type") == "merchant"
        for source_id in row.get("source_ids") or []
    }
    non_map_shop_rows = {
        row.get("shop_row_id")
        for row in source.get("non_map_acquisitions") or []
        if row.get("source_type") == "shop"
    }
    for acquisition in source.get("acquisitions") or []:
        if acquisition.get("source_type") != "shop":
            continue
        shop_row_id = acquisition.get("shop_row_id")
        if not shop_row_id or shop_row_id in represented_shop_rows:
            continue
        # 50m rows are ERR's global/utility catalogs. They are useful source
        # provenance but are not a canonical player-facing merchant.
        if shop_row_id in non_map_shop_rows or int(shop_row_id) >= 50_000_000:
            continue
        mapped_shop = next((row for row in map_item_acquisitions(game, noun, source["name"])
                            if row.get("source_type") == "shop" and row.get("source_id") == shop_row_id), None)
        if mapped_shop:
            link = _map_url("elden-ring-reforged" if game == "err" else "elden-ring",
                            mapped_shop, query=source["name"], kinds=noun)
            rows.append({
                "source_type": "merchant", "source_label": "Merchant",
                "label": mapped_shop["label"], "description": mapped_shop["description"],
                "source_ids": [shop_row_id],
                "placements": [{"map_id": "", "label": mapped_shop["label"],
                                "url": link, "map_url": link, "in_chest": False}],
            })
            continue
        if game == "err" and 101800 <= int(shop_row_id) <= 101899:
            merchant = "Twin Maiden Husks"
            place = "Roundtable Hold"
        else:
            merchant = "a merchant"
            place = "an interior shop"
        price = int(acquisition.get("price") or 0)
        price_copy = f" for {price:,} runes" if price > 0 else ""
        rows.append({
            "source_type": "merchant",
            "source_label": "Merchant",
            "label": f"Purchase from {merchant}",
            "description": (
                f"Purchase {source['name']} from {merchant} in {place}{price_copy}. "
                "This interior shop has no overworld map pin."
            ),
            "source_ids": [shop_row_id],
            "placements": [{
                "map_id": "",
                "label": place,
                "url": "",
                "map_url": "",
                "in_chest": False,
            }],
        })
    if not rows:
        resolution = source.get("acquisition_resolution") or ""
        resolution_copy = {
            "alteration_service_no_independent_spawn": (
                "Obtain the base armor, then alter it at a Site of Grace or through Boc."
            ),
            "dynamic_quest_or_boss_reward_no_static_spawn": (
                "This is a dynamic quest or boss reward; the regulation data does not expose a safe fixed map pin."
            ),
            "internal_or_unused_no_acquisition": (
                "This record is internal or unused and has no confirmed player acquisition."
            ),
            "loadout_or_utility_only_no_independent_spawn": (
                "This record is used by a loadout or utility catalog and has no independent player pickup."
            ),
        }
        rows.append({
            "source_type": "classified_no_marker",
            "source_label": "Acquisition status",
            "label": _equipment_location_summary(game, source),
            "description": resolution_copy.get(
                resolution, "No trustworthy player acquisition method is exposed by the current regulation data."
            ),
            "source_ids": [],
        })
    return rows


@lru_cache(maxsize=2)
def _armor_catalog_rows(game):
    """Expose every regulation armor row through the shared detail system."""
    # Imported lazily because views_pages also uses this module's URL helpers.
    from .views_pages import _err_builder_regulation, _vanilla_builder_regulation

    regulation = (
        _err_builder_regulation() if game == "err" else _vanilla_builder_regulation()
    )
    regulation_by_name = {
        _text_key(name): values
        for name, values in regulation.get("armor", {}).items()
    }
    slot_labels = {
        "head": "Helm", "body": "Chest armor",
        "arms": "Gauntlets", "legs": "Leg armor",
    }
    slot_types = {"head": "helm", "body": "chest", "arms": "gauntlet", "legs": "leg"}
    defense_keys = {
        "physical": "phy", "magic": "mag", "fire": "fir",
        "lightning": "lit", "holy": "hol",
    }
    rows = []
    for source in armor_records(game):
        name = source["name"]
        values = regulation_by_name.get(_text_key(name)) or {}
        passive = values.get("passive") or {}
        passive_effects = list(passive.get("descriptions") or [])
        regulation_id = source.get("id")
        slot = source.get("slot") or "armor"
        calculated = source.get("calculated") or {}
        acquisition_summary = _equipment_location_summary(game, source)
        defense = {
            defense_keys.get(key, key): value
            for key, value in (calculated.get("damage_negation_percent") or {}).items()
        }
        rows.append({
            "route_key": f"armor-{regulation_id or 'named'}-{slugify(name)}",
            "stable_id": source.get("stable_id") or "",
            "regulation_id": regulation_id,
            "name": name,
            "kind": slot_labels.get(slot, "Armor"),
            "type": slot_types.get(slot, slot),
            "icon_category": "armor",
            "description": source.get("effect_description") or "",
            "caption": source.get("lore_description") or "",
            "defense": defense,
            "resistances": dict(calculated.get("resistances") or {}),
            "poise": source.get("poise", 0),
            "poise_rate": values.get("poise_rate"),
            "weight": round(float(source.get("weight") or 0), 1),
            "passive": passive,
            "passive_effects": passive_effects,
            "effect_description": source.get("effect_description") or "",
            "is_altered_variant": bool(source.get("is_altered_variant")),
            "sell_value": source.get("sell_value", 0),
            "rarity": source.get("rarity", 0),
            "acquisitions": list(source.get("acquisitions") or []),
            "non_map_acquisitions": list(source.get("non_map_acquisitions") or []),
            "exact_locations": list(source.get("exact_locations") or []),
            "map_area_locations": list(source.get("map_area_locations") or []),
            "acquisition_resolution": source.get("acquisition_resolution") or "",
            "location_coverage": dict(source.get("location_coverage") or {}),
            "acquisition_summary": acquisition_summary,
            "has_player_acquisition": source.get("acquisition_resolution") not in {
                "internal_or_unused_no_acquisition",
                "loadout_or_utility_only_no_independent_spawn",
            },
            "coverage": dict(source.get("coverage") or {}),
            "regulation_verified": True,
        })
    return tuple(sorted(rows, key=lambda row: row["name"].casefold()))


def _armor_acquisition_rows(game, source):
    return _equipment_acquisition_rows(game, source, "armor")


@lru_cache(maxsize=2)
def _talisman_catalog_rows(game):
    """Expose every supplied talisman with current regulation calculations."""
    from .views_pages import (
        _current_err_talisman, _current_err_talisman_effect_text,
        _current_vanilla_talisman, _round_display_regulation_values,
    )

    rows = []
    for source in talisman_records(game):
        name = source["name"]
        current = (
            _current_err_talisman(name) if game == "err"
            else _current_vanilla_talisman(name)
        ) or {}
        acquisitions = list(source.get("acquisitions") or [])
        acquisition_summary = _equipment_location_summary(game, source)
        effect = (
            _current_err_talisman_effect_text(name) if game == "err" else ""
        ) or source.get("description") or ""
        modifiers = _round_display_regulation_values(current.get("modifiers", {}))
        rows.append({
            "route_key": f"talisman-{source.get('id') or 'named'}-{slugify(name)}",
            "stable_id": source.get("stable_id") or "",
            "regulation_id": source.get("id"),
            "name": name, "kind": "Talisman", "type": "talisman",
            "icon_category": "talisman",
            "description": effect, "effect": effect,
            "caption": source.get("caption") or "",
            "weight": round(float(current.get("weight", source.get("weight", 0)) or 0), 1),
            "equip_load_mult": float(
                current.get("equip_load_mult", current.get("modifiers", {}).get("eqload", 1)) or 1
            ),
            "modifiers": modifiers,
            "effect_ref_id": source.get("effect_ref_id"),
            "resident_effect_ids": list(source.get("resident_effect_ids") or []),
            "acquisitions": acquisitions,
            "non_map_acquisitions": list(source.get("non_map_acquisitions") or []),
            "exact_locations": list(source.get("exact_locations") or []),
            "map_area_locations": list(source.get("map_area_locations") or []),
            "acquisition_resolution": source.get("acquisition_resolution") or "",
            "location_coverage": dict(source.get("location_coverage") or {}),
            "acquisition_summary": acquisition_summary,
            "has_player_acquisition": source.get("acquisition_resolution") not in {
                "internal_or_unused_no_acquisition",
                "loadout_or_utility_only_no_independent_spawn",
            },
            "coverage": dict(source.get("coverage") or {}),
            "regulation_verified": bool(current),
        })
    return tuple(sorted(rows, key=lambda row: row["name"].casefold()))


def _talisman_acquisition_rows(game, source):
    return _equipment_acquisition_rows(game, source, "talisman")


@lru_cache(maxsize=2)
def _weapon_catalog_rows(game):
    """Expose all armament and ammunition handoff records on detail pages."""
    rows = []
    versions = weapon_release_versions(game)
    for source in weapon_records(game):
        name = source["name"]
        category = source.get("category") or "weapon"
        rows.append({
            "route_key": f"weapon-{source.get('id') or 'named'}-{slugify(name)}",
            "stable_id": source.get("stable_id") or "",
            "regulation_id": source.get("id"), "name": name,
            "release_versions": dict(versions),
            "kind": "Ammunition" if category == "ammunition" else "Weapon",
            "type": category, "icon_category": "weapon",
            "description": source.get("effect_description") or "",
            "caption": source.get("lore_description") or "",
            "weight": round(float(source.get("weight") or 0), 1),
            "weapon_type": source.get("weapon_type"),
            "skill": dict(source.get("skill") or {}),
            "requirements": dict(source.get("requirements") or {}),
            "acquisitions": list(source.get("acquisitions") or []),
            "non_map_acquisitions": list(source.get("non_map_acquisitions") or []),
            "exact_locations": list(source.get("exact_locations") or []),
            "map_area_locations": list(source.get("map_area_locations") or []),
            "acquisition_resolution": source.get("acquisition_resolution") or "",
            "location_coverage": dict(source.get("location_coverage") or {}),
            "acquisition_summary": _equipment_location_summary(game, source),
            "has_player_acquisition": source.get("acquisition_resolution") not in {
                "internal_or_unused_no_acquisition",
                "loadout_or_utility_only_no_independent_spawn",
            },
            "coverage": dict(source.get("coverage") or {}),
            "regulation_verified": True,
        })
    return tuple(sorted(rows, key=lambda row: row["name"].casefold()))


def _weapon_acquisition_rows(game, source):
    return _equipment_acquisition_rows(game, source, "weapon")


def _remembrance_name(game, source):
    """Resolve the material named by an inherited remembrance shop row."""
    row_ids = {
        int(row_id)
        for location in source.get("exact_locations") or ()
        if location.get("location_type") == "remembrance_shop"
        for row_id in location.get("shop_row_ids") or ()
        if str(row_id).isdigit()
    }
    if not row_ids:
        return ""
    # ERR inherits the canonical ER remembrance shop bindings. The live ERR
    # row has the weapon/material IDs but no localized shop name.
    releases = ("err", "er") if game == "err" else ("er",)
    for release_game in releases:
        for row in category_payload(release_game, "shop").get("rows") or ():
            if row.get("id") not in row_ids:
                continue
            match = re.match(r"^\[([^]]+)]", str(row.get("name") or ""))
            if match:
                return match.group(1).strip()
    return ""


def _remembrance_boss(game, remembrance):
    """Link a remembrance description to one unambiguous boss profile."""
    goods = next(
        (row for row in catalog_rows(game, "goods") if _text_key(row.get("name")) == _text_key(remembrance)),
        None,
    )
    if not goods:
        return None, None
    caption = str(goods.get("caption") or "")
    match = re.search(r"Remembrance of (.+?), hewn into", caption, flags=re.I)
    boss_name = match.group(1).strip() if match else ""
    if not boss_name:
        return goods, None

    # Import lazily: the calculated weapon view imports this catalog module.
    from .soulslike_database_release import _soulslike_boss_combat

    bosses = (
        (_soulslike_boss_combat().get("games") or {}).get(game, {}).get("bosses")
        or {}
    )
    full_key = _phrase_key(boss_name).strip()
    full_keys = {full_key, re.sub(r"^the\s+", "", full_key)}
    short_key = _phrase_key(boss_name.split(",", 1)[0]).strip()
    searchable_profiles = []
    for key, profile in bosses.items():
        searchable = _phrase_key(f"{key} {profile.get('name') or ''}").strip()
        searchable_profiles.append((key, profile, searchable))
    candidates = [
        (key, profile)
        for key, profile, searchable in searchable_profiles
        if any(candidate and candidate in searchable for candidate in full_keys)
    ]
    if not candidates and len(short_key) >= 5:
        target_tokens = {
            token for token in full_key.split()
            if len(token) >= 4 and token not in {"lord", "king", "queen"}
        }
        scored = [
            (len(target_tokens.intersection(searchable.split())), key, profile)
            for key, profile, searchable in searchable_profiles
            if short_key in searchable
        ]
        best = max((score for score, _key, _profile in scored), default=0)
        candidates = [
            (key, profile) for score, key, profile in scored if score == best
        ]
    if len(candidates) != 1:
        return goods, None
    key, profile = candidates[0]
    key_location = re.search(r"\(([^()]+)\)\s*$", key)
    location = str(profile.get("location") or "").strip()
    if not location and key_location:
        location = key_location.group(1).strip()
    map_candidates = []
    boss_phrase = _phrase_key(boss_name).strip()
    boss_tokens = {
        token for token in boss_phrase.split()
        if len(token) >= 5 and token not in {"lord", "queen"}
    }
    for marker in map_payload(game).get("markers") or ():
        if marker.get("kind") not in {"boss", "grace"}:
            continue
        marker_phrase = _phrase_key(marker.get("label")).strip()
        overlap = len(boss_tokens.intersection(marker_phrase.split()))
        if boss_phrase == marker_phrase:
            score = 100
        elif overlap:
            score = overlap * 10 + (2 if marker.get("kind") == "boss" else 0)
        else:
            continue
        if marker.get("layer") and marker.get("x") is not None and marker.get("y") is not None:
            map_candidates.append((score, marker))
    boss_map_url = ""
    if map_candidates:
        _score, marker = max(map_candidates, key=lambda row: row[0])
        game_slug = "elden-ring-reforged" if game == "err" else "elden-ring"
        boss_map_url = (
            f"/soulslike/database/{game_slug}/map/?"
            + urlencode({
                "layer": marker["layer"], "x": marker["x"], "y": marker["y"],
                "zoom": 6, "focus": 1, "q": boss_name, "kinds": "boss",
            })
        )
    return goods, {
        "name": boss_name,
        "encounter_name": profile.get("name") or boss_name,
        "location": location,
        "region": str(profile.get("region") or "").strip(),
        "map_url": boss_map_url,
        "url": (
            f"/soulslike/database/bosses/{quote(key, safe='')}/?"
            + urlencode({"game": game})
        ),
    }


@lru_cache(maxsize=1200)
def weapon_player_profile(game, name):
    """Return source-backed lore, effects, and actionable acquisition data."""
    source = weapon_record(game, name)
    if not source:
        return {}
    acquisitions = [dict(row) for row in _weapon_acquisition_rows(game, source)]
    remembrance = _remembrance_name(game, source)
    goods, boss = _remembrance_boss(game, remembrance) if remembrance else (None, None)
    if remembrance:
        boss_step = (
            f"Defeat {boss['name']} in {boss['location']} to receive {remembrance}. "
            if boss and boss.get("location") else
            f"Defeat {boss['name']} to receive {remembrance}. "
            if boss else
            f"Obtain {remembrance}. "
        )
        for row in acquisitions:
            if row.get("source_type") != "remembrance_shop":
                continue
            row.update({
                "label": "Exchange with Finger Reader Enia",
                "description": (
                    boss_step
                    + f"Then exchange it with Finger Reader Enia at Roundtable Hold for {source['name']}."
                ),
                "placements": [{
                    "map_id": "roundtable_hold",
                    "label": "Roundtable Hold · Finger Reader Enia",
                    # Roundtable Hold is an off-world interior. It must not be
                    # represented by a fabricated Lands Between coordinate.
                    "url": "",
                    "map_url": "",
                    "in_chest": False,
                }],
            })

    effects = []
    if source.get("effect_description"):
        effects.append(source["effect_description"])
    lore = str(source.get("lore_description") or "")
    for paragraph in re.split(r"\n\s*\n|\n", lore):
        text = paragraph.strip()
        if text and re.search(
            r"\b(restor\w*|increas\w*|decreas\w*|caus\w*|grant\w*|boost\w*|reduc\w*)\b",
            text,
            re.I,
        ):
            if text not in effects:
                effects.append(text)
    remembrance_payload = None
    if remembrance:
        remembrance_payload = {
            "name": remembrance,
            "url": catalog_detail_url(game, "goods", goods["route_key"]) if goods else "",
            "boss": boss,
        }
    acquisition_map_url = next(
        (
            placement.get("map_url") or placement.get("url")
            for row in acquisitions
            for placement in row.get("placements") or ()
            if placement.get("map_url") or placement.get("url")
        ),
        "",
    )
    map_url = (
        (boss or {}).get("map_url", "")
        if remembrance else acquisition_map_url
    )
    return {
        "source": source,
        "release_versions": weapon_release_versions(game),
        "lore": lore,
        "effects": effects,
        "acquisitions": acquisitions,
        "map_url": map_url,
        "remembrance": remembrance_payload,
    }


@lru_cache(maxsize=6)
def catalog_rows(game, entity_type):
    if game not in _GAME_SLUGS.values() or entity_type not in _ENTITY_FILES:
        return ()
    if entity_type in {
        "affinities", "enkindling", "fortunes", "curios", "runeforging",
        "ashes", "classes", "spirits", "tears",
    }:
        return _system_catalog_rows(game, entity_type)
    if entity_type == "quests":
        return _normalized_quests(game)
    if entity_type == "armor":
        return _armor_catalog_rows(game)
    if entity_type == "talismans":
        return _talisman_catalog_rows(game)
    if entity_type == "weapons":
        return _weapon_catalog_rows(game)
    # Detail/list preparation adds player-facing classification below. Clone
    # the cached source rows so those additions can never leak into another
    # request or game catalog.
    rows = [dict(row) for row in _raw_catalog_rows(game, entity_type)]
    if entity_type == "goods":
        rows = apply_goods_release(rows, game)
    if entity_type == "locations":
        return tuple(_normalize_location_row(game, row) for row in rows if row.get("route_key"))
    if entity_type == "npcs":
        for npc in rows:
            locations = []
            for location in npc.get("locations") or []:
                if str(location.get("marker_id") or "") in _ROUNDTABLE_HOLD_NPC_MARKER_IDS:
                    relocated = dict(location)
                    relocated.update({
                        "layer": ROUNDTABLE_HOLD_MAP_ANCHOR["layer"],
                        "x": round(float(location.get("x")) + ROUNDTABLE_HOLD_MAP_OFFSET["x"], 2),
                        "y": round(float(location.get("y")) + ROUNDTABLE_HOLD_MAP_OFFSET["y"], 2),
                        "world": ROUNDTABLE_HOLD_MAP_ANCHOR["world"],
                        "marker_id": f"reference:{location['marker_id']}",
                        "kind": "npc",
                    })
                    locations.append(relocated)
                    continue
                locations.append(dict(location))
            npc["locations"] = locations
        for quest in _normalized_quests(game):
            matches = [
                npc for npc in rows
                if any(
                    _npc_name_matches(reference, npc.get("name"))
                    for reference in _quest_npc_names(quest)
                )
            ]
            if matches:
                for npc in matches:
                    npc["kind"] = "Quest NPC"
                continue
            name = str(quest.get("primary_npc") or quest.get("name") or "").strip()
            if not name:
                continue
            rows.append({
                "route_key": f"npc-quest-{slugify(name)}",
                "name": name,
                "kind": "Quest NPC",
                "description": f"A character in the {quest['name']} questline.",
                "locations": list(quest.get("locations") or []),
                "quest_only": True,
                "map_query": quest["name"],
            })
    return tuple(row for row in rows if isinstance(row, dict) and row.get("route_key"))


@lru_cache(maxsize=6)
def _route_index(game, entity_type):
    return {row["route_key"]: row for row in catalog_rows(game, entity_type)}


@lru_cache(maxsize=6)
def _name_index(game, entity_type):
    result = {}
    for row in catalog_rows(game, entity_type):
        candidate = row.get("name")
        key = _text_key(candidate)
        if key and key not in result:
            result[key] = row
    return result


def catalog_detail_url(game, entity_type, route_key):
    slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    return f"/soulslike/database/{slug}/{entity_type}/{route_key}/"


def catalog_url_for_name(game, entity_type, name):
    needle = _text_key(name)
    if not needle:
        return ""
    row = _name_index(game, entity_type).get(needle)
    return catalog_detail_url(game, entity_type, row["route_key"]) if row else ""


@lru_cache(maxsize=2)
def _quest_reference_index(game):
    result = {}
    for row in catalog_rows(game, "quests"):
        for value in (row.get("quest_id"), row.get("name")):
            key = _text_key(value)
            if key and key not in result:
                result[key] = row
    return result


def _quest_reference(game, value):
    key = _text_key(value)
    row = _quest_reference_index(game).get(key)
    if not row:
        return {"label": value, "url": ""}
    return {
        "label": row["name"],
        "url": catalog_detail_url(game, "quests", row["route_key"]),
    }


@lru_cache(maxsize=2)
def _quest_npc_link_index(game):
    by_quest, by_npc = {}, {}
    npcs = catalog_rows(game, "npcs")
    for quest in catalog_rows(game, "quests"):
        matches = [
            npc for npc in npcs
            if any(_npc_name_matches(name, npc.get("name")) for name in _quest_npc_names(quest))
        ]
        links = tuple({
            "name": npc["name"],
            "url": catalog_detail_url(game, "npcs", npc["route_key"]),
            "map_url": _map_url(
                "elden-ring-reforged" if game == "err" else "elden-ring",
                (npc.get("locations") or [None])[0],
                query=npc.get("map_query") or npc["name"],
                kinds=(npc.get("locations") or [{}])[0].get("kind") or (
                    "quest" if npc.get("quest_only") else "npc"
                ),
            ) if npc.get("locations") else "",
        } for npc in matches)
        by_quest[quest["route_key"]] = links
        for npc in matches:
            by_npc.setdefault(npc["route_key"], []).append(quest)
    return by_quest, {key: tuple(value) for key, value in by_npc.items()}


def _quest_reference_text(quest):
    """Return player-facing quest copy used for exact catalog relationships."""
    values = [
        quest.get("name"), quest.get("summary"), quest.get("start"),
        *(quest.get("rewards") or []),
        *(quest.get("failure_conditions") or []),
    ]
    for step in quest.get("steps") or []:
        if not isinstance(step, dict):
            continue
        values.extend((
            step.get("title"), step.get("instructions"),
            step.get("location_text"), step.get("warning_or_failure_condition"),
            *(step.get("rewards_text") or []),
        ))
    return " ".join(str(value) for value in values if value)


@lru_cache(maxsize=2)
def _quest_goods_link_index(game):
    """Connect exact item names/IDs stated by the ordered quest handoff."""
    goods = catalog_rows(game, "goods")
    goods_by_id = {int(row["id"]): row for row in goods if row.get("id") is not None}
    prepared_names = tuple(
        (_phrase_key(row.get("name")), row)
        for row in goods if len(_phrase_key(row.get("name")).strip()) >= 5
    )
    by_quest, by_goods = {}, {}
    for quest in catalog_rows(game, "quests"):
        reference_text = _quest_reference_text(quest)
        searchable = _phrase_key(reference_text)
        matched = {
            row["route_key"]: row
            for phrase, row in prepared_names if phrase in searchable
        }
        for goods_id in re.findall(r"\bGoods\s+(\d+)\b", reference_text, flags=re.I):
            row = goods_by_id.get(int(goods_id))
            if row:
                matched[row["route_key"]] = row
        linked = tuple(sorted(matched.values(), key=lambda row: row["name"].casefold()))
        by_quest[quest["route_key"]] = linked
        for row in linked:
            by_goods.setdefault(row["route_key"], []).append(quest)
    return by_quest, {key: tuple(value) for key, value in by_goods.items()}


def _quest_database_url(game, category, name):
    game_slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    if category == "weapons":
        return (
            f"/soulslike/database/weapons/{quote(name, safe='')}/?"
            + urlencode({"game": game})
        )
    return (
        f"/soulslike/database/{game_slug}/?"
        + urlencode({"category": category, "view": "detailed", "q": name})
    )


@lru_cache(maxsize=2)
def _quest_relation_catalogs(game):
    """Load the version-pinned names once for shared quest relationships."""
    # Imported lazily to avoid the database release module's catalog import
    # cycle while keeping quest pages on the same version-pinned datasets.
    from .soulslike_database_release import (
        _err_builder_regulation,
        _vanilla_builder_regulation,
    )

    regulation = (
        _err_builder_regulation() if game == "err"
        else _vanilla_builder_regulation()
    )
    return (
        ("weapons", "Weapon", "weapon", tuple(regulation.get("weapons") or {})),
        ("armor", "Armor", "armor", tuple(regulation.get("armor") or {})),
        ("talismans", "Talisman", "talisman", tuple(regulation.get("talismans") or {})),
        ("spells", "Magic", "spell", tuple(regulation.get("magic") or {})),
    )


def _quest_related_catalog_links(game, quest):
    """Link only exact equipment and magic names present in quest copy."""
    searchable = _phrase_key(_quest_reference_text(quest))
    specs = _quest_relation_catalogs(game)
    matched_phrases = {
        _phrase_key(name)
        for _, _, _, rows in specs
        for name in rows
        if len(_phrase_key(name).strip()) >= 5
        and _phrase_key(name) in searchable
    }
    matched_phrases.update(
        _phrase_key(row.get("name"))
        for row in catalog_rows(game, "goods")
        if len(_phrase_key(row.get("name")).strip()) >= 5
        and _phrase_key(row.get("name")) in searchable
    )
    links = []
    for category, label, map_category, rows in specs:
        for name in rows:
            name = str(name or "").strip()
            phrase = _phrase_key(name)
            if len(phrase.strip()) < 5 or phrase not in searchable:
                continue
            if any(
                len(other) > len(phrase) and phrase.strip() in other.strip()
                for other in matched_phrases
            ):
                # Do not turn WEATHERED DAGGER into an unrelated Dagger link,
                # or otherwise let a shorter catalog name steal a longer one.
                continue
            locations = map_item_acquisitions(game, map_category, name)
            links.append({
                "name": name,
                "kind": label,
                "image_url": item_icon_url(game, map_category, name),
                "url": _quest_database_url(game, category, name),
                "map_url": _map_url(
                    "elden-ring-reforged" if game == "err" else "elden-ring",
                    locations[0], query=name,
                    kinds=locations[0].get("map_kind") or map_category,
                ) if locations else "",
                "location_count": len(locations),
            })
    return tuple(sorted(
        links, key=lambda row: (row["kind"].casefold(), row["name"].casefold())
    ))


def _quest_boss_links(game, quest):
    """Return unambiguous boss matchups explicitly named by quest copy."""
    from .soulslike_database_release import _soulslike_boss_combat

    searchable = _phrase_key(_quest_reference_text(quest))
    bosses = (
        (_soulslike_boss_combat().get("games") or {}).get(game, {}).get("bosses")
        or {}
    )
    candidates = {}
    for key, profile in bosses.items():
        name = str(profile.get("name") or "").strip()
        aliases = {name}
        duo_name = re.sub(r"\s*\(Duo\)\s*$", "", name, flags=re.I).strip()
        if duo_name != name:
            aliases.update((duo_name, f"{duo_name}s"))
        if not any(
            len(_phrase_key(alias).strip()) >= 5
            and _phrase_key(alias) in searchable
            for alias in aliases
        ):
            continue
        candidates.setdefault(name, []).append((key, profile))

    links = []
    for name, matches in candidates.items():
        if len(matches) != 1:
            # Repeated bosses need location-level evidence; do not guess which
            # encounter a quest means merely because its display name appears.
            location_matches = [
                row for row in matches
                if _phrase_key(str(row[0]).removeprefix(name).strip(" ()"))
                in searchable
            ]
            if len(location_matches) != 1:
                continue
            matches = location_matches
        key, profile = matches[0]
        links.append({
            "name": profile.get("name") or name,
            "url": (
                f"/soulslike/database/bosses/{quote(key, safe='')}/?"
                + urlencode({"game": game})
            ),
        })
    return tuple(sorted(links, key=lambda row: row["name"].casefold()))


def _prepared_map_locations(game, entity_type, source):
    game_slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    result, seen_locations = [], set()
    curio_name = (
        curio_name_for_goods(source.get("name"), source.get("id"))
        if game == "err" and entity_type == "goods" else ""
    )
    if curio_name:
        _base_goods_name, sealed_goods_name = curio_goods_names(curio_name)
        return _curio_map_locations(game, {
            "name": curio_name,
            "sealed_goods_name": sealed_goods_name,
            "acquisition": (
                f"Found as {sealed_goods_name}. Unlock the sealed Curio with "
                "Ember Pieces at a Site of Grace."
            ),
        })
    if entity_type in {
        "goods", "armor", "talismans", "weapons", "tears", "spirits",
    }:
        map_category = {
            "goods": "item", "armor": "armor", "talismans": "talisman",
            "weapons": "weapon", "tears": "item", "spirits": "item",
        }[entity_type]
        map_rows = map_item_acquisitions(game, map_category, source["name"])
        piece_kind = {
            "Rune Piece": "rune_piece",
            "Ember Piece": "ember_piece",
        }.get(source.get("name")) if game == "err" and entity_type == "goods" else None
        if len(map_rows) > 100:
            layer = (
                "shadow_realm" if piece_kind == "ember_piece" else
                (map_rows[0].get("map_layer") or "lands_between")
            )
            result.append({
                "display_label": f"{len(map_rows):,} exact mapped placements",
                "description": "Open the interactive map to browse every mapped placement.",
                "map_url": (
                    f"/soulslike/database/{game_slug}/map/?"
                    + urlencode({
                        "layer": layer, "zoom": 1,
                        "kinds": piece_kind or map_category, "q": source["name"],
                        "focus": 1,
                    })
                ),
                "placement_count": len(map_rows),
            })
            return result
        for row in map_rows:
            entry = dict(row)
            entry["display_label"] = (
                entry.get("description") or entry.get("label") or "Map location"
                if entity_type in {"tears", "spirits"}
                else entry.get("label") or "Map location"
            )
            entry["map_url"] = _map_url(
                game_slug, entry, query=source["name"],
                kinds=entry.get("map_kind") or map_category,
            )
            result.append(entry)
            seen_locations.add((
                entry.get("map_layer"), round(float(entry.get("map_x") or 0)),
                round(float(entry.get("map_y") or 0)),
            ))
        for row in source.get("event_locations") or []:
            identity = (
                row.get("layer"), round(float(row.get("x") or 0)),
                round(float(row.get("y") or 0)),
            )
            if identity in seen_locations:
                continue
            entry = dict(row)
            entry["display_label"] = f"{entry.get('label', 'Acquisition area')} · {entry.get('world', '')}".strip(" ·")
            entry["map_url"] = _map_url(
                game_slug, entry, query=source["name"],
                kinds=entry.get("kind") or "item",
            )
            result.append(entry)
    else:
        kinds = {
            "npcs": "quest" if source.get("quest_only") else "npc",
            "quests": "quest",
            "locations": "dungeon,grace",
        }.get(entity_type, "")
        for row in source.get("locations") or []:
            entry = dict(row)
            if (
                entity_type == "quests" and entry.get("step_id")
                and not entry.get("shared_map_anchor")
            ):
                entry["marker_id"] = f"{game}:quest:{entry['step_id']}"
            entry["display_label"] = entry.get("world") or "Map location"
            entry["map_url"] = _map_url(
                game_slug, entry,
                query=source.get("map_query") or source["name"],
                kinds=entry.get("kind") or kinds,
            )
            result.append(entry)
    return result


def _npc_map_context(game, location):
    """Add useful, conservative place names to a legacy NPC map pin."""
    try:
        x, y = float(location["x"]), float(location["y"])
    except (KeyError, TypeError, ValueError):
        return {"area_name": "", "nearest_grace": ""}
    layer = location.get("layer") or "lands_between"
    nearby = []
    for marker in (map_payload(game) or {}).get("markers", ()):
        if marker.get("layer") != layer:
            continue
        try:
            distance = math.hypot(float(marker["x"]) - x, float(marker["y"]) - y)
        except (KeyError, TypeError, ValueError):
            continue
        nearby.append((distance, marker))

    def closest(kind, maximum_distance):
        matches = [
            (distance, marker) for distance, marker in nearby
            if marker.get("kind") == kind and marker.get("label")
            and distance <= maximum_distance
        ]
        return min(matches, default=(None, {}), key=lambda row: row[0])[1]

    area = closest("region", 600)
    grace = closest("grace", 500)
    return {
        "area_name": str(area.get("label") or "").strip(),
        "nearest_grace": str(grace.get("label") or "").strip(),
    }


def _prepare_npc_detail(game, item):
    locations = []
    for source_location in item.get("map_locations") or ():
        location = dict(source_location)
        context = _npc_map_context(game, location)
        area_name = context["area_name"]
        layer_name = str(location.get("world") or "").strip()
        location["area_name"] = area_name
        location["nearest_grace"] = context["nearest_grace"]
        location["display_label"] = area_name or layer_name or "Mapped appearance"
        details = []
        if area_name and layer_name and _text_key(area_name) != _text_key(layer_name):
            details.append(f"{layer_name} map")
        if context["nearest_grace"]:
            details.append(f"Closest mapped Site of Grace: {context['nearest_grace']}")
        location["description"] = ". ".join(details) + ("." if details else "")
        locations.append(location)
    item["map_locations"] = locations

    is_merchant = "merchant" in _text_key(item.get("name"))
    item["npc_role"] = "Merchant" if is_merchant else (
        "Quest character" if item.get("kind") == "Quest NPC" else "NPC"
    )
    item["npc_icon"] = "fa-shop" if is_merchant else "fa-user"
    item["area_names"] = tuple(dict.fromkeys(
        row["area_name"] for row in locations if row.get("area_name")
    ))
    first = locations[0] if locations else {}
    existing_description = str(item.get("description") or "").strip()
    if not existing_description or existing_description.startswith("Known map appearances for "):
        place = first.get("area_name") or first.get("world") or "the mapped location below"
        opening = "A merchant" if is_merchant else "A character"
        item["description"] = f"{opening} found in {place}."
        if first.get("nearest_grace"):
            item["description"] += (
                f" The closest mapped Site of Grace is {first['nearest_grace']}."
            )
    return item


def _curio_map_locations(game, item):
    game_slug = "elden-ring-reforged"
    locations = []
    for source in map_item_acquisitions(
        game, "item", item.get("sealed_goods_name") or "",
    ):
        location = dict(source)
        context = _npc_map_context(game, {
            "layer": location.get("map_layer"),
            "x": location.get("map_x"),
            "y": location.get("map_y"),
        })
        area = context.get("area_name") or "Realm of Shadow"
        location.update({
            "display_label": f"Exact pickup · {area}",
            "description": item.get("acquisition") or "Exact regulation-backed pickup.",
            "location_accuracy": "exact",
            "map_url": _map_url(
                game_slug, location,
                query=item.get("sealed_goods_name") or item["name"],
                kinds="item",
            ),
        })
        locations.append(location)
    if locations:
        return locations

    anchor = CURIO_ROUTE_ANCHORS.get(item.get("name"))
    if not anchor:
        return locations
    label, guidance = anchor
    marker = next((
        row for row in (map_payload(game) or {}).get("markers", ())
        if row.get("kind") == "grace" and row.get("label") == label
    ), None)
    if marker:
        location = {
            "layer": marker.get("layer"),
            "x": marker.get("x"), "y": marker.get("y"),
            "marker_id": marker.get("id"),
            "display_label": f"Route anchor · {label}",
            "description": guidance,
            "location_accuracy": "route_anchor",
        }
        location["map_url"] = _map_url(
            game_slug, location, query=label, kinds="grace",
        )
        locations.append(location)
    return locations


def _quest_link(game, quest):
    locations = _prepared_map_locations(game, "quests", quest)
    return {
        "name": quest["name"],
        "url": catalog_detail_url(game, "quests", quest["route_key"]),
        "summary": quest.get("summary") or "",
        "map_url": locations[0]["map_url"] if locations else "",
        "npc_links": _quest_npc_link_index(game)[0].get(quest["route_key"], ()),
        "npc_consequence_count": len(quest.get("npc_consequences") or []),
        "alternate_outcome_count": len(quest.get("alternate_outcomes") or []),
    }


def _goods_link(game, goods):
    locations = _prepared_map_locations(game, "goods", goods)
    return {
        "name": goods["name"], "kind": goods.get("kind") or "Item",
        "image_url": item_icon_url(game, goods.get("icon_category", "item"), goods["name"]),
        "url": catalog_detail_url(game, "goods", goods["route_key"]),
        "map_url": locations[0]["map_url"] if locations else "",
        "location_count": len(locations),
    }


def _remembrance_exchange_links(game, remembrance):
    if game != "err" or remembrance.get("kind") != "Remembrance":
        return ()
    rows_by_id = {
        int(row["id"]): row
        for row in catalog_rows(game, "goods")
        if row.get("id") is not None
    }
    result = []
    for exchange in _ERR_REMEMBRANCE_EXCHANGES.get(
        int(remembrance.get("id") or 0), ()
    ):
        reward = rows_by_id.get(exchange["goods_id"])
        if not reward or reward.get("name") != exchange["name"]:
            continue
        result.append({
            **exchange,
            "rune_cost_display": f"{exchange['rune_cost']:,}",
            "kind": reward.get("kind") or "Reward",
            "description": reward.get("description") or "",
            "image_url": item_icon_url(
                game, reward.get("icon_category", "item"), reward["name"]
            ),
            "url": catalog_detail_url(game, "goods", reward["route_key"]),
            "remembrance_name": remembrance["name"],
        })
    return tuple(result)


def _location_item_link(game, source):
    item_type = source.get("item_type")
    name = source.get("name") or "Unknown item"
    icon_category = {
        "protector": "armor", "accessory": "talisman", "goods": "item",
        "weapon": "weapon", "magic": "spell",
    }.get(item_type, "item")
    url = catalog_url_for_name(game, "goods", name) if item_type == "goods" else ""
    if not url and item_type in {"protector", "accessory"}:
        url = catalog_url_for_name(
            game, "armor" if item_type == "protector" else "talismans", name,
        )
    if not url and item_type in {"weapon", "protector", "accessory", "magic"}:
        category = {
            "weapon": "weapons", "protector": "armor",
            "accessory": "talismans", "magic": "spells",
        }[item_type]
        slug = "elden-ring-reforged" if game == "err" else "elden-ring"
        url = f"/soulslike/database/{slug}/?{urlencode({'category': category, 'q': name})}"
    row = dict(source)
    row.update({"image_url": item_icon_url(game, icon_category, name), "url": url})
    return row


def _location_quest_links(game, location):
    needle = _phrase_key(location.get("name"))
    return tuple(
        _quest_link(game, quest) for quest in catalog_rows(game, "quests")
        if any(
            needle in _phrase_key(step.get("location_text"))
            for step in quest.get("steps") or [] if isinstance(step, dict)
        )
    )


@ratelimit(key="ip", rate="120/m", block=True)
@require_GET
def api_er_err_reference_catalog(request, game, entity_type):
    if game not in _GAME_SLUGS.values() or entity_type not in _ENTITY_FILES:
        raise Http404("Catalog not found")
    source_rows = catalog_rows(game, entity_type)
    kind_filter = _text_key(request.GET.get("kind"))
    if entity_type == "goods" and kind_filter:
        source_rows = tuple(
            row for row in source_rows
            if _text_key(row.get("kind")) == kind_filter
            and not str(row.get("name") or "").startswith("[DEV]")
        )
    rows = []
    for source in source_rows:
        row = {
            "route_key": source["route_key"], "name": source["name"],
            "kind": source.get("kind") or _ENTITY_LABELS[entity_type],
            "description": source.get("description") or "",
            "detail_url": catalog_detail_url(game, entity_type, source["route_key"]),
        }
        if entity_type == "goods":
            goods_locations = (
                _prepared_map_locations(game, "goods", source)
                if game == "err" and curio_name_for_goods(
                    source.get("name"), source.get("id"),
                )
                else ()
            )
            row.update({
                "image_url": item_icon_url(game, source.get("icon_category", "item"), source["name"]),
                "max_quantity": source.get("max_quantity", 0),
                "price": source.get("price", 0), "weight": source.get("weight", 0),
                "fp_cost": source.get("fp_cost", 0), "hp_cost": source.get("hp_cost", 0),
                "base_spirit_hp": source.get("base_spirit_hp"),
                "location_count": len(goods_locations),
                "location_summary": (
                    goods_locations[0].get("display_label")
                    if goods_locations else "Location not yet verified"
                ),
                "location_verified": any(
                    location.get("location_accuracy") == "exact"
                    for location in goods_locations
                ),
            })
        elif entity_type == "armor":
            map_rows = map_item_acquisitions(game, "armor", source["name"])
            row.update({
                "image_url": item_icon_url(game, "armor", source["name"]),
                "location_count": len(map_rows),
                "location_summary": (
                    map_rows[0].get("label") if map_rows
                    else "Location not yet verified"
                ),
                "defense": source.get("defense") or {},
                "resistances": source.get("resistances") or {},
                "poise": source.get("poise", 0),
                "weight": source.get("weight", 0),
                "passive_effects": source.get("passive_effects") or [],
            })
        elif entity_type == "talismans":
            map_rows = map_item_acquisitions(game, "talisman", source["name"])
            row.update({
                "image_url": item_icon_url(game, "talisman", source["name"]),
                "location_count": len(map_rows),
                "location_summary": (
                    map_rows[0].get("label") if map_rows
                    else source.get("acquisition_summary") or "Location not yet verified"
                ),
                "location_verified": bool(map_rows),
                "has_player_acquisition": bool(source.get("has_player_acquisition")),
                "effect": source.get("effect") or "",
                "weight": source.get("weight", 0),
                "equip_load_mult": source.get("equip_load_mult", 1),
                "modifiers": source.get("modifiers") or {},
            })
        elif entity_type == "weapons":
            map_rows = map_item_acquisitions(game, "weapon", source["name"])
            row.update({
                "image_url": item_icon_url(game, "weapon", source["name"]),
                "location_count": len(map_rows),
                "location_summary": source.get("acquisition_summary") or "Location not yet verified",
                "location_verified": bool(map_rows),
                "has_player_acquisition": bool(source.get("has_player_acquisition")),
                "weight": source.get("weight", 0),
                "requirements": source.get("requirements") or {},
                "skill": source.get("skill") or {},
                "category": source.get("type") or "weapon",
                "caption": source.get("caption") or "",
                "release_versions": source.get("release_versions") or {},
            })
        else:
            row["location_count"] = len(source.get("locations") or [])
            if entity_type in {"tears", "spirits"}:
                map_rows = map_item_acquisitions(game, "item", source["name"])
                row.update({
                    "location_count": len(map_rows),
                    "location_summary": (
                        map_rows[0].get("description")
                        or map_rows[0].get("label")
                        if map_rows else "Location not yet verified"
                    ),
                    "location_verified": bool(map_rows),
                })
            elif entity_type == "quests":
                row["step_count"] = len(source.get("steps") or [])
                row["npc_count"] = len(_quest_npc_link_index(game)[0].get(source["route_key"], ()))
                row["item_count"] = len(_quest_goods_link_index(game)[0].get(source["route_key"], ()))
            elif entity_type == "npcs":
                row["quest_count"] = len(_quest_npc_link_index(game)[1].get(source["route_key"], ()))
            elif entity_type == "locations":
                row.update({
                    "boss_count": len(source.get("bosses") or []),
                    "enemy_count": len(source.get("enemies") or []),
                    "item_count": len(source.get("items") or []),
                })
        rows.append(row)
    return JsonResponse({entity_type: rows, "count": len(rows)})


@add_web_user_context
def er_err_catalog_detail(request, game_slug, entity_type, route_key):
    game = _GAME_SLUGS.get(str(game_slug or "").casefold())
    if not game or entity_type not in _ENTITY_FILES:
        raise Http404("Catalog entry not found")
    source = _route_index(game, entity_type).get(route_key)
    if not source:
        raise Http404("Catalog entry not found")
    item = _clean_player_data(dict(source))
    item["modifier_rows"] = _player_effect_rows(item.get("modifiers"))
    item["mechanic"] = _structured_mechanic(item.get("unique_effects"))
    item["duration_label"] = _duration_label(item.get("duration"))
    if item.get("tiers"):
        item["tiers"] = [
            {
                **tier,
                "static_effect_rows": _player_effect_rows(
                    tier.get("static_effect")
                ),
            }
            if isinstance(tier, dict) else tier
            for tier in item["tiers"]
        ]
    if entity_type in {
        "affinities", "enkindling", "fortunes", "curios", "runeforging",
        "ashes", "classes", "spirits", "tears",
    }:
        if entity_type == "tears":
            item["map_locations"] = _prepared_map_locations(
                game, entity_type, item,
            )
        if entity_type == "spirits":
            item["map_locations"] = _prepared_map_locations(
                game, entity_type, item,
            )
            item["availability_label"] = item.get("availability") or ""
            acquisition = str(item.get("acquisition") or "").strip()
            if _text_key(acquisition) in {
                "base game", "shadow of the erdtree", "dlc",
            }:
                item["availability_label"] = acquisition
                item["acquisition"] = ""
        if entity_type == "curios":
            item["map_locations"] = _curio_map_locations(game, item)
            item["has_exact_map_location"] = any(
                row.get("location_accuracy") == "exact"
                for row in item["map_locations"]
            )
        if entity_type == "classes":
            attribute_specs = (
                ("vigor", "Vigor", "fa-heart"),
                ("mind", "Mind", "fa-droplet"),
                ("endurance", "Endurance", "fa-person-running"),
                ("strength", "Strength", "fa-hand-fist"),
                ("dexterity", "Dexterity", "fa-feather"),
                ("intelligence", "Intelligence", "fa-wand-magic-sparkles"),
                ("faith", "Faith", "fa-sun"),
                ("arcane", "Arcane", "fa-eye"),
            )
            item["attribute_rows"] = tuple({
                "key": key, "label": label, "icon": icon,
                "value": item.get(key, 0),
            } for key, label, icon in attribute_specs)
            item["starting_loadout"] = _class_starting_loadout(game, item)
        icon_category = {
            "ashes": "ash_of_war", "spirits": "item", "tears": "item",
            "runeforging": "item",
        }.get(entity_type)
        hero_icon_url = (
            item_icon_url(game, icon_category, item.get("name"))
            if icon_category else ""
        )
        if entity_type == "curios":
            hero_icon_url = item.get("image_url") or ""
        if entity_type == "ashes" and not hero_icon_url:
            hero_icon_url = item_icon_url(
                game, "ash_of_war", f"Ash of War: {item.get('name', '')}"
            )
        return render(request, "questlog_web/er_err_system_detail.html", {
            "web_user": request.web_user,
            "active_page": "soulslike_database",
            "database_slug": game_slug,
            "entity_type": entity_type,
            "entity_label": _ENTITY_LABELS[entity_type],
            "game_name": (
                "Elden Ring Reforged" if game == "err" else "Elden Ring"
            ),
            "item": item,
            "hero_icon_url": hero_icon_url,
            "entity_icon": _SYSTEM_DETAIL_ICONS[entity_type],
            "back_url": (
                f"/soulslike/database/{game_slug}/?"
                + urlencode({"category": entity_type, "view": "detailed"})
            ),
        })
    item.setdefault("caption", "")
    item["image_url"] = item_icon_url(
        game, item.get("icon_category", "item"), item.get("name")
    ) if entity_type in {"goods", "armor", "talismans", "weapons"} else ""
    item["map_locations"] = _prepared_map_locations(game, entity_type, item)
    if entity_type == "armor":
        item["armor_acquisition_rows"] = _armor_acquisition_rows(game, item)
        item["loadout_evidence_count"] = sum(
            1 for row in (
                list(item.get("acquisitions") or [])
                + list(item.get("non_map_acquisitions") or [])
            )
            if row.get("source_type") == "character_loadout"
        )
    if entity_type == "talismans":
        item["talisman_acquisition_rows"] = _talisman_acquisition_rows(game, item)
    if entity_type == "weapons":
        item["weapon_acquisition_rows"] = _weapon_acquisition_rows(game, item)
    if entity_type == "quests":
        item["npc_links"] = _quest_npc_link_index(game)[0].get(item["route_key"], ())
        item["quest_item_links"] = tuple(
            _goods_link(game, row)
            for row in _quest_goods_link_index(game)[0].get(item["route_key"], ())
        )
        item["related_catalog_links"] = _quest_related_catalog_links(game, item)
        item["boss_links"] = _quest_boss_links(game, item)
        item["related_quest_links"] = [
            _quest_reference(game, value)
            for value in item.get("related_quests") or []
        ]
        item["prerequisite_links"] = [
            _quest_reference(game, value)
            for value in item.get("prerequisites") or []
        ]
        step_index = {
            step.get("step_id"): step
            for step in item.get("steps") or [] if isinstance(step, dict)
        }
        prepared_steps = []
        for source_step in item.get("steps") or []:
            if not isinstance(source_step, dict):
                continue
            step = dict(source_step)
            location = _quest_coordinate_location(step)
            if location and not location.get("shared_map_anchor"):
                location["marker_id"] = f"{game}:quest:{step.get('step_id') or ''}"
            step["map_url"] = _map_url(
                game_slug, location, query=item["name"],
                kinds=(location or {}).get("kind") or "quest",
            ) if location else ""
            step["prerequisite_labels"] = [
                (step_index.get(step_id) or {}).get("title") or step_id
                for step_id in step.get("prerequisites") or []
            ]
            prepared_steps.append(step)
        item["steps"] = prepared_steps
    elif entity_type == "npcs":
        quests = _quest_npc_link_index(game)[1].get(item["route_key"], ())
        item["quest_links"] = tuple(_quest_link(game, quest) for quest in quests)
        linked_goods = {}
        for quest in quests:
            for row in _quest_goods_link_index(game)[0].get(quest["route_key"], ()):
                linked_goods[row["route_key"]] = row
        item["quest_item_links"] = tuple(
            _goods_link(game, row)
            for row in sorted(linked_goods.values(), key=lambda value: value["name"].casefold())
        )
        _prepare_npc_detail(game, item)
    elif entity_type == "goods":
        item["quest_links"] = tuple(
            _quest_link(game, quest)
            for quest in _quest_goods_link_index(game)[1].get(item["route_key"], ())
        )
        curio_name = (
            curio_name_for_goods(item.get("name"), item.get("id"))
            if game == "err" else ""
        )
        if curio_name:
            item["related_url"] = catalog_detail_url(
                game, "curios", slugify(curio_name),
            )
            item["related_label"] = "Open complete Curio effects and acquisition"
        item["remembrance_exchanges"] = _remembrance_exchange_links(game, item)
        item["sell_value_display"] = f"{int(item.get('sell_value') or 0):,}"
        if item.get("kind") == "Remembrance":
            # Shop rows for remembrance menu availability are not player
            # purchases. The exchange cards above are the useful transaction.
            item["acquisitions"] = []
    elif entity_type == "locations":
        boss_game = "err" if game == "err" else "elden_ring"
        item["bosses"] = tuple({
            **boss,
            "url": f"/soulslike/database/bosses/{quote(boss['key'], safe='')}/?{urlencode({'game': boss_game})}",
        } for boss in item.get("bosses") or [])
        item["items"] = tuple(_location_item_link(game, row) for row in item.get("items") or [])
        item["quest_links"] = _location_quest_links(game, item)
    return render(request, "questlog_web/er_err_catalog_detail.html", {
        "web_user": request.web_user, "active_page": "soulslike_database",
        "database_game": game,
        "database_game_label": "Elden Ring Reforged" if game == "err" else "Elden Ring",
        "database_slug": game_slug, "entity_type": entity_type,
        "entity_label": _ENTITY_LABELS[entity_type], "item": item,
    })


def _map_url(game_slug, row, query="", kinds=""):
    params = {
        "layer": row.get("map_layer") or row.get("layer") or "lands_between",
        "x": round(float(row.get("map_x", row.get("x", 0)))),
        "y": round(float(row.get("map_y", row.get("y", 0)))),
        "zoom": 6,
        "focus": 1,
    }
    if query:
        params["q"] = str(query)[:100]
    if kinds:
        params["kinds"] = kinds
    if row.get("marker_id"):
        params["marker"] = str(row["marker_id"])[:190]
    return f"/soulslike/database/{game_slug}/map/?" + urlencode(params)
