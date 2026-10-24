"""Version-pinned Crimson Desert catalog adapter.

The 1.0.0.2976 handoff verifies catalog identity, classification, enhancement
tier selection, additive display stats, acquisition data, and item icons.
Combat damage, DPS, and enemy matchups remain explicitly out of scope.
"""

from functools import lru_cache
import hashlib
import html
import json
from pathlib import Path
import re


# Build 2976's 4,584 unique WebP files are byte-identical to the already
# deployed media set, so only the versioned data feed changes.
BUILD = "1.0.0.2976"
DATA_ROOT = Path(__file__).resolve().parent / "data" / "crimson_desert_1_0_0_2976"
STATIC_ROOT = (
    Path(__file__).resolve().parent
    / "static" / "questlog_web" / "crimson_desert" / "1_0_0_2760"
)
STATIC_URL = "/static/questlog_web/crimson_desert/1_0_0_2760/"
EXPECTED_CANDIDATE_SHA256 = "0871f5e1e97ac90e2c24f6b9143357558634352922b70e9c74a7d1d9ccbfe6e1"
EXPECTED_ICON_MANIFEST_SHA256 = "ce1e66e19f24a52319ffd8c24b8b6ddb45c3029c24bb6b5035652becb4a254a2"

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
    ("player", "main_hand", "Main hand", "Choose the weapon that defines the build."),
    ("player", "off_hand", "Off hand", "Pair a shield, second weapon, or support item."),
    ("player", "head", "Head", "Helms and headwear."),
    ("player", "face", "Face", "Face-slot equipment."),
    ("player", "body", "Body", "Your main armor piece."),
    ("player", "hands", "Hands", "Gloves and hand armor."),
    ("player", "feet", "Feet", "Boots and leg armor."),
    ("player", "cloak", "Cloak", "Cloaks and back pieces."),
    ("player", "backpack", "Backpack", "Back-mounted equipment and packs."),
    ("player", "tool", "Tool", "Tools carried by the player."),
    ("player", "necklace", "Necklace", "One necklace slot."),
    ("player", "earring", "Earring", "One earring slot."),
    ("player", "ring", "Ring", "One ring slot."),
    ("mount", "mount_head", "Mount head", "Head protection for your mount."),
    ("mount", "mount_armor", "Mount armor", "Body armor for your mount."),
    ("mount", "mount_saddle", "Saddle", "Your mount's saddle."),
    ("mount", "mount_stirrups", "Stirrups", "Your mount's stirrups."),
    ("mount", "mount_shoes", "Mount shoes", "Foot protection for your mount."),
    ("companion", "companion_head", "Companion head", "Headgear for a companion."),
    ("companion", "companion_armor", "Companion armor", "Body armor for a companion."),
    ("companion", "companion_accessory", "Companion accessory", "Accessory for a companion."),
    ("robot", "robot_weapon", "Robot weapon", "Weapon fitted to a robot."),
    ("robot", "robot_body", "Robot body", "Body equipment fitted to a robot."),
    ("robot", "robot_backpack", "Robot backpack", "Back-mounted robot equipment."),
    ("robot", "robot_feet", "Robot feet", "Movement equipment fitted to a robot."),
    ("robot", "robot_tool", "Robot tool", "Tool fitted to a robot."),
    ("special", "vehicle_armor", "Vehicle armor", "Armor fitted to a vehicle."),
    ("special", "dragon_armor", "Dragon armor", "Armor fitted to a dragon."),
)
RARITY_LABELS = {
    0: "Normal",
    1: "High Quality",
    2: "Rare",
    3: "Boss",
    4: "Ultimate",
    5: "Mythical",
}
CURRENCY_LABELS = {
    "1": "Copper",
    "11": "Camp Funds",
    "12": "Camp Food",
    "13": "Camp Timber",
    "14": "Camp Stone",
    "15": "Camp Weapons",
}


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
    audit = _read_json("catalog-audit.json")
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
        "calculation_profile": readiness.get("calculation_profile"),
        "verified_stat_count": int(audit.get("candidates_with_verified_display_stats") or 0),
        "store_item_count": int(audit.get("candidates_with_store_availability") or 0),
        "refinable_item_count": int(audit.get("candidates_with_refinement_recipes") or 0),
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
            source_name = str(value.get("stat_name") or "")
            kind = str(value.get("kind") or "")
            displayed = value.get("display_value")
            # The promoted feed includes only handoff-validated components, but
            # enforce the contract again at the presentation boundary. Zero
            # rows are valid yet add no useful information to an item card.
            if value.get("validated") is not True or displayed in (None, 0):
                continue
            if isinstance(displayed, float) and displayed.is_integer():
                displayed = int(displayed)
            stats.append({
                "id": str(value.get("stat_id") or ""),
                "key": source_name,
                "name": labels.get(source_name, source_name or "Stat"),
                "raw_value": value.get("raw_change_mb"),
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
    slot_data = row.get("slots") or ()
    if isinstance(slot_data, dict):
        slots = tuple(
            value for value in (slot_data.get("values") or ())
            if isinstance(value, str)
        )
        slot_confidence = str(slot_data.get("confidence") or "")
    else:
        slots = tuple(value for value in slot_data if isinstance(value, str))
        slot_confidence = str(row.get("slot_confidence") or "")
    # Twenty greataxes carry an authoritative occupied-slot object whose hash
    # has no exported player-facing label. Their verified TwoHandAxe equipment
    # type still makes main-hand placement safe, but keep the UI caveat.
    if not slots and row.get("class") == "weapons" and row.get("equip_type") == "TwoHandAxe":
        slots = ("main_hand",)
        slot_confidence = "inferred_requires_ui_validation"
    socket = row.get("socket") or {}
    catalog_data = row.get("catalog_data") or row.get("catalog") or {}
    icon_data = row.get("icon") or ""
    icon_url = _safe_icon_url(
        icon_data.get("webp") if isinstance(icon_data, dict) else icon_data
    )
    recipes = []
    recipe_rows = row.get("refinement_recipes")
    if recipe_rows is None:
        recipe_rows = row.get("recipes") or ()
    for recipe in recipe_rows:
        materials = []
        for material in recipe.get("materials") or ():
            item_id = str(material.get("item_key") or material.get("item") or "")
            if not item_id or item_id == "0" or not material.get("count"):
                continue
            materials.append({
                "id": item_id,
                "name": item_names.get(item_id) or f"Item {item_id}",
                "count": int(material.get("count") or 0),
                "level": int(
                    material.get("enchant_level")
                    if material.get("enchant_level") is not None
                    else material.get("level") or 0
                ),
            })
        recipe_prices = []
        for price_row in recipe.get("target_tier_prices") or recipe.get("prices") or ():
            currency_id = price_row.get("key", price_row.get("currency"))
            price_value = price_row.get("price")
            amount = (
                price_value.get("price")
                if isinstance(price_value, dict)
                else price_row.get("amount", price_value)
            )
            if currency_id is None or not isinstance(amount, (int, float)) or amount <= 0:
                continue
            recipe_prices.append({
                "currency_id": str(currency_id),
                "currency": CURRENCY_LABELS.get(str(currency_id), "Other currency"),
                "amount": amount,
            })
        recipes.append({
            "from": (
                recipe.get("source_enchant_level")
                if recipe.get("source_enchant_level") is not None
                else recipe.get("from")
            ),
            "to": (
                recipe.get("target_enchant_level")
                if recipe.get("target_enchant_level") is not None
                else recipe.get("to")
            ),
            "materials": tuple(materials),
            "prices": tuple(recipe_prices),
        })
    store_rows = row.get("store_availability")
    if store_rows is None:
        store_rows = row.get("stores") or ()
    stores = tuple({
        "id": str(value.get("store_key") or value.get("id") or ""),
        "name": _pretty_internal(
            value.get("store_name") or value.get("name"), "Store_"
        ) or f'Store {value.get("store_key") or value.get("id")}',
        "buyable": bool(value.get("buyable")),
        "sellable": bool(value.get("sellable")),
        "refills": (
            value.get("max_refill_count")
            if value.get("max_refill_count") is not None
            else value.get("refills")
        ),
        "min_price_multiplier": value.get("min_price_multiplier"),
        "max_price_multiplier": value.get("max_price_multiplier"),
    } for value in store_rows if value.get("buyable"))
    stat_tiers = _stat_rows(row.get("stats_by_tier"))
    default_tier_index = next((
        index for index, value in enumerate(stat_tiers)
        if value["name"].casefold() == "enhance +0"
    ), 0)
    has_stats = any(tier["stats"] for tier in stat_tiers)
    tier = int(row.get("tier") or 0)
    base_prices = []
    for price_row in catalog_data.get("prices") or ():
        currency_id = price_row.get("key", price_row.get("currency"))
        price_value = price_row.get("price")
        amount = (
            price_value.get("price")
            if isinstance(price_value, dict)
            else price_row.get("amount", price_value)
        )
        if currency_id is None or not isinstance(amount, (int, float)) or amount <= 0:
            continue
        base_prices.append({
            "currency_id": str(currency_id),
            "currency": CURRENCY_LABELS.get(str(currency_id), "Other currency"),
            "amount": amount,
        })
    socket_defaults = tuple(
        {
            "id": str(value),
            "name": item_names.get(str(value)) or f"Item {value}",
        }
        for value in socket.get("default_items", socket.get("defaults", ())) or ()
        if value
    )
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
        "rarity": RARITY_LABELS.get(tier, f"Tier {tier}"),
        "slots": slots,
        "slot_confidence": slot_confidence,
        "slot_is_verified": slot_confidence == "authoritative",
        "stats_by_tier": stat_tiers,
        "default_tier_index": default_tier_index,
        "default_stats_tier": stat_tiers[default_tier_index] if stat_tiers else None,
        "passive_skills": tuple({
            "skill": str(value.get("skill")), "level": value.get("level"),
        } for value in row.get("passive_skills") or ()),
        "socket_enabled": bool(socket.get("enabled")),
        "socket_count": int(socket.get("valid_count", socket.get("count", 0)) or 0),
        "socket_defaults": socket_defaults,
        "stores": stores,
        "recipes": tuple(recipes),
        "prices": tuple(base_prices),
        "important": bool(catalog_data.get("is_important_item", catalog_data.get("important"))),
        "dyeable": bool(catalog_data.get("is_dyeable", catalog_data.get("dyeable"))),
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
        "rarity": (
            RARITY_LABELS.get(tier, f"Tier {tier}")
            if isinstance(tier, int) else "Unranked"
        ),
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


def catalog(category, *, query="", equip_type="", source="", slot="", tier=None):
    needle = str(query or "").strip().casefold()
    selected_type = str(equip_type or "").strip().casefold()
    selected_source = str(source or "").strip().casefold()
    selected_slot = str(slot or "").strip().casefold()
    selected_tier = None if tier in (None, "") else int(tier)
    rows = []
    for row in _category_rows(str(category)):
        if selected_type and row["equip_type"].casefold() != selected_type:
            continue
        if selected_slot and selected_slot not in {value.casefold() for value in row["slots"]}:
            continue
        if selected_tier is not None and row.get("tier") != selected_tier:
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


def builder_search(*, slot="", query="", tier=None, limit=24):
    selected_slot = str(slot or "").strip().casefold()
    needle = str(query or "").strip().casefold()
    selected_tier = None if tier in (None, "") else int(tier)
    rows = []
    for row in builder_candidates():
        if selected_slot and selected_slot not in {value.casefold() for value in row["slots"]}:
            continue
        if selected_tier is not None and row["tier"] != selected_tier:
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
