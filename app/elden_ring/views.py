"""Vanilla Elden Ring page entry points."""

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from app.questlog_web.helpers import add_web_user_context
from app.questlog_web.views_pages import render_soulslike_live_game
from app.soulslike.spell_catalog import spell_detail_record


ELDEN_RING_HOME = {
    "active_page": "soulslike_elden_ring",
    "mode": "elden_ring",
    "theme": "er",
    "hero_icon": "fa-ring",
    "builder_enabled": True,
    "show_community_stats": True,
    "eyebrow": "The Lands Between",
    "headline": "Your Tarnished journey, remembered.",
    "intro": (
        "Plan the build, track every boss and death, complete the collection, "
        "and keep the whole journey connected from first grace to final victory."
    ),
    "dashboard_title": "Continue through the Lands Between",
    "dashboard_items": (
        ("Character", "Build", "Attributes, equipment, and attack rating"),
        ("Progress", "Bosses", "Defeated, fighting, and deaths"),
        ("Collection", "Manifest", "Items found and still needed"),
        ("Live", "EldenTracker", "Live save tracking and stream overlays"),
    ),
    "features": (
        (
            "Build Planner",
            "Create and share regulation-backed builds with attributes, "
            "equipment, attack rating, and derived stats.",
            "fa-shield-halved",
            "builder",
        ),
        (
            "Death Tracker",
            "Record deaths, focus bosses, follow survival time, and keep a "
            "complete history of the run.",
            "fa-skull",
            "runs",
        ),
        (
            "Journey Collection",
            "See the items and bosses recorded in each journey, what you "
            "found, and what remains for that character.",
            "fa-list-check",
            "runs",
        ),
        (
            "EldenTracker",
            "Sync runs, bosses, deaths, and live save-tracked item collections "
            "to QuestLog and stream overlays.",
            "fa-display",
            "tracker",
        ),
    ),
}


@ensure_csrf_cookie
@add_web_user_context
def elden_ring_home(request):
    """Render the vanilla Elden Ring destination."""
    return render_soulslike_live_game(
        request,
        "elden_ring",
        page=ELDEN_RING_HOME,
        template_name="elden_ring/home.html",
    )


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def elden_ring_spell_detail(request, spell_id):
    spell = spell_detail_record("elden_ring", spell_id)
    if not spell:
        raise Http404("Spell not found")
    return render(
        request,
        "elden_ring/spell_detail.html",
        {
            "web_user": request.web_user,
            "active_page": "soulslike_database",
            "spell": spell,
            "spell_game_name": "Elden Ring",
            "spell_back_url": (
                "/soulslike/database/elden-ring/"
                "?category=spells&view=detailed"
            ),
        },
    )
