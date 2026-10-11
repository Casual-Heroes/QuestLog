"""Shared wiki pages and Dragon's Dogma 2 builder/API endpoints."""

from __future__ import annotations

import hashlib
import json
import base64
import binascii
import math
import re
from pathlib import Path
import secrets
import time

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session
from .dd2_wiki import (
    DD2_ADAPTER, GAME_ID, RELEASE_ID, THEME_TOKENS, _active_entity_rows,
    _dd2_enemy_page, _public_text, select_enemy_family_variant,
    builder_catalog, dd2_skill_is_compatible, dd2_skill_is_public,
    present_dd2_entity,
    normalize_build_state,
)
from .dd2_calculations import (
    active_vocation_status_boost, build_attack_totals, calculation_documents,
    enemy_matchup_payload, ordinary_damage, player_stats,
)
from .game_wiki import (
    active_release, entities_by_route_keys, entity_detail, entity_page,
    reveal_requested, search_entities, stable_route_key, wiki_adapter,
    wiki_adapter_for_slug,
)
from .game_wiki_player import (
    apply_player_record_action, owned_game_journeys, player_record_rows,
)
from .journey_state import JourneyStateUnavailable, load_journey_state
from .helpers import add_web_user_context, web_verified_required


_DD2_HUB_SECTION_META = {
    "item": ("Items and materials", "Materials, consumables, key items, and travel tools.", "fa-gem"),
    "weapon": ("Weapons", "Find vocation-compatible weapons and their upgrade paths.", "fa-khanda"),
    "armor": ("Armor", "Compare head, body, leg, cloak, and face equipment.", "fa-shield-halved"),
    "ring": ("Rings", "Browse rings that complete an Arisen or Pawn loadout.", "fa-ring"),
    "vocation": ("Vocations", "Plan roles, compatible equipment, and progression.", "fa-person-rays"),
    "skill": ("Skills", "Find weapon skills and core skills for each vocation.", "fa-burst"),
    "augment": ("Augments", "Choose passive bonuses for Arisen and Pawn builds.", "fa-sparkles"),
    "enhancement": ("Enhancements", "Review smithing styles, ranks, and Wyrmfire paths.", "fa-hammer"),
    "location": ("Locations", "Find settlements, caves, routes, and points of interest.", "fa-location-dot"),
    "area": ("Regions", "Explore the larger areas that organize the world.", "fa-map"),
    "map_marker": ("Map markers", "Browse exact placements for useful discoveries.", "fa-map-pin"),
    "enemy": ("Enemies", "Prepare around weaknesses, resistances, drops, and habitats.", "fa-dragon"),
    "boss": ("Bosses", "Find major encounters and the preparation tied to them.", "fa-skull"),
    "acquisition_source": ("Where to find it", "Follow shops, drops, rewards, and other acquisition paths.", "fa-compass"),
    "quest": ("Quests", "Follow objectives, connected NPCs, rewards, and questlines.", "fa-scroll"),
    "quest_reward": ("Quest rewards", "See what completed quests grant your character.", "fa-gift"),
    "npc": ("NPCs", "Find characters, quest involvement, affinity, and schedules.", "fa-user-group"),
    "npc_schedule": ("NPC schedules", "Check where characters may be during the day.", "fa-clock"),
    "affinity": ("Affinity", "Understand NPC and Main Pawn affinity systems.", "fa-heart"),
    "affinity_action": ("Affinity actions", "See actions that change affinity or anger.", "fa-hand-holding-heart"),
    "pawn_badge": ("Pawn badges", "Track knowledge earned from monsters and adventures.", "fa-medal"),
    "merchant": ("Merchants", "Find inventories, availability, and restocking behavior.", "fa-store"),
    "tutorial": ("Tutorials", "Read the game's instructions by topic and page.", "fa-graduation-cap"),
    "loading_tip": ("Loading tips", "Browse the game's contextual loading-screen guidance.", "fa-lightbulb"),
    "pawn_inclination": ("Pawn inclinations", "Compare Pawn behavior and party roles.", "fa-people-group"),
    "pawn_specialization": ("Pawn specializations", "Choose the utility skill your Main Pawn brings.", "fa-wand-magic-sparkles"),
}


def _dd2_present_enhancement_steps(steps):
    """Attach player-facing labels to enhancement values used by templates."""
    currency_labels = {
        "gold": "gold",
        "wyrmslife_crystal": "Wyrmslife Crystal",
    }
    for step in steps or []:
        cost = dict(step.get("cost") or {})
        currency = str(cost.get("currency") or "").strip()
        if currency:
            cost["currency_label"] = currency_labels.get(
                currency.casefold(), currency.replace("_", " ").title(),
            )
            step["cost"] = cost
    return steps or []

_DD2_DATABASE_GAME_OPTIONS = (
    {"key": "elden_ring", "label": "Elden Ring"},
    {"key": "err", "label": "Elden Ring Reforged"},
    {"key": "nrftw", "label": "No Rest for the Wicked"},
    {"key": "mortal_shell_2", "label": "Mortal Shell II"},
    {"key": "remnant_2", "label": "Remnant 2"},
    {"key": "crimson_desert", "label": "Crimson Desert"},
    {"key": GAME_ID, "label": "Dragon's Dogma 2"},
)

_DD2_DATABASE_NAV_KEYS = (
    "item", "weapon", "armor", "ring", "vocation", "skill", "quest",
    "npc", "enemy", "boss", "location", "merchant", "tutorial",
    "pawn_inclination", "pawn_specialization",
)

_DD2_INTERNAL_SPATIAL_TYPES = {"area", "map_marker", "placement"}


def _safe_int(value, default, minimum, maximum):
    try:
        return max(minimum, min(int(value), maximum))
    except (TypeError, ValueError):
        return default


def _dd2_database_shell_context(section_map=None, active="overview"):
    section_map = section_map or {}
    categories = [{
        "key": "overview", "label": "Overview",
        "href": reverse("questlog_web_database_dragons_dogma_2"),
    }]
    for key in _DD2_DATABASE_NAV_KEYS:
        section = section_map.get(key)
        categories.append({
            "key": key,
            "label": _DD2_HUB_SECTION_META[key][0],
            "href": section["url"] if section else reverse(
                "questlog_web_wiki_entity_index", kwargs={
                    "game_slug": DD2_ADAPTER.route_slug,
                    "entity_type": key,
                },
            ),
        })
    return {
        "database_game": GAME_ID,
        "database_game_label": DD2_ADAPTER.display_name,
        "database_game_options": _DD2_DATABASE_GAME_OPTIONS,
        "game_home_url": reverse("questlog_web_soulslike_dragons_dogma_2"),
        "database_home_url": reverse("questlog_web_database_dragons_dogma_2"),
        "database_builder_url": (
            f"{reverse('questlog_web_soulslike_builder')}?game={GAME_ID}"
        ),
        "database_categories": categories,
        "database_category": active,
    }


def _entity_url(entity, adapter=DD2_ADAPTER):
    return reverse("questlog_web_wiki_entity_detail", kwargs={
        "game_slug": adapter.route_slug,
        "entity_type": entity["entity_type"],
        "route_key": entity["route_key"],
    })


def _usable_icon_keys(game_id, icon_keys):
    keys = list(dict.fromkeys(
        str(value or "")[:191] for value in icon_keys if value
    ))
    release = active_release(game_id)
    if not release or not keys:
        return set()
    placeholders = ",".join(f":icon_{index}" for index, _key in enumerate(keys))
    params = {"release_id": release["id"]}
    params.update({f"icon_{index}": key for index, key in enumerate(keys)})
    with get_db_session() as db:
        rows = db.execute(text(f"""
            SELECT stable_id FROM sl_wiki_assets
            WHERE release_row_id=:release_id AND is_usable=1
              AND stable_id IN ({placeholders})
        """), params).mappings().all()
    return {row["stable_id"] for row in rows}


def _dd2_icon_candidates(icon_key):
    """Prefer the requested icon, then its authority-supplied base variant."""
    key = str(icon_key or "")
    candidates = [key] if key else []
    prefix = "dd2:icon:item:icon_"
    if key.startswith(prefix):
        try:
            icon_number = int(key.removeprefix(prefix))
        except ValueError:
            icon_number = 0
        if icon_number >= 10000:
            candidates.append(f"{prefix}{icon_number - 10000}")
    return candidates


def _resolved_icon_keys(rows, adapter):
    candidate_map = {
        row.get("icon_stable_id"): _dd2_icon_candidates(
            row.get("icon_stable_id"),
        ) if adapter.game_id == GAME_ID else [row.get("icon_stable_id")]
        for row in rows if row.get("icon_stable_id")
    }
    usable = _usable_icon_keys(
        adapter.game_id,
        (candidate for candidates in candidate_map.values() for candidate in candidates),
    )
    return {
        source: next((candidate for candidate in candidates if candidate in usable), None)
        for source, candidates in candidate_map.items()
    }


def _icon_fallback_class(entity_type):
    return _DD2_HUB_SECTION_META.get(
        entity_type, ("", "", "fa-book-open"),
    )[2]


def _decorate_entities(rows, adapter=DD2_ADAPTER):
    resolved_icons = _resolved_icon_keys(rows, adapter)
    for row in rows:
        row["entity_type_label"] = _DD2_HUB_SECTION_META.get(
            row.get("entity_type"),
            (str(row.get("entity_type") or "Record").replace("_", " ").title(), "", ""),
        )[0]
        detail_url = _entity_url(row, adapter)
        row["reveal_url"] = detail_url
        row["url"] = None if row.get("is_concealed") else detail_url
        resolved_icon = resolved_icons.get(row.get("icon_stable_id"))
        row["icon_url"] = (
            reverse("api_game_wiki_asset", kwargs={
                "game_id": adapter.game_id,
                "asset_key": resolved_icon,
            }) if resolved_icon else None
        )
        row["icon_fallback_class"] = _icon_fallback_class(
            row.get("entity_type"),
        )
    return rows


_RELATION_LABELS = {
    "awards": "Rewards",
    "reward_for": "Reward for",
    "inverse_reward_for": "Reward for",
    "follows_quest": "Previous quest",
    "inverse_follows_quest": "Next quest",
    "related_quest": "Related quests",
    "involves_npc": "Characters",
    "found_at": "Where to find it",
    "sold_by": "Sold by",
    "drops_from": "Dropped by",
}


def _player_relation_sections(entity, relations):
    # Tutorials are self-contained reference pages. Their extraction links
    # explain when the game opens them, but are not player-facing quest steps.
    if entity.get("entity_type") == "tutorial":
        return []
    grouped = {}
    seen = set()
    for relation in relations:
        relation_type = str(relation.get("relation_type") or "")
        if (
            entity.get("entity_type") in {"item", "weapon", "armor", "ring"}
            and relation_type == "acquired_from"
        ):
            continue
        # Some quest extraction relationships are intentionally broad. A wall
        # of dozens of names is not useful as a quest guide.
        if entity.get("entity_type") == "quest" and relation_type == "involves_npc":
            continue
        key = (
            relation.get("stable_id") or relation.get("route_key"),
            "quest_reward" if (
                entity.get("entity_type") == "quest"
                and relation.get("entity_type") == "quest_reward"
            ) else relation_type.replace("inverse_", ""),
        )
        if (
            entity.get("entity_type") in {"item", "weapon", "armor", "ring"}
            and relation.get("entity_type") == "quest_reward"
        ):
            key = ("quest_reward", str(relation.get("label") or "").casefold())
        if key in seen:
            continue
        seen.add(key)
        title = _RELATION_LABELS.get(
            relation_type,
            relation_type.replace("inverse_", "").replace("_", " ").title(),
        )
        if entity.get("entity_type") == "quest" and relation.get("entity_type") == "quest_reward":
            # Quest rewards are rendered with their actual contents beside
            # the outcome control, not as opaque relationship cards.
            continue
        if (
            entity.get("entity_type") in {"item", "weapon", "armor", "ring"}
            and relation.get("entity_type") == "quest_reward"
        ):
            title = "Quest rewards"
        if relation.get("entity_type") == "npc_schedule" or relation_type == "schedule_for":
            # Schedules are rendered as one deduplicated timetable.
            continue
        if (
            entity.get("entity_type") == "npc"
            and relation.get("entity_type") == "merchant"
        ):
            # NPC-operated shops are rendered with stock, prices, and restocks.
            continue
        grouped.setdefault(title, []).append(relation)
    return [{"title": title, "rows": rows} for title, rows in grouped.items()]


def _dd2_integer(value):
    if isinstance(value, dict):
        value = value.get("integer_value")
    return value if isinstance(value, int) else 0


def _dd2_schedule_location_indexes(rows):
    """Index public place names by the symbols used in NPC schedules."""
    local_areas = {}
    ai_areas = {}
    for row in rows:
        label = _public_text(row.get("canonical_label"))
        if not label:
            continue
        payload = row.get("payload") or {}
        if row.get("entity_type") == "location":
            symbol = str((payload.get("name") or {}).get("key") or "").strip()
            if symbol and symbol != "None":
                local_areas[symbol] = row
        elif row.get("entity_type") == "area":
            symbol = str(payload.get("message_key") or "").strip()
            if symbol and symbol != "None":
                ai_areas[symbol] = row
    return {"local_areas": local_areas, "ai_areas": ai_areas}


def _dd2_schedule_location(schedule, indexes):
    """Resolve the most specific named place available for a schedule row."""
    local_symbol = str(schedule.get("local_area_symbol") or "").strip()
    if local_symbol and local_symbol != "None":
        location = indexes["local_areas"].get(local_symbol)
        if location:
            return location
    ai_symbol = str(schedule.get("ai_area_symbol") or "").strip()
    if ai_symbol and ai_symbol != "None":
        # Some schedules store the public location's AIArea key in this field
        # even when no separate public area record exists. Prefer the named
        # location so NPC pages link to a useful guide.
        return (
            indexes["local_areas"].get(ai_symbol)
            or indexes["ai_areas"].get(ai_symbol)
        )
    return None


def _dd2_npc_relation_fact_ids(release):
    """Return NPCs connected to a public quest or merchant guide."""
    if not release or not release.get("id"):
        return set()
    with get_db_session() as db:
        rows = db.execute(text("""
            SELECT DISTINCT r.source_stable_id
            FROM sl_wiki_relations r
            JOIN sl_wiki_entities target
              ON target.release_row_id=r.release_row_id
             AND target.stable_id=r.target_stable_id
            WHERE r.release_row_id=:release_id
              AND r.relation_type IN (
                  'inverse_involves_npc', 'inverse_operated_by'
              )
              AND target.entity_type IN ('quest', 'merchant')
              AND target.is_public=1
        """), {"release_id": release["id"]}).scalars().all()
    return {str(row) for row in rows}


def _dd2_npc_page_has_public_facts(entity, relation_sections):
    """Keep NPC guides only when the authority supplies something useful."""
    return bool(
        _public_text(entity.get("description"))
        or entity.get("npc_schedules")
        or entity.get("npc_shops")
        or any(section.get("rows") for section in relation_sections)
    )


def _dd2_enrich_shop(shop, references):
    """Join a merchant's stock to public item, quest, NPC, and location pages."""
    payload = shop.get("payload") or {}
    merchant = dict(shop.get("merchant") or payload.get("merchant") or {})
    inventory = []
    for source_stock in merchant.get("inventory") or payload.get("inventory") or []:
        stock = dict(source_stock)
        item = references.get(stock.get("item_ref")) or {}
        item_payload = item.get("payload") or {}
        quest = references.get(stock.get("quest_ref")) or {}
        stock["item_label"] = _public_text(
            item.get("canonical_label") or stock.get("item_label")
        ) or "Item"
        stock["item_url"] = _entity_url(item, DD2_ADAPTER) if item else ""
        price = item_payload.get("buy_price")
        stock["price"] = price if isinstance(price, (int, float)) else None
        stock["price_label"] = (
            f"{price:,.0f} G" if isinstance(price, (int, float))
            else "Price not listed"
        )
        if quest and not stock.get("quest_label"):
            stock["quest_label"] = _public_text(quest.get("canonical_label"))
        inventory.append(stock)
    merchant["inventory"] = inventory
    merchant["visible_inventory"] = inventory[:12]
    merchant["more_inventory"] = inventory[12:]
    shop["merchant"] = merchant

    name_guid = str(payload.get("name_guid") or "").strip()
    locations = []
    for row in references.values():
        if row.get("entity_type") != "location":
            continue
        row_guid = str(
            ((row.get("payload") or {}).get("name") or {}).get("guid") or ""
        ).strip()
        if name_guid and row_guid == name_guid:
            locations.append(row)
    if locations:
        location = locations[0]
        shop["shop_label"] = _public_text(location.get("canonical_label"))
        shop["location_label"] = shop["shop_label"]
        shop["location_url"] = _entity_url(location, DD2_ADAPTER)
    else:
        shop["shop_label"] = f"{shop.get('label') or 'Merchant'}'s shop"
        shop["location_label"] = ""
        shop["location_url"] = ""

    operators = []
    seen_operators = set()
    for npc_ref in payload.get("npc_refs") or []:
        npc = references.get(npc_ref) or {}
        label = _public_text(npc.get("canonical_label"))
        if not label or npc_ref in seen_operators:
            continue
        seen_operators.add(npc_ref)
        operators.append({
            "label": label,
            "url": _entity_url(npc, DD2_ADAPTER),
        })
    shop["operators"] = operators
    rates = merchant.get("affinity_price_rates") or {}
    discounts = []
    for key, label in (("like", "High affinity"), ("love", "Maximum affinity")):
        rate = rates.get(key)
        if isinstance(rate, (int, float)) and rate < 100:
            discounts.append(f"{label}: {100 - rate:.0f}% off")
    shop["discount_label"] = " · ".join(discounts)
    return shop


def _dd2_enrich_detail_relationships(entity, relations):
    """Replace opaque reward/schedule identifiers with player-facing facts."""
    relevant = entity.get("entity_type") in {
        "quest", "quest_reward", "item", "weapon", "armor", "ring", "npc",
        "merchant", "location",
    }
    if not relevant:
        return
    reference_types = [
        "quest", "item", "weapon", "armor", "ring", "location", "area",
        "merchant", "npc",
    ]
    if entity.get("entity_type") == "location":
        reference_types.append("npc_schedule")
    _release, reference_rows = _active_entity_rows(tuple(reference_types))
    references = {row["stable_id"]: row for row in reference_rows}
    schedule_location_indexes = _dd2_schedule_location_indexes(reference_rows)

    reward_rows = []
    seen_reward_ids = set()
    for row in relations:
        if row.get("entity_type") != "quest_reward":
            continue
        reward_id = row.get("stable_id") or row.get("route_key")
        if reward_id in seen_reward_ids:
            continue
        seen_reward_ids.add(reward_id)
        reward_rows.append(row)
    if entity.get("entity_type") == "quest_reward":
        reward_rows.insert(0, entity)
    for row in reward_rows:
        payload = row.get("payload") or {}
        reward = row.get("quest_reward") or payload.get("quest_reward") or {}
        quest_names = [
            references[ref]["canonical_label"]
            for ref in payload.get("quest_refs") or [] if ref in references
        ]
        items = []
        for item in reward.get("items") or payload.get("items") or []:
            ref = item.get("item_ref")
            linked = references.get(ref) or {}
            name = _public_text(linked.get("canonical_label") or item.get("item_name"))
            if not name:
                continue
            items.append({
                "name": name,
                "quantity": _safe_int(item.get("quantity"), 1, 1, 999999),
                "url": _entity_url(linked, DD2_ADAPTER) if linked else "",
            })
        facts = []
        for field, label in (
            ("experience", "XP"), ("discipline", "Dcp"),
            ("gold", "gold"), ("rift_crystals", "RC"),
        ):
            amount = _dd2_integer(reward.get(field))
            if amount:
                facts.append(f"{amount:,} {label}")
        facts.extend(
            f"{item['quantity']}× {item['name']}" if item["quantity"] != 1 else item["name"]
            for item in items
        )
        row["reward_quests"] = quest_names
        row["reward_items"] = items
        row["reward_summary"] = " · ".join(facts) or "Reward contents not listed"
        if quest_names:
            row["label"] = f"Rewards for {', '.join(quest_names)}"

    if entity.get("entity_type") == "quest_reward" and reward_rows:
        entity.update({
            key: reward_rows[0].get(key)
            for key in ("label", "reward_quests", "reward_items", "reward_summary")
        })
    if entity.get("entity_type") == "quest":
        unique_rewards = []
        seen_reward_contents = set()
        for row in reward_rows:
            reward_contents = row.get("reward_summary")
            if reward_contents in seen_reward_contents:
                continue
            seen_reward_contents.add(reward_contents)
            unique_rewards.append(row)
        entity["quest_rewards"] = unique_rewards

    if entity.get("entity_type") == "npc":
        schedules = []
        seen = set()
        for row in relations:
            if row.get("entity_type") != "npc_schedule":
                continue
            schedule = row.get("schedule") or (row.get("payload") or {}).get("schedule") or {}
            start = _safe_int(schedule.get("start_hour"), 0, 0, 24)
            end = _safe_int(schedule.get("end_hour"), 24, 0, 24)
            location = _dd2_schedule_location(
                schedule, schedule_location_indexes,
            )
            if not location:
                continue
            place = _public_text(location.get("canonical_label"))
            key = (start, end, place.casefold())
            if key in seen:
                continue
            seen.add(key)
            schedules.append({
                "time": "All day" if start == 0 and end in {0, 24} else f"{start:02d}:00–{end:02d}:00",
                "location": place,
                "location_url": _entity_url(location, DD2_ADAPTER) if location else "",
            })
        entity["npc_schedules"] = schedules

        shops = []
        seen_shops = set()
        for row in relations:
            if row.get("entity_type") != "merchant":
                continue
            stable_id = row.get("stable_id")
            if stable_id in seen_shops:
                continue
            seen_shops.add(stable_id)
            shops.append(_dd2_enrich_shop(dict(row), references))
        entity["npc_shops"] = shops

    if entity.get("entity_type") == "merchant":
        _dd2_enrich_shop(entity, references)

    if entity.get("entity_type") == "location":
        location_guid = str(
            ((entity.get("payload") or {}).get("name") or {}).get("guid") or ""
        ).strip()
        scheduled_here = set()
        location_indexes = _dd2_schedule_location_indexes(reference_rows)
        for schedule_row in reference_rows:
            if schedule_row.get("entity_type") != "npc_schedule":
                continue
            schedule_payload = schedule_row.get("payload") or {}
            resolved_location = _dd2_schedule_location(
                schedule_payload.get("schedule") or {}, location_indexes,
            )
            if resolved_location and resolved_location.get("stable_id") == entity.get("stable_id"):
                npc_ref = schedule_payload.get("npc_ref")
                if npc_ref:
                    scheduled_here.add(npc_ref)
        shops = []
        seen_shops = set()
        for row in reference_rows:
            if row.get("entity_type") != "merchant":
                continue
            merchant_guid = str(
                (row.get("payload") or {}).get("name_guid") or ""
            ).strip()
            merchant_npcs = set((row.get("payload") or {}).get("npc_refs") or [])
            is_exact_shop = bool(location_guid and merchant_guid == location_guid)
            is_scheduled_here = bool(merchant_npcs & scheduled_here)
            if not (is_exact_shop or is_scheduled_here):
                continue
            if row.get("stable_id") in seen_shops:
                continue
            seen_shops.add(row.get("stable_id"))
            shop = present_dd2_entity(dict(row), reveal=True)
            shop["url"] = _entity_url(shop, DD2_ADAPTER)
            shops.append(_dd2_enrich_shop(shop, references))
        entity["location_shops"] = shops


def _dd2_item_acquisition_routes(entity, relations):
    """Turn acquisition records into concise directions for an item page."""
    if entity.get("entity_type") not in {"item", "weapon", "armor", "ring"}:
        return []
    sources = [
        row for row in relations
        if row.get("relation_type") == "acquired_from"
        and not row.get("is_concealed")
    ]
    if not sources:
        return []
    _release, merchants = _active_entity_rows(("merchant",))
    merchant_names = {}
    for merchant in merchants:
        for mapping in (merchant.get("payload") or {}).get("facility_mappings") or []:
            shop_id = mapping.get("shop_id")
            if shop_id is not None:
                merchant_names[str(shop_id)] = merchant.get("canonical_label")
    routes = []
    seen = set()
    for source in sources:
        method, method_label, detail = _dd2_acquisition_summary(
            source.get("payload") or {},
            source.get("relation_payload") or {},
            merchant_names,
        )
        if method == "other":
            continue
        key = (method, detail.casefold())
        if key in seen:
            continue
        seen.add(key)
        routes.append({
            "method": method,
            "method_label": method_label,
            "detail": detail,
        })
    grouped = {}
    for route in routes:
        group = grouped.setdefault(route["method"], {
            "method": route["method"],
            "method_label": route["method_label"],
            "details": [],
        })
        group["details"].append(route["detail"])
    result = []
    for group in grouped.values():
        details = group["details"]
        result.append({
            **group,
            "details": details[:4],
            "more_count": max(0, len(details) - 4),
        })
    return result


_DD2_LOCATION_RESEARCH = {
    "dd2:local_area:719": {
        "description": (
            "A small abandoned dwelling north of Borderwatch Outpost, reached "
            "from the far side of The Mountains' Secret. The hut overlooks the "
            "trail below and contains several useful discoveries."
        ),
        "travel_notes": [
            "Travel north from Borderwatch Outpost toward The Mountains' Secret.",
            "Pass through The Mountains' Secret and use its far exit to reach the dwelling.",
            "The Riftstone of Potential is immediately outside the dwelling.",
        ],
        "loot": [
            {"name": "Jasper", "detail": "On a crate inside the dwelling."},
            {"name": "Seeker's Token", "detail": "On a crate inside the dwelling."},
            {
                "name": "Harpysnare Smoke Beacon",
                "detail": "Inside the treasure chest in the dwelling.",
            },
        ],
        "sources": [
            {
                "label": "Dragon's Dogma Wiki — The Mountain's Secret",
                "url": "https://dragonsdogma.fandom.com/wiki/The_Mountain%27s_Secret",
            },
            {
                "label": "MapMaster — Dragon's Dogma 2 chest guide",
                "url": "https://mapmaster.io/games/dragon-s-dogma-2/guides/Chest",
            },
            {
                "label": "MapMaster — Dragon's Dogma 2 Seeker's Token guide",
                "url": "https://mapmaster.io/games/dragon-s-dogma-2/guides/Seeker%27s%20Token",
            },
        ],
    },
    "agamen volcanic island": {
        "description": (
            "The volcanic island south of Battahl contains Volcanic Island "
            "Camp, the Excavation Site and Agamen Ruins. Its roads connect "
            "shops, hot springs, ropeway stations, caves and high-level "
            "enemy habitats."
        ),
        "travel_notes": [
            "From southern Battahl, pass through Drabnir's Grotto to reach the island without waiting for story progression.",
            "The main story later opens the approach through the Spellseal Door in Bakbattahl.",
            "Use the Volcanic Island and Agamen Ruins ropeway stations to cross the island more quickly.",
        ],
        "marker_terms": (
            "agamen", "volcanic island", "excavation site",
        ),
        "monsters": (
            "Hobgoblin", "Succubus", "Magma Scale", "Knacker",
            "Coral Snake", "Ooze", "Scavenger", "Warg",
        ),
        "bosses": ("Cyclops",),
        "loot": [
            {"name": "Pointed Fang", "detail": "Possible drop from Wargs on the island."},
            {"name": "Fuligin Ore", "detail": "Gathered from ore deposits around the island."},
            {"name": "Southron Iron", "detail": "Gathered from ore deposits around the island."},
            {"name": "Copperstone", "detail": "Gathered from ore deposits around the island."},
            {"name": "Harspud", "detail": "Gathered in the Volcanic Island Camp area."},
            {"name": "Greenwarish", "detail": "Gathered in the Volcanic Island Camp area."},
            {"name": "Quince", "detail": "Gathered in the Volcanic Island Camp area."},
            {"name": "Sunbloom", "detail": "Gathered in the Volcanic Island Camp area."},
            {"name": "Noonbloom", "detail": "Gathered in the Volcanic Island Camp area."},
            {"name": "Whitecobble", "detail": "Gathered in the Volcanic Island Camp area."},
        ],
        "discoveries": [
            "Volcanic Island Camp", "Excavation Site", "Agamen Ruins",
            "Volcanic Island Armory", "Volcanic Island Riftstone",
            "Volcanic Island Ropeway Station", "Agamen Ruins Ropeway Station",
        ],
        "sources": [
            {
                "label": "AllThings.How — Volcanic Island Camp map and discoveries",
                "url": "https://allthings.how/dragons-dogma-2/map/volcanic-island-camp/",
            },
            {
                "label": "Game8 — How to reach Agamen Volcanic Island",
                "url": "https://game8.co/games/Dragons-Dogma-2/archives/450315",
            },
        ],
    },
}


def _dd2_location_acquisition_loot(release, source_rows, location_key):
    """Join location-resolved acquisition sources back to public item pages."""
    matching = {}
    for row in source_rows:
        payload = row.get("payload") or {}
        areas = payload.get("player_facing_areas") or []
        if any(
            isinstance(area, dict)
            and str(area.get("name") or "").strip().casefold() == location_key
            for area in areas
        ):
            matching[row["stable_id"]] = payload
    if not release or not matching:
        return []
    placeholders = ",".join(
        f":source_{index}" for index, _value in enumerate(matching)
    )
    params = {"release_id": release["id"]}
    params.update({
        f"source_{index}": value
        for index, value in enumerate(matching)
    })
    with get_db_session() as db:
        rows = db.execute(text(f"""
            SELECT e.stable_id, e.entity_type, e.canonical_label, e.route_key,
                   r.target_stable_id, r.payload_json AS relation_payload_json
            FROM sl_wiki_relations r
            JOIN sl_wiki_entities e
              ON e.release_row_id=r.release_row_id
             AND e.stable_id=r.source_stable_id
            WHERE r.release_row_id=:release_id
              AND r.relation_type='acquired_from'
              AND r.target_stable_id IN ({placeholders})
              AND e.is_public=1
            ORDER BY e.canonical_label, e.stable_id
        """), params).mappings().all()
    loot = {}
    for row in rows:
        source = matching.get(row["target_stable_id"]) or {}
        relation_payload = json.loads(row["relation_payload_json"] or "{}")
        data = relation_payload.get("data") or {}
        kind = str(source.get("kind") or "")
        identity = source.get("identity") or {}
        source_name = _public_text(identity.get("display_name"))
        method = "World find"
        detail = "Found while exploring this location."
        if kind.startswith("enemy_drop"):
            method = "Enemy drop"
            detail = f"Dropped by {source_name}" if source_name else "Enemy drop in this area"
        elif kind.startswith("gimmick_drop"):
            detail = "Found from a chest, container, or world pickup in this area."
        key = str(row["canonical_label"] or "").casefold()
        entry = loot.setdefault(key, {
            "name": row["canonical_label"],
            "detail": detail,
            "method": method,
            "rate": None,
            "quantity": None,
            "url": _entity_url(row, DD2_ADAPTER),
        })
        rate = data.get("rate")
        if isinstance(rate, (int, float)) and (
            entry["rate"] is None or rate > entry["rate"]
        ):
            entry["rate"] = rate
        quantity = data.get("quantity")
        if isinstance(quantity, int) and quantity > (entry["quantity"] or 0):
            entry["quantity"] = quantity
    return sorted(loot.values(), key=lambda row: row["name"].casefold())


def _dd2_location_page(entity, *, reveal_spoilers=False):
    """Build a player-facing location guide from existing DD2 relationships."""
    if entity.get("entity_type") != "location":
        return None

    payload = entity.get("payload") or {}
    location_name = str(entity.get("label") or "").strip()
    location_key = location_name.casefold()
    stable_id = entity.get("stable_id")
    display_local_area_id = (payload.get("game_ids") or {}).get(
        "display_local_area_id"
    )
    release, rows = _active_entity_rows((
        "map_marker", "enemy", "boss", "acquisition_source", "location",
    ))
    research = (
        _DD2_LOCATION_RESEARCH.get(stable_id)
        or _DD2_LOCATION_RESEARCH.get(location_key)
        or (
            _DD2_LOCATION_RESEARCH.get("agamen volcanic island")
            if "agamen ruins" in location_key else None
        )
        or {}
    )
    marker_terms = tuple(
        str(value).strip().casefold()
        for value in (research.get("marker_terms") or ())
        if str(value).strip()
    )
    researched_monsters = {
        str(value).strip().casefold()
        for value in (research.get("monsters") or ())
        if str(value).strip()
    }
    researched_bosses = {
        str(value).strip().casefold()
        for value in (research.get("bosses") or ())
        if str(value).strip()
    }

    marker_rows = []
    encounter_rows = []
    acquisition_rows = []
    for row in rows:
        row_payload = row.get("payload") or {}
        if row.get("entity_type") == "acquisition_source":
            acquisition_rows.append(row)
            continue
        if row.get("entity_type") == "map_marker":
            marker_label = str(row.get("canonical_label") or "").strip().casefold()
            is_direct = stable_id in (row_payload.get("location_refs") or [])
            marker_local_area_id = (row_payload.get("game_ids") or {}).get(
                "local_area_id"
            )
            is_same_local_area = (
                display_local_area_id is not None
                and marker_local_area_id == display_local_area_id
            )
            is_named_marker = marker_label == location_key
            is_researched_marker = bool(marker_terms) and any(
                term in marker_label for term in marker_terms
            )
            if not (
                is_direct or is_same_local_area or is_named_marker
                or is_researched_marker
            ):
                continue
            marker_rows.append(present_dd2_entity(dict(row), reveal=True))
            continue
        row_locations = row_payload.get("locations") or {}
        areas = (
            row_locations
            if isinstance(row_locations, list)
            else row_locations.get("player_facing_areas") or []
        )
        in_location = any(
            isinstance(area, dict)
            and str(area.get("name") or "").strip().casefold() == location_key
            for area in areas
        )
        encounter_name = str(row.get("canonical_label") or "").strip().casefold()
        if in_location or encounter_name in researched_monsters or encounter_name in researched_bosses:
            encounter_rows.append(row)

    markers = []
    seen_markers = set()
    for marker in marker_rows:
        position = (marker.get("payload") or {}).get("position") or {}
        coordinates = []
        for axis in ("x", "y", "z"):
            value = position.get(axis)
            if isinstance(value, (int, float)):
                coordinates.append(f"{axis.upper()} {value:,.1f}")
        marker["coordinates"] = ", ".join(coordinates)
        marker_key = (marker.get("label"), marker["coordinates"])
        if marker_key in seen_markers:
            continue
        seen_markers.add(marker_key)
        markers.append(marker)
    _decorate_entities(markers, DD2_ADAPTER)

    anchor = next((
        (marker.get("payload") or {}).get("position") or {}
        for marker in marker_rows
        if (marker.get("payload") or {}).get("position")
    ), {})
    direct_marker_ids = {
        marker.get("stable_id") for marker in marker_rows
    }
    nearby = []
    seen_nearby = set()
    location_by_name = {
        str(row.get("canonical_label") or "").strip().casefold(): row
        for row in rows if row.get("entity_type") == "location"
    }
    location_by_guid = {
        str(((row.get("payload") or {}).get("name") or {}).get("guid") or "").strip(): row
        for row in rows if row.get("entity_type") == "location"
        and str(((row.get("payload") or {}).get("name") or {}).get("guid") or "").strip()
    }
    location_by_local_area = {
        ((row.get("payload") or {}).get("game_ids") or {}).get("display_local_area_id"): row
        for row in rows if row.get("entity_type") == "location"
        and ((row.get("payload") or {}).get("game_ids") or {}).get("display_local_area_id") is not None
    }
    region_by_marker_local_area = {}
    for marker_row in rows:
        if marker_row.get("entity_type") != "map_marker":
            continue
        marker_label = str(marker_row.get("canonical_label") or "").strip().casefold()
        target = location_by_name.get(marker_label)
        if not target or (target.get("payload") or {}).get("entity_type") != "region":
            continue
        marker_local_area = (
            ((marker_row.get("payload") or {}).get("game_ids") or {}).get("local_area_id")
        )
        if marker_local_area is not None:
            region_by_marker_local_area[marker_local_area] = target
    if all(isinstance(anchor.get(axis), (int, float)) for axis in ("x", "z")):
        for row in rows:
            if (
                row.get("entity_type") != "map_marker"
                or row.get("stable_id") in direct_marker_ids
            ):
                continue
            label = _public_text(row.get("canonical_label"))
            position = (row.get("payload") or {}).get("position") or {}
            if not label or label.casefold() in {"map marker", "map_marker"}:
                continue
            if not all(isinstance(position.get(axis), (int, float)) for axis in ("x", "z")):
                continue
            distance = math.sqrt(sum(
                (position[axis] - anchor[axis]) ** 2
                for axis in ("x", "z")
            ))
            if distance > 250 or label.casefold() in seen_nearby:
                continue
            seen_nearby.add(label.casefold())
            marker_guid = str(
                ((row.get("payload") or {}).get("name") or {}).get("guid") or ""
            ).strip()
            target = (
                location_by_guid.get(marker_guid)
                or location_by_name.get(label.casefold())
                or location_by_local_area.get(
                    ((row.get("payload") or {}).get("game_ids") or {}).get("local_area_id")
                )
                or region_by_marker_local_area.get(
                    ((row.get("payload") or {}).get("game_ids") or {}).get("local_area_id")
                )
            )
            nearby.append({
                "name": label,
                "distance": round(distance),
                "url": _entity_url(target, DD2_ADAPTER) if target else "",
            })
        nearby.sort(key=lambda row: (row["distance"], row["name"].casefold()))

    monsters = []
    bosses = []
    loot_by_name = {}
    if encounter_rows:
        boss_rows = [row for row in encounter_rows if row.get("entity_type") == "boss"]
        boss_index = ({}, {
            str(row.get("canonical_label") or "").casefold(): row
            for row in boss_rows
        })
        monster_only_rows = _dd2_monster_only_rows(
            [row for row in encounter_rows if row.get("entity_type") == "enemy"],
            boss_index,
        )
        seen_encounters = set()
        for row in [*boss_rows, *monster_only_rows]:
            monster = present_dd2_entity(dict(row), reveal=True)
            encounter_key = (
                str(monster.get("entity_type") or ""),
                str(monster.get("label") or "").casefold(),
            )
            if not encounter_key[1] or encounter_key in seen_encounters:
                continue
            seen_encounters.add(encounter_key)
            (bosses if row.get("entity_type") == "boss" else monsters).append(monster)
            for drop in (monster.get("enemy_page") or {}).get("drops") or []:
                name = str(drop.get("name") or "").strip()
                if not name:
                    continue
                loot = loot_by_name.setdefault(name.casefold(), {
                    "name": name, "rate": None, "monsters": [],
                    "detail": "", "method": "Enemy drop", "url": "",
                })
                rate = drop.get("rate")
                if isinstance(rate, (int, float)) and (
                    loot["rate"] is None or rate > loot["rate"]
                ):
                    loot["rate"] = rate
                if monster["label"] not in loot["monsters"]:
                    loot["monsters"].append(monster["label"])
                loot["detail"] = f"Dropped by {', '.join(loot['monsters'])}"
        monsters.sort(key=lambda row: str(row.get("label") or "").casefold())
        bosses.sort(key=lambda row: str(row.get("label") or "").casefold())
        _decorate_entities(monsters, DD2_ADAPTER)
        _decorate_entities(bosses, DD2_ADAPTER)

    known_monster_names = {
        str(row.get("label") or "").casefold() for row in [*monsters, *bosses]
    }
    for name in research.get("monsters") or ():
        if str(name).casefold() not in known_monster_names:
            monsters.append({"label": name, "url": "", "icon_url": ""})
    monsters.sort(key=lambda row: str(row.get("label") or "").casefold())
    known_boss_names = {
        str(row.get("label") or "").casefold() for row in bosses
    }
    for name in research.get("bosses") or ():
        if str(name).casefold() not in known_boss_names:
            bosses.append({"label": name, "url": "", "icon_url": ""})
    bosses.sort(key=lambda row: str(row.get("label") or "").casefold())

    for entry in _dd2_location_acquisition_loot(
        release, acquisition_rows, location_key,
    ):
        loot_by_name.setdefault(entry["name"].casefold(), entry)
    for entry in research.get("loot") or []:
        loot_by_name.setdefault(entry["name"].casefold(), {
            **entry, "method": "Found here", "rate": None,
            "quantity": None, "url": "", "monsters": [],
        })

    loot = sorted(loot_by_name.values(), key=lambda row: row["name"].casefold())
    description = research.get("description") or entity.get("description") or ""
    if not description and markers:
        description = (
            f"{location_name} is a named {'dungeon' if payload.get('is_dungeon') else 'location'} "
            f"recorded on the world map at {markers[0]['coordinates']}."
        )
    return {
        "location_type": (
            "Dungeon" if payload.get("is_dungeon")
            else "Region" if payload.get("entity_type") == "region"
            else "Location"
        ),
        "description": description,
        "travel_notes": research.get("travel_notes") or [],
        "markers": markers,
        "nearby": nearby[:8],
        "nearby_help": (
            "Relative map distance is calculated between X/Z world-map "
            "coordinates. It is useful for comparing nearby markers, but "
            "it is not meters or walking distance."
        ),
        "discoveries": research.get("discoveries") or [],
        "shops": entity.get("location_shops") or [],
        "monsters": monsters[:8],
        "more_monsters": monsters[8:],
        "monster_total": len(monsters),
        "bosses": bosses[:8],
        "more_bosses": bosses[8:],
        "boss_total": len(bosses),
        "loot": loot[:12],
        "more_loot": loot[12:],
        "loot_total": len(loot),
        "sources": research.get("sources") or [],
        "encounters_protected": False,
    }


def _remember_recent_record(request, game_id, route_key):
    key = f"game_wiki_recent:{game_id}"
    values = [
        value for value in list(request.session.get(key) or [])
        if value != route_key
    ]
    request.session[key] = [route_key, *values][:20]


def _related_stable_id(game_id, route_key, *, reveal=False):
    release = active_release(game_id)
    if not release or len(route_key) != 24:
        return ""
    try:
        with get_db_session() as db:
            row = db.execute(text("""
                SELECT stable_id, spoiler_hidden FROM sl_wiki_entities
                WHERE release_row_id=:release_id AND route_key=:route_key
                  AND is_public=1 LIMIT 1
            """), {
                "release_id": release["id"], "route_key": route_key,
            }).mappings().first()
    except SQLAlchemyError:
        return ""
    if not row or row["spoiler_hidden"] and not reveal:
        return ""
    return str(row["stable_id"])[:191]


def _dd2_retention_context(request):
    recent_keys = request.session.get(f"game_wiki_recent:{GAME_ID}") or []
    _release, recent = entities_by_route_keys(
        GAME_ID, recent_keys, reveal=True, limit=8,
    )
    result = {
        "is_returning": False,
        "featured_journey": None,
        "recent_records": _decorate_entities(recent),
        "saved_records": [],
        "recent_builds": [],
    }
    if not getattr(request, "web_user", None):
        return result
    try:
        with get_db_session() as db:
            journeys = owned_game_journeys(
                db, user_id=request.web_user.id, game_id=GAME_ID,
            )
            featured = journeys[0] if journeys else None
            if featured:
                featured["url"] = reverse(
                    "questlog_web_sl_run_detail",
                    kwargs={"token": featured["token"]},
                )
                featured["state"] = load_journey_state(
                    db, source_type="soulslike_run",
                    source_id=featured["token"],
                    owner_user_id=request.web_user.id, is_owner=True,
                )
            saved_rows = player_record_rows(
                db, user_id=request.web_user.id, game_id=GAME_ID, limit=8,
            )
            builds = [dict(row) for row in db.execute(text("""
                SELECT id, name, updated_at FROM sl_wiki_builds
                WHERE user_id=:user_id AND game_id=:game_id
                ORDER BY updated_at DESC LIMIT 4
            """), {
                "user_id": request.web_user.id, "game_id": GAME_ID,
            }).mappings().all()]
    except SQLAlchemyError:
        return result
    stable_state = {}
    stable_keys = []
    for row in saved_rows:
        stable_state.setdefault(row["stable_id"], row)
        stable_keys.append(stable_route_key(row["stable_id"]))
    _release, saved_entities = entities_by_route_keys(
        GAME_ID, stable_keys, reveal=True, limit=8,
    )
    for entity in _decorate_entities(saved_entities):
        entity["player_state"] = stable_state.get(entity["stable_id"]) or {}
    result.update({
        "is_returning": bool(featured or saved_entities or builds or recent),
        "featured_journey": featured,
        "saved_records": saved_entities,
        "recent_builds": builds,
    })
    return result


def _entity_personal_context(request, entity):
    empty = {"journeys": [], "records": [], "builds": []}
    if not getattr(request, "web_user", None) or entity.get("is_concealed"):
        return empty
    try:
        with get_db_session() as db:
            journeys = owned_game_journeys(
                db, user_id=request.web_user.id, game_id=GAME_ID,
            )
            records = player_record_rows(
                db, user_id=request.web_user.id, game_id=GAME_ID,
                stable_id=entity["stable_id"], limit=50,
            )
            builds = [dict(row) for row in db.execute(text("""
                SELECT id, name FROM sl_wiki_builds
                WHERE user_id=:user_id AND game_id=:game_id
                ORDER BY updated_at DESC LIMIT 50
            """), {
                "user_id": request.web_user.id, "game_id": GAME_ID,
            }).mappings().all()]
    except SQLAlchemyError:
        return empty
    for journey in journeys:
        journey["url"] = reverse(
            "questlog_web_sl_run_detail", kwargs={"token": journey["token"]},
        )
    journey_urls = {journey["token"]: journey["url"] for journey in journeys}
    for record in records:
        record["journey_url"] = journey_urls.get(record["journey_token"])
    return {"journeys": journeys, "records": records, "builds": builds}


def _dd2_saved_builds(request, limit=50):
    """Return the signed-in player's DD2 builds for matchup controls."""
    if not getattr(request, "web_user", None):
        return []
    try:
        with get_db_session() as db:
            return [dict(row) for row in db.execute(text("""
                SELECT id, name FROM sl_wiki_builds
                WHERE user_id=:user_id AND game_id=:game_id
                ORDER BY updated_at DESC LIMIT :limit
            """), {
                "user_id": request.web_user.id,
                "game_id": GAME_ID,
                "limit": int(limit),
            }).mappings().all()]
    except SQLAlchemyError:
        return []


@ensure_csrf_cookie
@add_web_user_context
def game_wiki_home(request, game_slug):
    adapter = wiki_adapter_for_slug(game_slug)
    if not adapter:
        raise Http404("Game database not found")
    release = active_release(adapter.game_id)
    section_counts = {}
    if release:
        try:
            with get_db_session() as db:
                section_counts = {
                    row["entity_type"]: int(row["record_count"])
                    for row in db.execute(text("""
                        SELECT entity_type, COUNT(*) AS record_count
                        FROM sl_wiki_entities
                        WHERE release_row_id=:release_id AND is_public=1
                        GROUP BY entity_type
                    """), {"release_id": release["id"]}).mappings().all()
                }
        except SQLAlchemyError:
            section_counts = {}
    sections = []
    for entity_type in adapter.entity_types:
        if adapter.game_id == GAME_ID and entity_type not in _DD2_DATABASE_NAV_KEYS:
            continue
        if entity_type in {"status_profile"}:
            continue
        label, description, icon = _DD2_HUB_SECTION_META.get(
            entity_type,
            (entity_type.replace("_", " ").title(), "Browse game records.", "fa-book"),
        )
        sections.append({
            "key": entity_type,
            "label": label,
            "description": description,
            "icon": icon,
            "count": section_counts.get(entity_type, 0),
            "available": section_counts.get(entity_type, 0) > 0,
            "url": reverse("questlog_web_wiki_entity_index", kwargs={
                "game_slug": game_slug, "entity_type": entity_type,
            }),
        })
    section_map = {section["key"]: section for section in sections}
    context = {
        "web_user": request.web_user,
        "active_page": "soulslike_database",
        "wiki_adapter": adapter,
        "wiki_release": release,
        "wiki_sections": sections,
        "wiki_theme": THEME_TOKENS,
        "spoilers_revealed": reveal_requested(request),
        "builder_url": f"{reverse('questlog_web_soulslike_builder')}?game={adapter.game_id}",
        "search_url": reverse(
            "questlog_web_wiki_search", kwargs={"game_slug": game_slug},
        ),
        "compare_url": reverse("questlog_web_dd2_compare"),
        "acquisition_url": reverse(
            "questlog_web_wiki_entity_index", kwargs={
                "game_slug": game_slug, "entity_type": "acquisition_source",
            },
        ),
        "map_url": reverse(
            "questlog_web_wiki_entity_index", kwargs={
                "game_slug": game_slug, "entity_type": "location",
            },
        ),
        "journeys_url": f"{reverse('questlog_web_sl_runs')}?game={adapter.game_id}",
        "lfg_url": (
            f"{reverse('questlog_web_lfg_browse')}?game=Dragon%27s%20Dogma%202"
        ),
        **_dd2_database_shell_context(section_map),
    }
    if adapter.game_id == GAME_ID:
        context["retention"] = _dd2_retention_context(request)
        context["hub_stats"] = [
            {
                "label": "Quests", "count": section_counts.get("quest", 0),
                "url": section_map["quest"]["url"], "icon": "fa-scroll",
            }, {
                "label": "Equipment",
                "count": sum(section_counts.get(key, 0) for key in ("weapon", "armor", "ring")),
                "url": section_map["weapon"]["url"], "icon": "fa-shield-halved",
            }, {
                "label": "NPCs", "count": section_counts.get("npc", 0),
                "url": section_map["npc"]["url"], "icon": "fa-user-group",
            }, {
                "label": "Locations", "count": section_counts.get("location", 0),
                "url": section_map["location"]["url"], "icon": "fa-map-pin",
            },
        ]
        context["hub_focus"] = [
            {
                "eyebrow": "Continue the story", "title": "Quests and decisions",
                "copy": "Find questlines, connected NPCs, rewards, and the next objective worth saving.",
                "url": section_map["quest"]["url"], "icon": "fa-scroll",
            }, {
                "eyebrow": "Shape the party", "title": "Arisen and Pawn builds",
                "copy": "Choose vocations, compatible equipment, skills, augments, and enhancement paths.",
                "url": context["builder_url"], "icon": "fa-shield-halved",
            }, {
                "eyebrow": "Prepare for the road", "title": "Equipment and upgrades",
                "copy": "Compare gear, see how to improve it, and add missing pieces to your Journey.",
                "url": context["compare_url"], "icon": "fa-hammer",
            }, {
                "eyebrow": "Know the people", "title": "NPCs and affinity",
                "copy": "Connect characters to their quests, schedules, relationships, and affinity actions.",
                "url": section_map["npc"]["url"], "icon": "fa-heart",
            }, {
                "eyebrow": "Plan the encounter", "title": "Enemies and bosses",
                "copy": "Review weaknesses, resistances, drops, and locations before the next fight.",
                "url": section_map["enemy"]["url"], "icon": "fa-dragon",
            }, {
                "eyebrow": "Find the route", "title": "Locations and discoveries",
                "copy": "Browse caves, settlements, routes, and the discoveries found there.",
                "url": section_map["location"]["url"], "icon": "fa-map-location-dot",
            }, {
                "eyebrow": "Complete the plan", "title": "Merchants and sources",
                "copy": "Find sellers, stock requirements, restocks, drops, rewards, and materials.",
                "url": section_map["merchant"]["url"], "icon": "fa-store",
            }, {
                "eyebrow": "Play together", "title": "Pawns and players",
                "copy": "Compare inclinations and specializations before shaping a Main Pawn build.",
                "url": section_map["pawn_inclination"]["url"], "icon": "fa-users",
            }, {
                "eyebrow": "Learn the systems", "title": "Tutorials",
                "copy": "Read the game's instructions by topic and return to the mechanics you need.",
                "url": section_map["tutorial"]["url"], "icon": "fa-graduation-cap",
            },
        ]
        _weapon_release, weapon_rows = _active_entity_rows(("weapon",))
        weapon_families = []
        shield_count = sum(
            1 for row in weapon_rows
            if (row.get("payload") or {}).get("kind") == "shield"
        )
        if shield_count:
            weapon_families.append({
                "label": "Shields", "count": shield_count,
                "url": f"{section_map['weapon']['url']}?subtype=shield",
            })
        for vocation_id, vocation_label in _DD2_VOCATION_FILTERS:
            count = sum(
                1 for row in weapon_rows
                if (row.get("payload") or {}).get("kind") != "shield"
                and int((row.get("payload") or {}).get("vocation_mask") or 0)
                & (1 << int(vocation_id))
            )
            if count:
                weapon_families.append({
                    "label": f"{vocation_label} weapons", "count": count,
                    "url": (
                        f"{section_map['weapon']['url']}?subtype="
                        f"vocation%3A{vocation_id}"
                    ),
                })
        context["weapon_families"] = sorted(
            weapon_families,
            key=lambda row: (-row["count"], row["label"].casefold()),
        )
        return render(request, "questlog_web/dd2_database_overview.html", context)
    return render(request, "questlog_web/game_wiki_home.html", context)


@ensure_csrf_cookie
@add_web_user_context
@ratelimit(key="ip", rate="30/m", block=True)
def game_wiki_search(request, game_slug):
    adapter = wiki_adapter_for_slug(game_slug)
    if not adapter:
        raise Http404("Game database not found")
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    entity_type = str(request.GET.get("type") or "")[:64]
    if entity_type not in adapter.entity_types:
        entity_type = ""
    related_key = str(request.GET.get("related") or "")[:24]
    dd2_reveal = adapter.game_id == GAME_ID
    related_to = _related_stable_id(
        adapter.game_id, related_key,
        reveal=dd2_reveal or reveal_requested(request, related_key),
    ) if related_key else ""
    release, rows = search_entities(
        adapter.game_id, query, entity_type=entity_type,
        related_to=related_to, limit=50,
        reveal=dd2_reveal or reveal_requested(request),
        revealed_route_keys=request.session.get(
            "soulslike_spoiler_entries", (),
        ),
    ) if query or related_to else (active_release(adapter.game_id), [])
    if adapter.game_id == GAME_ID:
        rows = _dd2_monster_only_rows(rows)
    recent_searches = list(request.session.get(
        f"game_wiki_searches:{adapter.game_id}",
    ) or [])
    if query:
        recent_searches = [value for value in recent_searches if value != query]
        recent_searches.insert(0, query)
        recent_searches = recent_searches[:8]
        request.session[f"game_wiki_searches:{adapter.game_id}"] = recent_searches
    search_template = (
        "questlog_web/dd2_database_search.html"
        if adapter.game_id == GAME_ID else "questlog_web/game_wiki_search.html"
    )
    return render(request, search_template, {
        "web_user": request.web_user,
        "active_page": "soulslike_database",
        "wiki_adapter": adapter,
        "wiki_release": release,
        "entities": _decorate_entities(rows, adapter),
        "search_query": query,
        "selected_type": entity_type,
        "search_types": [
            {
                "key": key,
                "label": _DD2_HUB_SECTION_META.get(
                    key, (key.replace("_", " ").title(), "", ""),
                )[0],
            }
            for key in adapter.entity_types if key != "status_profile"
        ] if adapter.game_id == GAME_ID else adapter.entity_types,
        "recent_searches": recent_searches,
        "related_key": related_key if related_to else "",
        "wiki_theme": THEME_TOKENS,
        "spoilers_revealed": reveal_requested(request),
        **_dd2_database_shell_context(active="search"),
    })


@ensure_csrf_cookie
@add_web_user_context
def dd2_equipment_compare(request):
    reveal = reveal_requested(request)
    release, source_rows = _active_entity_rows((
        "weapon", "armor", "ring", "enhancement",
    ))
    enhancement_profiles = {
        row["stable_id"]: row["payload"]
        for row in source_rows
        if row["entity_type"] == "enhancement"
        and (reveal or not row["spoiler_hidden"])
    }
    equipment = []
    usable_icons = _usable_icon_keys(
        GAME_ID, (row.get("icon_stable_id") for row in source_rows),
    )
    for row in source_rows:
        if row["entity_type"] == "enhancement":
            continue
        if row["spoiler_hidden"] and not reveal:
            continue
        payload = row["payload"]
        icon = payload.get("icon") or payload.get("icon_ref") or {}
        icon_key = icon.get("sprite_id") if isinstance(icon, dict) else None
        enhancement = enhancement_profiles.get(
            payload.get("enhancement_profile_id"), {},
        )
        item = {
            "id": row["stable_id"],
            "route_key": row["route_key"],
            "name": row["canonical_label"],
            "kind": payload.get("kind") or row["entity_type"],
            "entity_type": row["entity_type"],
            "description": str(payload.get("description") or ""),
            "icon_url": reverse("api_game_wiki_asset", kwargs={
                "game_id": GAME_ID, "asset_key": icon_key,
            }) if icon_key in usable_icons else "",
            "icon_fallback_class": _icon_fallback_class(row["entity_type"]),
            "detail_url": reverse(
                "questlog_web_wiki_entity_detail", kwargs={
                    "game_slug": DD2_ADAPTER.route_slug,
                    "entity_type": row["entity_type"],
                    "route_key": row["route_key"],
                },
            ),
            "weight_kg": payload.get("weight_kg"),
            "buy_price": payload.get("buy_price"),
            "sell_price": payload.get("sell_price"),
            "combat": payload.get("combat") or {},
            "defenses": payload.get("defenses") or {},
            "resistances": payload.get("resistances") or {},
            "enhancement_steps": _dd2_present_enhancement_steps(
                enhancement.get("steps") or [],
            ),
        }
        if row["entity_type"] == "armor":
            slot = int(payload.get("equipment_slot_id") or 0)
            slot_labels = {
                2: "Head armor", 3: "Body armor", 4: "Leg armor",
                5: "Cloaks", 7: "Face equipment",
            }
            item["subtype_key"] = f"slot:{slot}"
            item["subtype_label"] = slot_labels.get(slot, "Other armor")
        elif row["entity_type"] == "weapon":
            if item["kind"] == "shield":
                item["subtype_key"] = "shield"
                item["subtype_label"] = "Shields"
            else:
                mask = int(payload.get("vocation_mask") or 0)
                vocation_labels = {
                    2: "Fighter weapons", 4: "Archer weapons",
                    8: "Mage weapons", 16: "Thief weapons",
                    32: "Warrior weapons", 64: "Sorcerer weapons",
                    128: "Mystic Spearhand weapons",
                    256: "Magick Archer weapons",
                    512: "Trickster weapons",
                }
                item["subtype_key"] = f"vocation:{mask}"
                item["subtype_label"] = vocation_labels.get(
                    mask, "Other weapons",
                )
        else:
            item["subtype_key"] = "ring"
            item["subtype_label"] = "Rings"
        equipment.append(item)
    by_id = {row["id"]: row for row in equipment}
    requested_ids = list(dict.fromkeys(
        str(value)[:191] for value in request.GET.getlist("item")
    ))[:4]
    equipment_class = str(request.GET.get("class") or "").casefold()
    if equipment_class not in {"weapon", "armor", "ring"}:
        first_selected = next(
            (by_id[value] for value in requested_ids if value in by_id), None,
        )
        equipment_class = (
            first_selected["entity_type"] if first_selected else "weapon"
        )
    class_equipment = [
        row for row in equipment if row["entity_type"] == equipment_class
    ]
    subtype_options = []
    seen_subtypes = set()
    for row in class_equipment:
        if row["subtype_key"] in seen_subtypes:
            continue
        seen_subtypes.add(row["subtype_key"])
        subtype_options.append({
            "key": row["subtype_key"], "label": row["subtype_label"],
        })
    subtype_options.sort(key=lambda row: row["label"])
    equipment_subtype = str(request.GET.get("subtype") or "")[:40]
    if equipment_subtype not in seen_subtypes:
        equipment_subtype = ""
    filtered_equipment = [
        row for row in class_equipment
        if not equipment_subtype or row["subtype_key"] == equipment_subtype
    ]
    selected_ids = [
        value for value in requested_ids
        if value in by_id
        and by_id[value]["entity_type"] == equipment_class
        and (
            not equipment_subtype
            or by_id[value]["subtype_key"] == equipment_subtype
        )
    ]
    selected = [by_id[value] for value in selected_ids]
    query = " ".join(str(request.GET.get("q") or "").split())[:80].casefold()
    matching = []
    seen_choices = set()
    for row in filtered_equipment:
        if query and query not in str(row.get("name") or "").casefold():
            continue
        signature = (
            row["name"].casefold(), row["kind"], row["weight_kg"],
            json.dumps(row["combat"], sort_keys=True),
            json.dumps(row["defenses"], sort_keys=True),
            json.dumps(row["resistances"], sort_keys=True),
        )
        if signature in seen_choices:
            continue
        seen_choices.add(signature)
        matching.append(row)
        if len(matching) >= 100:
            break
    choices = list(selected)
    choices.extend(row for row in matching if row["id"] not in selected_ids)

    stat_definitions = (
        ("weight_kg", "Weight", "Equipment", " kg"),
        ("buy_price", "Buy price", "Equipment", " gold"),
        ("sell_price", "Sell price", "Equipment", " gold"),
        ("physical_attack", "Physical attack", "Offense", ""),
        ("magick_attack", "Magick attack", "Offense", ""),
        ("knockdown_power", "Knockdown power", "Offense", ""),
        ("slash_percent", "Slash damage", "Offense", "%"),
        ("strike_percent", "Strike damage", "Offense", "%"),
        ("physical_defense", "Physical defense", "Defense", ""),
        ("magick_defense", "Magick defense", "Defense", ""),
        ("knockdown_resistance", "Knockdown resistance", "Defense", ""),
        ("fire_defense", "Fire defense", "Defense", ""),
        ("ice_defense", "Ice defense", "Defense", ""),
        ("lightning_defense", "Lightning defense", "Defense", ""),
        ("dark_defense", "Dark defense", "Defense", ""),
        ("fire_resistance", "Fire resistance", "Resistance", ""),
        ("ice_resistance", "Ice resistance", "Resistance", ""),
        ("lightning_resistance", "Lightning resistance", "Resistance", ""),
        ("poison_resistance", "Poison resistance", "Resistance", ""),
        ("sleep_resistance", "Sleep resistance", "Resistance", ""),
        ("silence_resistance", "Silence resistance", "Resistance", ""),
        ("petrification_resistance", "Petrification resistance", "Resistance", ""),
    )

    def item_stat(item, key):
        if key in {"weight_kg", "buy_price", "sell_price"}:
            return item.get(key)
        for group in ("combat", "defenses", "resistances"):
            if key in item[group]:
                return item[group][key]
        return None

    comparison_rows = []
    for key, label, section, suffix in stat_definitions:
        values = [item_stat(item, key) for item in selected]
        if not any(value not in (None, 0, "") for value in values):
            continue
        comparison_rows.append({
            "key": key, "label": label, "section": section,
            "values": [
                {
                    "item_name": item["name"],
                    "display": f"{value}{suffix}" if value is not None else "—",
                }
                for item, value in zip(selected, values)
            ],
        })
    comparison_sections = [
        {
            "id": section.casefold().replace(" ", "-"),
            "label": section,
            "rows": [row for row in comparison_rows if row["section"] == section],
        }
        for section in ("Equipment", "Offense", "Defense", "Resistance")
        if any(row["section"] == section for row in comparison_rows)
    ]

    for item in selected:
        for step in item["enhancement_steps"]:
            deltas = [
                f"{str(key).replace('_', ' ').title()} +{value}"
                for key, value in (step.get("stat_deltas") or {}).items()
                if value not in (None, 0) and key not in {"element_id", "special_id"}
            ]
            materials = [
                f"{material.get('quantity', 1)} x {material.get('name', 'Material')}"
                for material in step.get("materials") or []
            ]
            step["stat_summary"] = ", ".join(deltas) or "No stat change listed"
            step["material_summary"] = ", ".join(materials) or "None"
    return render(request, "questlog_web/dd2_equipment_compare.html", {
        "web_user": request.web_user,
        "active_page": "soulslike_database",
        "wiki_adapter": DD2_ADAPTER,
        "wiki_release": release,
        "choices": choices,
        "selected": selected,
        "selected_ids": selected_ids,
        "search_query": query,
        "comparison_rows": comparison_rows,
        "comparison_sections": comparison_sections,
        "equipment_class": equipment_class,
        "equipment_class_label": {
            "weapon": "Weapons", "armor": "Armor", "ring": "Rings",
        }[equipment_class],
        "equipment_subtype": equipment_subtype,
        "subtype_options": subtype_options,
        "equipment_entity_index_url": reverse(
            "questlog_web_wiki_entity_index", kwargs={
                "game_slug": DD2_ADAPTER.route_slug,
                "entity_type": equipment_class,
            },
        ),
        **_dd2_database_shell_context(active=equipment_class),
    })


_DD2_VOCATION_FILTERS = (
    ("1", "Fighter"), ("2", "Archer"), ("3", "Mage"),
    ("4", "Thief"), ("5", "Warrior"), ("6", "Sorcerer"),
    ("7", "Mystic Spearhand"), ("8", "Magick Archer"),
    ("9", "Trickster"), ("10", "Warfarer"),
)

_DD2_PRIMARY_SPOILER_TYPES = {"quest"}
_DD2_SELECTIVE_SPOILER_TYPES = set()
_DD2_VOCATION_QUESTS = {
    "Flickering Shadows", "Put a Spring in Thy Step", "Readvent of Calamity",
    "The Sotted Sage", "Vocation Frustration",
}


def _dd2_boss_identity_index():
    """Return the authoritative enemy identities already promoted to bosses."""
    _release, boss_rows = _active_entity_rows(("boss",))
    by_source = {}
    by_label = {}
    for row in boss_rows:
        source_id = str((row.get("payload") or {}).get("source_entity_id") or "")
        if source_id:
            by_source[source_id] = row
        label = str(row.get("canonical_label") or "").strip().casefold()
        if label:
            by_label.setdefault(label, row)
    return by_source, by_label


def _dd2_boss_for_enemy(enemy, boss_index=None):
    by_source, by_label = boss_index or _dd2_boss_identity_index()
    stable_id = str(enemy.get("stable_id") or "")
    label = str(
        enemy.get("canonical_label") or enemy.get("label") or ""
    ).strip().casefold()
    return by_source.get(stable_id) or by_label.get(label)


def _dd2_monster_only_rows(rows, boss_index=None):
    boss_index = boss_index or _dd2_boss_identity_index()
    return [
        row for row in rows
        if row.get("entity_type") != "enemy"
        or (
            _dd2_boss_for_enemy(row, boss_index) is None
            and _dd2_enemy_has_public_facts(row.get("payload") or {})
        )
    ]


def _dd2_enemy_page_has_public_facts(page):
    page = page or {}
    return any((
        page.get("hp") is not None,
        page.get("physical_defense") is not None,
        page.get("magick_defense") is not None,
        bool(page.get("weaknesses")),
        bool(page.get("resistances")),
        bool(page.get("comparable_statuses") or page.get("statuses")),
        bool(page.get("locations")),
        bool(page.get("drops")),
    ))


def _dd2_enemy_has_public_facts(payload):
    return _dd2_enemy_page_has_public_facts(_dd2_enemy_page(payload or {}))


def _dd2_enemy_category(payload):
    """Classify enemy-catalog rows without calling every row a monster."""
    payload = payload or {}
    character_code = str(payload.get("character_code") or "").casefold()
    if not character_code and payload.get("family_id"):
        representative = str(payload.get("representative_variant_id") or "")
        character_code = representative.rsplit(":", 1)[-1].casefold()
    code_match = re.match(r"(ch\d{3})", character_code)
    character_code = code_match.group(1) if code_match else ""
    if not character_code:
        prefab_path = str(payload.get("prefab_path") or "").casefold()
        match = re.search(r"/ch/(ch\d{3})/", prefab_path)
        character_code = match.group(1) if match else ""
    if character_code == "ch230":
        return "humanoid"
    if character_code == "ch299":
        return "wildlife"
    if character_code in {"ch225", "ch226", "ch227", "ch228", "ch229", "ch231"}:
        return "undead"
    classification = payload.get("encounter_classification") or {}
    encounter_class = str(classification.get("class") or "")
    if encounter_class == "large_monster":
        return "large_monster"
    if encounter_class == "special_encounter_candidate":
        return "special"
    return "creature"


_DD2_ENEMY_CATEGORY_LABELS = {
    "humanoid": "Humanoid enemy",
    "wildlife": "Wildlife or pest",
    "undead": "Undead enemy",
    "large_monster": "Large monster",
    "special": "Special encounter",
    "creature": "Creature enemy",
}


def _dd2_collapse_named_encounters(rows):
    """Expose one player-facing entry per named creature, not runtime variant."""
    by_label = {}
    for row in rows:
        label = str(row.get("canonical_label") or "").strip().casefold()
        key = label or str(row.get("stable_id") or "")
        page = _dd2_enemy_page(row.get("payload") or {})
        score = (
            len(page.get("locations") or []),
            len(page.get("weaknesses") or []) + len(page.get("resistances") or []),
            len(page.get("statuses") or []),
            bool(page.get("hp")),
        )
        current = by_label.get(key)
        if current is None or score > current[0]:
            by_label[key] = (score, row)
    return [value[1] for value in by_label.values()]


def _dd2_merge_enemy_pages(primary, pages):
    """Fill public encounter facts from equivalent runtime variants.

    The authority contains several internal character variants under one
    player-facing monster name.  Their spatial and resistance joins are often
    complementary, so the public guide should show the combined known habitat
    and matchup facts instead of presenting near-identical rows with blanks.
    Variant-specific health and defense stay attached to the selected record.
    """
    merged = dict(primary or {})
    list_fields = (
        "weaknesses", "resistances", "locations", "drops", "statuses",
        "comparable_statuses", "status_reactions", "elemental_matchups", "combat_modes",
    )
    for field in list_fields:
        values = []
        seen = set()
        for page in [primary or {}, *(pages or [])]:
            for value in page.get(field) or []:
                if isinstance(value, dict):
                    if field in {"statuses", "comparable_statuses", "status_reactions"}:
                        key = (
                            str(value.get("name") or "").casefold(),
                            value.get("threshold"),
                        )
                    elif field == "drops":
                        key = str(value.get("name") or "").casefold()
                    elif field == "elemental_matchups":
                        key = (
                            str(value.get("name") or "").casefold(),
                            str(value.get("result") or ""),
                        )
                    else:
                        key = tuple(sorted((str(k), str(v)) for k, v in value.items()))
                else:
                    key = str(value).casefold()
                if not key or key in seen:
                    continue
                seen.add(key)
                values.append(value)
        if field in {"statuses", "comparable_statuses", "status_reactions"}:
            by_name = {}
            for value in values:
                name = str(value.get("name") or "").casefold()
                current = by_name.get(name)
                if not current or value.get("threshold", 999999) < current.get("threshold", 999999):
                    by_name[name] = value
            values = sorted(
                by_name.values(),
                key=lambda row: (row.get("threshold", 999999), row.get("name", "")),
            )
        merged[field] = values
    comparable = merged.get("comparable_statuses") or [
        row for row in merged.get("statuses") or []
        if not row.get("triggers_on_application")
    ]
    merged["comparable_statuses"] = comparable
    merged["easiest_status"] = min(
        comparable,
        key=lambda row: row.get("threshold", 999999),
        default=None,
    )
    merged["elemental_data_available"] = any(
        page.get("elemental_data_available")
        for page in [primary or {}, *(pages or [])]
    )
    merged["hp_data_available"] = any(
        page.get("hp_data_available")
        for page in [primary or {}, *(pages or [])]
    )
    merged["defense_data_available"] = any(
        page.get("defense_data_available")
        for page in [primary or {}, *(pages or [])]
    )
    merged["status_data_available"] = any(
        page.get("status_data_available")
        for page in [primary or {}, *(pages or [])]
    )
    merged["location_data_available"] = any(
        page.get("location_data_available")
        for page in [primary or {}, *(pages or [])]
    )
    return merged


def _dd2_enemy_family_index(rows):
    families = {}
    for row in rows:
        label = str(row.get("canonical_label") or "").strip().casefold()
        if label:
            families.setdefault(label, []).append(_dd2_enemy_page(row.get("payload") or {}))
    return families


def _dd2_enrich_enemy_entity(entity):
    if not entity or entity.get("entity_type") not in {"enemy", "boss"}:
        return entity
    if (
        entity.get("entity_type") == "enemy"
        and (entity.get("payload") or {}).get("family_id")
    ):
        # R5 family rows are already the canonical, attributed public view.
        # Name-based merging would flatten distinct variant drops and stats.
        return entity
    # Bosses project underlying enemy variants. Merge both collections so a
    # matchup can inherit verified habitats and traits attached to that enemy.
    entity_types = (
        ("enemy", "boss")
        if entity.get("entity_type") == "boss"
        else ("enemy",)
    )
    _release, rows = _active_entity_rows(entity_types)
    family = _dd2_enemy_family_index(rows).get(
        str(entity.get("label") or entity.get("canonical_label") or "").strip().casefold(),
        [],
    )
    entity["enemy_page"] = _dd2_merge_enemy_pages(
        entity.get("enemy_page") or {}, family,
    )
    return entity


def _dd2_select_boss_variant(entity, boss_rows, requested_variant=""):
    """Return one exact, independently classified boss profile."""
    def display_number(value):
        return f"{value:,.0f}" if isinstance(value, (int, float)) else "Unavailable"

    label = str(
        entity.get("label") or entity.get("canonical_label") or ""
    ).strip().casefold()
    variants = []
    for row in boss_rows:
        row_label = str(row.get("canonical_label") or "").strip().casefold()
        if not label or row_label != label:
            continue
        locations = (row.get("payload") or {}).get("locations") or {}
        if locations.get("encounter_model") == "internal_status_holder_variant":
            continue
        presented = present_dd2_entity(dict(row), reveal=True)
        fight = presented.get("enemy_page") or {}
        variants.append({
            "variant_id": str(
                (presented.get("payload") or {}).get("source_entity_id") or ""
            ),
            "token": presented.get("route_key"),
            "entity": presented,
            "fight": fight,
        })
    if not variants:
        return entity, entity.get("enemy_page") or {}
    selected = next((
        value for value in variants
        if value["token"] == requested_variant
    ), None)
    if selected is None:
        selected = next((
            value for value in variants
            if value["token"] == entity.get("route_key")
        ), variants[0])
    health_values = sorted({
        int(value["fight"]["hp"]) for value in variants
        for fight in [value["fight"]]
        if isinstance(fight.get("hp"), (int, float))
    })
    variant_location_rows = [{
        "label": f"Variant {index}",
        "locations": list(value["fight"].get("locations") or []),
        "selected": value["variant_id"] == selected["variant_id"],
    } for index, value in enumerate(variants, 1)]
    related_drops = []
    seen_related_drops = set()
    for index, value in enumerate(variants, 1):
        if value["variant_id"] == selected["variant_id"]:
            continue
        for drop in value["fight"].get("drops") or []:
            key = (
                str(drop.get("name") or "").casefold(),
                drop.get("quantity"), drop.get("rate"),
            )
            if not key[0] or key in seen_related_drops:
                continue
            seen_related_drops.add(key)
            related_drops.append({
                **drop,
                "variant_label": f"Variant {index}",
            })
    mapped_location_names = {
        location
        for value in variant_location_rows
        for location in value["locations"]
    }
    selected_entity = selected["entity"]
    selected_fight = dict(selected["fight"])
    selected_fight.update({
        "variant_count": len(variants),
        "variant_options": [{
            "id": value["token"],
            "label": (
                f"Variant {index} · {display_number(value['fight'].get('hp'))} HP · "
                f"{display_number(value['fight'].get('physical_defense'))} physical / "
                f"{display_number(value['fight'].get('magick_defense'))} magick defense"
            ),
            "selected": value["variant_id"] == selected["variant_id"],
        } for index, value in enumerate(variants, 1)],
        "selected_variant_token": "",
        "calculation_entity_route": selected["token"],
        "exact_variant_selected": True,
        "health_min": health_values[0] if health_values else None,
        "health_max": health_values[-1] if health_values else None,
        "health_varies": len(health_values) > 1,
        "variant_location_rows": variant_location_rows,
        "mapped_location_count": len(mapped_location_names),
        "unmapped_variant_count": sum(
            not value["locations"] for value in variant_location_rows
        ),
        "related_variant_drops": related_drops,
    })
    selected_entity["enemy_page"] = selected_fight
    return selected_entity, selected_fight


def _dd2_enrich_matchup_links(enemy, fight, entity_type):
    """Link encounter places and expose rewards already tied to boss quests."""
    source_types = ["location"]
    if entity_type == "boss":
        source_types.extend((
            "boss", "quest", "quest_reward", "item", "weapon", "armor",
            "ring",
        ))
    _release, rows = _active_entity_rows(tuple(source_types))
    locations = {
        str(row.get("canonical_label") or "").strip().casefold(): row
        for row in rows if row.get("entity_type") == "location"
    }
    current_details = fight.get("location_details") or [
        {"name": name} for name in fight.get("locations") or []
    ]
    fight["location_details"] = [{
        **detail,
        "url": _entity_url(target, DD2_ADAPTER) if target else "",
    } for detail in current_details for target in [
        locations.get(str(detail.get("name") or "").strip().casefold())
    ]]
    if entity_type != "boss":
        return fight

    boss_name = str(enemy.get("label") or "").strip()
    if not boss_name:
        return fight
    boss_pattern = re.compile(rf"\b{re.escape(boss_name)}\b", re.IGNORECASE)
    # Do not attribute Willan Barbatos rewards to Barbatos, or Fallen Dragon
    # rewards to Dragon, merely because the shorter family name is contained
    # in a different boss's full name.
    more_specific_boss_patterns = [
        re.compile(rf"\b{re.escape(label)}\b", re.IGNORECASE)
        for label in {
            str(row.get("canonical_label") or "").strip()
            for row in rows if row.get("entity_type") == "boss"
        }
        if label and label.casefold() != boss_name.casefold()
        and boss_name.casefold() in label.casefold()
    ]
    reward_by_id = {
        row["stable_id"]: row for row in rows
        if row.get("entity_type") == "quest_reward"
    }
    item_by_id = {
        row["stable_id"]: row for row in rows
        if row.get("entity_type") in {"item", "weapon", "armor", "ring"}
    }
    quest_rewards = []
    related_quests = []
    seen_rewards = set()
    encounter_action = re.compile(
        r"\b(defeat|defeated|fell|felled|slay|slew|slain|vanquish|"
        r"vanquished|kill|killed|obtain|obtained|recover|recovered|"
        r"pursue|pursued|locate|located|track|tracked|halt|halted|"
        r"encounter|encountered|battle|fought)\b",
        re.IGNORECASE,
    )
    for quest in rows:
        if quest.get("entity_type") != "quest":
            continue
        payload = quest.get("payload") or {}
        mentioned_entries = [
            str(entry.get("en") or "").strip()
            for entry in payload.get("log_entries") or []
            if "#Rejected#" not in str(entry.get("en") or "")
            and boss_pattern.search(str(entry.get("en") or ""))
            and not any(
                pattern.search(str(entry.get("en") or ""))
                for pattern in more_specific_boss_patterns
            )
        ]
        encounter_entries = [
            value for value in mentioned_entries if encounter_action.search(value)
        ]
        if not encounter_entries:
            continue
        related_quests.append({
            "quest": quest.get("canonical_label"),
            "quest_url": _entity_url(quest, DD2_ADAPTER),
            "context": encounter_entries[0],
            "has_formal_rewards": bool(payload.get("reward_refs")),
        })
        for reward_ref in payload.get("reward_refs") or []:
            reward_row = reward_by_id.get(reward_ref)
            if not reward_row:
                continue
            reward_payload = reward_row.get("payload") or {}
            reward = reward_payload.get("quest_reward") or reward_payload
            facts = []
            for field, label in (
                ("experience", "XP"), ("discipline", "Dcp"),
                ("gold", "gold"), ("rift_crystals", "RC"),
            ):
                amount = _dd2_integer(reward.get(field))
                if amount:
                    facts.append(f"{amount:,} {label}")
            for item in reward.get("items") or reward_payload.get("items") or []:
                linked = item_by_id.get(item.get("item_ref")) or {}
                name = _public_text(
                    linked.get("canonical_label") or item.get("item_name")
                )
                if not name:
                    continue
                quantity = _safe_int(item.get("quantity"), 1, 1, 999999)
                facts.append(f"{quantity}× {name}" if quantity != 1 else name)
            if facts:
                reward_key = (quest.get("stable_id"), " · ".join(facts))
                if reward_key in seen_rewards:
                    continue
                seen_rewards.add(reward_key)
                quest_rewards.append({
                    "quest": quest.get("canonical_label"),
                    "quest_url": _entity_url(quest, DD2_ADAPTER),
                    "reward_url": _entity_url(reward_row, DD2_ADAPTER),
                    "summary": " · ".join(facts),
                })
    fight["quest_rewards"] = quest_rewards
    fight["related_quests"] = related_quests
    return fight


def _dd2_quest_matches_type(payload, value):
    quest_id = _safe_int(payload.get("quest_id"), 0, 0, 999999)
    title = str((payload.get("title") or {}).get("en") or payload.get("description") or "")
    if value == "vocation":
        return title in _DD2_VOCATION_QUESTS
    prefix = quest_id // 10000
    return {
        "main": prefix == 1,
        "side": prefix == 2,
        "character": prefix == 3,
        "expansion_main": prefix == 4,
        "expansion_side": prefix == 5,
    }.get(value, False)


def _dd2_filter_groups(entity_type):
    """Player-facing filters backed by fields present in the DD2 authority."""
    definitions = {
        "item": (("availability", "Availability", (
            ("buyable", "Available to buy"), ("sellable", "Can be sold"),
        )),),
        "weapon": (("subtype", "Weapon type", (
            ("shield", "Shields"),
            *((f"vocation:{key}", f"{label} weapons") for key, label in _DD2_VOCATION_FILTERS),
        )),),
        "armor": (
            ("slot", "Armor slot", (
                ("2", "Head armor"), ("3", "Body armor"),
                ("4", "Leg armor"), ("5", "Cloaks"),
                ("7", "Face equipment"),
            )),
            ("vocation", "Vocation", _DD2_VOCATION_FILTERS),
        ),
        "ring": (("availability", "Availability", (
            ("buyable", "Available to buy"), ("sellable", "Can be sold"),
        )),),
        "vocation": (("pawn", "Character", (
            ("pawn", "Pawn vocations"), ("arisen", "Arisen-only vocations"),
        )),),
        "skill": (
            ("family", "Skill type", (
                ("custom", "Weapon skills"), ("core", "Core skills"),
            )),
            ("vocation", "Vocation", _DD2_VOCATION_FILTERS),
        ),
        "quest": (
            ("quest_type", "Quest type", (
                ("main", "Main story"), ("side", "Side quests"),
                ("character", "Character questlines"),
                ("vocation", "Vocation unlock quests"),
                ("expansion_main", "Dark Arisen story"),
                ("expansion_side", "Dark Arisen side quests"),
            )),
            ("level", "Recommended level", (
                ("unknown", "No level listed"), ("1-10", "Levels 1–10"),
                ("11-20", "Levels 11–20"), ("21-30", "Levels 21–30"),
                ("31+", "Level 31+"),
            )),
            ("progress", "Quest position", (
                ("starting", "Starting quests"),
                ("follow_up", "Follow-up quests"),
            )),
        ),
        "npc": (("schedule", "Schedule", (
            ("available", "Schedule available"),
            ("unavailable", "No schedule listed"),
        )),),
        "enemy": (("enemy_family", "Enemy family", (
            ("humanoid", "Humanoid enemies"),
            ("creature", "Creature enemies"),
            ("large_monster", "Large monsters"),
            ("undead", "Undead enemies"),
            ("wildlife", "Wildlife and pests"),
            ("special", "Special encounters"),
        )),),
        "boss": (("tier", "Boss type", (
            ("story", "Story bosses"),
            ("optional", "Optional bosses"),
            ("field", "Field bosses"),
            ("expansion", "Dark Arisen bosses"),
        )),),
        "location": (("location", "Location type", (
            ("dungeon", "Dungeons"), ("world", "World locations"),
            ("unclassified", "Unclassified locations"),
        )),),
        "merchant": (("stock", "Inventory", (
            ("restocks", "Has restocking items"),
            ("one_time", "Has non-restocking items"),
        )),),
        "tutorial": (
            ("category", "Topic", (
                ("battle", "Battle"), ("search", "Exploration"),
                ("facility", "Facilities"), ("pawn", "Pawns"),
                ("vocation", "Vocations"), ("item", "Items"),
            )),
            ("content", "Game content", (
                ("base_game", "Dragon's Dogma 2"),
                ("dlc_2593290", "Dark Arisen"),
            )),
        ),
        "loading_tip": (("content", "Game content", (
            ("base_game", "Dragon's Dogma 2"),
            ("dlc_2593290", "Dark Arisen"),
        )),),
        "acquisition_source": (("method", "How to get it", (
            ("shop", "Buy from merchants"),
            ("enemy_drop", "Enemy drops"),
            ("world_find", "World finds"),
            ("quest_reward", "Quest rewards"),
            ("crafting", "Crafting"),
        )),),
    }
    groups = [
        {"key": key, "label": label, "options": [
            {"value": value, "label": option_label}
            for value, option_label in options
        ]}
        for key, label, options in definitions.get(entity_type, ())
    ]
    return groups


def _dd2_filter_matches(entity_type, payload, selected, label=""):
    for key, value in selected.items():
        if not value:
            continue
        if key == "availability":
            field = "buy_price" if value == "buyable" else "sell_price"
            if not payload.get(field):
                return False
        elif entity_type == "weapon" and key == "subtype":
            if value == "shield":
                if payload.get("kind") != "shield":
                    return False
            elif value.startswith("vocation:"):
                vocation_id = int(value.split(":", 1)[1])
                if payload.get("kind") == "shield" or not (
                    int(payload.get("vocation_mask") or 0) & (1 << vocation_id)
                ):
                    return False
        elif entity_type == "armor" and key == "vocation":
            vocation_id = int(value)
            if not int(payload.get("vocation_mask") or 0) & (1 << vocation_id):
                return False
        elif entity_type == "armor" and key == "slot":
            if str(payload.get("equipment_slot_id") or "") != value:
                return False
        elif entity_type == "vocation" and key == "pawn":
            pawn_eligible = bool(payload.get("pawn_eligible"))
            if pawn_eligible != (value == "pawn"):
                return False
        elif entity_type == "skill" and key == "family":
            if str(payload.get("skill_family") or "") != value:
                return False
        elif entity_type == "skill" and key == "vocation":
            if not dd2_skill_is_compatible(payload, value, label):
                return False
        elif entity_type == "quest" and key == "quest_type":
            if not _dd2_quest_matches_type(payload, value):
                return False
        elif entity_type == "quest" and key == "level":
            level = int(payload.get("recommended_level") or 0)
            if value == "unknown" and level:
                return False
            if value == "1-10" and not 1 <= level <= 10:
                return False
            if value == "11-20" and not 11 <= level <= 20:
                return False
            if value == "21-30" and not 21 <= level <= 30:
                return False
            if value == "31+" and level < 31:
                return False
        elif entity_type == "quest" and key == "progress":
            has_predecessor = bool(
                payload.get("predecessor_refs")
                or payload.get("predecessor_quest_ids")
            )
            if has_predecessor != (value == "follow_up"):
                return False
        elif entity_type == "npc" and key == "schedule":
            available = payload.get(
                "_resolved_schedule_available",
                payload.get("schedule_join_status") == "resolved",
            )
            if available != (value == "available"):
                return False
        elif entity_type == "enemy" and key == "enemy_family":
            if _dd2_enemy_category(payload) != value:
                return False
        elif entity_type == "boss" and key == "tier":
            role = str((payload.get("boss") or {}).get("role") or "")
            if value == "story" and role not in {"story_boss", "endgame_story_boss"}:
                return False
            if value == "optional" and role not in {"unique_optional_boss", "special_large_monster"}:
                return False
            if value == "field" and role != "field_boss":
                return False
            if value == "expansion" and not role.startswith("expansion_"):
                return False
        elif entity_type == "location" and key == "location":
            is_dungeon = payload.get("is_dungeon")
            actual = "dungeon" if is_dungeon is True else (
                "world" if is_dungeon is False else "unclassified"
            )
            if actual != value:
                return False
        elif entity_type == "merchant" and key == "stock":
            inventory = (payload.get("merchant") or {}).get("inventory") or payload.get("inventory") or []
            has_requested = any(
                (int(row.get("restock_quantity") or 0) > 0)
                == (value == "restocks")
                for row in inventory
            )
            if not has_requested:
                return False
        elif entity_type == "tutorial" and key == "category":
            if str(payload.get("category") or "") != value:
                return False
        elif entity_type in {"tutorial", "loading_tip"} and key == "content":
            if str(payload.get("content_scope") or "") != value:
                return False
    return True


def _dd2_public_catalog_score(row, entity_type):
    """Choose the most useful public representative for same-name records."""
    payload = row.get("payload") or {}
    if entity_type == "skill":
        rank = _safe_int(payload.get("unlock_rank"), 999999999, 0, 999999999)
        cost = _safe_int(payload.get("unlock_cost_dcp"), 999999999, 0, 999999999)
        # Sentinel unlock values are internal gates, not useful player data.
        usable_unlock = int(rank <= 20) + int(cost <= 99999)
        return (
            usable_unlock,
            int(bool(row.get("description"))),
            int(bool(row.get("icon_stable_id"))),
            -rank,
            -cost,
            str(row.get("stable_id") or ""),
        )
    combat = row.get("combat") or payload.get("combat") or {}
    defenses = row.get("defenses") or payload.get("defenses") or {}
    resistances = row.get("resistances") or payload.get("resistances") or {}
    numeric_total = sum(
        float(value)
        for values in (combat, defenses, resistances)
        for value in values.values()
        if isinstance(value, (int, float))
    )
    return (
        int(bool(payload.get("acquisition_edge_ids"))),
        len(payload.get("acquisition_edge_ids") or []),
        numeric_total,
        int(bool(row.get("description"))),
        int(bool(row.get("icon_stable_id"))),
        str(row.get("stable_id") or ""),
    )


def _dd2_collapse_public_catalog_entries(rows, entity_type):
    """Show one entry for each name while retaining merged compatibility data."""
    if entity_type not in {"weapon", "armor", "ring", "skill"}:
        return rows
    grouped = {}
    order = []
    for row in rows:
        label = " ".join(str(row.get("label") or "").split()).casefold()
        key = label or str(row.get("stable_id") or "")
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(row)

    collapsed = []
    for key in order:
        variants = grouped[key]
        representative = max(
            variants,
            key=lambda row: _dd2_public_catalog_score(row, entity_type),
        )
        if len(variants) == 1:
            collapsed.append(representative)
            continue
        representative = dict(representative)
        payload = dict(representative.get("payload") or {})
        payload["vocation_mask"] = 0
        acquisition_ids = set()
        merged_refs = []
        seen_refs = set()
        for variant in variants:
            variant_payload = variant.get("payload") or {}
            payload["vocation_mask"] |= int(
                variant_payload.get("vocation_mask") or 0
            )
            acquisition_ids.update(
                str(value)
                for value in variant_payload.get("acquisition_edge_ids") or []
                if value
            )
            for field in ("vocation_refs", "relations"):
                for relation in variant_payload.get(field) or []:
                    relation_key = (
                        str(relation.get("entity_id") or ""),
                        str(relation.get("relation") or ""),
                    )
                    if relation_key in seen_refs:
                        continue
                    seen_refs.add(relation_key)
                    merged_refs.append(relation)
        if acquisition_ids:
            payload["acquisition_edge_ids"] = sorted(acquisition_ids)
        if merged_refs:
            payload["vocation_refs"] = merged_refs
            payload["relations"] = merged_refs
        representative["payload"] = payload
        representative["catalog_variant_count"] = len(variants)
        representative["catalog_variant_ids"] = [
            row.get("stable_id") for row in variants if row.get("stable_id")
        ]
        collapsed.append(representative)
    return collapsed


def _dd2_acquisition_summary(payload, edge, merchant_names):
    """Describe one acquisition route without exposing runtime identifiers."""
    kind = str(payload.get("kind") or "")
    data = payload.get("data") or {}
    edge_data = edge.get("data") or {}
    identity = payload.get("identity") or {}
    areas = [
        _public_text(row.get("name"))
        for row in payload.get("player_facing_areas") or []
    ]
    areas = [value for value in areas if value]
    if kind == "shop":
        shop_id = data.get("shop_id")
        merchant = merchant_names.get(str(shop_id))
        detail = f"Sold by {merchant}" if merchant else "Sold by a merchant"
        restock_days = int(edge_data.get("restock_days") or 0)
        if restock_days:
            detail += f" · Restocks every {restock_days} day{'s' if restock_days != 1 else ''}"
        elif int(edge_data.get("stock") or 0) > 0:
            detail += " · Limited stock"
        return "shop", "Merchant", detail
    if kind.startswith("enemy_drop"):
        enemy = _public_text(identity.get("display_name"))
        detail = (
            f"Dropped by {enemy}"
            if enemy else
            f"Dropped by enemies in {', '.join(areas)}"
            if areas else
            "Enemy drop"
        )
        rate = edge_data.get("rate")
        quantity = int(edge_data.get("quantity") or 0)
        if rate is not None:
            detail += f" · {rate}% chance"
        if quantity > 1:
            detail += f" · Quantity {quantity}"
        return "enemy_drop", "Enemy drop", detail
    if kind.startswith("gimmick_drop"):
        detail = f"Found in {', '.join(areas)}" if areas else "Found while exploring"
        quantity = int(edge_data.get("quantity") or 0)
        if quantity > 1:
            detail += f" · Quantity {quantity}"
        return "world_find", "World find", detail
    if kind == "quest_reward":
        return "quest_reward", "Quest reward", "Received as a quest reward"
    if kind == "crafting_recipe":
        return "crafting", "Crafting", "Created by combining materials"
    return "other", "Other source", "Additional acquisition route"


def _dd2_acquisition_finder_page(request, *, limit, reveal):
    release, source_rows = _active_entity_rows(("acquisition_source",))
    if not release:
        return {
            "release": None, "rows": [], "query": "", "filter_groups": [],
            "selected_filters": {}, "sort": "name_asc", "result_count": 0,
            "previous_page_url": "", "next_page_url": "",
            "filters_active": False, "show_spoiler_control": False,
        }
    visible_sources = {
        row["stable_id"]: row
        for row in source_rows
        if reveal or not row.get("spoiler_hidden")
    }
    _, merchants = _active_entity_rows(("merchant",))
    merchant_names = {}
    for merchant in merchants:
        for mapping in merchant["payload"].get("facility_mappings") or []:
            shop_id = mapping.get("shop_id")
            if shop_id is not None:
                merchant_names[str(shop_id)] = merchant["canonical_label"]
    with get_db_session() as db:
        relation_rows = db.execute(text("""
            SELECT i.stable_id, i.route_key, i.entity_type,
                   i.canonical_label, i.icon_stable_id, i.spoiler_hidden,
                   r.target_stable_id AS source_id,
                   r.payload_json AS edge_payload_json
            FROM sl_wiki_relations r
            JOIN sl_wiki_entities i
              ON i.release_row_id=r.release_row_id
             AND i.stable_id=r.source_stable_id
            WHERE r.release_row_id=:release_id
              AND r.relation_type='acquired_from'
              AND i.is_public=1
            ORDER BY i.canonical_label, i.stable_id
        """), {"release_id": release["id"]}).mappings().all()
    grouped = {}
    for relation in relation_rows:
        source = visible_sources.get(relation["source_id"])
        if not source or (relation["spoiler_hidden"] and not reveal):
            continue
        try:
            edge = json.loads(relation["edge_payload_json"] or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            edge = {}
        method, method_label, detail = _dd2_acquisition_summary(
            source["payload"], edge, merchant_names,
        )
        item = grouped.setdefault(relation["stable_id"], {
            "stable_id": relation["stable_id"],
            "route_key": relation["route_key"],
            "entity_type": relation["entity_type"],
            "label": _public_text(relation["canonical_label"]),
            "canonical_label": _public_text(relation["canonical_label"]),
            "icon_stable_id": relation["icon_stable_id"],
            "is_concealed": False,
            "payload": {},
            "description": "",
            "acquisition_methods": set(),
            "acquisition_routes": [],
            "_route_keys": set(),
        })
        item["acquisition_methods"].add(method)
        route_key = (method, detail)
        if route_key not in item["_route_keys"]:
            item["_route_keys"].add(route_key)
            item["acquisition_routes"].append({
                "method": method, "method_label": method_label,
                "detail": detail,
            })
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    method = str(request.GET.get("method") or "")[:32]
    allowed_methods = {"shop", "enemy_drop", "world_find", "quest_reward", "crafting"}
    method = method if method in allowed_methods else ""
    values = []
    for item in grouped.values():
        searchable = " ".join([
            item["label"],
            *(route["detail"] for route in item["acquisition_routes"]),
        ]).casefold()
        if query and query.casefold() not in searchable:
            continue
        if method and method not in item["acquisition_methods"]:
            continue
        item["description"] = " · ".join(sorted({
            route["method_label"] for route in item["acquisition_routes"]
        }))
        item["acquisition_route_count"] = len(item["acquisition_routes"])
        item["acquisition_methods"] = sorted(item["acquisition_methods"])
        item.pop("_route_keys", None)
        values.append(item)
    sort = str(request.GET.get("sort") or "name_asc")
    if sort not in {"name_asc", "name_desc"}:
        sort = "name_asc"
    values.sort(
        key=lambda row: row["label"].casefold(),
        reverse=sort == "name_desc",
    )
    page = _safe_int(request.GET.get("page"), 1, 1, 10000)
    start = (page - 1) * limit

    def page_url(number):
        params = request.GET.copy()
        params["page"] = str(number)
        return f"?{params.urlencode()}"

    groups = _dd2_filter_groups("acquisition_source")
    for group in groups:
        group["selected"] = method
        for option in group["options"]:
            option["selected"] = option["value"] == method
    return {
        "release": release, "rows": values[start:start + limit],
        "query": query, "filter_groups": groups,
        "selected_filters": {"method": method}, "sort": sort,
        "result_count": len(values),
        "previous_page_url": page_url(page - 1) if page > 1 else "",
        "next_page_url": page_url(page + 1) if start + limit < len(values) else "",
        "filters_active": bool(method),
        "show_spoiler_control": any(row.get("spoiler_hidden") for row in source_rows),
    }


def _dd2_filtered_entity_page(request, entity_type, *, limit, reveal):
    if entity_type == "acquisition_source":
        return _dd2_acquisition_finder_page(
            request, limit=limit, reveal=reveal,
        )
    release, source_rows = _active_entity_rows((entity_type,))
    if entity_type == "enemy":
        source_rows = _dd2_monster_only_rows(source_rows)
    boss_variant_rows = []
    if entity_type == "boss":
        # Boss cards summarize a family, while exact placement and combat data
        # remain attributed to each underlying variant.
        _release, boss_variant_rows = _active_entity_rows(("boss",))
        enemy_families = {}
        source_rows = _dd2_collapse_named_encounters(source_rows)
    elif entity_type == "enemy":
        enemy_families = {}
        source_rows = [
            row for row in source_rows
            if str(row.get("canonical_label") or "").strip().casefold()
            not in {"enemy", "monster", "unknown"}
        ]
    else:
        enemy_families = {}
    groups = _dd2_filter_groups(entity_type)
    allowed = {
        group["key"]: {option["value"] for option in group["options"]}
        for group in groups
    }
    selected = {
        key: str(request.GET.get(key) or "")[:64]
        for key in allowed
    }
    selected = {
        key: value if value in allowed[key] else ""
        for key, value in selected.items()
    }
    for group in groups:
        group["selected"] = selected[group["key"]]
        for option in group["options"]:
            option["selected"] = option["value"] == group["selected"]
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    default_sort = "quest_order" if entity_type == "quest" else "name_asc"
    sort = str(request.GET.get("sort") or default_sort)
    allowed_sorts = {"name_asc", "name_desc"}
    if entity_type == "quest":
        allowed_sorts.update({"quest_order", "level_asc"})
    if sort not in allowed_sorts:
        sort = default_sort
    quest_rows = {row["stable_id"]: row for row in source_rows}
    npc_schedule_map = {}
    location_index = {}
    if entity_type == "npc":
        _schedule_release, schedule_sources = _active_entity_rows((
            "npc_schedule", "location", "area",
        ))
        location_index = _dd2_schedule_location_indexes(schedule_sources)
        for schedule_row in schedule_sources:
            if schedule_row.get("entity_type") != "npc_schedule":
                continue
            owner = str((schedule_row.get("payload") or {}).get("npc_ref") or "")
            if owner:
                npc_schedule_map.setdefault(owner, []).append(schedule_row)
        npc_fact_ids = _dd2_npc_relation_fact_ids(release)
        for owner, owner_schedules in npc_schedule_map.items():
            if any(
                _dd2_schedule_location(
                    (schedule_row.get("payload") or {}).get("schedule") or {},
                    location_index,
                )
                for schedule_row in owner_schedules
            ):
                npc_fact_ids.add(owner)
        source_rows = [
            row for row in source_rows
            if row["stable_id"] in npc_fact_ids
            or _public_text((row.get("payload") or {}).get("description"))
        ]

    def quest_depth(stable_id, trail=()):
        if stable_id in trail:
            return 0
        row = quest_rows.get(stable_id) or {}
        predecessors = (row.get("payload") or {}).get("predecessor_refs") or []
        known = [value for value in predecessors if value in quest_rows]
        if not known:
            return 0
        return 1 + max(quest_depth(value, (*trail, stable_id)) for value in known)

    quest_story_rows = {}
    if entity_type == "quest":
        for family, prefix in (("main", 1), ("expansion_main", 4)):
            family_rows = [
                row for row in source_rows
                if _safe_int((row.get("payload") or {}).get("quest_id"), 0, 0, 999999) // 10000 == prefix
            ]
            family_rows.sort(key=lambda row: (
                quest_depth(row["stable_id"]),
                _safe_int((row.get("payload") or {}).get("quest_id"), 0, 0, 999999),
                str(row.get("canonical_label") or "").casefold(),
            ))
            for index, row in enumerate(family_rows, 1):
                quest_story_rows[row["stable_id"]] = (family, index)
    values = []
    filters_active = any(selected.values())
    for row in source_rows:
        row_revealed = reveal or reveal_requested(request, row["route_key"])
        hidden = bool(
            entity_type in {"tutorial", "loading_tip", "pawn_specialization"}
            and row.get("spoiler_hidden") and not row_revealed
        )
        payload = row["payload"]
        label = (
            "Undiscovered monster"
            if hidden and entity_type in {"enemy", "boss"}
            else row["safe_label"] if hidden else row["canonical_label"]
        )
        if (
            entity_type == "skill"
            and not dd2_skill_is_public(payload, label)
        ):
            continue
        if query and query.casefold() not in str(label or "").casefold():
            continue
        if filters_active and hidden:
            continue
        if entity_type == "npc":
            payload = dict(payload)
            payload["_resolved_schedule_available"] = any(
                _dd2_schedule_location(
                    (schedule_row.get("payload") or {}).get("schedule") or {},
                    location_index,
                )
                for schedule_row in npc_schedule_map.get(row["stable_id"], [])
            )
        if not hidden and not _dd2_filter_matches(
            entity_type, payload, selected, label,
        ):
            continue
        value = dict(row)
        if hidden:
            value.update({
                "is_concealed": True,
                "label": (
                    "Undiscovered monster"
                    if entity_type in {"enemy", "boss"}
                    else row["safe_label"] or "Undiscovered entry"
                ),
                "canonical_label": "", "icon_stable_id": None,
                "payload": {"spoiler": {"hidden": True}},
            })
        else:
            value.update({
                "is_concealed": False, "label": row["canonical_label"],
            })
        value = present_dd2_entity(value, reveal=True)
        if entity_type == "skill":
            skill_payload = value.get("payload") or {}
            rank = _safe_int(
                skill_payload.get("unlock_rank"), 0, 0, 999999999,
            )
            cost = _safe_int(
                skill_payload.get("unlock_cost_dcp"), 0, 0, 999999999,
            )
            value["unlock_rank_display"] = rank if 1 <= rank <= 9 else None
            value["unlock_cost_display"] = (
                cost if 0 < cost <= 100000 else None
            )
        if entity_type == "npc":
            summaries = []
            seen_summaries = set()
            for schedule_row in npc_schedule_map.get(value["stable_id"], []):
                schedule = (schedule_row.get("payload") or {}).get("schedule") or {}
                start_hour = _safe_int(schedule.get("start_hour"), 0, 0, 24)
                end_hour = _safe_int(schedule.get("end_hour"), 24, 0, 24)
                location = _dd2_schedule_location(schedule, location_index)
                if not location:
                    continue
                place = _public_text(location.get("canonical_label"))
                time_label = (
                    "All day" if start_hour == 0 and end_hour in {0, 24}
                    else f"{start_hour:02d}:00–{end_hour:02d}:00"
                )
                summary_key = (time_label, place.casefold())
                if summary_key in seen_summaries:
                    continue
                seen_summaries.add(summary_key)
                summaries.append({"time": time_label, "location": place})
            value["listing_schedules"] = summaries[:3]
        if entity_type in {"enemy", "boss"}:
            if entity_type == "boss":
                value, value["enemy_page"] = _dd2_select_boss_variant(
                    value, boss_variant_rows,
                )
                variant_locations = value["enemy_page"].get(
                    "variant_location_rows", [],
                )
                if len(variant_locations) > 1:
                    value["enemy_page"]["locations"] = [
                        "Varies by variant",
                        *(
                            f"{row['label']}: "
                            f"{', '.join(row['locations']) if row['locations'] else 'No confirmed map placement'}"
                            for row in variant_locations
                        ),
                    ]
            elif not (
                entity_type == "enemy"
                and (value.get("payload") or {}).get("family_id")
            ):
                value["enemy_page"] = _dd2_merge_enemy_pages(
                    value.get("enemy_page") or {},
                    enemy_families.get(str(value.get("label") or "").casefold(), []),
                )
            if (
                entity_type == "enemy"
                and not _dd2_enemy_page_has_public_facts(value["enemy_page"])
            ):
                continue
            if entity_type == "enemy":
                category = _dd2_enemy_category(value.get("payload") or {})
                value["enemy_category"] = category
                value["enemy_category_label"] = _DD2_ENEMY_CATEGORY_LABELS[category]
        if entity_type == "quest":
            predecessors = (value.get("payload") or {}).get("predecessor_refs") or []
            value["quest_prerequisites"] = [
                quest_rows[stable_id]["canonical_label"]
                for stable_id in predecessors if stable_id in quest_rows
            ]
            story_position = quest_story_rows.get(value["stable_id"])
            if story_position:
                family, index = story_position
                value["quest_order_index"] = index
                value["quest_order_family_rank"] = (
                    1 if family == "expansion_main" else 0
                )
                value["quest_order_display"] = (
                    f"Dark Arisen story step {index}"
                    if family == "expansion_main" else f"Main story step {index}"
                )
            listing_context = []
            if value.get("quest_order_display"):
                listing_context.append(value["quest_order_display"])
            if value["quest_prerequisites"]:
                listing_context.append(
                    f"Requires {', '.join(value['quest_prerequisites'])}"
                )
            if listing_context:
                value["description"] = ". ".join(listing_context) + ". " + str(
                    value.get("description") or ""
                )
            if not row_revealed and value["quest_guide"]["completion_notes"]:
                value["quest_outcome_hidden"] = True
                value["quest_guide"]["completion_notes"] = []
        values.append(value)
    values = _dd2_collapse_public_catalog_entries(values, entity_type)
    if entity_type == "skill" and selected.get("vocation") == "10":
        vocation_names = dict(_DD2_VOCATION_FILTERS)
        for value in values:
            source_ids = {
                str(ref.get("entity_id") or "").rsplit(":", 1)[-1]
                for ref in (value.get("payload") or {}).get("vocation_refs") or []
            }
            value["skill_source_vocations"] = [
                vocation_names[source_id]
                for source_id in sorted(
                    source_ids, key=lambda source_id: int(source_id)
                )
                if source_id in vocation_names
            ]
    if sort == "quest_order":
        values.sort(key=lambda row: (
            0 if row.get("quest_order_index") else 1,
            row.get("quest_order_family_rank", 99),
            row.get("quest_order_index", 999999),
            _safe_int(row.get("quest_id"), 999999, 0, 999999),
            str(row.get("label") or "").casefold(),
        ))
    elif sort == "level_asc":
        values.sort(key=lambda row: (
            _safe_int((row.get("payload") or {}).get("recommended_level"), 999999, 1, 999999),
            str(row.get("label") or "").casefold(),
        ))
    else:
        values.sort(
            key=lambda row: str(row.get("label") or "").casefold(),
            reverse=sort == "name_desc",
        )
    page = _safe_int(request.GET.get("page"), 1, 1, 10000)
    start = (page - 1) * limit
    page_rows = values[start:start + limit]

    def page_url(number):
        params = request.GET.copy()
        params["page"] = str(number)
        return f"?{params.urlencode()}"

    return {
        "release": release, "rows": page_rows, "query": query,
        "filter_groups": groups, "selected_filters": selected,
        "sort": sort, "result_count": len(values),
        "previous_page_url": page_url(page - 1) if page > 1 else "",
        "next_page_url": page_url(page + 1) if start + limit < len(values) else "",
        "filters_active": filters_active,
        "show_spoiler_control": entity_type == "quest",
        "listing_note": (
            "Warfarer has one exclusive weapon skill, Rearmament. This list "
            "also includes learned weapon and core skills it can use from "
            "other vocations; Maister skills are excluded, and each skill "
            "requires its matching weapon."
            if entity_type == "skill" and selected.get("vocation") == "10"
            else ""
        ),
    }


@ensure_csrf_cookie
@add_web_user_context
def game_wiki_entity_index(request, game_slug, entity_type):
    adapter = wiki_adapter_for_slug(game_slug)
    if not adapter:
        raise Http404("Game database not found")
    if adapter.game_id == GAME_ID and entity_type == "loading_tip":
        return redirect(
            "questlog_web_wiki_entity_index",
            game_slug=game_slug,
            entity_type="tutorial",
        )
    if adapter.game_id == GAME_ID and entity_type in _DD2_INTERNAL_SPATIAL_TYPES:
        return redirect("questlog_web_wiki_entity_index", game_slug=game_slug, entity_type="location")
    limit = _safe_int(request.GET.get("limit"), 48, 1, 100)
    cursor = str(request.GET.get("cursor") or "")[:255]
    if entity_type not in adapter.entity_types:
        raise Http404("Database section not found")
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    dd2_filters = None
    if adapter.game_id == GAME_ID:
        dd2_filters = _dd2_filtered_entity_page(
            request, entity_type, limit=limit,
            reveal=reveal_requested(request),
        )
        release = dd2_filters["release"]
        rows = dd2_filters["rows"]
        query = dd2_filters["query"]
        next_cursor = ""
    elif query:
        release, rows = search_entities(
            adapter.game_id, query, entity_type=entity_type, limit=limit,
            reveal=reveal_requested(request),
        )
        next_cursor = ""
    else:
        release, rows, next_cursor = entity_page(
            adapter.game_id, entity_type, limit=limit, cursor=cursor,
            reveal=reveal_requested(request),
        )
    comparison_builds = []
    selected_build_id = None
    detail_view = False
    quick_view_url = detailed_view_url = ""
    if adapter.game_id == GAME_ID and entity_type in {"enemy", "boss"}:
        comparison_builds = _dd2_saved_builds(request)
        requested_build_id = _safe_int(
            request.GET.get("build"), 0, 1, 2 ** 63 - 1,
        )
        if requested_build_id in {int(row["id"]) for row in comparison_builds}:
            selected_build_id = requested_build_id
        detail_view = str(request.GET.get("view") or "detailed") != "quick"
        quick_params = request.GET.copy()
        quick_params["view"] = "quick"
        quick_params.pop("page", None)
        detailed_params = request.GET.copy()
        detailed_params["view"] = "detailed"
        detailed_params.pop("page", None)
        quick_view_url = f"?{quick_params.urlencode()}"
        detailed_view_url = f"?{detailed_params.urlencode()}"
    index_template = (
        "questlog_web/dd2_database_index.html"
        if adapter.game_id == GAME_ID else "questlog_web/game_wiki_index.html"
    )
    return render(request, index_template, {
        "web_user": request.web_user,
        "active_page": "soulslike_database",
        "wiki_adapter": adapter,
        "wiki_release": release,
        "entity_type": entity_type,
        "section": {
            "label": _DD2_HUB_SECTION_META.get(
                entity_type, (entity_type.replace("_", " ").title(), "Browse this section.", "fa-book"),
            )[0],
            "description": _DD2_HUB_SECTION_META.get(
                entity_type, ("", "Browse this section.", "fa-book"),
            )[1],
        },
        "entities": _decorate_entities(rows, adapter),
        "next_cursor": next_cursor,
        "search_query": query,
        "wiki_theme": THEME_TOKENS,
        "spoilers_revealed": reveal_requested(request),
        "spoiler_settings_url": reverse(
            "questlog_web_wiki_spoilers", kwargs={"game_slug": game_slug},
        ),
        "comparison_builds": comparison_builds,
        "selected_build_id": selected_build_id,
        "detail_view": detail_view,
        "quick_view_url": quick_view_url,
        "detailed_view_url": detailed_view_url,
        **(dd2_filters or {}),
        **_dd2_database_shell_context(active=entity_type),
    })


@ensure_csrf_cookie
@add_web_user_context
def game_wiki_entity_detail(request, game_slug, entity_type, route_key):
    adapter = wiki_adapter_for_slug(game_slug)
    if not adapter:
        raise Http404("Game database not found")
    if adapter.game_id == GAME_ID and entity_type in _DD2_INTERNAL_SPATIAL_TYPES:
        return redirect("questlog_web_wiki_entity_index", game_slug=game_slug, entity_type="location")
    quest_outcomes_revealed = reveal_requested(request, route_key)
    # DD2 database records are reference information. Only quest completion
    # outcomes are spoiler-controlled later in this view; the record itself
    # remains readable.
    reveal = True if adapter.game_id == GAME_ID else quest_outcomes_revealed
    release, entity, relations = entity_detail(
        adapter.game_id, entity_type, route_key,
        reveal=reveal,
    )
    if not entity:
        raise Http404("Database entry not found")
    if adapter.game_id == GAME_ID and entity_type in {"enemy", "boss"}:
        if entity_type == "enemy":
            boss_record = _dd2_boss_for_enemy(entity)
            if boss_record:
                boss_release, boss_entity, _boss_relations = entity_detail(
                    GAME_ID, "boss", boss_record["route_key"], reveal=True,
                )
                if boss_entity:
                    return _render_dd2_matchup_page(
                        request, boss_release, boss_entity, "boss",
                    )
            _dd2_enrich_enemy_entity(entity)
            if not _dd2_enemy_page_has_public_facts(entity.get("enemy_page")):
                raise Http404("Enemy matchup is not ready for publication")
        return _render_dd2_matchup_page(
            request, release, entity, entity_type,
        )
    if (
        adapter.game_id == GAME_ID
        and entity_type == "quest"
        and not quest_outcomes_revealed
        and (entity.get("quest_guide") or {}).get("completion_notes")
    ):
        entity["quest_outcome_hidden"] = True
        entity["quest_guide"] = dict(entity["quest_guide"])
        entity["quest_guide"]["completion_notes"] = []
    if not (adapter.game_id == GAME_ID and entity_type == "tutorial"):
        _remember_recent_record(request, adapter.game_id, route_key)
    relation_groups = {}
    decorated_relations = _decorate_entities(relations, adapter)
    if adapter.game_id == GAME_ID:
        _dd2_enrich_detail_relationships(entity, decorated_relations)
        if (
            entity_type == "quest" and not quest_outcomes_revealed
            and entity.get("quest_rewards")
        ):
            entity["quest_outcome_hidden"] = True
    for relation in decorated_relations:
        relation_groups.setdefault(relation["relation_type"], []).append(relation)
        if relation["relation_type"] == "has_enhancement":
            entity["enhancement_steps"] = _dd2_present_enhancement_steps(
                relation.get("enhancement_steps") or [],
            )
    relation_sections = _player_relation_sections(entity, decorated_relations)
    if (
        adapter.game_id == GAME_ID
        and entity_type == "npc"
        and not _dd2_npc_page_has_public_facts(entity, relation_sections)
    ):
        raise Http404("NPC guide is not ready for publication")
    if adapter.game_id == GAME_ID and entity_type == "quest":
        entity["quest_prerequisites"] = [
            row.get("label")
            for row in relation_groups.get("follows_quest", [])
            if row.get("label")
        ]
    item_acquisition_routes = _dd2_item_acquisition_routes(
        entity, [row for rows in relation_groups.values() for row in rows],
    ) if adapter.game_id == GAME_ID else []
    location_page = (
        _dd2_location_page(entity, reveal_spoilers=True)
        if adapter.game_id == GAME_ID else None
    )
    vocation_page = None
    if adapter.game_id == GAME_ID and entity.get("entity_type") == "vocation":
        vocation_payload = entity.get("payload") or {}
        job_id = _safe_int(
            (vocation_payload.get("game_ids") or {}).get("job_id"),
            0, 0, 100,
        )
        direct_abilities = [
            row for row in relation_groups.get("inverse_belongs_to_vocation", [])
            if not row.get("is_concealed")
            and row.get("entity_type") in {"skill", "augment"}
        ]
        related_augments = [
            row for row in direct_abilities
            if row.get("entity_type") == "augment"
        ]
        if job_id == 10:
            _skill_release, candidate_skills = _active_entity_rows(("skill",))
            candidate_skills = [
                row for row in candidate_skills
                if dd2_skill_is_compatible(
                    row.get("payload") or {}, job_id,
                    row.get("canonical_label"),
                )
            ]
            related_skills = _dd2_collapse_public_catalog_entries(
                _decorate_entities(candidate_skills, adapter), "skill",
            )
        else:
            related_skills = [
                row for row in direct_abilities
                if row.get("entity_type") == "skill"
                and dd2_skill_is_public(
                    row.get("payload") or {}, row.get("label"),
                )
            ]
        related_abilities = [*related_skills, *related_augments]
        for row in related_abilities:
            payload = row.get("payload") or {}
            rank = _safe_int(payload.get("unlock_rank"), 0, 0, 9999999)
            cost = _safe_int(payload.get("unlock_cost_dcp"), 0, 0, 9999999)
            row["unlock_rank_display"] = rank if 1 <= rank <= 9 else None
            row["unlock_cost_display"] = cost if 0 < cost <= 100000 else None
        related_abilities.sort(key=lambda row: (
            row.get("unlock_rank_display") or 99,
            str(row.get("label") or "").casefold(),
        ))
        vocation_page = {
            "availability": (
                "Arisen and Pawns"
                if vocation_payload.get("pawn_eligible") else "Arisen only"
            ),
            "unlock_cost": _safe_int(
                vocation_payload.get("unlock_cost_dcp"), 0, 0, 100000,
            ),
            "ability_count": sum(
                1 for row in related_abilities
                if row.get("entity_type") == "skill"
            ),
            "starting_equipment": [
                row for row in relation_groups.get("starts_with", [])
                if not row.get("is_concealed")
                and row.get("entity_type") in {"weapon", "armor", "ring"}
            ],
            "core_skills": [
                row for row in related_abilities
                if row.get("entity_type") == "skill"
                and (row.get("payload") or {}).get("skill_family") == "core"
            ],
            "weapon_skills": [
                row for row in related_abilities
                if row.get("entity_type") == "skill"
                and (row.get("payload") or {}).get("skill_family") != "core"
            ],
            "augments": [
                row for row in related_abilities
                if row.get("entity_type") == "augment"
            ],
            "skill_scope_note": (
                "Includes Rearmament plus learned non-Maister weapon and "
                "core skills from the other vocations. Each inherited skill "
                "requires its matching weapon."
                if job_id == 10 else ""
            ),
            "skills_url": (
                reverse("questlog_web_wiki_entity_index", kwargs={
                    "game_slug": adapter.route_slug, "entity_type": "skill",
                }) + (f"?vocation={job_id}" if job_id else "")
            ),
        }
    resolved_entity_icon = _resolved_icon_keys([entity], adapter).get(
        entity.get("icon_stable_id"),
    )
    entity["icon_url"] = (
        reverse("api_game_wiki_asset", kwargs={
            "game_id": adapter.game_id,
            "asset_key": resolved_entity_icon,
        }) if resolved_entity_icon else None
    )
    entity["icon_fallback_class"] = _icon_fallback_class(
        entity.get("entity_type"),
    )
    entity["entity_type_label"] = _DD2_HUB_SECTION_META.get(
        entity.get("entity_type"),
        (str(entity.get("entity_type") or "Record").replace("_", " ").title(), "", ""),
    )[0]
    detail_template = (
        "questlog_web/dd2_wiki_detail.html"
        if adapter.game_id == GAME_ID
        else "questlog_web/game_wiki_structured_detail.html"
        if entity.get("structured_detail")
        else "questlog_web/game_wiki_detail_v7.html"
    )
    return render(request, detail_template, {
        "web_user": request.web_user,
        "active_page": "soulslike_database",
        "wiki_adapter": adapter,
        "wiki_release": release,
        "entity": entity,
        "relation_groups": relation_groups,
        "relation_sections": relation_sections,
        "item_acquisition_routes": item_acquisition_routes,
        "entity_type": entity_type,
        "location_page": location_page,
        "vocation_page": vocation_page,
        "wiki_theme": THEME_TOKENS,
        "spoilers_revealed": quest_outcomes_revealed,
        "show_spoiler_control": entity_type == "quest",
        "personal": (
            _entity_personal_context(request, entity)
            if adapter.game_id == GAME_ID and entity_type != "tutorial"
            else {"journeys": [], "records": [], "builds": []}
        ),
        "player_action_url": reverse(
            "questlog_web_wiki_player_action", kwargs={
                "game_slug": game_slug, "entity_type": entity_type,
                "route_key": route_key,
            },
        ),
        "journeys_url": f"{reverse('questlog_web_sl_runs')}?game={adapter.game_id}",
        "builder_url": f"{reverse('questlog_web_soulslike_builder')}?game={adapter.game_id}",
        "lfg_url": reverse("questlog_web_lfg_create"),
        "community_url": reverse("questlog_web_feed"),
        "feedback_url": reverse("questlog_web_feedback"),
        "search_url": reverse(
            "questlog_web_wiki_search", kwargs={"game_slug": game_slug},
        ),
        **_dd2_database_shell_context(active=entity_type),
    })


@web_verified_required
@ratelimit(key="user_or_ip", rate="30/m", block=True)
@require_POST
def game_wiki_player_action(request, game_slug, entity_type, route_key):
    """Attach one revealed wiki record to the owner's saved player state."""
    if len(request.body) > 16_384:
        return JsonResponse({
            "ok": False, "error": "Player progress request is too large.",
        }, status=413)
    adapter = wiki_adapter_for_slug(game_slug)
    if not adapter or adapter.game_id != GAME_ID:
        raise Http404("Game database not found")
    if entity_type == "tutorial":
        raise Http404("Tutorials are reference information, not Journey records")
    reveal = reveal_requested(request, route_key)
    _release, entity, _relations = entity_detail(
        adapter.game_id, entity_type, route_key, reveal=reveal,
    )
    if not entity or entity.get("is_concealed"):
        raise Http404("Database entry not found")
    payload = {
        "action": request.POST.get("action"),
        "journey_token": request.POST.get("journey_token"),
        "purpose": request.POST.get("purpose"),
        "personal_note": request.POST.get("personal_note"),
        "record_state": request.POST.get("record_state"),
        "connected_build_id": request.POST.get("connected_build_id"),
    }
    try:
        with get_db_session() as db:
            result = apply_player_record_action(
                db, user_id=request.web_user.id, game_id=adapter.game_id,
                stable_id=entity["stable_id"], label=entity["label"],
                payload=payload,
            )
            db.commit()
    except ValueError as exc:
        if request.headers.get("Accept") == "application/json":
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        target = _entity_url(entity, adapter)
        return redirect(f"{target}?progress_error=1")
    except JourneyStateUnavailable:
        if request.headers.get("Accept") == "application/json":
            return JsonResponse({
                "ok": False, "error": "Journey planning is temporarily unavailable.",
            }, status=503)
        return redirect(f"{_entity_url(entity, adapter)}?progress_error=1")
    except SQLAlchemyError:
        if request.headers.get("Accept") == "application/json":
            return JsonResponse({
                "ok": False, "error": "Player progress is temporarily unavailable.",
            }, status=503)
        return redirect(f"{_entity_url(entity, adapter)}?progress_error=1")
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"ok": True, "result": result})
    return redirect(f"{_entity_url(entity, adapter)}?progress_saved=1")


@require_POST
def game_wiki_spoiler_preference(request, game_slug):
    adapter = wiki_adapter_for_slug(game_slug)
    if not adapter:
        raise Http404("Game database not found")
    action = str(request.POST.get("action") or "").casefold()
    if action == "reveal_one":
        route_key = str(request.POST.get("route_key") or "")[:24]
        if not all(character in "0123456789abcdef" for character in route_key) or len(route_key) != 24:
            raise Http404("Spoiler entry not found")
        entries = list(request.session.get("soulslike_spoiler_entries") or [])
        if route_key not in entries:
            entries.append(route_key)
        request.session["soulslike_spoiler_entries"] = entries[-100:]
    else:
        reveal = str(request.POST.get("reveal") or "").casefold() == "true"
        request.session["soulslike_spoilers_revealed"] = reveal
        if not reveal:
            request.session["soulslike_spoiler_entries"] = []
    target = str(request.POST.get("next") or "")
    if not target.startswith("/soulslike/") or target.startswith("//"):
        target = reverse(
            "questlog_web_wiki_home", kwargs={"game_slug": game_slug},
        )
    return redirect(target)


@ratelimit(key="ip", rate="60/m", block=True)
@require_GET
def api_game_wiki_search(request, game_id):
    query = str(request.GET.get("q") or "")[:100]
    entity_type = str(request.GET.get("type") or "")[:64]
    related_key = str(request.GET.get("related") or "")[:24]
    dd2_reveal = game_id == GAME_ID
    related_to = _related_stable_id(
        game_id, related_key,
        reveal=dd2_reveal or reveal_requested(request, related_key),
    ) if related_key else ""
    if related_key and not related_to:
        return JsonResponse({"error": "Related record unavailable"}, status=404)
    release, rows = search_entities(
        game_id, query, entity_type=entity_type, related_to=related_to,
        limit=_safe_int(request.GET.get("limit"), 20, 1, 50),
        reveal=dd2_reveal or reveal_requested(request),
    )
    if game_id == GAME_ID:
        rows = _dd2_monster_only_rows(rows)
    if not release:
        return JsonResponse({"error": "Game catalog unavailable"}, status=404)
    usable_icons = _usable_icon_keys(
        game_id, (row.get("icon_stable_id") for row in rows),
    )
    results = [{
        "id": row["stable_id"], "type": row["entity_type"],
        "label": row["label"], "content_scope": row["content_scope"],
        "content_attribution": row.get("content_attribution") or {},
        "icon_url": (
            reverse("api_game_wiki_asset", kwargs={
                "game_id": game_id, "asset_key": row["icon_stable_id"],
            }) if row.get("icon_stable_id") in usable_icons else None
        ),
        "url": None if row.get("is_concealed") else _entity_url(
            row, wiki_adapter(game_id),
        ),
    } for row in rows]
    response = JsonResponse({
        "game_id": game_id, "release_id": release["release_id"],
        "steam_build_id": release["steam_build_id"],
        "related": related_key if related_to else None, "results": results,
    })
    response["Cache-Control"] = "private, max-age=60"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@ratelimit(key="ip", rate="600/m", block=True)
@require_GET
def api_game_wiki_asset(request, game_id, asset_key):
    release = active_release(game_id)
    if not release or len(asset_key) > 191:
        raise Http404("Asset not found")
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT relative_path, sha256, mime_type, byte_count
            FROM sl_wiki_assets
            WHERE release_row_id=:release_id AND stable_id=:asset_key
              AND is_usable=1 LIMIT 1
        """), {"release_id": release["id"], "asset_key": asset_key}).mappings().first()
    if not row or row["mime_type"] != "image/png":
        raise Http404("Asset not found")
    root = (Path(getattr(
        settings, "GAME_WIKI_ASSET_ROOT",
        Path(settings.BASE_DIR) / "app" / "runtime_data" / "game_wiki",
    )).resolve() / release["release_id"]).resolve()
    path = (root / row["relative_path"]).resolve()
    if root not in path.parents or not path.is_file():
        raise Http404("Asset not found")
    content = path.read_bytes()
    if len(content) != row["byte_count"] or hashlib.sha256(content).hexdigest() != row["sha256"]:
        raise Http404("Asset failed verification")
    if request.headers.get("If-None-Match", "").strip('W/"') == row["sha256"]:
        response = HttpResponse(status=304)
    else:
        response = FileResponse(path.open("rb"), content_type="image/png")
    response["ETag"] = f'"{row["sha256"]}"'
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@ratelimit(key="ip", rate="60/m", block=True)
@require_GET
def api_dd2_builder_catalog(request):
    catalog = builder_catalog(reveal=True)
    if not catalog:
        return JsonResponse({"error": "Dragon's Dogma 2 catalog unavailable"}, status=503)
    response = JsonResponse(catalog)
    response["Cache-Control"] = "private, max-age=60"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@ratelimit(key="ip", rate="120/m", block=True)
@require_POST
def api_dd2_build_stats(request):
    """Return the verified level, vocation, equipment, and enhancement totals."""
    if len(request.body) > 64 * 1024:
        return JsonResponse({"error": "Build request is too large."}, status=413)
    try:
        data = json.loads(request.body.decode("utf-8"))
        state = normalize_build_state(data.get("state") or {})
        if state.get("planning_scope"):
            state = (state.get("members") or {}).get(state.get("active_member"))
            if not state:
                raise ValueError("Choose the party member whose build you want to calculate.")
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc) or "Invalid build request."}, status=400)
    release = active_release(GAME_ID)
    if not release:
        return JsonResponse({"error": "Dragon's Dogma 2 catalog unavailable."}, status=503)
    try:
        with get_db_session() as db:
            documents = calculation_documents(db, release["id"])
            progression = documents.get("player_stat_progression") or {}
            formula = documents.get("player_stat_formula") or {}
            if not progression:
                raise ValueError("Verified player progression is unavailable.")
            base = player_stats(state, progression, formula)
            total = build_attack_totals(db, release["id"], state, progression, formula)
            vocation_boost = active_vocation_status_boost(state, formula)
    except (ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    keys = (
        "Hitpoint", "Stamina", "Attack", "MagicAttack", "Defence",
        "MagicDefence", "Blow", "BlowResistance", "Weight",
    )
    response = JsonResponse({
        "schema_version": "questlog.dd2-build-stats.v1",
        "release_id": release["release_id"],
        "level": state["level"],
        "base": {key: str(base[key]) for key in keys},
        "total": {key: str(total[key]) for key in keys},
        "equipment_bonus": {
            key: str(total[key] - base[key]) for key in keys
        },
        "active_vocation_bonus": {
            key: str(value) for key, value in vocation_boost.items() if value
        },
    })
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@ensure_csrf_cookie
@add_web_user_context
def dd2_builder(request):
    catalog = builder_catalog(reveal=True)
    saved_builds = []
    initial_build = None
    shared_token = str(request.GET.get("view") or "")[:64]
    encoded_state = str(request.GET.get("state") or "")[:16000]
    if encoded_state:
        try:
            padding = "=" * (-len(encoded_state) % 4)
            decoded = base64.urlsafe_b64decode(encoded_state + padding)
            initial_build = {
                "id": 0, "name": "Draft build", "description": "",
                "is_public": False,
                "state": normalize_build_state(json.loads(decoded.decode("utf-8"))),
            }
        except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            raise Http404("Invalid build state")
    if request.web_user and not initial_build:
        try:
            with get_db_session() as db:
                saved_builds = [dict(row) for row in db.execute(text("""
                    SELECT id, name, is_public, share_token, updated_at
                    FROM sl_wiki_builds
                    WHERE user_id=:user_id AND game_id=:game_id
                    ORDER BY updated_at DESC LIMIT 50
                """), {"user_id": request.web_user.id, "game_id": GAME_ID}).mappings().all()]
                build_id = _safe_int(request.GET.get("build"), 0, 0, 2 ** 63 - 1)
                if build_id:
                    row = db.execute(text("""
                        SELECT id, name, description, state_json, is_public
                        FROM sl_wiki_builds
                        WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
                        LIMIT 1
                    """), {"build_id": build_id, "user_id": request.web_user.id, "game_id": GAME_ID}).mappings().first()
                    if not row:
                        raise Http404("Build not found")
                    initial_build = dict(row)
                    initial_build["state"] = normalize_build_state(
                        json.loads(initial_build.pop("state_json"))
                    )
        except Http404:
            raise
        except (SQLAlchemyError, json.JSONDecodeError, ValueError):
            saved_builds = []
            initial_build = None
    if shared_token and not initial_build:
        try:
            with get_db_session() as db:
                row = db.execute(text("""
                    SELECT name, description, state_json, is_public
                    FROM sl_wiki_builds
                    WHERE share_token=:token AND game_id=:game_id
                      AND is_public=1 LIMIT 1
                """), {"token": shared_token, "game_id": GAME_ID}).mappings().first()
            if not row:
                raise Http404("Shared build not found")
            initial_build = dict(row)
            initial_build["id"] = 0
            initial_build["name"] = f"Copy of {initial_build['name']}"[:200]
            initial_build["state"] = normalize_build_state(
                json.loads(initial_build.pop("state_json"))
            )
        except Http404:
            raise
        except (SQLAlchemyError, json.JSONDecodeError, ValueError):
            raise Http404("Shared build is unavailable")
    from .views_soulslike import builder_journey_context

    return render(request, "questlog_web/dd2_builder_shared.html", {
        "web_user": request.web_user,
        "active_page": "soulslike_builder",
        "builder_game": GAME_ID,
        "wiki_adapter": DD2_ADAPTER,
        "wiki_release": active_release(GAME_ID),
        "builder_catalog": catalog,
        "saved_builds": saved_builds,
        "initial_build": initial_build,
        "wiki_theme": THEME_TOKENS,
        **builder_journey_context(request, GAME_ID),
    })


def _render_dd2_matchup_page(request, release, enemy, entity_type):
    """Render fight preparation at the canonical boss or monster URL."""
    canonical_route_key = enemy.get("route_key")
    if entity_type == "boss":
        _boss_release, boss_rows = _active_entity_rows(("boss",))
        enemy, fight = _dd2_select_boss_variant(
            enemy,
            boss_rows,
            str(request.GET.get("variant") or "")[:191],
        )
    else:
        _dd2_enrich_enemy_entity(enemy)
        fight = enemy.get("enemy_page") or {}
    if entity_type == "enemy" and (enemy.get("payload") or {}).get("family_id"):
        requested_variant = str(request.GET.get("variant") or "")[:191]
        if requested_variant:
            selected_payload = select_enemy_family_variant(
                enemy["payload"], requested_variant,
            )
            enemy["enemy_page"] = _dd2_enemy_page(selected_payload)
            fight = enemy["enemy_page"]
    _dd2_enrich_matchup_links(enemy, fight, entity_type)
    _remember_recent_record(request, GAME_ID, canonical_route_key)
    saved_builds = _dd2_saved_builds(request)
    requested_build_id = _safe_int(
        request.GET.get("build"), 0, 1, 2 ** 63 - 1,
    )
    selected_build_id = (
        requested_build_id
        if requested_build_id in {int(row["id"]) for row in saved_builds}
        else None
    )
    best_damage = list(fight.get("weaknesses") or [])
    resistant_damage = list(fight.get("resistances") or [])
    statuses = list(fight.get("comparable_statuses") or [])
    enemy_category = (
        _dd2_enemy_category(enemy.get("payload") or {})
        if entity_type == "enemy" else ""
    )
    return render(request, "questlog_web/dd2_matchup.html", {
        "web_user": request.web_user,
        "active_page": "soulslike_database",
        "wiki_adapter": DD2_ADAPTER,
        "wiki_release": release,
        "enemy": enemy,
        "enemy_entity_type": entity_type,
        "enemy_category_label": _DD2_ENEMY_CATEGORY_LABELS.get(
            enemy_category, "Enemy encounter",
        ),
        "saved_builds": saved_builds,
        "selected_build_id": selected_build_id,
        "fight": fight,
        "best_damage_label": ", ".join(best_damage) if best_damage else "No listed elemental weakness",
        "resistant_damage_label": ", ".join(resistant_damage) if resistant_damage else "No listed elemental resistance",
        "status_rows": statuses,
        "status_reactions": list(fight.get("status_reactions") or []),
        "builder_url": f"{reverse('questlog_web_soulslike_builder')}?game={GAME_ID}",
        "bosses_url": reverse(
            "questlog_web_wiki_entity_index", kwargs={
                "game_slug": DD2_ADAPTER.route_slug,
                "entity_type": "boss" if entity_type == "boss" else "enemy",
            },
        ),
        "wiki_theme": THEME_TOKENS,
    })


@ratelimit(key="ip", rate="30/m", block=True)
@require_POST
@add_web_user_context
def api_dd2_matchup(request):
    if len(request.body) > 64 * 1024:
        return JsonResponse({"error": "Matchup request is too large."}, status=413)
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid matchup request."}, status=400)
    mode = str(data.get("input_mode") or "manual")
    lane = str(data.get("lane") or "physical")
    if mode not in {"manual", "saved_build", "build_state"} or lane not in {"physical", "magick"}:
        return JsonResponse({"error": "Unsupported matchup mode."}, status=400)
    release = active_release(GAME_ID)
    if not release:
        return JsonResponse({"error": "Dragon's Dogma 2 catalog unavailable."}, status=503)
    try:
        with get_db_session() as db:
            enemy = enemy_matchup_payload(
                db, release["id"], str(data.get("enemy_id") or "")[:191],
                str(data.get("combat_mode") or "normal")[:32],
                variant_id=str(data.get("variant_id") or "")[:191],
                reveal=reveal_requested(request),
            )
            player = None
            if mode in {"saved_build", "build_state"}:
                if mode == "build_state":
                    state = normalize_build_state(data.get("state") or {})
                else:
                    build_id = _safe_int(data.get("build_id"), 0, 1, 2 ** 63 - 1)
                    user_id = getattr(getattr(request, "web_user", None), "id", 0) or 0
                    row = db.execute(text("""
                        SELECT state_json FROM sl_wiki_builds
                        WHERE id=:build_id AND game_id=:game_id
                          AND (user_id=:user_id OR is_public=1) LIMIT 1
                    """), {"build_id": build_id, "game_id": GAME_ID, "user_id": user_id}).mappings().first()
                    if not row:
                        return JsonResponse({"error": "Saved build not found."}, status=404)
                    state = normalize_build_state(_json_object(row["state_json"]))
                if state.get("planning_scope"):
                    state = (state.get("members") or {}).get(state.get("active_member"))
                    if not state:
                        raise ValueError("Choose the party member whose build you want to test.")
                documents = calculation_documents(db, release["id"])
                progression = documents.get("player_stat_progression") or {}
                formula = documents.get("player_stat_formula") or {}
                if not progression:
                    raise ValueError("Verified player progression is unavailable.")
                totals = build_attack_totals(
                    db, release["id"], state, progression, formula,
                )
                attack_base = totals["Attack" if lane == "physical" else "MagicAttack"]
                player = {key: str(value) for key, value in totals.items()}
            else:
                attack_base = data.get("attack_base")
            defense = enemy["physical_defense" if lane == "physical" else "magick_defense"]
            result = ordinary_damage(
                attack_base=attack_base, enemy_defense=defense,
                action_rate=data.get("action_rate", 1),
                damage_rate=data.get("damage_rate", 1),
                damage_rate_action=data.get("damage_rate_action", 1),
            )
    except (ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    response = JsonResponse({
        "schema_version": "questlog.dd2-matchup.v1",
        "release_id": release["release_id"],
        "input_mode": mode,
        "lane": lane,
        "enemy": enemy,
        "player": player,
        "ordinary_hit": result,
        "unsupported": [
            "guard and perfect guard", "fixed damage", "minimum damage",
            "weak-point branches outside golden observations",
            "full combat simulation",
        ],
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _json_object(value):
    try:
        result = json.loads(value or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return result if isinstance(result, dict) else {}


def _canonical_state(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@web_verified_required
@ratelimit(key="user_or_ip", rate="30/m", block=True)
@require_http_methods(["POST"])
def api_dd2_build_save(request):
    if len(request.body) > 128 * 1024:
        return JsonResponse({"error": "Build request is too large."}, status=413)
    try:
        data = json.loads(request.body.decode("utf-8"))
        state = normalize_build_state(data.get("state") or data)
        build_id = _safe_int(data.get("build_id"), 0, 0, 2 ** 63 - 1)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        return JsonResponse({"error": str(exc) or "Invalid build request."}, status=400)
    name = " ".join(str(data.get("name") or "Dragon's Dogma 2 Build").split())[:200]
    description = str(data.get("description") or "").strip()[:2000]
    is_public = 1 if data.get("is_public") else 0
    journey_token = str(data.get("journey_token") or "")[:64]
    replace_journey_build = bool(data.get("replace_journey_build"))
    now = int(time.time())
    with get_db_session() as db:
        if build_id:
            existing = db.execute(text("""
                SELECT id, share_token FROM sl_wiki_builds
                WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
                FOR UPDATE
            """), {"build_id": build_id, "user_id": request.web_user.id, "game_id": GAME_ID}).mappings().first()
            if not existing:
                return JsonResponse({"error": "Build not found."}, status=404)
            token = existing["share_token"]
            db.execute(text("""
                UPDATE sl_wiki_builds SET name=:name, description=:description,
                    state_json=:state, is_public=:is_public,
                    source_release_id=:release_id, updated_at=:updated_at
                WHERE id=:build_id AND user_id=:user_id
            """), {
                "name": name, "description": description,
                "state": _canonical_state(state), "is_public": is_public,
                "release_id": RELEASE_ID, "updated_at": now,
                "build_id": build_id, "user_id": request.web_user.id,
            })
        else:
            count = db.execute(text("""
                SELECT COUNT(*) FROM sl_wiki_builds
                WHERE user_id=:user_id AND game_id=:game_id
            """), {"user_id": request.web_user.id, "game_id": GAME_ID}).scalar() or 0
            if int(count) >= 50:
                return JsonResponse({"error": "You have reached the 50-build limit."}, status=400)
            token = secrets.token_urlsafe(12)
            result = db.execute(text("""
                INSERT INTO sl_wiki_builds
                    (user_id, game_id, source_release_id, name, description,
                     state_json, is_public, share_token, created_at, updated_at)
                VALUES
                    (:user_id, :game_id, :release_id, :name, :description,
                     :state, :is_public, :token, :created_at, :updated_at)
            """), {
                "user_id": request.web_user.id, "game_id": GAME_ID,
                "release_id": RELEASE_ID, "name": name,
                "description": description, "state": _canonical_state(state),
                "is_public": is_public, "token": token,
                "created_at": now, "updated_at": now,
            })
            build_id = result.lastrowid
        latest = db.execute(text("""
            SELECT version_number, state_json FROM sl_wiki_build_versions
            WHERE build_id=:build_id ORDER BY version_number DESC LIMIT 1
        """), {"build_id": build_id}).mappings().first()
        state_json = _canonical_state(state)
        if not latest or latest["state_json"] != state_json:
            version = int(latest["version_number"] if latest else 0) + 1
            db.execute(text("""
                INSERT INTO sl_wiki_build_versions
                    (build_id, version_number, state_json, changes_json,
                     change_reason, created_at)
                VALUES (:build_id, :version, :state, :changes, 'save', :created_at)
            """), {
                "build_id": build_id,
                "version": version,
                "state": state_json, "changes": '["Build saved"]',
                "created_at": now,
            })
            db.execute(text("""
                DELETE FROM sl_wiki_build_versions
                WHERE build_id=:build_id AND version_number <= :cutoff
            """), {
                "build_id": build_id,
                "cutoff": version - 100,
            })
        if journey_token:
            from .views_soulslike import attach_owned_journey_build

            connection = attach_owned_journey_build(
                db, user_id=request.web_user.id, token=journey_token,
                build_id=int(build_id), replace=replace_journey_build,
            )
            if not connection.get("ok"):
                db.rollback()
                return JsonResponse({
                    "error": connection.get("error") or "Could not connect the Journey.",
                    "code": connection.get("code"),
                }, status=int(connection.get("status") or 400))
        db.commit()
    return JsonResponse({
        "ok": True, "build_id": build_id, "share_token": token,
        "url": f"{reverse('questlog_web_soulslike_builder')}?game={GAME_ID}&build={build_id}",
    })


@web_verified_required
@ratelimit(key="user_or_ip", rate="30/m", block=True)
@require_POST
def api_dd2_build_delete(request, build_id):
    with get_db_session() as db:
        owned = db.execute(text("""
            SELECT id FROM sl_wiki_builds
            WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
        """), {"build_id": build_id, "user_id": request.web_user.id, "game_id": GAME_ID}).scalar()
        if not owned:
            return JsonResponse({"error": "Build not found."}, status=404)
        db.execute(text(
            "DELETE FROM sl_wiki_build_versions WHERE build_id=:build_id"
        ), {"build_id": build_id})
        try:
            db.execute(text("""
                UPDATE sl_wiki_player_records SET connected_build_id=NULL
                WHERE user_id=:user_id AND game_id=:game_id
                  AND connected_build_id=:build_id
            """), {
                "user_id": request.web_user.id, "game_id": GAME_ID,
                "build_id": build_id,
            })
        except SQLAlchemyError:
            pass
        db.execute(text("""
            DELETE FROM sl_wiki_builds
            WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
        """), {"build_id": build_id, "user_id": request.web_user.id, "game_id": GAME_ID})
        db.commit()
    return JsonResponse({"ok": True})
