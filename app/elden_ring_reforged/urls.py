"""Elden Ring Reforged routes with existing public identities."""

from django.urls import path

from app.questlog_web.soulslike_database_release import soulslike_database
from app.questlog_web.views_er_err_catalog import er_err_catalog_detail
from app.questlog_web.views_pages import er_err_world_map

from .difficulty import api_sl_err_difficulty_challenges
from .views import err_home, err_spell_detail


landing_urlpatterns = [
    path("soulslike/err/", err_home, name="questlog_web_soulslike_err"),
]

database_urlpatterns = [
    path(
        "soulslike/database/elden-ring-reforged/",
        soulslike_database,
        {"game_slug": "elden-ring-reforged"},
        name="questlog_web_database_err",
    ),
    path(
        "soulslike/database/elden-ring-reforged/spells/<int:spell_id>/",
        err_spell_detail,
        name="questlog_web_err_spell_detail",
    ),
    path(
        "soulslike/database/elden-ring-reforged/<slug:entity_type>/<str:route_key>/",
        er_err_catalog_detail,
        {"game_slug": "elden-ring-reforged"},
        name="questlog_web_err_catalog_detail",
    ),
    path(
        "soulslike/database/elden-ring-reforged/map/",
        er_err_world_map,
        {"game_slug": "elden-ring-reforged"},
        name="questlog_web_err_map",
    ),
]

api_urlpatterns = [
    path(
        "api/soulslike/err/difficulty-challenges/",
        api_sl_err_difficulty_challenges,
        name="api_sl_err_difficulty_challenges",
    ),
]

urlpatterns = [*landing_urlpatterns, *database_urlpatterns, *api_urlpatterns]
