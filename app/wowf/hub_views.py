"""MMO navigation and the edition-specific WoW Forever reference preview."""

import logging

from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from app.alfador_ai.protocol import Denied
from app.questlog_web.helpers import add_web_user_context
from app.questlog_web.hub_access import (
    effective_access_mode,
    hub_user_allowed,
    load_hub_access_policy,
)
from app.questlog_web.landing_context import build_landing_game_capabilities

from . import foreverdb
from .character_views import connection_context, selected_character
from .quest_research import _load as load_quest_source

logger = logging.getLogger(__name__)

WOW_SCREENSHOT = "sc15aes"
FFXIV_COVER = "cobl9m"

MMO_HOME = {
    "theme": "err",
    "headline": "MMO Hub",
    "intro": "Explore WoW Forever references and Elric-WoW, or open the Final Fantasy XIV tools for your character and Free Company.",
    "dashboard_title": "Tools by game",
    "hero_icon": "fa-globe",
    "dashboard_items": (
        ("WoW Forever", "Elric-WoW", "Quest journal snapshots and a searchable quest reference"),
        ("Final Fantasy XIV", "Character tools", "Job guides, collections, resets, and Free Company tools"),
    ),
}

WOW_HOME = {
    "theme": "er",
    "headline": "WoW Forever",
    "intro": "Explore the WoW Forever game hub for quests, equipment, talents, and the world of Azeroth.",
    "dashboard_title": "WoW Forever at a glance",
    "hero_icon": "fa-book-open",
    "dashboard_items": (
        ("Quests", "Quest Database", "Search WoW Forever quests by name or ID"),
        ("Catalog", "Equipment & Talents", "Planned reference sections"),
    ),
    "features_title": "WoW Forever tools and reference",
    "features": (
        ("Weapons", "Damage, speed, requirements and acquisition.", "fa-khanda", "planned"),
        ("Armor", "Slots, armor type, stat bonuses and sources.", "fa-shield-halved", "planned"),
        ("Stats", "Attribute effects and class-specific scaling.", "fa-chart-line", "planned"),
        ("Talents & spells", "Trees, ranks, requirements and effects.", "fa-wand-sparkles", "planned"),
        ("Zones & NPCs", "Zone guides, quest givers, trainers and vendors.", "fa-map-location-dot", "planned"),
        ("Dungeons, raids & professions", "Encounters, loot, recipes and materials.", "fa-hammer", "planned"),
    ),
}


def igdb_art(variant, image_id):
    return reverse("api_igdb_artwork", kwargs={
        "variant": variant, "image_id": image_id, "extension": "jpg",
    })


@never_cache
@require_safe
@add_web_user_context
def mmo_hub(request):
    policy = load_hub_access_policy()
    wow = build_landing_game_capabilities()["wow_forever"]
    games = (
        {
            "key": "ffxiv",
            "name": "Final Fantasy XIV",
            "kind": "Utility suite",
            "hub_href": reverse("ffxiv_tools"),
            "cover_url": igdb_art("t_cover_big", FFXIV_COVER),
            "badge": "Utility Suite",
            "capabilities": ("Job Guides", "Collections", "Free Company"),
            "copy": "Character, collection, reset, hunt, market, planning and Free Company tools.",
            "hub_cta": "Open tools",
            "actions": (
                {"title": "My Journeys", "href": reverse("ffxiv_journeys")},
                {"title": "Collections", "href": reverse("ffxiv_collection")},
                {"title": "Free Company", "href": reverse("ffxiv_fc")},
                {"title": "Job Guides", "href": reverse("ffxiv_job_guides")},
            ),
            "is_locked": not hub_user_allowed(
                request.web_user, effective_access_mode("ffxiv", "home", policy=policy)
            ),
        },
        {
            "key": "wow_forever",
            **wow,
            "kind": "Quests and characters",
            "copy": "Find quests, view your character and meet the Elric add-on.",
            "is_locked": not hub_user_allowed(
                request.web_user, effective_access_mode("mmo", "wow_forever", policy=policy)
            ),
        },
    )
    return render(request, "questlog_web/mmo_hub.html", {
        "active_page": "mmo_hub",
        "web_user": request.web_user,
        "game_profile": {"name": "MMO Hub", "summary": MMO_HOME["intro"]},
        "game_page": MMO_HOME,
        "mmo_games": games,
    })


@never_cache
@require_safe
@add_web_user_context
def wow_forever(request):
    from app.communities_social.views_gamer_hubs import read_hubs

    features = (
        ("Elric-WoW", "Meet Elric and see how his WoW add-on works.", "fa-puzzle-piece", "", reverse("questlog_wow_alfador")),
        ("Quests", "Search quests by name or ID, and check their zone and level.", "fa-scroll", "", reverse("questlog_wow_quests")),
        ("My Character", "View the Blizzard snapshot for your selected WoW Forever character.", "fa-user", "", reverse("questlog_wow_character")),
        *WOW_HOME["features"],
    )
    return render(request, "questlog_web/wow_forever_hub.html", {
        "active_page": "wow_forever",
        "web_user": request.web_user,
        "game_profile": {"name": "WoW Forever", "short_name": "WoW Forever", "summary": WOW_HOME["intro"]},
        "game_page": {**WOW_HOME, "features": features},
        "wow_art": igdb_art("t_screenshot_big", WOW_SCREENSHOT),
        "gamer_hub_game": "wow_forever",
        "published_gamer_hubs": read_hubs(game="wow_forever", limit=4),
        **connection_context(request),
    })


@never_cache
@require_safe
@add_web_user_context
def wow_alfador(request):
    return render(request, "questlog_web/wow_alfador.html", {
        "active_page": "wow_forever",
        "web_user": request.web_user,
        "page_title": "Elric-WoW",
        "selected_character": selected_character(request),
    })


@never_cache
@require_safe
@add_web_user_context
def wow_quests(request):
    query = " ".join(request.GET.get("q", "")[:100].split())
    page_value = request.GET.get("page", "")
    page = 1
    if len(page_value) <= 4 and page_value.isascii() and page_value.isdecimal():
        page = min(foreverdb.MAX_PAGE, max(1, int(page_value)))
    catalog = foreverdb.search_quests(query, page)
    source = None
    quests = []
    if catalog is not None:
        quests = catalog["quests"]
    else:
        needle = query.casefold()
        try:
            source, _ = load_quest_source()
            quests = sorted(
                (row for row in source["records"]
                 if not needle or needle in row["name"].casefold()
                 or needle == str(row["quest_id"])),
                key=lambda row: (row["quest_level"], row["name"]),
            )
        except (Denied, OSError, ValueError):
            logger.warning("WoW Forever quest reference snapshot unavailable")

    return render(request, "questlog_web/wow_quests.html", {
        "active_page": "wow_forever",
        "web_user": request.web_user,
        "page_title": "Quests",
        "selected_character": selected_character(request),
        "query": query,
        "quests": quests,
        "quest_source": source["source"] if source else None,
        "foreverdb_catalog": catalog,
        "foreverdb_credit_url": foreverdb.SOURCE_URL,
        "previous_page": page - 1 if catalog is not None and page > 1 else None,
        "next_page": page + 1 if catalog and catalog["has_next"] else None,
    })
