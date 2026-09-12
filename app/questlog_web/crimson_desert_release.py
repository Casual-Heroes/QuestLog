"""Version-pinned Crimson Desert catalog adapter.

The 1.0.0.2760 handoff contains publication-ready catalog identity,
classification, enhancement tiers, and item icons. Runtime combat formulae are
still gated by the handoff, so this module never derives damage or defense.
"""

from functools import lru_cache
import hashlib
import html
import json
from pathlib import Path
import re


BUILD = "1.0.0.2760"
DATA_ROOT = Path(__file__).resolve().parent / "data" / "crimson_desert_1_0_0_2760"
STATIC_ROOT = (
    Path(__file__).resolve().parent
    / "static" / "questlog_web" / "crimson_desert" / "1_0_0_2760"
)
STATIC_URL = "/static/questlog_web/crimson_desert/1_0_0_2760/"
EXPECTED_CANDIDATE_SHA256 = "42762c074d61d9320094c69c29cd477c617832d5ebf177a47fe58ca9f60286ee"
EXPECTED_ICON_MANIFEST_SHA256 = "da69c51b3fc13565b399ed39d37f8cb3ddcecbbeccdfe95784742e2ec69475ab"

EQUIPMENT_CATEGORY_CLASSES = {
    "weapons": {"weapons"},
    "armor": {"armor"},
    "accessories": {"accessories"},
    "companions": {"companion_equipment"},
    "mounts": {"vehicle_equipment"},
}
FEED_CATEGORIES = {"items": ("consumables", "materials", "tools")}
CATEGORY_CLASSES = {**EQUIPMENT_CATEGORY_CLASSES, **FEED_CATEGORIES}
BUILDER_SLOTS = (
    ("main_hand", "Main hand", "Choose the weapon that defines the build."),
    ("off_hand", "Off hand", "Pair a shield, second weapon, or support item."),
    ("head", "Head", "Helms and headwear."),
    ("body", "Body", "Your main armor piece."),
    ("hands", "Hands", "Gloves and hand armor."),
    ("feet", "Feet", "Boots and leg armor."),
    ("cloak", "Cloak", "Cloaks and back pieces."),
    ("necklace", "Necklace", "One necklace slot."),
    ("earring", "Earring", "One earring slot."),
    ("ring", "Ring", "One ring slot."),
)


def _read_json(name):
    with (DATA_ROOT / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _plain_text(value):
    value = re.sub(r"<\s*br\s*/?\s*>", " ", str(value or ""), flags=re.I)
    value = re.sub(r"<[^>]+>", "", value)
    return " ".join(html.unescape(value).split())


def _safe_icon_url(value):
    relative = str(value or "").replace("\\", "/")
    if relative.startswith("webp/"):
        relative = relative[5:]
    if not relative or relative.startswith("/") or ".." in relative.split("/"):
        return ""
    return f"{STATIC_URL}{relative}" if (STATIC_ROOT / relative).is_file() else ""


@lru_cache(maxsize=1)
def release_status():
    readiness = _read_json("release-readiness.json")
    contract = _read_json("ingest-contract.json")
    candidate_path = DATA_ROOT / "builder-candidates.jsonl"
    icon_manifest_path = DATA_ROOT / "item-icon-manifest.jsonl"
    candidate_sha = _sha256(candidate_path)
    icon_manifest_sha = _sha256(icon_manifest_path)
    return {
        "build": BUILD,
        "candidate_count": int(readiness.get("builder_candidates") or 0),
        "equipment_count": int(readiness.get("equipment_records") or 0),
        "classification": readiness.get("classification"),
        "catalog_ready": candidate_sha == EXPECTED_CANDIDATE_SHA256,
        "candidate_sha256": candidate_sha,
        "icons_ready": icon_manifest_sha == EXPECTED_ICON_MANIFEST_SHA256,
        "icon_count": 4584,
        "formula_ready": readiness.get("combat_matchup_formula") == "verified",
        "safe_for_site": tuple(readiness.get("safe_for_site") or ()),
        "must_label_unvalidated": tuple(readiness.get("must_label_unvalidated") or ()),
        "null_policy": contract.get("null_policy"),
    }


def _stat_rows(stats_by_tier):
    labels = {
        "DDD": "Attack",
        "DPV": "Defense",
        "CriticalRate": "Critical rate level",
        "AttackSpeedRate": "Attack speed level",
        "MoveSpeedRate": "Move speed level",
    }
    tiers = []
    for tier_name, values in (stats_by_tier or {}).items():
        stats = []
        for value in values or ():
            raw = value.get("raw_change_mb")
            source_name = str(value.get("stat_name") or "")
            kind = str(value.get("kind") or "")
            # The handoff validates displayed DDD/DPV and additive level stats.
            # Other raw fields stay out of the player UI until their units are
            # proven. Zero rows add noise without changing a loadout.
            if raw in (None, 0) or not (
                source_name in {"DDD", "DPV"} or kind == "per level"
            ):
                continue
            displayed = float(raw) / 1000 if source_name in {"DDD", "DPV"} else raw
            if isinstance(displayed, float) and displayed.is_integer():
                displayed = int(displayed)
            stats.append({
                "id": str(value.get("stat_id") or ""),
                "key": source_name,
                "name": labels.get(source_name, source_name or "Stat"),
                "raw_value": raw,
                "value": displayed,
                "display_value": f"{displayed:,}" if isinstance(displayed, (int, float)) else str(displayed),
                "kind": kind,
            })
        tiers.append({"name": str(tier_name), "stats": tuple(stats)})
    return tuple(tiers)


def _pretty_internal(value, prefix=""):
    value = str(value or "")
    if prefix and value.casefold().startswith(prefix.casefold()):
        value = value[len(prefix):]
    return " ".join(value.replace("_", " ").split()).strip().title()


def _present_equipment(row, item_names=None):
    item_names = item_names or {}
    slots = tuple(value for value in (row.get("slots") or ()) if isinstance(value, str))
    socket = row.get("socket") or {}
    catalog_data = row.get("catalog") or {}
    icon_url = _safe_icon_url(row.get("icon"))
    recipes = []
    for recipe in row.get("recipes") or ():
        materials = []
        for material in recipe.get("materials") or ():
            item_id = str(material.get("item") or "")
            if not item_id or item_id == "0" or not material.get("count"):
                continue
            materials.append({
                "id": item_id,
                "name": item_names.get(item_id) or f"Item {item_id}",
                "count": int(material.get("count") or 0),
                "level": int(material.get("level") or 0),
            })
        recipes.append({
            "from": recipe.get("from"),
            "to": recipe.get("to"),
            "materials": tuple(materials),
        })
    stores = tuple({
        "id": str(value.get("id") or ""),
        "name": _pretty_internal(value.get("name"), "Store_") or f'Store {value.get("id")}',
        "buyable": bool(value.get("buyable")),
        "refills": value.get("refills"),
    } for value in row.get("stores") or () if value.get("buyable"))
    stat_tiers = _stat_rows(row.get("stats_by_tier"))
    default_tier_index = next((
        index for index, value in enumerate(stat_tiers)
        if value["name"].casefold() == "enhance +0"
    ), 0)
    has_stats = any(tier["stats"] for tier in stat_tiers)
    tier = int(row.get("tier") or 0)
    recommendation_score = (
        tier * 100 + (25 if has_stats else 0) + (12 if recipes else 0)
        + (8 if stores else 0) + (5 if row.get("description") else 0)
        - (1000 if str(row.get("slug") or "").startswith("Quest_") else 0)
    )
    return {
        "id": str(row.get("id")),
        "slug": str(row.get("slug") or ""),
        "name": _plain_text(row.get("name")) or "Unnamed equipment",
        "description": _plain_text(row.get("description")),
        "item_class": str(row.get("class") or ""),
        "equip_type": _plain_text(row.get("equip_type")) or "Equipment",
        "tier": tier,
        "slots": slots,
        "slot_confidence": str(row.get("slot_confidence") or ""),
        "slot_is_verified": row.get("slot_confidence") == "authoritative",
        "stats_by_tier": stat_tiers,
        "default_tier_index": default_tier_index,
        "default_stats_tier": stat_tiers[default_tier_index] if stat_tiers else None,
        "passive_skills": tuple({
            "skill": str(value.get("skill")), "level": value.get("level"),
        } for value in row.get("passive_skills") or ()),
        "socket_enabled": bool(socket.get("enabled")),
        "socket_count": int(socket.get("count") or 0),
        "stores": stores,
        "recipes": tuple(recipes),
        "important": bool(catalog_data.get("important")),
        "dyeable": bool(catalog_data.get("dyeable")),
        "recommendation_score": recommendation_score,
        "icon_url": icon_url,
        "icon_available": bool(icon_url),
        "details": (),
    }


@lru_cache(maxsize=1)
def _icon_urls_by_item():
    if not release_status()["icons_ready"]:
        return {}
    output = {}
    with (DATA_ROOT / "item-icon-manifest.jsonl").open("r", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            icon_url = _safe_icon_url((row.get("export") or {}).get("webp"))
            if not icon_url:
                continue
            for item_key in row.get("referencing_item_keys") or ():
                output.setdefault(str(item_key), icon_url)
    return output


def _localized(row, field):
    value = row.get(field)
    return _plain_text(value.get("en")) if isinstance(value, dict) else ""


def _present_item(row, feed):
    item_id = str(row.get("key"))
    details = []
    max_stack = row.get("max_stack_count")
    if isinstance(max_stack, int) and max_stack > 1:
        details.append(f"Stacks to {max_stack}")
    tier = row.get("item_tier")
    if isinstance(tier, int) and tier > 0:
        details.append(f"Tier {tier}")
    prices = row.get("price_list") or ()
    if prices:
        price = (prices[0].get("price") or {}).get("price")
        if isinstance(price, int) and price > 0:
            details.append(f"Price {price:,}")
    label = {"consumables": "Consumable", "materials": "Material", "tools": "Tool"}.get(feed, "Item")
    icon_url = _icon_urls_by_item().get(item_id, "")
    return {
        "id": item_id,
        "slug": str(row.get("string_key") or item_id),
        "name": _localized(row, "item_name"),
        "description": _localized(row, "item_desc") or _localized(row, "item_desc2"),
        "item_class": feed,
        "equip_type": label,
        "tier": tier,
        "slots": (),
        "slot_confidence": "",
        "slot_is_verified": False,
        "stats_by_tier": (),
        "passive_skills": (),
        "socket_enabled": False,
        "socket_count": 0,
        "icon_url": icon_url,
        "icon_available": bool(icon_url),
        "details": tuple(details),
    }


@lru_cache(maxsize=1)
def builder_candidates():
    if not release_status()["catalog_ready"]:
        return ()
    source_rows = []
    with (DATA_ROOT / "builder-candidates.jsonl").open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                source_rows.append(json.loads(line))
    item_names = {str(row.get("id")): _plain_text(row.get("name")) for row in source_rows}
    for feed in FEED_CATEGORIES["items"]:
        path = DATA_ROOT / "normalized" / f"{feed}.jsonl"
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                source = json.loads(line)
                name = _localized(source, "item_name")
                if name:
                    item_names.setdefault(str(source.get("key")), name)
    return tuple(_present_equipment(row, item_names) for row in source_rows)


@lru_cache(maxsize=None)
def _feed_rows(feed):
    rows = []
    path = DATA_ROOT / "normalized" / f"{feed}.jsonl"
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("is_blocked") or not row.get("is_editor_usable", 1):
                continue
            presented = _present_item(row, feed)
            if presented["name"]:
                rows.append(presented)
    return tuple(rows)


@lru_cache(maxsize=1)
def category_counts():
    counts = {key: 0 for key in CATEGORY_CLASSES}
    for row in builder_candidates():
        for category, classes in EQUIPMENT_CATEGORY_CLASSES.items():
            if row["item_class"] in classes:
                counts[category] += 1
                break
    counts["items"] = len(_category_rows("items"))
    return counts


@lru_cache(maxsize=None)
def _category_rows(category):
    if category in EQUIPMENT_CATEGORY_CLASSES:
        classes = EQUIPMENT_CATEGORY_CLASSES[category]
        return tuple(row for row in builder_candidates() if row["item_class"] in classes)
    if category in FEED_CATEGORIES:
        found = {}
        for feed in FEED_CATEGORIES[category]:
            for row in _feed_rows(feed):
                found.setdefault(row["id"], row)
        return tuple(found.values())
    return ()


def catalog(category, *, query="", equip_type="", source="", slot=""):
    needle = str(query or "").strip().casefold()
    selected_type = str(equip_type or "").strip().casefold()
    selected_source = str(source or "").strip().casefold()
    selected_slot = str(slot or "").strip().casefold()
    rows = []
    for row in _category_rows(str(category)):
        if selected_type and row["equip_type"].casefold() != selected_type:
            continue
        if selected_slot and selected_slot not in {value.casefold() for value in row["slots"]}:
            continue
        if selected_source == "store" and not row.get("stores"):
            continue
        if selected_source == "refinement" and not row.get("recipes"):
            continue
        if needle and needle not in (
            f'{row["name"]} {row["description"]} {row["equip_type"]} '
            f'{" ".join(row["slots"])}'
        ).casefold():
            continue
        rows.append(row)
    return tuple(rows)


@lru_cache(maxsize=1)
def equipment_by_id():
    return {row["id"]: row for row in builder_candidates()}


def builder_search(*, slot="", query="", limit=24):
    selected_slot = str(slot or "").strip().casefold()
    needle = str(query or "").strip().casefold()
    rows = []
    for row in builder_candidates():
        if selected_slot and selected_slot not in {value.casefold() for value in row["slots"]}:
            continue
        if needle and needle not in f'{row["name"]} {row["equip_type"]} {row["description"]}'.casefold():
            continue
        rows.append(row)
    rows.sort(key=lambda row: (-row["recommendation_score"], row["name"].casefold(), row["id"]))
    return tuple(rows[:max(1, min(int(limit or 24), 60))])


def equip_types(category):
    return tuple(sorted(
        {row["equip_type"] for row in _category_rows(str(category))},
        key=str.casefold,
    ))
