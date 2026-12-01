from django.shortcuts import redirect
from django.urls import path

from app.questlog_web.soulslike_database_release import soulslike_database

from .views import (
    mortal_shell_2_boss_detail,
    mortal_shell_2_bosses,
    mortal_shell_2_catalog_detail,
    mortal_shell_2_build_delete,
    mortal_shell_2_build_detail,
    mortal_shell_2_builder_legacy_redirect,
    mortal_shell_2_data,
    mortal_shell_2_items,
    mortal_shell_2_matchup_preview,
    mortal_shell_2_my_builds,
    mortal_shell_2_shells,
    mortal_shell_2_tarstones,
    mortal_shell_2_weapon_detail,
    mortal_shell_2_weapons,
    soulslike_mortal_shell_2_home,
)


landing_urlpatterns = [
    path("soulslike/mortal-shell-2/", soulslike_mortal_shell_2_home, name="questlog_web_soulslike_mortal_shell_2"),
    path("soulslike/mortal-shell-2/weapons/", mortal_shell_2_weapons, name="questlog_web_ms2_weapons"),
    path("soulslike/mortal-shell-2/weapons/<str:weapon_id>/", mortal_shell_2_weapon_detail, name="questlog_web_ms2_weapon_detail"),
    path("soulslike/mortal-shell-2/bosses/", mortal_shell_2_bosses, name="questlog_web_ms2_bosses"),
    path("soulslike/mortal-shell-2/bosses/<str:source_id>/", mortal_shell_2_boss_detail, name="questlog_web_ms2_boss_detail"),
    path("soulslike/mortal-shell-2/shells/", mortal_shell_2_shells, name="questlog_web_ms2_shells"),
    path("soulslike/mortal-shell-2/shells/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "shells"}, name="questlog_web_ms2_shell_detail"),
    path("soulslike/mortal-shell-2/tarstones/", mortal_shell_2_tarstones, name="questlog_web_ms2_tarstones"),
    path("soulslike/mortal-shell-2/tarstones/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "tarstones"}, name="questlog_web_ms2_tarstone_detail"),
    path("soulslike/mortal-shell-2/items/", mortal_shell_2_items, name="questlog_web_ms2_items"),
    path("soulslike/mortal-shell-2/pickups/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "pickups"}, name="questlog_web_ms2_pickup_detail"),
    path("soulslike/mortal-shell-2/seals/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "seals"}, name="questlog_web_ms2_seal_detail"),
    path("soulslike/mortal-shell-2/items/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "items"}, name="questlog_web_ms2_item_detail"),
    path("soulslike/mortal-shell-2/data/", mortal_shell_2_data, name="questlog_web_ms2_data"),
    path("soulslike/mortal-shell-2/builder/", mortal_shell_2_builder_legacy_redirect, name="questlog_web_ms2_builder_legacy"),
    path("soulslike/mortal-shell-2/builds/", mortal_shell_2_my_builds, name="questlog_web_ms2_builds"),
    path("soulslike/mortal-shell-2/builds/<str:share_token>/", mortal_shell_2_build_detail, name="questlog_web_ms2_build_detail"),
    path(
        "soulslike/mortal-shell-ii/",
        lambda request: redirect("questlog_web_soulslike_mortal_shell_2", permanent=True),
        name="questlog_web_soulslike_mortal_shell_2_legacy_redirect",
    ),
]

api_urlpatterns = [
    path("api/soulslike/mortal-shell-2/matchup-preview/", mortal_shell_2_matchup_preview, name="questlog_web_ms2_matchup_preview"),
    path("api/soulslike/mortal-shell-2/builds/<int:build_id>/delete/", mortal_shell_2_build_delete, name="questlog_web_ms2_build_delete"),
]

database_urlpatterns = [
    path("soulslike/database/mortal-shell-2/shells/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "shells"}, name="questlog_web_database_ms2_shell_detail"),
    path("soulslike/database/mortal-shell-2/tarstones/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "tarstones"}, name="questlog_web_database_ms2_tarstone_detail"),
    path("soulslike/database/mortal-shell-2/pickups/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "pickups"}, name="questlog_web_database_ms2_pickup_detail"),
    path("soulslike/database/mortal-shell-2/seals/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "seals"}, name="questlog_web_database_ms2_seal_detail"),
    path("soulslike/database/mortal-shell-2/items/<str:source_id>/", mortal_shell_2_catalog_detail, {"category": "items"}, name="questlog_web_database_ms2_item_detail"),
    path("soulslike/database/mortal-shell-2/", soulslike_database, {"game_slug": "mortal-shell-2"}, name="questlog_web_database_ms2"),
]
