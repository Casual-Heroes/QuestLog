"""Shared wiki pages and Dragon's Dogma 2 builder/API endpoints."""

from __future__ import annotations

import hashlib
import json
import base64
import binascii
import math
import re
from io import BytesIO
from pathlib import Path
from functools import lru_cache
from urllib.parse import urlencode
import secrets
import time
from collections import Counter
from difflib import SequenceMatcher

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from PIL import Image, ImageDraw, ImageFont

from app.public_errors import PublicInputError
from app.db import get_db_session
from .catalog import (
    DD2_ADAPTER, GAME_ID, RELEASE_ID, THEME_TOKENS, _active_entity_rows,
    _dd2_enemy_page, _public_text, select_enemy_family_variant,
    builder_catalog, dd2_maister_skill_guide, dd2_skill_is_compatible,
    dd2_skill_is_public,
    present_dd2_entity,
    normalize_build_state,
)
from .calculations import (
    active_vocation_status_boost, build_attack_totals, calculation_documents,
    enemy_matchup_payload, ordinary_damage, player_stats,
)
from .game_wiki import (
    active_release, entities_by_route_keys, entity_detail, entity_page,
    reveal_requested, search_entities, stable_route_key, wiki_adapter,
    wiki_adapter_for_slug,
)
from .player import (
    apply_player_record_action, owned_game_journeys, player_record_rows,
)
from app.journeys.state import JourneyStateUnavailable, load_journey_state
from app.questlog_web.helpers import add_web_user_context, safe_redirect_url, web_verified_required
from app.questlog_web.database_navigation import database_category_groups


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
_DD2_UNRESOLVED_MAP_NPC_ID = "dd2:npc:1857826560"
_DD2_MAP_LAYER_LABELS = {
    "base": "Dragon's Dogma 2 — Base Game",
    "dlc_2593290": "Dark Arisen Expansion",
}


def _dd2_world_map_placement_clause(alias):
    """Keep local dungeon-floor coordinates off the 8192px world atlas."""
    if alias not in {"placement", "sl_wiki_map_placements"}:
        raise ValueError("Unknown DD2 map placement alias")
    return f"""NOT EXISTS (
        SELECT 1
        FROM sl_wiki_map_placement_refs dungeon_ref
        JOIN sl_wiki_map_local_layers dungeon_layer
          ON dungeon_layer.release_row_id=dungeon_ref.release_row_id
         AND dungeon_layer.location_stable_id=dungeon_ref.ref_stable_id
         AND dungeon_layer.is_dungeon=1
        WHERE dungeon_ref.release_row_id={alias}.release_row_id
          AND dungeon_ref.placement_stable_id={alias}.stable_id
          AND dungeon_ref.ref_type='location'
    )"""


@ensure_csrf_cookie
@add_web_user_context
def dragons_dogma_2_home(request):
    """Render the existing Dragon's Dogma 2 destination unchanged."""
    from app.questlog_web.views_pages import render_soulslike_live_game

    return render_soulslike_live_game(request, "dragons_dogma_2")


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
    }, {
        "key": "map", "label": "Interactive map",
        "href": reverse("questlog_web_wiki_map", kwargs={
            "game_slug": DD2_ADAPTER.route_slug,
        }),
    }, {
        "key": "search", "label": "Search everything",
        "href": reverse("questlog_web_wiki_search", kwargs={
            "game_slug": DD2_ADAPTER.route_slug,
        }),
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
        "database_category_groups": database_category_groups(
            categories, active
        ),
        "database_category": active,
        "database_navigation_theme": GAME_ID,
    }


def _entity_url(entity, adapter=DD2_ADAPTER):
    return reverse("questlog_web_wiki_entity_detail", kwargs={
        "game_slug": adapter.route_slug,
        "entity_type": entity["entity_type"],
        "route_key": entity["route_key"],
    })


def _dd2_public_entity_route_map(release_id, stable_ids):
    """Resolve extracted IDs to real public detail routes in one query."""
    stable_ids = sorted({str(value) for value in stable_ids if value})
    if not stable_ids:
        return {}
    params = {"release_id": release_id}
    placeholders = []
    for index, stable_id in enumerate(stable_ids):
        key = f"linked_entity_{index}"
        params[key] = stable_id
        placeholders.append(f":{key}")
    with get_db_session() as db:
        rows = db.execute(text(f"""
            SELECT stable_id, entity_type, route_key
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND is_public=1
              AND stable_id IN ({','.join(placeholders)})
        """), params).mappings().all()
    return {
        row["stable_id"]: _entity_url(row, DD2_ADAPTER)
        for row in rows
        if row["entity_type"] not in _DD2_INTERNAL_SPATIAL_TYPES
    }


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


def _dd2_npc_page_has_public_facts(entity, relation_sections, map_facts=None):
    """Keep NPC guides only when the authority supplies something useful."""
    return bool(
        _public_text(entity.get("description"))
        or entity.get("npc_schedules")
        or entity.get("npc_shops")
        or map_facts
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
    if not locations:
        operator_refs = set(payload.get("npc_refs") or [])
        schedule_indexes = _dd2_schedule_location_indexes(references.values())
        seen_locations = set()
        for row in references.values():
            if row.get("entity_type") != "npc_schedule":
                continue
            schedule_payload = row.get("payload") or {}
            if schedule_payload.get("npc_ref") not in operator_refs:
                continue
            location = _dd2_schedule_location(
                schedule_payload.get("schedule") or {}, schedule_indexes,
            )
            if not location or location.get("stable_id") in seen_locations:
                continue
            seen_locations.add(location.get("stable_id"))
            locations.append(location)
    shop["locations"] = [{
        "label": _public_text(location.get("canonical_label")),
        "url": _entity_url(location, DD2_ADAPTER),
    } for location in locations if _public_text(location.get("canonical_label"))]
    if locations:
        location = locations[0]
        shop["shop_label"] = _public_text(location.get("canonical_label"))
        shop["location_label"] = shop["shop_label"]
        shop["location_url"] = _entity_url(location, DD2_ADAPTER)
    else:
        shop["shop_label"] = f"{shop.get('label') or 'Merchant'}'s shop"
        shop["location_label"] = ""
        shop["location_url"] = ""
    if not shop["locations"]:
        seen_map_places = set()
        for npc_ref in payload.get("npc_refs") or []:
            npc = references.get(npc_ref) or {}
            map_facts = _dd2_map_facts(npc, reveal_spoilers=False)
            if not map_facts:
                continue
            for place in [
                *(map_facts.get("locations") or []),
                *(map_facts.get("regions") or []),
            ]:
                label = _public_text(place.get("canonical_label"))
                key = label.casefold()
                if not label or key in seen_map_places:
                    continue
                seen_map_places.add(key)
                shop["locations"].append({
                    "label": label,
                    "url": place.get("url") or map_facts["map_url"],
                })
        if shop["locations"]:
            shop["location_label"] = shop["locations"][0]["label"]
            shop["location_url"] = shop["locations"][0]["url"]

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


@lru_cache(maxsize=16)
def _dd2_detail_reference_rows(release_row_id, reference_types):
    """Cache sanitized lookup catalogs reused by every DD2 detail page."""
    release, rows = _active_entity_rows(reference_types)
    if not release or int(release.get("id") or 0) != int(release_row_id or 0):
        return ()
    return tuple(rows)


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
    if entity.get("entity_type") in {"npc", "merchant", "location"}:
        reference_types.append("npc_schedule")
    active = active_release(GAME_ID)
    reference_rows = _dd2_detail_reference_rows(
        (active or {}).get("id"), tuple(reference_types),
    )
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


def _dd2_item_acquisition_routes(entity, relations, *, map_facts=None):
    """Turn acquisition records into concise, player-useful directions."""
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
    enemy_names = set()
    enemy_areas = set()
    enemy_rates = set()
    enemy_source_count = 0
    world_areas = set()
    for source in sources:
        payload = source.get("payload") or {}
        edge = source.get("relation_payload") or {}
        method, method_label, detail = _dd2_acquisition_summary(
            payload,
            edge,
            merchant_names,
        )
        if method == "other":
            continue
        if method == "enemy_drop":
            enemy_source_count += 1
            enemy = _public_text((payload.get("identity") or {}).get("display_name"))
            if enemy:
                enemy_names.add(enemy)
            enemy_areas.update(
                value for value in (
                    _public_text(row.get("name"))
                    for row in payload.get("player_facing_areas") or []
                ) if value
            )
            rate = (edge.get("data") or {}).get("rate")
            if isinstance(rate, (int, float)):
                enemy_rates.add(float(rate))
            continue
        if method == "world_find":
            # Exact R7 map placements are presented in the Treasure locations
            # section. Acquisition records without a place name add no guidance.
            if map_facts:
                continue
            world_areas.update(
                value for value in (
                    _public_text(row.get("name"))
                    for row in payload.get("player_facing_areas") or []
                ) if value
            )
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
    def compact(values, *, limit=6, remainder_label="locations"):
        values = sorted(set(values), key=str.casefold)
        if len(values) <= limit:
            return ", ".join(values)
        return (
            f"{', '.join(values[:limit])}, and "
            f"{len(values) - limit} more {remainder_label}"
        )

    result = []
    if enemy_source_count:
        details = []
        if enemy_names:
            details.append(f"Dropped by {compact(enemy_names, remainder_label='enemies')}")
        if enemy_areas:
            details.append(
                f"Known drop locations: {compact(enemy_areas)}"
            )
        if not details:
            details.append("Dropped by enemies")
        if enemy_rates:
            low = min(enemy_rates)
            high = max(enemy_rates)
            rate_label = f"{low:g}%" if low == high else f"{low:g}–{high:g}%"
            details.append(f"Recorded drop chance: {rate_label}, depending on encounter")
        result.append({
            "method": "enemy_drop",
            "method_label": "Enemy drop",
            "details": details,
            "more_count": 0,
        })
    if world_areas:
        result.append({
            "method": "world_find",
            "method_label": "World find",
            "details": [f"Found in {compact(world_areas)}"],
            "more_count": 0,
        })
    for group in grouped.values():
        details = group["details"]
        result.append({
            **group,
            "details": details[:4],
            "more_count": max(0, len(details) - 4),
        })
    return result


def _dd2_map_entity_ids(entity, fight=None):
    """Return exact authority IDs that can own canonical map placements."""
    payload = entity.get("payload") or {}
    fight = fight or {}
    values = {str(entity.get("stable_id") or "")}
    selected_variant = str(
        fight.get("selected_variant_id")
        or payload.get("selected_variant_id")
        or ""
    )
    if selected_variant:
        values.add(selected_variant)
    elif payload.get("combat_variants"):
        values.update(
            str(row.get("entity_id") or "")
            for row in payload.get("combat_variants") or []
        )
    character_variant = str(payload.get("character_variant") or "")
    if character_variant:
        values.add(f"dd2:enemy_variant:{character_variant}")
    values.update(
        str(payload.get(key) or "")
        for key in ("entity_id", "source_entity_id")
    )
    return sorted(value for value in values if value)


@lru_cache(maxsize=2)
def _dd2_map_encounter_index(*, reveal_spoilers=False):
    """Map runtime enemy variants to their public enemy or boss guides."""
    _release, rows = _active_entity_rows(("enemy", "boss"))
    index = {}
    # Families provide the normal enemy fallback. Boss variants then replace
    # the same runtime ID so major encounters link to the boss guide.
    for entity_type in ("enemy", "boss"):
        for row in rows:
            if row.get("entity_type") != entity_type:
                continue
            payload = row.get("payload") or {}
            variant_ids = []
            if entity_type == "enemy" and payload.get("combat_variants"):
                variant_ids = [
                    str(value.get("entity_id") or "")
                    for value in payload.get("combat_variants") or []
                ]
            elif entity_type == "boss" and payload.get("character_variant"):
                variant_ids = [
                    f"dd2:enemy_variant:{payload['character_variant']}",
                ]
            label = _public_text(
                row.get("canonical_label")
                if reveal_spoilers or not row.get("spoiler_hidden")
                else row.get("safe_label")
            )
            if not label:
                continue
            public_row = {
                "label": label,
                "entity_type": entity_type,
                "url": _entity_url(row, DD2_ADAPTER),
            }
            for variant_id in variant_ids:
                if variant_id:
                    index[variant_id] = public_row
    return index


def _dd2_map_facts(entity, *, fight=None, reveal_spoilers=False):
    """Project exact map backlinks into reusable player-facing location facts."""
    if entity.get("entity_type") not in {
        "item", "weapon", "armor", "ring", "npc", "enemy", "boss",
    }:
        return None
    release = active_release(GAME_ID)
    if not release or release.get("schema_version") != "7r7":
        return None
    entity_ids = _dd2_map_entity_ids(entity, fight)
    if not entity_ids:
        return None
    params = {
        "release_id": release["id"],
        "reveal": 1 if reveal_spoilers else 0,
        "unresolved_npc": _DD2_UNRESOLVED_MAP_NPC_ID,
    }
    placeholders = []
    for index, stable_id in enumerate(entity_ids):
        key = f"map_entity_{index}"
        params[key] = stable_id
        placeholders.append(f":{key}")
    id_list = ",".join(placeholders)
    is_item = entity.get("entity_type") in {"item", "weapon", "armor", "ring"}
    match_sql = f"placement.entity_stable_id IN ({id_list})"
    match_join = ""
    if is_item:
        match_join = """
            JOIN sl_wiki_map_placement_refs matched_item_ref
              ON matched_item_ref.release_row_id=placement.release_row_id
             AND matched_item_ref.placement_stable_id=placement.stable_id
             AND matched_item_ref.ref_type='item'
        """
        match_sql = f"matched_item_ref.ref_stable_id IN ({id_list})"
    visibility_sql = """
        placement.release_row_id=:release_id
        AND placement.is_public=1
        AND (:reveal=1 OR placement.spoiler_hidden=0)
    """
    with get_db_session() as db:
        summary = db.execute(text(f"""
            SELECT COUNT(DISTINCT placement.stable_id) AS placement_count
            FROM sl_wiki_map_placements placement
            {match_join}
            WHERE {visibility_sql} AND {match_sql}
        """), params).mappings().first()
        map_point = db.execute(text(f"""
            SELECT placement.pixel_x, placement.pixel_y,
                   placement.content_scope, placement.entity_stable_id
            FROM sl_wiki_map_placements placement
            {match_join}
            WHERE {visibility_sql} AND {match_sql}
            ORDER BY placement.stable_id
            LIMIT 1
        """), params).mappings().first()
        location_rows = db.execute(text(f"""
            SELECT location.stable_id, location.canonical_label,
                   location.route_key,
                   COUNT(DISTINCT placement.stable_id) AS placement_count,
                   MIN(placement.pixel_x) AS pixel_x,
                   MIN(placement.pixel_y) AS pixel_y,
                   MIN(placement.content_scope) AS content_scope
            FROM sl_wiki_map_placements placement
            {match_join}
            JOIN sl_wiki_map_placement_refs location_ref
              ON location_ref.release_row_id=placement.release_row_id
             AND location_ref.placement_stable_id=placement.stable_id
             AND location_ref.ref_type='location'
            JOIN sl_wiki_entities location
              ON location.release_row_id=placement.release_row_id
             AND location.stable_id=location_ref.ref_stable_id
             AND location.entity_type='location'
             AND location.is_public=1
            WHERE {visibility_sql} AND {match_sql}
            GROUP BY location.stable_id, location.canonical_label,
                     location.route_key
            ORDER BY location.canonical_label
        """), params).mappings().all()
        region_rows = db.execute(text(f"""
            SELECT region.stable_id, region.canonical_label,
                   COUNT(DISTINCT placement.stable_id) AS placement_count,
                   (
                       SELECT location.route_key
                       FROM sl_wiki_entities location
                       WHERE location.release_row_id=region.release_row_id
                         AND location.entity_type IN ('location', 'area')
                         AND location.is_public=1
                         AND LOWER(location.canonical_label)=LOWER(region.canonical_label)
                       ORDER BY CASE WHEN location.entity_type='location' THEN 0 ELSE 1 END,
                                location.stable_id
                       LIMIT 1
                   ) AS route_key,
                   (
                       SELECT location.entity_type
                       FROM sl_wiki_entities location
                       WHERE location.release_row_id=region.release_row_id
                         AND location.entity_type IN ('location', 'area')
                         AND location.is_public=1
                         AND LOWER(location.canonical_label)=LOWER(region.canonical_label)
                       ORDER BY CASE WHEN location.entity_type='location' THEN 0 ELSE 1 END,
                                location.stable_id
                       LIMIT 1
                   ) AS route_entity_type
            FROM sl_wiki_map_placements placement
            {match_join}
            JOIN sl_wiki_map_placement_refs region_ref
              ON region_ref.release_row_id=placement.release_row_id
             AND region_ref.placement_stable_id=placement.stable_id
             AND region_ref.ref_type='region'
            JOIN sl_wiki_map_regions region
              ON region.release_row_id=placement.release_row_id
             AND region.stable_id=region_ref.ref_stable_id
             AND region.is_public=1
            WHERE {visibility_sql} AND {match_sql}
            GROUP BY region.stable_id, region.canonical_label
            ORDER BY region.canonical_label
        """), params).mappings().all()
    placement_count = int((summary or {}).get("placement_count") or 0)
    if not placement_count:
        return None
    locations = [{
        **dict(row),
        "url": _entity_url({
            "entity_type": "location", "route_key": row["route_key"],
        }, DD2_ADAPTER),
    } for row in location_rows]
    regions = [{
        **dict(row),
        "url": _entity_url({
            "entity_type": row["route_entity_type"],
            "route_key": row["route_key"],
        }, DD2_ADAPTER) if row.get("route_key") else "",
    } for row in region_rows]
    layer = (
        "dlc_2593290"
        if "dlc_2593290" in str((map_point or {}).get("content_scope") or "")
        else "base"
    )
    filter_entity_id = (
        str(entity.get("stable_id") or "")
        if is_item else str((map_point or {}).get("entity_stable_id") or "")
    )
    map_url = _dd2_map_url(
        layer_scope=layer,
        anchor=dict(map_point) if map_point else None,
        entity_id=filter_entity_id,
    )
    return {
        "placement_count": placement_count,
        "locations": locations,
        "regions": regions,
        "map_url": map_url,
    }


def _dd2_attach_map_listing_facts(rows, entity_type, *, reveal_spoilers=False):
    """Attach one bounded map summary to each already-paginated catalog row."""
    if entity_type not in {
        "location", "item", "weapon", "armor", "ring", "npc", "enemy", "boss",
    } or not rows:
        return rows
    release = active_release(GAME_ID)
    if not release or release.get("schema_version") != "7r7":
        return rows
    owner_rows = {}
    aliases = {}
    for row in rows:
        owner = str(row.get("stable_id") or "")
        if not owner:
            continue
        owner_rows[owner] = row
        if entity_type == "location":
            aliases.setdefault(owner, set()).add(owner)
        else:
            for alias in _dd2_map_entity_ids(row, row.get("enemy_page")):
                aliases.setdefault(alias, set()).add(owner)
    if not aliases:
        return rows
    params = {
        "release_id": release["id"],
        "reveal": 1 if reveal_spoilers else 0,
        "unresolved_npc": _DD2_UNRESOLVED_MAP_NPC_ID,
    }
    placeholders = []
    for index, alias in enumerate(aliases):
        key = f"listing_map_{index}"
        params[key] = alias
        placeholders.append(f":{key}")
    values_sql = ",".join(placeholders)
    visibility_sql = """
        placement.release_row_id=:release_id
        AND placement.is_public=1
        AND (:reveal=1 OR placement.spoiler_hidden=0)
    """
    if entity_type == "location":
        owner_sql = "location_ref.ref_stable_id"
        joins = """
            JOIN sl_wiki_map_placement_refs location_ref
              ON location_ref.release_row_id=placement.release_row_id
             AND location_ref.placement_stable_id=placement.stable_id
             AND location_ref.ref_type='location'
        """
        match_sql = f"location_ref.ref_stable_id IN ({values_sql})"
    elif entity_type in {"item", "weapon", "armor", "ring"}:
        owner_sql = "item_ref.ref_stable_id"
        joins = """
            JOIN sl_wiki_map_placement_refs item_ref
              ON item_ref.release_row_id=placement.release_row_id
             AND item_ref.placement_stable_id=placement.stable_id
             AND item_ref.ref_type='item'
        """
        match_sql = f"item_ref.ref_stable_id IN ({values_sql})"
    else:
        owner_sql = "placement.entity_stable_id"
        joins = ""
        match_sql = f"placement.entity_stable_id IN ({values_sql})"
    with get_db_session() as db:
        facts = db.execute(text(f"""
            SELECT {owner_sql} AS owner_id,
                   COUNT(DISTINCT placement.stable_id) AS placement_count,
                   COUNT(DISTINCT CASE WHEN placement.placement_kind='enemy'
                         THEN placement.stable_id END) AS enemy_count,
                   COUNT(DISTINCT CASE WHEN placement.placement_kind='npc'
                         AND placement.entity_stable_id<>:unresolved_npc
                         THEN placement.stable_id END) AS npc_count,
                   COUNT(DISTINCT CASE WHEN placement.has_loot=1
                         THEN placement.stable_id END) AS loot_count,
                   MIN(location.canonical_label) AS first_location
            FROM sl_wiki_map_placements placement
            {joins}
            LEFT JOIN sl_wiki_map_placement_refs listed_location_ref
              ON listed_location_ref.release_row_id=placement.release_row_id
             AND listed_location_ref.placement_stable_id=placement.stable_id
             AND listed_location_ref.ref_type='location'
            LEFT JOIN sl_wiki_entities location
              ON location.release_row_id=placement.release_row_id
             AND location.stable_id=listed_location_ref.ref_stable_id
             AND location.entity_type='location'
             AND location.is_public=1
            WHERE {visibility_sql} AND {match_sql}
            GROUP BY {owner_sql}
        """), params).mappings().all()
    combined = {}
    for fact in facts:
        for owner in aliases.get(str(fact["owner_id"]), ()):
            current = combined.setdefault(owner, {
                "placement_count": 0, "enemy_count": 0,
                "npc_count": 0, "loot_count": 0,
                "first_location": "",
            })
            for key in ("placement_count", "enemy_count", "npc_count", "loot_count"):
                current[key] += int(fact.get(key) or 0)
            location = _public_text(fact.get("first_location"))
            if location and (
                not current["first_location"]
                or location.casefold() < current["first_location"].casefold()
            ):
                current["first_location"] = location
    for owner, fact in combined.items():
        row = owner_rows[owner]
        row["map_listing"] = fact
        if entity_type == "location":
            parts = []
            if fact["enemy_count"]:
                parts.append(
                    f"{fact['enemy_count']:,} enem"
                    f"{'y' if fact['enemy_count'] == 1 else 'ies'}"
                )
            if fact["npc_count"]:
                parts.append(
                    f"{fact['npc_count']:,} NPC"
                    f"{'' if fact['npc_count'] == 1 else 's'}"
                )
            if fact["loot_count"]:
                parts.append(
                    f"{fact['loot_count']:,} treasure location"
                    f"{'' if fact['loot_count'] == 1 else 's'}"
                )
            if parts:
                row["description"] = " · ".join(parts) + "."
        elif entity_type in {"enemy", "boss"}:
            if fact["first_location"]:
                enemy_page = dict(row.get("enemy_page") or {})
                locations = list(enemy_page.get("locations") or [])
                locations = [
                    fact["first_location"],
                    *(value for value in locations
                      if str(value).casefold() != fact["first_location"].casefold()),
                ]
                enemy_page["locations"] = locations
                row["enemy_page"] = enemy_page
        elif fact["first_location"]:
            existing = str(row.get("description") or "").strip()
            row["description"] = (
                f"Found at {fact['first_location']}."
                + (f" {existing}" if existing else "")
            )
    return rows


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
        method = "World pickup"
        detail = "World pickup recorded in this area."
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


@lru_cache(maxsize=4)
def _dd2_location_authority_rows(release_row_id):
    """Cache immutable extracted location-source rows for one active release."""
    release, rows = _active_entity_rows((
        "map_marker", "enemy", "boss", "acquisition_source", "location",
    ))
    if not release or int(release.get("id") or 0) != int(release_row_id or 0):
        return release, ()
    return release, tuple(rows)


def _dd2_legacy_location_page(entity, *, reveal_spoilers=False):
    """Build a player-facing location guide from existing DD2 relationships."""
    if entity.get("entity_type") not in {"location", "area"}:
        return None

    payload = entity.get("payload") or {}
    location_name = str(entity.get("label") or "").strip()
    location_key = location_name.casefold()
    stable_id = entity.get("stable_id")
    display_local_area_id = (payload.get("game_ids") or {}).get(
        "display_local_area_id"
    )
    active = active_release(GAME_ID)
    release, rows = _dd2_location_authority_rows(
        (active or {}).get("id"),
    )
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
            if not (
                is_direct or is_same_local_area or is_named_marker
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
        if in_location:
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

    for entry in _dd2_location_acquisition_loot(
        release, acquisition_rows, location_key,
    ):
        loot_by_name.setdefault(entry["name"].casefold(), entry)

    loot = sorted(loot_by_name.values(), key=lambda row: row["name"].casefold())
    description = entity.get("description") or ""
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
        "travel_notes": [],
        "markers": markers,
        "nearby": nearby[:8],
        "nearby_help": (
            "Relative map distance is calculated between X/Z world-map "
            "coordinates. It is useful for comparing nearby markers, but "
            "it is not meters or walking distance."
        ),
        "discoveries": [],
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
        "encounters_protected": False,
    }


_DD2_DEFAULT_MAP_KINDS = ("enemy", "npc", "loot", "poi")


def _dd2_map_url(
    *, layer_scope="base", anchor=None, zoom=4, region_ids=(),
    location_id="", entity_id="", marker_id="",
    kinds=_DD2_DEFAULT_MAP_KINDS,
):
    """Build one canonical, safely encoded DD2 map deep link."""
    if layer_scope not in {"base", "dlc_2593290"}:
        layer_scope = "base"
    params = {"layer": layer_scope}
    if anchor:
        try:
            pixel_x = float(anchor.get("pixel_x"))
            pixel_y = float(anchor.get("pixel_y"))
            zoom_value = float(zoom)
        except (AttributeError, TypeError, ValueError):
            pixel_x = pixel_y = zoom_value = math.nan
        if (
            math.isfinite(pixel_x) and 0 <= pixel_x <= 8192
            and math.isfinite(pixel_y) and 0 <= pixel_y <= 8192
        ):
            if not math.isfinite(zoom_value):
                zoom_value = 4
            params.update({
                "x": f"{pixel_x:.3f}",
                "y": f"{pixel_y:.3f}",
                "zoom": f"{min(18, max(.5, zoom_value)):g}",
            })
    clean_ids = [
        str(value)[:191] for value in region_ids
        if re.fullmatch(r"[A-Za-z0-9:_-]{1,191}", str(value))
    ][:20]
    if clean_ids:
        params["region"] = ",".join(clean_ids)
    for key, value in (("location", location_id), ("entity_id", entity_id)):
        if clean_ids or any(name in params for name in ("location", "entity_id")):
            break
        value = str(value or "")[:191]
        if re.fullmatch(r"[A-Za-z0-9:_-]{1,191}", value):
            params[key] = value
    clean_marker_id = str(marker_id or "")[:191]
    if re.fullmatch(r"[A-Za-z0-9:_-]{1,191}", clean_marker_id):
        params["marker_id"] = clean_marker_id
    clean_kinds = [
        str(value) for value in kinds
        if str(value) in {*_DD2_DEFAULT_MAP_KINDS, "__none__"}
    ][:20]
    params["kinds"] = ",".join(clean_kinds) if clean_kinds else "__none__"
    map_path = reverse(
        "questlog_web_wiki_map", kwargs={"game_slug": DD2_ADAPTER.route_slug},
    )
    return f"{map_path}?{urlencode(params)}"


def _dd2_location_page(entity, *, reveal_spoilers=False):
    """Build a location page only from the active R7 location/map authority."""
    if entity.get("entity_type") not in {"location", "area"}:
        return None
    release = active_release(GAME_ID)
    if not release or release.get("schema_version") != "7r7":
        return None
    catalog_facts = _dd2_legacy_location_page(
        entity, reveal_spoilers=reveal_spoilers,
    ) or {}

    location_label = str(entity.get("label") or "").strip().casefold()
    canonical_anchors = []
    for marker in catalog_facts.get("markers") or []:
        marker_payload = marker.get("payload") or {}
        marker_pixel = marker_payload.get("full_map_pixel") or {}
        if marker_payload.get("full_map_projection_status") != "inside":
            continue
        try:
            pixel_x = float(marker_pixel["x"])
            pixel_y = float(marker_pixel["y"])
        except (KeyError, TypeError, ValueError):
            continue
        canonical_anchors.append((
            str(marker.get("label") or "").strip().casefold()
            != location_label,
            str(marker.get("stable_id") or ""),
            {"pixel_x": pixel_x, "pixel_y": pixel_y},
        ))
    canonical_anchors.sort(key=lambda row: (row[0], row[1]))
    canonical_anchor = canonical_anchors[0][2] if canonical_anchors else None
    canonical_marker_id = canonical_anchors[0][1] if canonical_anchors else ""

    stable_id = str(entity.get("stable_id") or "")
    payload = entity.get("payload") or {}
    map_payload = payload.get("map") or {}
    content_scope = str(entity.get("content_scope") or "base")
    layer_scope = "dlc_2593290" if "dlc_2593290" in content_scope else "base"
    params = {
        "release_id": release["id"],
        "location_id": stable_id,
        "location_name": str(entity.get("label") or "")[:255],
        "layer_scope": layer_scope,
        "unresolved_npc": _DD2_UNRESOLVED_MAP_NPC_ID,
        "reveal": 1 if reveal_spoilers else 0,
    }
    with get_db_session() as db:
        local_layer_rows = db.execute(text("""
            SELECT stable_id, floor_number, content_scope, payload_json
            FROM sl_wiki_map_local_layers
            WHERE release_row_id=:release_id
              AND location_stable_id=:location_id
            ORDER BY floor_number, stable_id
        """), params).mappings().all()
        placement_rows = db.execute(text("""
            SELECT placement.stable_id, placement.entity_stable_id,
                   placement.placement_kind, placement.content_scope,
                   placement.pixel_x, placement.pixel_y,
                   placement.world_x, placement.world_y, placement.world_z,
                   placement.primary_region_id, placement.has_loot,
                   placement.payload_json, entity.canonical_label,
                   entity.safe_label, entity.route_key, entity.entity_type,
                   entity.is_public AS entity_is_public,
                   entity.spoiler_hidden AS entity_spoiler_hidden
            FROM sl_wiki_map_placement_refs map_ref
            JOIN sl_wiki_map_placements placement
              ON placement.release_row_id=map_ref.release_row_id
             AND placement.stable_id=map_ref.placement_stable_id
            LEFT JOIN sl_wiki_entities entity
              ON entity.release_row_id=placement.release_row_id
             AND entity.stable_id=placement.entity_stable_id
            WHERE map_ref.release_row_id=:release_id
              AND map_ref.ref_type IN ('location', 'region')
              AND map_ref.ref_stable_id=:location_id
              AND placement.is_public=1
              AND (:reveal=1 OR placement.spoiler_hidden=0)
              AND NOT (
                  placement.placement_kind='npc'
                  AND placement.entity_stable_id=:unresolved_npc
                  AND placement.has_loot=0
              )
            ORDER BY placement.stable_id
            LIMIT 2000
        """), params).mappings().all()
        location_filter_exists = bool(db.execute(text("""
            SELECT 1
            FROM sl_wiki_map_placement_refs map_ref
            JOIN sl_wiki_map_placements placement
              ON placement.release_row_id=map_ref.release_row_id
             AND placement.stable_id=map_ref.placement_stable_id
            WHERE map_ref.release_row_id=:release_id
              AND map_ref.ref_type='location'
              AND map_ref.ref_stable_id=:location_id
              AND placement.is_public=1
            LIMIT 1
        """), params).first())
        named_region_rows = db.execute(text("""
            SELECT stable_id
            FROM sl_wiki_map_regions
            WHERE release_row_id=:release_id
              AND is_public=1
              AND content_scope IN (
                  :layer_scope, 'shared_base_and_dlc_2593290'
              )
              AND (
                  stable_id=:location_id
                  OR LOWER(canonical_label)=LOWER(:location_name)
              )
            ORDER BY stable_id
            LIMIT 20
        """), params).mappings().all()
        map_region_ids = [str(row["stable_id"]) for row in named_region_rows]
        region_anchor = None
        if map_region_ids:
            region_params = {"release_id": release["id"]}
            region_placeholders = []
            for index, region_id in enumerate(map_region_ids):
                key = f"map_region_{index}"
                region_params[key] = region_id
                region_placeholders.append(f":{key}")
            region_placement_rows = db.execute(text(f"""
                SELECT placement.stable_id, placement.entity_stable_id,
                       placement.placement_kind, placement.content_scope,
                       placement.pixel_x, placement.pixel_y,
                       placement.world_x, placement.world_y, placement.world_z,
                       placement.primary_region_id, placement.has_loot,
                       placement.payload_json, entity.canonical_label,
                       entity.safe_label, entity.route_key, entity.entity_type,
                       entity.is_public AS entity_is_public,
                       entity.spoiler_hidden AS entity_spoiler_hidden
                FROM sl_wiki_map_placement_refs map_ref
                JOIN sl_wiki_map_placements placement
                  ON placement.release_row_id=map_ref.release_row_id
                 AND placement.stable_id=map_ref.placement_stable_id
                LEFT JOIN sl_wiki_entities entity
                  ON entity.release_row_id=placement.release_row_id
                 AND entity.stable_id=placement.entity_stable_id
                WHERE map_ref.release_row_id=:release_id
                  AND map_ref.ref_type='region'
                  AND map_ref.ref_stable_id IN ({','.join(region_placeholders)})
                  AND placement.is_public=1
                  AND (:reveal=1 OR placement.spoiler_hidden=0)
                  AND NOT (
                      placement.placement_kind='npc'
                      AND placement.entity_stable_id=:unresolved_npc
                      AND placement.has_loot=0
                  )
                ORDER BY placement.stable_id
                LIMIT 2000
            """), {
                **region_params,
                "reveal": params["reveal"],
                "unresolved_npc": params["unresolved_npc"],
            }).mappings().all()
            seen_placements = {str(row["stable_id"]) for row in placement_rows}
            placement_rows = [
                *placement_rows,
                *(
                    row for row in region_placement_rows
                    if str(row["stable_id"]) not in seen_placements
                ),
            ]
            region_anchor = db.execute(text(f"""
                SELECT AVG(placement.pixel_x) AS pixel_x,
                       AVG(placement.pixel_y) AS pixel_y
                FROM sl_wiki_map_placement_refs map_ref
                JOIN sl_wiki_map_placements placement
                  ON placement.release_row_id=map_ref.release_row_id
                 AND placement.stable_id=map_ref.placement_stable_id
                WHERE map_ref.release_row_id=:release_id
                  AND map_ref.ref_type='region'
                  AND map_ref.ref_stable_id IN (
                      {','.join(region_placeholders)}
                  )
                  AND placement.is_public=1
            """), region_params).mappings().first()

        region_ids = sorted({
            str(row["primary_region_id"])
            for row in placement_rows if row["primary_region_id"]
        })
        regions = []
        if region_ids:
            region_params = {"release_id": release["id"]}
            region_keys = []
            for index, region_id in enumerate(region_ids):
                key = f"region_{index}"
                region_params[key] = region_id
                region_keys.append(f":{key}")
            regions = [dict(row) for row in db.execute(text(f"""
                SELECT region.stable_id, region.canonical_label,
                       region.content_scope,
                       (
                           SELECT target.route_key
                           FROM sl_wiki_entities target
                           WHERE target.release_row_id=region.release_row_id
                             AND target.entity_type IN ('location', 'area')
                             AND target.is_public=1
                             AND LOWER(target.canonical_label)=LOWER(region.canonical_label)
                           ORDER BY CASE WHEN target.entity_type='location' THEN 0 ELSE 1 END,
                                    target.stable_id
                           LIMIT 1
                       ) AS route_key,
                       (
                           SELECT target.entity_type
                           FROM sl_wiki_entities target
                           WHERE target.release_row_id=region.release_row_id
                             AND target.entity_type IN ('location', 'area')
                             AND target.is_public=1
                             AND LOWER(target.canonical_label)=LOWER(region.canonical_label)
                           ORDER BY CASE WHEN target.entity_type='location' THEN 0 ELSE 1 END,
                                    target.stable_id
                           LIMIT 1
                       ) AS route_entity_type
                FROM sl_wiki_map_regions region
                WHERE region.release_row_id=:release_id
                  AND region.is_public=1
                  AND region.stable_id IN ({','.join(region_keys)})
                ORDER BY region.canonical_label
            """), region_params).mappings().all()]
            for region in regions:
                region["url"] = _entity_url({
                    "entity_type": region["route_entity_type"],
                    "route_key": region["route_key"],
                }, DD2_ADAPTER) if region.get("route_key") else ""

    local_layers = []
    for source in local_layer_rows:
        row = dict(source)
        try:
            layer_payload = json.loads(row.pop("payload_json") or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            layer_payload = {}
        raster = layer_payload.get("raster") or {}
        local_layers.append({
            **row,
            "label": f"Floor {row['floor_number']}",
            "width": raster.get("width"),
            "height": raster.get("height"),
        })

    markers = []
    for index, point in enumerate(map_payload.get("world_points") or [], 1):
        world = point.get("world") or {}
        pixel = point.get("full_map_pixel") or {}
        coordinates = [
            f"{axis.upper()} {world[axis]:,.1f}"
            for axis in ("x", "y", "z")
            if isinstance(world.get(axis), (int, float))
        ]
        markers.append({
            "label": "Main entrance" if point.get("main_entrance") else f"Map point {index}",
            "coordinates": ", ".join(coordinates),
            "pixel_x": pixel.get("x"),
            "pixel_y": pixel.get("y"),
        })

    entity_rows = {}
    placement_records = []
    treasure_rows = []
    encounter_index = _dd2_map_encounter_index(
        reveal_spoilers=reveal_spoilers,
    )
    for source in placement_rows:
        row = dict(source)
        try:
            placement_payload = json.loads(row.pop("payload_json") or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            placement_payload = {}
        identity = placement_payload.get("identity") or {}
        identity_name = _public_text((identity.get("name") or {}).get("en"))
        mapped_encounter = encounter_index.get(
            str(row.get("entity_stable_id") or ""),
        )
        entity_label = (
            mapped_encounter.get("label") if mapped_encounter else
            row.get("safe_label")
            if row.get("entity_spoiler_hidden") and not reveal_spoilers
            else row.get("canonical_label")
        )
        label = _public_text(entity_label) or identity_name
        record = {**row, "label": label, "payload": placement_payload}
        placement_records.append(record)
        if (
            label and row.get("placement_kind") in {"enemy", "npc"}
            and row.get("entity_stable_id") != _DD2_UNRESOLVED_MAP_NPC_ID
        ):
            display_kind = (
                mapped_encounter.get("entity_type")
                if mapped_encounter else row["placement_kind"]
            )
            key = (display_kind, label.casefold())
            entry = entity_rows.setdefault(key, {
                "label": label,
                "placement_count": 0,
                "url": mapped_encounter.get("url") if mapped_encounter else _entity_url({
                    "route_key": row.get("route_key"),
                    "entity_type": row.get("entity_type"),
                }, DD2_ADAPTER) if row.get("entity_is_public") else "",
            })
            entry["placement_count"] += 1
        treasure = placement_payload.get("treasure") or {}
        for reward in treasure.get("rewards") or []:
            if reward.get("publication_status") != "published":
                continue
            name = _public_text(
                reward.get("name") or (reward.get("display") or {}).get("label")
            )
            if name:
                treasure_rows.append({
                    "item_ref": str(reward.get("item_ref") or ""),
                    "name": name,
                    "quantity": _safe_int(reward.get("quantity"), 1, 1, 999999),
                    "method": "Treasure",
                    "detail": "Found at this location.",
                    "rate": None,
                    "url": "",
                })

    treasure_refs = {
        row["item_ref"] for row in treasure_rows if row.get("item_ref")
    }
    if treasure_refs:
        _item_release, item_rows = _active_entity_rows((
            "item", "weapon", "armor", "ring",
        ))
        item_urls = {
            row["stable_id"]: _entity_url(row, DD2_ADAPTER)
            for row in item_rows
            if row.get("stable_id") in treasure_refs and row.get("is_public")
        }
        for row in treasure_rows:
            row["url"] = item_urls.get(row.get("item_ref"), "")

    monsters = sorted(
        (row for (kind, _name), row in entity_rows.items() if kind == "enemy"),
        key=lambda row: row["label"].casefold(),
    )
    bosses = sorted(
        (row for (kind, _name), row in entity_rows.items() if kind == "boss"),
        key=lambda row: row["label"].casefold(),
    )
    npcs = sorted(
        (row for (kind, _name), row in entity_rows.items() if kind == "npc"),
        key=lambda row: row["label"].casefold(),
    )
    loot_by_name = {}
    for row in treasure_rows:
        existing = loot_by_name.setdefault(row["name"].casefold(), row)
        if existing is not row:
            existing["quantity"] += row["quantity"]
    loot = sorted(loot_by_name.values(), key=lambda row: row["name"].casefold())

    def merge_unique(primary, secondary, key):
        merged = []
        seen = set()
        for row in [*primary, *secondary]:
            identity = key(row)
            if not identity or identity in seen:
                continue
            seen.add(identity)
            merged.append(row)
        return merged

    monsters = merge_unique(
        monsters,
        [
            *(catalog_facts.get("monsters") or []),
            *(catalog_facts.get("more_monsters") or []),
        ],
        lambda row: str(row.get("label") or "").casefold(),
    )
    bosses = merge_unique(
        bosses,
        [
            *(catalog_facts.get("bosses") or []),
            *(catalog_facts.get("more_bosses") or []),
        ],
        lambda row: str(row.get("label") or "").casefold(),
    )
    loot = merge_unique(
        loot,
        [
            *(catalog_facts.get("loot") or []),
            *(catalog_facts.get("more_loot") or []),
        ],
        lambda row: (
            str(row.get("name") or "").casefold(),
            str(row.get("method") or "").casefold(),
            str(row.get("detail") or "").casefold(),
        ),
    )

    anchor = canonical_anchor or next((
        marker for marker in markers
        if isinstance(marker.get("pixel_x"), (int, float))
        and isinstance(marker.get("pixel_y"), (int, float))
    ), None)
    if anchor is None and placement_records:
        anchor = {
            "pixel_x": placement_records[0].get("pixel_x"),
            "pixel_y": placement_records[0].get("pixel_y"),
        }
    if not anchor and region_anchor:
        anchor = dict(region_anchor)
    map_url = ""
    if anchor or location_filter_exists or map_region_ids:
        map_url = _dd2_map_url(
            layer_scope=layer_scope,
            anchor=anchor,
            location_id=(
                stable_id if location_filter_exists and not map_region_ids else ""
            ),
            region_ids=map_region_ids,
            marker_id=canonical_marker_id,
        )

    location_name = str(entity.get("label") or "This location")
    description = ""
    if markers or placement_records or local_layers:
        description = f"{location_name} is marked on the world map."
    elif catalog_facts.get("description"):
        description = catalog_facts["description"]
    return {
        "location_type": (
            "Dungeon" if payload.get("is_dungeon")
            else "Region" if payload.get("entity_type") == "region"
            else "Location"
        ),
        "description": description,
        "authority_label": "Location",
        "map_url": map_url,
        "map_scope_label": _DD2_MAP_LAYER_LABELS[layer_scope],
        "markers": markers,
        "local_layers": local_layers,
        "regions": regions,
        "placement_total": len(placement_records),
        "shops": [],
        "nearby": [],
        "discoveries": [],
        "travel_notes": [],
        "monsters": monsters[:12],
        "more_monsters": monsters[12:],
        "monster_total": len(monsters),
        "npcs": npcs[:12],
        "more_npcs": npcs[12:],
        "npc_total": len(npcs),
        "bosses": bosses[:12],
        "more_bosses": bosses[12:],
        "boss_total": len(bosses),
        "loot": loot[:12],
        "more_loot": loot[12:],
        "loot_total": len(loot),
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
    if (
        adapter.game_id == GAME_ID
        and str(request.GET.get("category") or "").casefold() == "weapons"
    ):
        from app.questlog_web.soulslike_database_release import soulslike_database
        return soulslike_database(request, game_slug="dragons-dogma-2")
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
        section_url = reverse("questlog_web_wiki_entity_index", kwargs={
            "game_slug": game_slug, "entity_type": entity_type,
        })
        if adapter.game_id == GAME_ID and entity_type == "weapon":
            section_url = (
                f"{reverse('questlog_web_database_dragons_dogma_2')}"
                "?category=weapons&view=detailed"
            )
        sections.append({
            "key": entity_type,
            "label": label,
            "description": description,
            "icon": icon,
            "count": section_counts.get(entity_type, 0),
            "available": section_counts.get(entity_type, 0) > 0,
            "url": section_url,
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
        "compare_url": (
            (
                f"{reverse('questlog_web_database_dragons_dogma_2')}"
                "?category=weapons&view=detailed"
            )
            if adapter.game_id == GAME_ID
            else (
                f"{reverse('questlog_web_soulslike_builder')}"
                f"?game={adapter.game_id}&tool=compare_weapons"
            )
        ),
        "acquisition_url": reverse(
            "questlog_web_wiki_entity_index", kwargs={
                "game_slug": game_slug, "entity_type": "acquisition_source",
            },
        ),
        "map_url": (
            reverse("questlog_web_wiki_map", kwargs={"game_slug": game_slug})
            if adapter.game_id == GAME_ID else reverse(
                "questlog_web_wiki_entity_index", kwargs={
                    "game_slug": game_slug, "entity_type": "location",
                },
            )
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
@require_GET
def game_wiki_map(request, game_slug):
    adapter = wiki_adapter_for_slug(game_slug)
    if not adapter or adapter.game_id != GAME_ID:
        raise Http404("Interactive map not found")
    release = active_release(GAME_ID)
    map_release = release if release and release.get("schema_version") == "7r7" else None
    context = {
        "web_user": request.web_user,
        "active_page": "soulslike_database",
        "wiki_adapter": adapter,
        "wiki_theme": THEME_TOKENS,
        "wiki_release": map_release,
        "map_metadata_url": reverse("api_dd2_map_metadata"),
        "map_placements_url": reverse("api_dd2_map_placements"),
        "map_focus_url": reverse("api_dd2_map_focus"),
        "database_home_url": reverse("questlog_web_database_dragons_dogma_2"),
        **_dd2_database_shell_context(active="map"),
    }
    return render(request, "questlog_web/game_wiki_map.html", context)


def _map_float(request, key):
    try:
        value = float(request.GET.get(key, ""))
    except (TypeError, ValueError):
        raise PublicInputError(f"{key} must be a number")
    if not math.isfinite(value) or not 0 <= value <= 8192:
        raise PublicInputError(f"{key} must be between 0 and 8192")
    return value


def _dd2_public_map_kind(row):
    """Translate authority container records into player-facing map types."""
    if (
        row.get("placement_kind") == "npc"
        and row.get("entity_stable_id") == _DD2_UNRESOLVED_MAP_NPC_ID
        and bool(row.get("has_loot"))
    ):
        return "loot"
    return row.get("placement_kind") or "other"


def _dd2_spatial_entity_map_url(entity, game_slug):
    """Link exact map-object and region records back to their map position."""
    if entity.get("entity_type") not in {"map_marker", "area"}:
        return ""
    payload = entity.get("payload") or {}
    pixel = payload.get("full_map_pixel") or {}
    try:
        pixel_x, pixel_y = float(pixel["x"]), float(pixel["y"])
    except (KeyError, TypeError, ValueError):
        pixel_x = pixel_y = None
    layer = (
        "dlc_2593290"
        if "dlc_2593290" in str(entity.get("content_scope") or "")
        else "base"
    )
    return _dd2_map_url(
        layer_scope=layer,
        anchor=(
            {"pixel_x": pixel_x, "pixel_y": pixel_y}
            if pixel_x is not None and pixel_y is not None else None
        ),
        region_ids=(
            (entity.get("stable_id"),)
            if entity.get("entity_type") == "area" else ()
        ),
    )


@ratelimit(key="ip", rate="180/m", block=True)
@require_GET
def api_dd2_map_metadata(request):
    release = active_release(GAME_ID)
    if not release or release.get("schema_version") != "7r7":
        return JsonResponse({"error": "Dragon's Dogma 2 map unavailable."}, status=503)
    try:
        with get_db_session() as db:
            layers = db.execute(text("""
            SELECT layer.layer_id, layer.content_scope, layer.asset_stable_id,
                   layer.width, layer.height,
                   optimized.stable_id AS optimized_asset_stable_id,
                   preview.stable_id AS preview_asset_stable_id
            FROM sl_wiki_map_layers layer
            LEFT JOIN sl_wiki_assets optimized
              ON optimized.release_row_id=layer.release_row_id
             AND optimized.stable_id=CONCAT(
                 'dd2:map_asset:', layer.content_scope, :optimized_suffix
             ) AND optimized.is_usable=1
            LEFT JOIN sl_wiki_assets preview
              ON preview.release_row_id=layer.release_row_id
             AND preview.stable_id=CONCAT(
                 'dd2:map_asset:', layer.content_scope, :preview_suffix
             ) AND preview.is_usable=1
            WHERE layer.release_row_id=:release_id
            ORDER BY layer.content_scope
        """), {
            "release_id": release["id"], "optimized_suffix": ":webp",
            "preview_suffix": ":thumbnail",
        }).mappings().all()
            regions = db.execute(text("""
            SELECT stable_id, canonical_label, content_scope
            FROM sl_wiki_map_regions
            WHERE release_row_id=:release_id AND is_public=1
            ORDER BY canonical_label
        """), {"release_id": release["id"]}).mappings().all()
            point_rows = db.execute(text("""
            SELECT stable_id, canonical_label, entity_type, route_key,
                   payload_json
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND entity_type='map_marker'
              AND is_public=1
            ORDER BY canonical_label, stable_id
        """), {"release_id": release["id"]}).mappings().all()
            region_centers = db.execute(text(f"""
            SELECT region.stable_id, region.canonical_label,
                   region.content_scope,
                   COUNT(DISTINCT placement.stable_id) AS placement_count,
                   AVG(placement.pixel_x) AS pixel_x,
                   AVG(placement.pixel_y) AS pixel_y
            FROM sl_wiki_map_regions region
            JOIN sl_wiki_map_placement_refs map_ref
              ON map_ref.release_row_id=region.release_row_id
             AND map_ref.ref_type='region'
             AND map_ref.ref_stable_id=region.stable_id
            JOIN sl_wiki_map_placements placement
              ON placement.release_row_id=map_ref.release_row_id
             AND placement.stable_id=map_ref.placement_stable_id
             AND placement.is_public=1
            WHERE region.release_row_id=:release_id
              AND region.is_public=1
              AND region.content_scope='dlc_2593290'
              AND {_dd2_world_map_placement_clause("placement")}
            GROUP BY region.stable_id, region.canonical_label,
                     region.content_scope
            ORDER BY region.canonical_label
        """), {"release_id": release["id"]}).mappings().all()
            kinds = db.execute(text(f"""
            SELECT placement_kind, COUNT(*) AS marker_count
            FROM sl_wiki_map_placements
            WHERE release_row_id=:release_id AND is_public=1
              AND (placement_kind<>'npc' OR has_loot=1 OR EXISTS (
                  SELECT 1 FROM sl_wiki_entities public_npc
                  WHERE public_npc.release_row_id=sl_wiki_map_placements.release_row_id
                    AND public_npc.stable_id=sl_wiki_map_placements.entity_stable_id
                    AND public_npc.entity_type='npc'
                    AND public_npc.is_public=1
              ))
              AND (placement_kind<>'enemy' OR EXISTS (
                  SELECT 1 FROM sl_wiki_relations enemy_relation
                  JOIN sl_wiki_entities public_enemy
                    ON public_enemy.release_row_id=enemy_relation.release_row_id
                   AND public_enemy.stable_id=enemy_relation.source_stable_id
                   AND public_enemy.entity_type IN ('enemy', 'boss')
                   AND public_enemy.is_public=1
                  WHERE enemy_relation.release_row_id=sl_wiki_map_placements.release_row_id
                    AND enemy_relation.target_stable_id=sl_wiki_map_placements.entity_stable_id
              ) OR EXISTS (
                  SELECT 1 FROM sl_wiki_entities direct_enemy
                  WHERE direct_enemy.release_row_id=sl_wiki_map_placements.release_row_id
                    AND direct_enemy.stable_id=sl_wiki_map_placements.entity_stable_id
                    AND direct_enemy.entity_type IN ('enemy', 'boss')
                  AND direct_enemy.is_public=1
              ))
              AND {_dd2_world_map_placement_clause("sl_wiki_map_placements")}
            GROUP BY placement_kind ORDER BY placement_kind
        """), {
            "release_id": release["id"],
            "unresolved_npc": _DD2_UNRESOLVED_MAP_NPC_ID,
        }).mappings().all()
            loot_count = db.execute(text(f"""
            SELECT COUNT(*) FROM sl_wiki_map_placements
            WHERE release_row_id=:release_id AND is_public=1 AND has_loot=1
              AND {_dd2_world_map_placement_clause("sl_wiki_map_placements")}
        """), {"release_id": release["id"]}).scalar() or 0
            locations = db.execute(text("""
            SELECT l.location_stable_id, e.canonical_label, l.content_scope,
                   COUNT(*) AS floor_count, MIN(l.floor_number) AS min_floor,
                   MAX(l.floor_number) AS max_floor
            FROM sl_wiki_map_local_layers l
            LEFT JOIN sl_wiki_entities e
              ON e.release_row_id=l.release_row_id
             AND e.stable_id=l.location_stable_id AND e.is_public=1
            WHERE l.release_row_id=:release_id AND l.is_dungeon=0
            GROUP BY l.location_stable_id, e.canonical_label, l.content_scope
            ORDER BY COALESCE(e.canonical_label, l.location_stable_id)
            """), {"release_id": release["id"]}).mappings().all()
            location_routes = db.execute(text("""
            SELECT stable_id, canonical_label, entity_type, route_key
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id
              AND entity_type IN ('location', 'area')
              AND is_public=1
            ORDER BY stable_id
            """), {"release_id": release["id"]}).mappings().all()
    except SQLAlchemyError:
        return JsonResponse({
            "error": "Dragon's Dogma 2 map data is not active yet."
        }, status=503)
    region_groups = {}
    for source in regions:
        row = dict(source)
        label = _public_text(row.get("canonical_label"))
        if not label or label == row.get("stable_id") or label.startswith("dd2:"):
            continue
        key = (row["content_scope"], label.casefold())
        group = region_groups.setdefault(key, {
            "canonical_label": label,
            "content_scope": row["content_scope"],
            "stable_ids": [],
        })
        group["stable_ids"].append(row["stable_id"])
    public_regions = sorted(
        region_groups.values(),
        key=lambda row: (row["content_scope"], row["canonical_label"].casefold()),
    )
    location_urls_by_id = {
        row["stable_id"]: _entity_url(row, DD2_ADAPTER)
        for row in location_routes
    }
    location_urls_by_label = {}
    for row in location_routes:
        label = _public_text(row["canonical_label"]).casefold()
        if label:
            location_urls_by_label.setdefault(
                label, _entity_url(row, DD2_ADAPTER),
            )
    points = []
    town_icon_types = {67, 68, 69}
    for source in point_rows:
        try:
            point_payload = json.loads(source["payload_json"])
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        pixel = point_payload.get("full_map_pixel") or {}
        if point_payload.get("full_map_projection_status") != "inside":
            continue
        label = re.sub(
            r"<[^>]+>\s*", "", _public_text(source["canonical_label"]),
        ).strip()
        if not label or label == "Map_Marker":
            continue
        try:
            pixel_x, pixel_y = float(pixel["x"]), float(pixel["y"])
        except (KeyError, TypeError, ValueError):
            continue
        icon_type = _safe_int(
            (point_payload.get("game_ids") or {}).get("icon_type"), 0, 0, 1000,
        )
        location_url = next((
            location_urls_by_id.get(stable_id, "")
            for stable_id in point_payload.get("location_refs") or []
            if location_urls_by_id.get(stable_id)
        ), "") or location_urls_by_label.get(label.casefold(), "")
        marker_url = _entity_url(source, DD2_ADAPTER)
        points.append({
            "stable_id": source["stable_id"],
            "label": label,
            "placement_kind": "town" if icon_type in town_icon_types else "poi",
            "content_scope": (
                "dlc_2593290"
                if point_payload.get("content_scope") == "contents0014"
                else "base"
            ),
            "pixel_x": pixel_x,
            "pixel_y": pixel_y,
            "has_loot": False,
            "icon_type": icon_type,
            "url": location_url or marker_url,
        })
    dlc_settlements = {"Lorade Castletown", "Norgandian Settlement"}
    exact_point_labels = {
        (row["content_scope"], row["label"].casefold()) for row in points
    }
    for source in region_centers:
        label = _public_text(source["canonical_label"]).strip()
        if (
            not label or label == source["stable_id"] or label.startswith("dd2:")
            or (source["content_scope"], label.casefold()) in exact_point_labels
        ):
            continue
        try:
            pixel_x, pixel_y = float(source["pixel_x"]), float(source["pixel_y"])
        except (TypeError, ValueError):
            continue
        points.append({
            "stable_id": f'{source["stable_id"]}:center',
            "label": label,
            "placement_kind": "town" if label in dlc_settlements else "area",
            "content_scope": source["content_scope"],
            "pixel_x": pixel_x,
            "pixel_y": pixel_y,
            "has_loot": False,
            "placement_count": int(source["placement_count"] or 0),
            "derived_from": "mapped_region_center",
            "url": (
                location_urls_by_id.get(source["stable_id"], "")
                or location_urls_by_label.get(label.casefold(), "")
            ),
        })
    point_counts = Counter(row["placement_kind"] for row in points)
    payload = {
        "coordinate_space": "field_1_complete_map_8192",
        "canvas": {"width": 8192, "height": 8192},
        "layers": [{
            **dict(row),
            "label": _DD2_MAP_LAYER_LABELS.get(
                row["content_scope"], row["content_scope"].replace("_", " ").title(),
            ),
            "image_url": reverse("api_game_wiki_asset", kwargs={
                "game_id": GAME_ID,
                "asset_key": (
                    row["optimized_asset_stable_id"] or row["asset_stable_id"]
                ),
            }),
            "preview_url": reverse("api_game_wiki_asset", kwargs={
                "game_id": GAME_ID,
                "asset_key": (
                    row["preview_asset_stable_id"]
                    or row["optimized_asset_stable_id"]
                    or row["asset_stable_id"]
                ),
            }),
        } for row in layers],
        "regions": public_regions,
        "kinds": [dict(row) for row in kinds] + [{
            "placement_kind": "loot", "marker_count": int(loot_count),
        }, {
            "placement_kind": "town", "marker_count": point_counts["town"],
        }, {
            "placement_kind": "poi", "marker_count": point_counts["poi"],
        }, {
            "placement_kind": "area", "marker_count": point_counts["area"],
        }],
        "points": points,
        "locations": [{
            **dict(row),
        } for row in locations if _public_text(row["canonical_label"])],
        "spoilers_revealed": True,
    }
    response = JsonResponse(payload)
    response["Cache-Control"] = "public, max-age=30"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@ratelimit(key="ip", rate="300/m", block=True)
@require_GET
def api_dd2_map_placements(request):
    release = active_release(GAME_ID)
    if not release or release.get("schema_version") != "7r7":
        return JsonResponse({"error": "Dragon's Dogma 2 map unavailable."}, status=503)
    try:
        x_min, y_min = _map_float(request, "x_min"), _map_float(request, "y_min")
        x_max, y_max = _map_float(request, "x_max"), _map_float(request, "y_max")
        zoom = float(request.GET.get("zoom", ""))
        if not math.isfinite(zoom) or not .25 <= zoom <= 18:
            raise PublicInputError("zoom must be between 0.25 and 18")
        if x_min >= x_max or y_min >= y_max:
            raise PublicInputError("viewport bounds must increase")
        if x_max - x_min > 4096 or y_max - y_min > 4096:
            raise PublicInputError("viewport is too large; request bounded map areas")
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid map coordinates."}, status=400)
    scope = str(request.GET.get("content_scope") or "base")[:64]
    if scope not in {"base", "dlc_2593290", "all"}:
        return JsonResponse({"error": "Unknown map layer."}, status=400)
    kinds = [
        value for value in str(request.GET.get("kinds") or "").split(",")
        if value in {*_DD2_DEFAULT_MAP_KINDS, "__none__"}
    ][:20]
    entity_id = str(request.GET.get("entity_id") or "")[:191]
    region_ids = [
        value for value in str(request.GET.get("region_id") or "").split(",")
        if re.fullmatch(r"[A-Za-z0-9:_-]{1,191}", value)
    ][:20]
    location_id = str(request.GET.get("location_id") or "")[:191]
    cursor = str(request.GET.get("cursor") or "")[:191]
    clustered = request.GET.get("cluster") == "1"
    limit = _safe_int(request.GET.get("limit"), 250, 1, 500)
    clauses = [
        "release_row_id=:release_id", "is_public=1",
        "pixel_x BETWEEN :x_min AND :x_max",
        "pixel_y BETWEEN :y_min AND :y_max",
        _dd2_world_map_placement_clause("sl_wiki_map_placements"),
        "(placement_kind<>'npc' OR has_loot=1 OR EXISTS ("
        "SELECT 1 FROM sl_wiki_entities public_npc "
        "WHERE public_npc.release_row_id=sl_wiki_map_placements.release_row_id "
        "AND public_npc.stable_id=sl_wiki_map_placements.entity_stable_id "
        "AND public_npc.entity_type='npc' AND public_npc.is_public=1))",
        "(placement_kind<>'enemy' OR EXISTS ("
        "SELECT 1 FROM sl_wiki_relations enemy_relation "
        "JOIN sl_wiki_entities public_enemy "
        "ON public_enemy.release_row_id=enemy_relation.release_row_id "
        "AND public_enemy.stable_id=enemy_relation.source_stable_id "
        "AND public_enemy.entity_type IN ('enemy','boss') "
        "AND public_enemy.is_public=1 "
        "WHERE enemy_relation.release_row_id=sl_wiki_map_placements.release_row_id "
        "AND enemy_relation.target_stable_id=sl_wiki_map_placements.entity_stable_id) "
        "OR EXISTS (SELECT 1 FROM sl_wiki_entities direct_enemy "
        "WHERE direct_enemy.release_row_id=sl_wiki_map_placements.release_row_id "
        "AND direct_enemy.stable_id=sl_wiki_map_placements.entity_stable_id "
        "AND direct_enemy.entity_type IN ('enemy','boss') "
        "AND direct_enemy.is_public=1))",
    ]
    if not clustered:
        clauses.append("stable_id > :cursor")
    params = {
        "release_id": release["id"], "content_scope": scope,
        "x_min": x_min, "x_max": x_max, "y_min": y_min, "y_max": y_max,
        "cursor": cursor, "limit": limit + 1,
        "unresolved_npc": _DD2_UNRESOLVED_MAP_NPC_ID,
        "reveal_entity": 1,
    }
    if scope == "all":
        clauses.append("content_scope IN ("
                       "'base', 'dlc_2593290', "
                       "'shared_base_and_dlc_2593290')")
    else:
        clauses.append(
            "content_scope IN (:content_scope, 'shared_base_and_dlc_2593290')"
        )
    if kinds:
        include_loot = "loot" in kinds
        placement_kinds = [kind for kind in kinds if kind != "loot"]
        kind_clauses = []
        for index, kind in enumerate(placement_kinds):
            key = f"kind_{index}"
            params[key] = kind
            if kind == "npc":
                kind_clauses.append(
                    f"(placement_kind=:{key} AND NOT ("
                    "entity_stable_id=:unresolved_npc AND has_loot=1))"
                )
            else:
                kind_clauses.append(f"placement_kind=:{key}")
        if include_loot:
            kind_clauses.append("has_loot=1")
        if kind_clauses:
            clauses.append(f"({' OR '.join(kind_clauses)})")
    if entity_id:
        params["entity"] = entity_id
        clauses.append("""(
            entity_stable_id=:entity
            OR EXISTS (
                SELECT 1 FROM sl_wiki_map_placement_refs entity_ref
                WHERE entity_ref.release_row_id=
                      sl_wiki_map_placements.release_row_id
                  AND entity_ref.placement_stable_id=
                      sl_wiki_map_placements.stable_id
                  AND entity_ref.ref_type='item'
                  AND entity_ref.ref_stable_id=:entity
            )
        )""")
    for field, values in (("region", region_ids), ("location", [location_id] if location_id else [])):
        if values:
            ref_names = []
            for index, value in enumerate(values):
                key = f"{field}_{index}"
                params[key] = value
                ref_names.append(f":{key}")
            clauses.append(f"""EXISTS (
                SELECT 1 FROM sl_wiki_map_placement_refs map_ref
                WHERE map_ref.release_row_id=sl_wiki_map_placements.release_row_id
                  AND map_ref.placement_stable_id=sl_wiki_map_placements.stable_id
                  AND map_ref.ref_type='{field}'
                  AND map_ref.ref_stable_id IN ({','.join(ref_names)})
            )""")
    if clustered:
        cell_size = max(x_max - x_min, y_max - y_min) / 18
        params["cell_size"] = max(32, cell_size)
        with get_db_session() as db:
            cluster_rows = db.execute(text(f"""
                SELECT FLOOR(pixel_x/:cell_size) AS cell_x,
                       FLOOR(pixel_y/:cell_size) AS cell_y,
                       AVG(pixel_x) AS pixel_x, AVG(pixel_y) AS pixel_y,
                       COUNT(*) AS marker_count,
                       SUM(CASE WHEN placement_kind='enemy' THEN 1 ELSE 0 END)
                           AS enemy_count,
                       SUM(CASE WHEN placement_kind='npc'
                                 AND entity_stable_id<>:unresolved_npc
                                THEN 1 ELSE 0 END) AS npc_count,
                       SUM(CASE WHEN has_loot=1 THEN 1 ELSE 0 END)
                           AS loot_count
                FROM sl_wiki_map_placements
                WHERE {' AND '.join(clauses)}
                GROUP BY FLOOR(pixel_x/:cell_size),
                         FLOOR(pixel_y/:cell_size)
                ORDER BY cell_y, cell_x
                LIMIT 500
            """), params).mappings().all()
        markers = []
        for source in cluster_rows:
            row = dict(source)
            marker_types = [
                kind for kind, count in (
                    ("enemy", row["enemy_count"]),
                    ("npc", row["npc_count"]),
                    ("loot", row["loot_count"]),
                ) if count
            ]
            markers.append({
                "stable_id": (
                    f"dd2:map_cluster:{int(row['cell_x'])}:"
                    f"{int(row['cell_y'])}"
                ),
                "entity_stable_id": "",
                "placement_kind": (
                    marker_types[0] if len(marker_types) == 1 else "mixed"
                ),
                "content_scope": scope,
                "pixel_x": float(row["pixel_x"]),
                "pixel_y": float(row["pixel_y"]),
                "has_loot": bool(row["loot_count"]),
                "marker_count": int(row["marker_count"]),
                "type_counts": {
                    "enemy": int(row["enemy_count"]),
                    "npc": int(row["npc_count"]),
                    "loot": int(row["loot_count"]),
                },
                "marker_types": marker_types,
                "label": f"{int(row['marker_count'])} nearby markers",
                "links": [], "url": "",
            })
        response = JsonResponse({
            "markers": markers, "next_cursor": "", "has_more": False,
            "clustered": True,
            "viewport": {
                "x_min": x_min, "y_min": y_min,
                "x_max": x_max, "y_max": y_max,
            },
        })
        response["Cache-Control"] = "public, max-age=20"
        response["X-Content-Type-Options"] = "nosniff"
        return response
    order_sql = (
        "CASE WHEN content_scope=:content_scope THEN 0 ELSE 1 END, stable_id"
        if scope != "all" else "stable_id"
    )
    with get_db_session() as db:
        rows = db.execute(text(f"""
            SELECT stable_id, entity_stable_id, placement_kind, content_scope,
                   pixel_x, pixel_y, world_x, world_y, world_z,
                   primary_region_id, primary_location_id, has_loot,
                   has_quest_condition, payload_json,
                   (SELECT CASE
                       WHEN entity.spoiler_hidden=1 AND :reveal_entity=0
                       THEN entity.safe_label ELSE entity.canonical_label END
                    FROM sl_wiki_entities entity
                    WHERE entity.release_row_id=sl_wiki_map_placements.release_row_id
                      AND entity.stable_id=sl_wiki_map_placements.entity_stable_id
                      AND entity.is_public=1 LIMIT 1) AS entity_label
            FROM sl_wiki_map_placements
            WHERE {' AND '.join(clauses)}
            ORDER BY {order_sql} LIMIT :limit
        """), params).mappings().all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    markers = []
    route_ids = set()
    for source in rows:
        row = dict(source)
        entity_label = row.pop("entity_label", "")
        try:
            authority_payload = json.loads(row.pop("payload_json"))
        except (TypeError, ValueError, json.JSONDecodeError):
            authority_payload = {}
        identity = authority_payload.get("identity") or {}
        public_kind = _dd2_public_map_kind(row)
        treasure_names = [
            _public_text(reward.get("name"))
            or _public_text((reward.get("display") or {}).get("label"))
            for reward in (authority_payload.get("treasure") or {}).get("rewards") or []
            if reward.get("publication_status") == "published"
        ]
        treasure_names = [value for value in treasure_names if value]
        label = (
            ", ".join(treasure_names[:3])
            if public_kind == "loot" and treasure_names
            else _public_text(entity_label)
            or _public_text((identity.get("name") or {}).get("en"))
            or public_kind.replace("_", " ").title()
        )
        treasure_links = [{
            "stable_id": str(reward.get("item_ref") or ""),
            "label": (
                _public_text(reward.get("name"))
                or _public_text((reward.get("display") or {}).get("label"))
            ),
        } for reward in (authority_payload.get("treasure") or {}).get("rewards") or []
            if reward.get("publication_status") == "published"
            and reward.get("item_ref")]
        link_candidates = (
            treasure_links if public_kind == "loot"
            else [] if public_kind == "enemy"
            else [{
                "stable_id": str(row.get("entity_stable_id") or ""),
                "label": label,
            }]
        )
        if (
            row.get("primary_location_id")
            and public_kind not in {"enemy", "npc", "loot"}
        ):
            link_candidates.append({
                "stable_id": str(row["primary_location_id"]),
                "label": "Location",
            })
        route_ids.update(
            candidate["stable_id"] for candidate in link_candidates
            if candidate["stable_id"]
        )
        markers.append({
            **row,
            "placement_kind": public_kind,
            "label": label,
            "region_ids": authority_payload.get("region_refs") or [],
            "location_ids": authority_payload.get("location_refs") or [],
            "floor_markers": authority_payload.get("local_map_pixels") or [],
            "_link_candidates": link_candidates,
        })
    route_map = _dd2_public_entity_route_map(release["id"], route_ids)
    encounter_index = _dd2_map_encounter_index(reveal_spoilers=True)
    for marker in markers:
        links = []
        seen_urls = set()
        mapped_encounter = encounter_index.get(
            str(marker.get("entity_stable_id") or ""),
        )
        if mapped_encounter and marker["placement_kind"] == "enemy":
            links.append({
                "label": mapped_encounter["label"],
                "url": mapped_encounter["url"],
            })
            seen_urls.add(mapped_encounter["url"])
        for candidate in marker.pop("_link_candidates", []):
            url = route_map.get(candidate["stable_id"], "")
            if not url or url in seen_urls:
                continue
            links.append({"label": candidate["label"] or marker["label"], "url": url})
            seen_urls.add(url)
        marker["links"] = links
        marker["url"] = links[0]["url"] if links else ""
    markers = [marker for marker in markers if marker.get("url")]
    response = JsonResponse({
        "markers": markers,
        "next_cursor": rows[-1]["stable_id"] if has_more and rows else "",
        "has_more": has_more,
        "viewport": {"x_min": x_min, "y_min": y_min, "x_max": x_max, "y_max": y_max},
    })
    response["Cache-Control"] = "public, max-age=20"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@ratelimit(key="ip", rate="120/m", block=True)
@require_GET
def api_dd2_map_focus(request):
    """Resolve one exact wiki entity/location to a spoiler-safe map center."""
    release = active_release(GAME_ID)
    if not release or release.get("schema_version") != "7r7":
        return JsonResponse({"error": "Dragon's Dogma 2 map unavailable."}, status=503)
    entity_id = str(request.GET.get("entity_id") or "")[:191]
    location_id = str(request.GET.get("location_id") or "")[:191]
    scope = str(request.GET.get("content_scope") or "base")[:64]
    if scope not in {"base", "dlc_2593290"}:
        return JsonResponse({"error": "Unknown map layer."}, status=400)
    if not entity_id and not location_id:
        return JsonResponse({"error": "Choose an entity or location."}, status=400)
    clauses = [
        "placement.release_row_id=:release_id", "placement.is_public=1",
        _dd2_world_map_placement_clause("placement"),
        "placement.content_scope IN (:content_scope, "
        "'shared_base_and_dlc_2593290')",
    ]
    params = {
        "release_id": release["id"], "entity_id": entity_id,
        "location_id": location_id, "content_scope": scope,
    }
    if entity_id:
        clauses.append("""(
            placement.entity_stable_id=:entity_id
            OR EXISTS (
                SELECT 1 FROM sl_wiki_map_placement_refs entity_ref
                WHERE entity_ref.release_row_id=placement.release_row_id
                  AND entity_ref.placement_stable_id=placement.stable_id
                  AND entity_ref.ref_type='item'
                  AND entity_ref.ref_stable_id=:entity_id
            )
        )""")
    else:
        clauses.append("""EXISTS (
            SELECT 1 FROM sl_wiki_map_placement_refs map_ref
            WHERE map_ref.release_row_id=placement.release_row_id
              AND map_ref.placement_stable_id=placement.stable_id
              AND map_ref.ref_type='location'
              AND map_ref.ref_stable_id=:location_id
        )""")
    with get_db_session() as db:
        row = db.execute(text(f"""
            SELECT AVG(placement.pixel_x) AS pixel_x,
                   AVG(placement.pixel_y) AS pixel_y,
                   COUNT(*) AS placement_count
            FROM sl_wiki_map_placements placement
            WHERE {' AND '.join(clauses)}
        """), params).mappings().first()
    if not row or not row["placement_count"]:
        raise Http404("No publishable map placement found")
    response = JsonResponse({
        "pixel_x": float(row["pixel_x"]), "pixel_y": float(row["pixel_y"]),
        "placement_count": int(row["placement_count"]),
    })
    response["Cache-Control"] = "public, max-age=30"
    return response


def _dd2_enemy_embed_match(query):
    """Resolve a player-entered name to one public DD2 enemy or boss."""
    normalized = " ".join(str(query or "").split()).casefold()
    if not normalized:
        return None, []
    _release, rows = _active_entity_rows(("enemy", "boss"))
    rows = _dd2_monster_only_rows(rows)

    def rank(row):
        label = str(row.get("canonical_label") or row.get("label") or "").strip()
        folded = label.casefold()
        if folded == normalized:
            match_rank = 0
        elif folded.startswith(normalized):
            match_rank = 1
        elif normalized in folded:
            match_rank = 2
        else:
            return None
        return (match_rank, len(label), label, row.get("entity_type") != "boss")

    matches = [(rank(row), row) for row in rows]
    matches = sorted((value for value in matches if value[0] is not None), key=lambda value: value[0])
    suggestions = []
    seen = set()
    for _score, row in matches:
        label = _public_text(row.get("canonical_label") or row.get("label"))
        if not label or label.casefold() in seen:
            continue
        seen.add(label.casefold())
        suggestions.append(label)
        if len(suggestions) == 8:
            break
    return (dict(matches[0][1]) if matches else None), suggestions


_DD2_EMBED_TYPES = {
    "weapons": ("weapon",),
    "armor": ("armor",),
    "rings": ("ring",),
    "vocations": ("vocation",),
    "quests": ("quest",),
    "skills": ("skill", "augment"),
    "items": ("item",),
    "merchants": ("merchant",),
    "pawn": ("pawn_inclination", "pawn_specialization"),
    "locations": ("location", "area"),
}

_DD2_EMBED_CATEGORY_BY_TYPE = {
    "enemy": "enemy",
    "boss": "boss",
    "weapon": "weapons",
    "armor": "armor",
    "ring": "rings",
    "vocation": "vocations",
    "quest": "quests",
    "skill": "skills",
    "augment": "skills",
    "item": "items",
    "merchant": "merchants",
    "pawn_inclination": "pawn",
    "pawn_specialization": "pawn",
    "location": "locations",
    "area": "locations",
}


def _dd2_universal_embed_match(query):
    """Resolve an exact public DD2 name across every supported embed type."""
    normalized = " ".join(str(query or "").split()).casefold()
    if not normalized:
        return None, [], []
    _release, rows = search_entities(
        GAME_ID, normalized, limit=80, reveal=True,
    )
    candidates = []
    boss_index = _dd2_boss_identity_index()
    for row in rows:
        entity_type = str(row.get("entity_type") or "")
        category = _DD2_EMBED_CATEGORY_BY_TYPE.get(entity_type)
        if not category:
            continue
        if (
            entity_type in {"enemy", "boss"}
            and not _dd2_monster_only_rows([row], boss_index)
        ):
            continue
        payload = row.get("payload") or {}
        if (
            entity_type in {"weapon", "armor", "ring"}
            and payload.get("content_scope") == "preloaded_end_catalog_unconfirmed"
        ):
            continue
        if entity_type in {"skill", "augment"} and not dd2_skill_is_public(
            payload, row.get("label") or row.get("canonical_label"),
        ):
            continue
        label = _public_text(row.get("label") or row.get("canonical_label"))
        if not label:
            continue
        folded = label.casefold()
        if folded == normalized:
            match_rank = 0
        elif folded.startswith(normalized):
            match_rank = 1
        elif normalized in folded:
            match_rank = 2
        else:
            match_rank = 3
        candidates.append({
            "category": category,
            "name": label,
            "match_rank": match_rank,
            "similarity": SequenceMatcher(None, normalized, folded).ratio(),
        })
    candidates.sort(key=lambda row: (
        row["match_rank"], -row["similarity"], len(row["name"]),
        row["name"].casefold(),
        row["category"],
    ))
    unique = []
    seen = set()
    for row in candidates:
        key = (row["category"], row["name"].casefold())
        if key in seen:
            continue
        seen.add(key)
        unique.append({
            "category": row["category"],
            "name": row["name"],
            "match_rank": row["match_rank"],
        })
    exact = [row for row in unique if row["match_rank"] == 0]
    if exact and {row["category"] for row in exact} <= {"enemy", "boss"}:
        selected = next(
            (row for row in exact if row["category"] == "boss"), exact[0],
        )
        return selected, unique[:8], exact
    if len(exact) == 1:
        return exact[0], unique[:8], exact
    return None, unique[:8], exact


@ratelimit(key="ip", rate="60/m", block=True)
@require_GET
def api_dd2_universal_embed(request):
    """Resolve a category for the short !dd2 <name> command."""
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    if len(query) < 2:
        return JsonResponse({"error": "Enter at least two characters."}, status=400)
    selected, suggestions, exact = _dd2_universal_embed_match(query)
    if selected:
        return JsonResponse({
            "category": selected["category"],
            "name": selected["name"],
        })
    if len(exact) > 1:
        return JsonResponse({
            "error": "That name exists in more than one DD2 category.",
            "matches": [
                {"category": row["category"], "name": row["name"]}
                for row in exact[:8]
            ],
        }, status=409)
    return JsonResponse({
        "error": "No exact DD2 record was found. Try one of these matches.",
        "suggestions": [
            {"category": row["category"], "name": row["name"]}
            for row in suggestions
        ],
    }, status=404)


def _dd2_record_embed_match(category, query):
    """Resolve one public DD2 record for the Fluxer category commands."""
    normalized = " ".join(str(query or "").split()).casefold()
    entity_types = _DD2_EMBED_TYPES.get(category) or ()
    if not normalized or not entity_types:
        return None, [], []
    candidates = []
    for entity_type in entity_types:
        _release, rows = search_entities(
            GAME_ID, normalized, entity_type=entity_type,
            limit=20, reveal=True,
        )
        for row in rows:
            if (
                entity_type in {"weapon", "armor", "ring"}
                and (row.get("payload") or {}).get("content_scope")
                == "preloaded_end_catalog_unconfirmed"
            ):
                continue
            if entity_type == "skill" and not dd2_skill_is_public(
                row.get("payload") or {}, row.get("label"),
            ):
                continue
            label = _public_text(row.get("label") or row.get("canonical_label"))
            folded = label.casefold()
            if folded == normalized:
                match_rank = 0
            elif folded.startswith(normalized):
                match_rank = 1
            elif normalized in folded:
                match_rank = 2
            else:
                match_rank = 3
            candidates.append(((match_rank, len(label), label.casefold()), row))
    candidates.sort(key=lambda value: value[0])
    suggestions = []
    seen = set()
    for _score, row in candidates:
        label = _public_text(row.get("label") or row.get("canonical_label"))
        if label and label.casefold() not in seen:
            seen.add(label.casefold())
            suggestions.append(label)
        if len(suggestions) == 8:
            break
    if not candidates:
        return None, suggestions, []
    best_rank = candidates[0][0][0]
    best = [row for score, row in candidates if score[0] == best_rank]
    selected = best[0]
    location_page = []
    if category == "locations" and best_rank == 0:
        # Several runtime location authorities may share a display name. Use
        # the public record with the richest joined map facts.
        scored = []
        for row in best[:8]:
            _release, entity, relations = entity_detail(
                GAME_ID, row["entity_type"], row["route_key"], reveal=True,
            )
            if not entity:
                continue
            page = _dd2_location_page(entity, reveal_spoilers=True) or {}
            score = sum(int(page.get(key) or 0) for key in (
                "placement_total", "monster_total", "boss_total",
                "loot_total", "npc_total",
            ))
            scored.append((score, row, entity, relations, page))
        if scored:
            _score, selected, entity, relations, location_page = max(
                scored, key=lambda value: value[0],
            )
            return selected, suggestions, (entity, relations, location_page)
    return selected, suggestions, []


def _dd2_embed_icon_url(entity):
    resolved = _resolved_icon_keys([entity], DD2_ADAPTER).get(
        entity.get("icon_stable_id"),
    )
    return reverse("api_game_wiki_asset", kwargs={
        "game_id": GAME_ID, "asset_key": resolved,
    }) if resolved else ""


def _dd2_embed_stat_lines(entity):
    lines = []
    combat_labels = (
        ("physical_attack", "Physical attack"),
        ("magick_attack", "Magick attack"),
        ("knockdown_power", "Knockdown power"),
        ("knockdown_guard", "Knockdown resistance"),
    )
    for key, label in combat_labels:
        value = (entity.get("combat") or {}).get(key)
        if isinstance(value, (int, float)) and value:
            lines.append(f"{label}: {value:,.0f}")
    defense_labels = {
        "physical": "Physical defense", "physical_defense": "Physical defense",
        "magick": "Magick defense", "magick_defense": "Magick defense",
    }
    for key, value in (entity.get("nonzero_defenses") or {}).items():
        if isinstance(value, (int, float)):
            label = defense_labels.get(key, str(key).replace("_", " ").title())
            lines.append(f"{label}: {value:,.0f}")
    return lines


def _dd2_embed_names(
    rows, label_key="label", limit=12, *, include_counts=True,
    summarize_more=False,
):
    values = []
    seen = set()
    for row in rows or []:
        label = _public_text(row.get(label_key) or row.get("name"))
        key = label.casefold()
        if not label or key in seen:
            continue
        seen.add(key)
        count = int(row.get("placement_count") or 0) if include_counts else 0
        values.append(
            f"{label} ({count} placement{'s' if count != 1 else ''})"
            if count else label
        )
    if limit and len(values) > limit:
        visible = values[:limit]
        if summarize_more:
            visible.append(f"+ {len(values) - limit} more on QuestLog")
        return visible
    return values


_DD2_EX_AUGMENT_ACQUISITION = {
    "advertence": (
        "Use Treatise on Advertence, found in the locked Beorcan Stronghold "
        "hoard after collecting both Twinned Keys."
    ),
    "fortuity": (
        "Use Treatise on Fortuity, found in the locked Beorcan Stronghold "
        "hoard after collecting both Twinned Keys."
    ),
    "generosity": (
        "Use Treatise on Generosity. Its exact location is not yet verified."
    ),
    "lupinity": (
        "Use Treatise on Lupinity, received from A Hound and His Bone."
    ),
    "proficiency": (
        "Use Treatise on Proficiency, received from A Keepsake, for Your Sake."
    ),
}


def _dd2_ex_augment_acquisition(label):
    return _DD2_EX_AUGMENT_ACQUISITION.get(
        str(label or "").strip().casefold(),
        f"Use the matching Dark Arisen treatise to learn {_public_text(label)}.",
    )


def _dd2_skill_acquisition_lines(entity, relations):
    """Explain how a public skill or augment is learned without sentinels."""
    if entity.get("entity_type") not in {"skill", "augment"}:
        return []
    payload = entity.get("payload") or {}
    vocation_names = _dd2_embed_names([
        row for row in relations or []
        if row.get("entity_type") == "vocation"
        and row.get("relation_type") == "belongs_to_vocation"
    ], limit=2)
    vocation = vocation_names[0] if len(vocation_names) == 1 else "matching vocation"
    rank = _safe_int(payload.get("unlock_rank"), 0, 0, 999999999)
    cost = _safe_int(payload.get("unlock_cost_dcp"), 0, 0, 999999999)

    if (
        entity.get("entity_type") == "augment"
        and str(payload.get("catalog_variant") or "") == "ex"
    ):
        return [_dd2_ex_augment_acquisition(entity.get("label"))]

    if str(payload.get("catalog_variant") or "") == "ex":
        if rank >= 99999:
            return [
                "Complete the Dark Arisen main story, then defeat the "
                f"{vocation} Maister spirit at its Obelisk of Benediction."
            ]
        if cost > 1:
            return [
                "In Norgan, carry an offering flame to the "
                f"{vocation} Obelisk of Benediction, then spend {cost:,} Dcp."
            ]
        return [
            "In Dark Arisen, find it as a rolled skill on a relic weapon "
            f"for {vocation}."
        ]

    maister = dd2_maister_skill_guide(payload, entity.get("label"))
    if maister:
        return [
            f"Maister skill — {maister['vocation']}",
            f"Maister: {maister['npc']} · {maister['location']}",
            f"What to do: {maister['steps']}",
            f"Learn it: Receive {maister['tome']} and use the tome to learn "
            f"{entity.get('label') or 'this skill'}.",
        ]
    if 1 <= rank <= 9:
        if cost:
            return [
                f"Reach {vocation} vocation rank {rank}, then spend "
                f"{cost:,} Dcp at a Vocation Guild or eligible inn."
            ]
        return [
            f"Reach {vocation} vocation rank {rank}; no Dcp purchase is required."
        ]
    if rank == 0 and cost == 0:
        return [f"Available automatically while using the {vocation} vocation."]
    return [
        f"Unlock through special {vocation} progression; it is not a normal "
        "vocation-rank purchase."
    ]


def _dd2_vocation_embed_sections(relations):
    """Return compact, player-facing vocation abilities and starting gear."""
    abilities = [
        row for row in relations or []
        if row.get("relation_type") == "inverse_belongs_to_vocation"
        and row.get("entity_type") in {"skill", "augment"}
        and not row.get("is_concealed")
        and dd2_skill_is_public(
            row.get("payload") or {}, row.get("label"),
        )
    ]

    def ability_sort(row):
        rank = (row.get("payload") or {}).get("unlock_rank")
        public_rank = rank if isinstance(rank, int) and 1 <= rank <= 9 else 99
        return public_rank, str(row.get("label") or "").casefold()

    def ability_lines(rows):
        values = []
        seen = set()
        for row in sorted(rows, key=ability_sort):
            label = _public_text(row.get("label"))
            key = label.casefold()
            if not label or key in seen:
                continue
            seen.add(key)
            payload = row.get("payload") or {}
            rank = payload.get("unlock_rank")
            cost = payload.get("unlock_cost_dcp")
            if (
                row.get("entity_type") == "augment"
                and str(payload.get("catalog_variant") or "") == "ex"
            ):
                values.append(
                    f"{label} — Dark Arisen · "
                    f"{_dd2_ex_augment_acquisition(label)}"
                )
                continue
            details = []
            if isinstance(rank, int) and 1 <= rank <= 9:
                details.append(f"Rank {rank}")
            if isinstance(cost, int) and 0 < cost <= 100000:
                details.append(f"{cost:,} Dcp")
            elif isinstance(rank, int) and 1 <= rank <= 9 and cost == 0:
                details.append("No Dcp")
            elif rank == 0 and cost == 0:
                details.append("Automatic")
            values.append(
                f"{label} — {' · '.join(details)}" if details else label
            )
        return values

    def special_skill_lines(rows):
        values = []
        seen = set()
        for row in sorted(rows, key=ability_sort):
            label = _public_text(row.get("label"))
            key = label.casefold()
            if not label or key in seen:
                continue
            seen.add(key)
            payload = row.get("payload") or {}
            if str(payload.get("catalog_variant") or "") == "ex":
                rank = _safe_int(payload.get("unlock_rank"), 0, 0, 999999999)
                cost = _safe_int(payload.get("unlock_cost_dcp"), 0, 0, 999999999)
                if rank >= 99999:
                    details = "Finish the Dark Arisen story · defeat the Maister spirit"
                elif cost > 1:
                    details = f"Offering Flame at the Norgan Obelisk · {cost:,} Dcp"
                else:
                    details = "Find as a rolled skill on a Dark Arisen relic weapon"
            else:
                maister = dd2_maister_skill_guide(payload, label)
                if not maister:
                    continue
                details = (
                    f"Maister {maister['npc']} at {maister['location']} · "
                    f"{maister['steps']} · Use {maister['tome']}"
                )
            values.append(f"{label} — {details}")
        return values

    normal_skills = [
        row for row in abilities
        if row.get("entity_type") == "skill"
        and str((row.get("payload") or {}).get("catalog_variant") or "") != "ex"
        and not dd2_maister_skill_guide(
            row.get("payload") or {}, row.get("label"),
        )
    ]
    maister_skill_rows = [
        row for row in abilities
        if row.get("entity_type") == "skill"
        and str((row.get("payload") or {}).get("catalog_variant") or "") != "ex"
        and dd2_maister_skill_guide(
            row.get("payload") or {}, row.get("label"),
        )
    ]
    dark_arisen_skill_rows = [
        row for row in abilities
        if row.get("entity_type") == "skill"
        and str((row.get("payload") or {}).get("catalog_variant") or "") == "ex"
    ]

    weapon_skills = ability_lines([
        row for row in normal_skills
        if (row.get("payload") or {}).get("skill_family") != "core"
    ])
    core_skills = ability_lines([
        row for row in normal_skills
        if (row.get("payload") or {}).get("skill_family") == "core"
    ])
    augments = ability_lines([
        row for row in abilities if row.get("entity_type") == "augment"
    ])
    starting_equipment = []
    seen_equipment = set()
    equipment_rows = sorted(
        (
            row for row in relations or []
            if row.get("relation_type") == "starts_with"
            and row.get("entity_type") in {"weapon", "armor", "ring"}
            and not row.get("is_concealed")
        ),
        key=lambda row: (
            row.get("entity_type") != "weapon",
            str(row.get("label") or "").casefold(),
        ),
    )
    for row in equipment_rows:
        label = _public_text(row.get("label"))
        key = label.casefold()
        if not label or key in seen_equipment:
            continue
        seen_equipment.add(key)
        kind = str(row.get("entity_type") or "equipment").title()
        starting_equipment.append(f"{label} ({kind})")
    return {
        "weapon_skills": weapon_skills,
        "maister_skills": special_skill_lines(maister_skill_rows),
        "dark_arisen_skills": special_skill_lines(dark_arisen_skill_rows),
        "core_skills": core_skills,
        "augments": augments,
        "starting_equipment": starting_equipment,
    }


@ratelimit(key="ip", rate="60/m", block=True)
@require_GET
def api_dd2_record_embed(request, category):
    """Public player-facing payload for non-enemy Fluxer DD2 lookups."""
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    if category not in _DD2_EMBED_TYPES:
        return JsonResponse({"error": "Unknown DD2 category."}, status=404)
    if len(query) < 2:
        return JsonResponse({"error": "Enter at least two characters."}, status=400)
    matched, suggestions, resolved = _dd2_record_embed_match(category, query)
    if not matched:
        return JsonResponse({
            "error": "No matching DD2 record found.",
            "suggestions": suggestions,
        }, status=404)
    if resolved:
        entity, relations, location_page = resolved
    else:
        _release, entity, relations = entity_detail(
            GAME_ID, matched["entity_type"], matched["route_key"], reveal=True,
        )
        location_page = {}
    if not entity:
        return JsonResponse({
            "error": "No matching DD2 record found.",
            "suggestions": suggestions,
        }, status=404)
    _dd2_enrich_detail_relationships(entity, relations)
    detail_path = _entity_url(entity, DD2_ADAPTER)
    payload = entity.get("payload") or {}
    details = []
    if isinstance(entity.get("weight_kg"), (int, float)):
        details.append(f"Weight: {entity['weight_kg']:g} kg")
    if isinstance(entity.get("buy_price"), (int, float)) and entity["buy_price"]:
        details.append(f"Buy price: {entity['buy_price']:,.0f} G")
    if isinstance(entity.get("sell_price"), (int, float)) and entity["sell_price"]:
        details.append(f"Sell price: {entity['sell_price']:,.0f} G")
    if entity["entity_type"] == "vocation":
        details.append("Available to Arisen and Pawns" if payload.get("pawn_eligible") else "Arisen only")
        if isinstance(payload.get("unlock_cost_dcp"), int):
            details.append(f"Unlock cost: {payload['unlock_cost_dcp']:,} Dcp")
    if entity["entity_type"] == "skill":
        family = str(payload.get("skill_family") or "").replace("_", " ").title()
        if family:
            details.append(f"Type: {family}")
        rank = payload.get("unlock_rank")
        if isinstance(rank, int) and 1 <= rank <= 9:
            details.append(f"Unlock rank: {rank}")
        vocations = _dd2_embed_names([
            row for row in relations
            if row.get("entity_type") == "vocation"
        ])
        if vocations:
            details.append(f"Vocation: {', '.join(vocations)}")
    if entity["entity_type"] == "pawn_inclination":
        details.append("Pawn inclination")
    elif entity["entity_type"] == "pawn_specialization":
        details.append("Pawn specialization")

    acquisition = _dd2_skill_acquisition_lines(entity, relations)
    for route in _dd2_item_acquisition_routes(entity, relations):
        acquisition.extend(route.get("details") or [])
    objectives = []
    description = entity.get("description") or ""
    if entity["entity_type"] == "quest":
        guide = entity.get("quest_guide") or {}
        description = guide.get("summary") or description
        objectives = [
            _public_text(row.get("title"))
            for row in guide.get("objectives") or []
            if _public_text(row.get("title"))
        ][:1]

    merchant = entity.get("merchant") or {}
    inventory = []
    for stock in merchant.get("visible_inventory") or merchant.get("inventory") or []:
        label = _public_text(stock.get("item_label"))
        if not label:
            continue
        extras = [stock.get("price_label"), stock.get("requirement_label")]
        extras = [str(value) for value in extras if value]
        inventory.append(f"{label} — {' · '.join(extras)}" if extras else label)
    locations = _dd2_embed_names(entity.get("locations") or [])
    vocation_sections = (
        _dd2_vocation_embed_sections(relations)
        if entity["entity_type"] == "vocation" else {}
    )

    if category == "locations" and not location_page:
        location_page = _dd2_location_page(entity, reveal_spoilers=True) or {}
    icon_path = _dd2_embed_icon_url(entity)
    response_payload = {
        "name": entity["label"],
        "entity_type": entity["entity_type"],
        "description": _public_text(
            (location_page or {}).get("description") or description,
        ),
        "detail_url": request.build_absolute_uri(detail_path),
        "icon_url": request.build_absolute_uri(icon_path) if icon_path else "",
        "details": details,
        "stats": _dd2_embed_stat_lines(entity),
        "acquisition": acquisition,
        "objectives": objectives,
        "inventory": inventory[:12],
        "locations": locations,
        "suggestions": suggestions,
        **vocation_sections,
    }
    if location_page:
        response_payload.update({
            "map_url": request.build_absolute_uri(location_page.get("map_url") or reverse(
                "questlog_web_wiki_map", kwargs={"game_slug": DD2_ADAPTER.route_slug},
            )),
            "monsters": _dd2_embed_names([
                *(location_page.get("monsters") or []),
                *(location_page.get("more_monsters") or []),
            ], limit=6, include_counts=False, summarize_more=True),
            "bosses": _dd2_embed_names([
                *(location_page.get("bosses") or []),
                *(location_page.get("more_bosses") or []),
            ], limit=6, include_counts=False, summarize_more=True),
            "loot": _dd2_embed_names([
                *(location_page.get("loot") or []),
                *(location_page.get("more_loot") or []),
            ], label_key="name", limit=6, include_counts=False,
                summarize_more=True),
            "npcs": _dd2_embed_names([
                *(location_page.get("npcs") or []),
                *(location_page.get("more_npcs") or []),
            ], limit=6, include_counts=False, summarize_more=True),
            "shops": _dd2_embed_names(
                location_page.get("shops") or [], limit=6,
                include_counts=False, summarize_more=True,
            ),
            "nearby": _dd2_embed_names(
                location_page.get("nearby") or [], limit=6,
                include_counts=False, summarize_more=True,
            ),
        })
    response = JsonResponse(response_payload)
    response["Cache-Control"] = "public, max-age=60"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _dd2_enemy_map_rows(entity, fight=None):
    """Return every public placement owned by an enemy's exact runtime IDs."""
    release = active_release(GAME_ID)
    entity_ids = _dd2_map_entity_ids(entity, fight)
    if not release or not entity_ids:
        return release, []
    params = {"release_id": release["id"]}
    placeholders = []
    for index, stable_id in enumerate(entity_ids):
        key = f"enemy_map_id_{index}"
        params[key] = stable_id
        placeholders.append(f":{key}")
    with get_db_session() as db:
        rows = db.execute(text(f"""
            SELECT stable_id, content_scope, pixel_x, pixel_y
            FROM sl_wiki_map_placements
            WHERE release_row_id=:release_id AND is_public=1
              AND entity_stable_id IN ({','.join(placeholders)})
            ORDER BY content_scope, stable_id
        """), params).mappings().all()
    return release, [dict(row) for row in rows]


def _dd2_map_thumbnail_path(release, content_scope):
    stable_id = f"dd2:map_asset:{content_scope}:thumbnail"
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT relative_path, sha256, byte_count
            FROM sl_wiki_assets
            WHERE release_row_id=:release_id AND stable_id=:stable_id
              AND is_usable=1 AND mime_type='image/webp'
            LIMIT 1
        """), {
            "release_id": release["id"], "stable_id": stable_id,
        }).mappings().first()
    if not row:
        raise Http404("Map image unavailable")
    root = (Path(getattr(
        settings, "GAME_WIKI_ASSET_ROOT",
        Path(settings.BASE_DIR) / "app" / "runtime_data" / "game_wiki",
    )).resolve() / release["release_id"]).resolve()
    path = (root / row["relative_path"]).resolve()
    if root not in path.parents or not path.is_file():
        raise Http404("Map image unavailable")
    content = path.read_bytes()
    if len(content) != row["byte_count"] or hashlib.sha256(content).hexdigest() != row["sha256"]:
        raise Http404("Map image failed verification")
    return path


def _dd2_map_panel(release, scope, points, size):
    """Render a focused square map panel from the verified authority thumbnail."""
    with Image.open(_dd2_map_thumbnail_path(release, scope)) as source:
        image = source.convert("RGB")
    source_width, source_height = image.size
    scaled = [
        (float(row["pixel_x"]) * source_width / 8192.0,
         float(row["pixel_y"]) * source_height / 8192.0)
        for row in points
    ]
    min_x = min(point[0] for point in scaled)
    max_x = max(point[0] for point in scaled)
    min_y = min(point[1] for point in scaled)
    max_y = max(point[1] for point in scaled)
    span = max(max_x - min_x, max_y - min_y, source_width * 0.28)
    span = min(source_width, span * 1.35)
    center_x = (min_x + max_x) / 2
    center_y = (min_y + max_y) / 2
    left = max(0.0, min(source_width - span, center_x - span / 2))
    top = max(0.0, min(source_height - span, center_y - span / 2))
    crop = image.crop((round(left), round(top), round(left + span), round(top + span)))
    crop = crop.resize((size, size), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(crop)
    marker_points = [
        ((x - left) * size / span, (y - top) * size / span)
        for x, y in scaled
    ]
    # Merge markers that would visually overlap while preserving the count.
    cells = {}
    cell_size = max(18, size // 28)
    for x, y in marker_points:
        key = (int(x // cell_size), int(y // cell_size))
        cell = cells.setdefault(key, {"x": 0.0, "y": 0.0, "count": 0})
        cell["x"] += x
        cell["y"] += y
        cell["count"] += 1
    try:
        marker_font = ImageFont.truetype("DejaVuSans-Bold.ttf", max(14, size // 38))
        label_font = ImageFont.truetype("DejaVuSans-Bold.ttf", max(17, size // 30))
    except OSError:
        marker_font = label_font = ImageFont.load_default()
    radius = max(12, size // 35)
    for cell in cells.values():
        x = cell["x"] / cell["count"]
        y = cell["y"] / cell["count"]
        draw.ellipse(
            (x - radius, y - radius, x + radius, y + radius),
            fill="#d9574f", outline="#17120f", width=max(2, radius // 5),
        )
        value = str(cell["count"]) if cell["count"] > 1 else "!"
        box = draw.textbbox((0, 0), value, font=marker_font)
        draw.text(
            (x - (box[2] - box[0]) / 2, y - (box[3] - box[1]) / 2 - 1),
            value, fill="#fff7df", font=marker_font,
        )
    layer_label = _DD2_MAP_LAYER_LABELS.get(scope, scope.replace("_", " ").title())
    text_box = draw.textbbox((0, 0), layer_label, font=label_font)
    draw.rounded_rectangle(
        (12, 12, text_box[2] + 32, text_box[3] + 28),
        radius=10, fill="#11130fe6", outline="#c8a85a", width=2,
    )
    draw.text((22, 18), layer_label, fill="#fff0bd", font=label_font)
    return crop


@ratelimit(key="ip", rate="60/m", block=True)
@require_GET
def api_dd2_enemy_embed(request):
    """Public, extracted-data-only payload for the Fluxer DD2 command."""
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    if len(query) < 2:
        return JsonResponse({"error": "Enter at least two characters."}, status=400)
    enemy, suggestions = _dd2_enemy_embed_match(query)
    if not enemy:
        return JsonResponse({"error": "No matching DD2 enemy found.", "suggestions": []}, status=404)
    presented = present_dd2_entity(enemy, reveal=True)
    _dd2_enrich_enemy_entity(presented)
    fight = presented.get("enemy_page") or {}
    map_facts = _dd2_map_facts(presented, fight=fight, reveal_spoilers=True)
    release = active_release(GAME_ID)
    adapter = DD2_ADAPTER
    detail_path = _entity_url(presented, adapter)
    map_image_path = reverse("api_dd2_enemy_map_image", kwargs={
        "entity_type": presented["entity_type"],
        "route_key": presented["route_key"],
    })
    icon_url = ""
    resolved_icon = _resolved_icon_keys([presented], adapter).get(presented.get("icon_stable_id"))
    if resolved_icon:
        icon_url = reverse("api_game_wiki_asset", kwargs={
            "game_id": GAME_ID, "asset_key": resolved_icon,
        })
    locations = []
    seen_locations = set()
    for value in [
        *(fight.get("locations") or []),
        *[row.get("canonical_label") for row in (map_facts or {}).get("locations", [])],
        *[row.get("canonical_label") for row in (map_facts or {}).get("regions", [])],
    ]:
        label = _public_text(value)
        if label and label.casefold() not in seen_locations:
            seen_locations.add(label.casefold())
            locations.append(label)
    payload = {
        "name": presented["label"],
        "entity_type": presented["entity_type"],
        "detail_url": request.build_absolute_uri(detail_path),
        "map_url": request.build_absolute_uri((map_facts or {}).get("map_url") or reverse(
            "questlog_web_wiki_map", kwargs={"game_slug": adapter.route_slug},
        )),
        "map_image_url": request.build_absolute_uri(map_image_path) if map_facts else "",
        "icon_url": request.build_absolute_uri(icon_url) if icon_url else "",
        "placement_count": int((map_facts or {}).get("placement_count") or 0),
        "locations": locations,
        "combat": {
            key: fight.get(key) for key in (
                "hp", "health_min", "health_max", "health_varies",
                "physical_attack", "magick_attack", "physical_defense",
                "magick_defense", "stagger_power", "stamina_damage",
            )
        },
        "weaknesses": fight.get("weaknesses") or [],
        "resistances": fight.get("resistances") or [],
        "drops": fight.get("drops") or [],
        "steam_build_id": (release or {}).get("steam_build_id"),
        "suggestions": suggestions,
    }
    response = JsonResponse(payload)
    response["Cache-Control"] = "public, max-age=60"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@ratelimit(key="ip", rate="120/m", block=True)
@require_GET
def api_dd2_enemy_map_image(request, entity_type, route_key):
    """Generate an embed-sized map with all verified placements highlighted."""
    if entity_type not in {"enemy", "boss"}:
        raise Http404("Enemy not found")
    _release, entity, _relations = entity_detail(
        GAME_ID, entity_type, route_key, reveal=True,
    )
    if not entity:
        raise Http404("Enemy not found")
    _dd2_enrich_enemy_entity(entity)
    fight = entity.get("enemy_page") or {}
    release, rows = _dd2_enemy_map_rows(entity, fight)
    if not release or not rows:
        raise Http404("No publishable map placement found")
    by_scope = {"base": [], "dlc_2593290": []}
    for row in rows:
        scope = str(row.get("content_scope") or "")
        if scope in by_scope:
            by_scope[scope].append(row)
        elif scope == "shared_base_and_dlc_2593290":
            by_scope["base"].append(row)
            by_scope["dlc_2593290"].append(row)
    populated = [(scope, points) for scope, points in by_scope.items() if points]
    if not populated:
        raise Http404("No publishable map placement found")
    panel_size = 900 if len(populated) == 1 else 600
    panels = [_dd2_map_panel(release, scope, points, panel_size) for scope, points in populated]
    output = panels[0] if len(panels) == 1 else Image.new(
        "RGB", (panel_size * len(panels), panel_size), "#11130f",
    )
    if len(panels) > 1:
        for index, panel in enumerate(panels):
            output.paste(panel, (index * panel_size, 0))
    buffer = BytesIO()
    output.save(buffer, format="PNG", optimize=True)
    content = buffer.getvalue()
    etag = hashlib.sha256(content).hexdigest()
    if request.headers.get("If-None-Match", "").strip('W/"') == etag:
        response = HttpResponse(status=304)
    else:
        response = HttpResponse(content, content_type="image/png")
    response["ETag"] = f'"{etag}"'
    response["Cache-Control"] = "public, max-age=300"
    response["X-Content-Type-Options"] = "nosniff"
    return response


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
        if not areas:
            return "other", "Other source", ""
        detail = f"Found in {', '.join(areas)}"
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
            value["is_maister_skill"] = bool(
                dd2_maister_skill_guide(skill_payload, value.get("label"))
            )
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
        "show_spoiler_control": entity_type in {
            "quest", "location", "item", "armor", "ring", "npc",
            "enemy", "boss",
        },
        "spoiler_control_kind": (
            "quest" if entity_type == "quest" else "exploration"
        ),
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
    if adapter.game_id == GAME_ID and entity_type == "weapon":
        from app.questlog_web.soulslike_database_release import soulslike_database
        return soulslike_database(
            request, game_slug="dragons-dogma-2", forced_category="weapons",
        )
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
    display_rows = _decorate_entities(rows, adapter)
    if adapter.game_id == GAME_ID:
        _dd2_attach_map_listing_facts(
            display_rows, entity_type,
            reveal_spoilers=reveal_requested(request),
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
        "entities": display_rows,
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
    if adapter.game_id == GAME_ID and entity_type == "weapon":
        from app.questlog_web.soulslike_database_release import soulslike_weapon_detail
        return soulslike_weapon_detail(
            request, entity.get("label") or "", game_id=GAME_ID,
        )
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
    map_facts = (
        _dd2_map_facts(
            entity, reveal_spoilers=reveal_requested(request),
        )
        if adapter.game_id == GAME_ID else None
    )
    if (
        adapter.game_id == GAME_ID
        and entity_type == "npc"
        and not _dd2_npc_page_has_public_facts(
            entity, relation_sections, map_facts,
        )
    ):
        raise Http404("NPC guide is not ready for publication")
    if adapter.game_id == GAME_ID and entity_type == "quest":
        entity["description"] = (
            "Quest details are protected from spoilers until you choose to reveal them."
        )
        entity["quest_prerequisites"] = [
            row.get("label")
            for row in relation_groups.get("follows_quest", [])
            if row.get("label")
        ]
    item_acquisition_routes = _dd2_item_acquisition_routes(
        entity,
        [row for rows in relation_groups.values() for row in rows],
        map_facts=map_facts,
    ) if adapter.game_id == GAME_ID else []
    skill_acquisition = (
        _dd2_skill_acquisition_lines(entity, decorated_relations)
        if adapter.game_id == GAME_ID else []
    )
    location_page = (
        _dd2_location_page(entity, reveal_spoilers=reveal_requested(request))
        if adapter.game_id == GAME_ID else None
    )
    if location_page:
        # R7 exact map/location joins replace the older generic relation cards.
        entity["description"] = ""
        relation_sections = []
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
        "skill_acquisition": skill_acquisition,
        "map_facts": map_facts,
        "entity_type": entity_type,
        "location_page": location_page,
        "entity_map_url": (
            location_page["map_url"] if location_page else
            map_facts["map_url"] if map_facts else
            _dd2_spatial_entity_map_url(entity, game_slug)
            if adapter.game_id == GAME_ID
            and entity_type in {"map_marker", "area"} else
            reverse("questlog_web_wiki_map", kwargs={"game_slug": game_slug})
            + f"?entity_id={entity['stable_id']}"
            if adapter.game_id == GAME_ID and entity_type in {"npc", "enemy"}
            else ""
        ),
        "vocation_page": vocation_page,
        "wiki_theme": THEME_TOKENS,
        "spoilers_revealed": (
            quest_outcomes_revealed
            if entity_type == "quest" else reveal_requested(request)
        ),
        "show_spoiler_control": entity_type in {
            "quest", "location", "item", "weapon", "armor", "ring",
            "npc", "enemy", "boss",
        },
        "spoiler_control_kind": (
            "quest" if entity_type == "quest" else "exploration"
        ),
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
    except (TypeError, ValueError) as exc:
        if request.headers.get("Accept") == "application/json":
            error = exc.public_message if isinstance(exc, PublicInputError) else "Invalid progress request."
            return JsonResponse({"ok": False, "error": error}, status=400)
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
    target = safe_redirect_url(request.POST.get("next"), default="")
    if not target.startswith("/soulslike/"):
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
    if not row or row["mime_type"] not in {
        "image/png", "image/webp", "image/avif",
    }:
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
        response = FileResponse(path.open("rb"), content_type=row["mime_type"])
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
                raise PublicInputError("Choose the party member whose build you want to calculate.")
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
    release = active_release(GAME_ID)
    if not release:
        return JsonResponse({"error": "Dragon's Dogma 2 catalog unavailable."}, status=503)
    try:
        with get_db_session() as db:
            documents = calculation_documents(db, release["id"])
            progression = documents.get("player_stat_progression") or {}
            formula = documents.get("player_stat_formula") or {}
            if not progression:
                raise PublicInputError("Verified player progression is unavailable.")
            base = player_stats(state, progression, formula)
            total = build_attack_totals(db, release["id"], state, progression, formula)
            vocation_boost = active_vocation_status_boost(state, formula)
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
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
    from app.questlog_web.views_soulslike import builder_journey_context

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
    fight["map_facts"] = _dd2_map_facts(
        enemy,
        fight=fight,
        reveal_spoilers=reveal_requested(request),
    )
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
                        raise PublicInputError("Choose the party member whose build you want to test.")
                documents = calculation_documents(db, release["id"])
                progression = documents.get("player_stat_progression") or {}
                formula = documents.get("player_stat_formula") or {}
                if not progression:
                    raise PublicInputError("Verified player progression is unavailable.")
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
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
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
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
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
