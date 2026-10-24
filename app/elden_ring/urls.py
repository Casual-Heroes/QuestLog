"""Vanilla Elden Ring routes with their existing public identities."""

from django.urls import path

from app.questlog_web.soulslike_database_release import soulslike_database
from app.questlog_web.views_er_err_catalog import er_err_catalog_detail
from app.questlog_web.views_pages import er_err_world_map

from .views import elden_ring_home, elden_ring_spell_detail


landing_urlpatterns = [
    path(
        "soulslike/elden-ring/",
        elden_ring_home,
        name="questlog_web_soulslike_elden_ring",
    ),
]

database_urlpatterns = [
    path(
        "soulslike/database/elden-ring/",
        soulslike_database,
        {"game_slug": "elden-ring"},
        name="questlog_web_database_elden_ring",
    ),
    path(
        "soulslike/database/elden-ring/spells/<int:spell_id>/",
        elden_ring_spell_detail,
        name="questlog_web_er_spell_detail",
    ),
    path(
        "soulslike/database/elden-ring/<slug:entity_type>/<str:route_key>/",
        er_err_catalog_detail,
        {"game_slug": "elden-ring"},
        name="questlog_web_er_catalog_detail",
    ),
    path(
        "soulslike/database/elden-ring/map/",
        er_err_world_map,
        {"game_slug": "elden-ring"},
        name="questlog_web_er_map",
    ),
]

urlpatterns = [*landing_urlpatterns, *database_urlpatterns]
