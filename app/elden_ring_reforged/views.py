"""Elden Ring Reforged page entry points."""

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from app.questlog_web.helpers import add_web_user_context
from app.questlog_web.views_pages import render_soulslike_live_game
from app.soulslike.spell_catalog import spell_detail_record


ERR_HOME = {
    "active_page": "soulslike_err",
    "mode": "err",
    "theme": "err",
    "hero_icon": "fa-wand-sparkles",
    "builder_enabled": True,
    "show_community_stats": True,
    "eyebrow": "Elden Ring Reforged",
    "headline": "A Reforged world needs a Reforged QuestLog.",
    "intro": (
        "Build around Reforged systems, track its expanded boss journey, "
        "survive Hollow, and keep affinities, fortunes, curios, and "
        "Enkindling tied to the run."
    ),
    "dashboard_title": "Continue your Reforged journey",
    "dashboard_items": (
        ("Character", "Reforged Build", "Affinities, Enkindling, and calculations"),
        ("Survival", "Hollow", "Deaths, recovery, and boss victories"),
        ("Progress", "Reforged Bosses", "Expanded encounters and history"),
        ("Live", "EldenTracker", "Live save tracking and stream overlays"),
    ),
    "features": (
        (
            "Build Planner",
            "Plan with Reforged classes, affinities, Enkindling, fortunes, "
            "curios, and regulation-backed values.",
            "fa-wand-sparkles",
            "builder",
        ),
        (
            "Death Tracker",
            "Track deaths, Tarnished Fury, Hollow state, focused bosses, "
            "survival time, and recovery through the run.",
            "fa-skull",
            "runs",
        ),
        (
            "Journey Collection",
            "Track Reforged equipment, fortunes, curios, spells, and the "
            "items still needed by that character.",
            "fa-list-check",
            "runs",
        ),
        (
            "EldenTracker",
            "Sync Reforged runs, bosses, deaths, Hollow state, and live "
            "save-tracked item collections to QuestLog and stream overlays.",
            "fa-display",
            "tracker",
        ),
    ),
}


@ensure_csrf_cookie
@add_web_user_context
def err_home(request):
    return render_soulslike_live_game(
        request,
        "err",
        page=ERR_HOME,
        template_name="elden_ring_reforged/home.html",
    )


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def err_spell_detail(request, spell_id):
    spell = spell_detail_record("err", spell_id)
    if not spell:
        raise Http404("Spell not found")
    return render(
        request,
        "elden_ring_reforged/spell_detail.html",
        {
            "web_user": request.web_user,
            "active_page": "soulslike_database",
            "spell": spell,
            "spell_game_name": "Elden Ring Reforged",
            "spell_back_url": (
                "/soulslike/database/elden-ring-reforged/"
                "?category=spells&view=detailed"
            ),
        },
    )
