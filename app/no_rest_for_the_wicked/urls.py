from django.shortcuts import redirect
from django.urls import path

from app.questlog_web.soulslike_database_release import soulslike_database
from app.questlog_web.views_soulslike_data import (
    api_nrftw_entity_media,
    api_nrftw_item_media,
    api_nrftw_world_media,
)

from .views import (
    api_nrftw_build_archive,
    api_nrftw_build_delete,
    api_nrftw_build_detail,
    api_nrftw_build_revisions,
    api_nrftw_builder_calculate,
    api_nrftw_builder_catalog,
    api_nrftw_builds,
    api_nrftw_weapon_progression,
    nrftw_armor,
    nrftw_boss_detail,
    nrftw_bosses,
    nrftw_builder,
    nrftw_gems,
    nrftw_item_detail,
    nrftw_items,
    nrftw_quivers,
    nrftw_rings,
    nrftw_runes,
    nrftw_weapons,
    nrftw_world,
    soulslike_nrftw_home,
)


landing_urlpatterns = [
    path("soulslike/nrftw/", soulslike_nrftw_home, name="questlog_web_soulslike_wicked"),
    path("soulslike/nrftw/builder/", nrftw_builder, name="questlog_web_nrftw_builder"),
    path("soulslike/nrftw/items/", nrftw_items, name="questlog_web_nrftw_items"),
    path("soulslike/nrftw/items/<slug:item_slug>/", nrftw_item_detail, name="questlog_web_nrftw_item_detail"),
    path("soulslike/nrftw/weapons/", nrftw_weapons, name="questlog_web_nrftw_weapons"),
    path("soulslike/nrftw/armor/", nrftw_armor, name="questlog_web_nrftw_armor"),
    path("soulslike/nrftw/rings/", nrftw_rings, name="questlog_web_nrftw_rings"),
    path("soulslike/nrftw/quivers/", nrftw_quivers, name="questlog_web_nrftw_quivers"),
    path("soulslike/nrftw/runes/", nrftw_runes, name="questlog_web_nrftw_runes"),
    path("soulslike/nrftw/gems/", nrftw_gems, name="questlog_web_nrftw_gems"),
    path("soulslike/nrftw/world/", nrftw_world, name="questlog_web_nrftw_world"),
    path("soulslike/nrftw/world/<slug:domain>/", nrftw_world, name="questlog_web_nrftw_world_domain"),
    path("soulslike/nrftw/bosses/", nrftw_bosses, name="questlog_web_nrftw_bosses"),
    path("soulslike/nrftw/bosses/<slug:boss_slug>/", nrftw_boss_detail, name="questlog_web_nrftw_boss_detail"),
    path("soulslike/nrftw/data/", lambda request: redirect("/soulslike/database/no-rest-for-the-wicked/?category=patches", permanent=True), name="questlog_web_nrftw_data"),
    path("soulslike/no-rest-for-the-wicked/", lambda request: redirect("questlog_web_soulslike_wicked", permanent=True), name="questlog_web_soulslike_wicked_legacy_redirect"),
]

api_urlpatterns = [
    path("api/soulslike/data/nrftw-media/<str:revision>/items/<str:item_id>.png", api_nrftw_item_media, name="api_nrftw_item_media"),
    path("api/soulslike/data/nrftw-entity-media/<str:revision>/<slug:asset_slug>.png", api_nrftw_entity_media, name="api_nrftw_entity_media"),
    path("api/soulslike/data/nrftw-world-media/<str:revision>/<slug:category>/<str:record_id>.png", api_nrftw_world_media, name="api_nrftw_world_media"),
    path("api/soulslike/nrftw/builder/catalog/", api_nrftw_builder_catalog, name="api_nrftw_builder_catalog"),
    path("api/soulslike/nrftw/builder/calculate/", api_nrftw_builder_calculate, name="api_nrftw_builder_calculate"),
    path("api/soulslike/nrftw/builder/weapons/<str:item_id>/", api_nrftw_weapon_progression, name="api_nrftw_weapon_progression"),
    path("api/soulslike/nrftw/builds/", api_nrftw_builds, name="api_nrftw_builds"),
    path("api/soulslike/nrftw/builds/<str:share_token>/revisions/", api_nrftw_build_revisions, name="api_nrftw_build_revisions"),
    path("api/soulslike/nrftw/builds/<str:share_token>/", api_nrftw_build_detail, name="api_nrftw_build_detail"),
    path("api/soulslike/nrftw/builds/<int:build_id>/archive/", api_nrftw_build_archive, name="api_nrftw_build_archive"),
    path("api/soulslike/nrftw/builds/<int:build_id>/delete/", api_nrftw_build_delete, name="api_nrftw_build_delete"),
]

database_detail_urlpatterns = [
    path("soulslike/database/no-rest-for-the-wicked/items/<slug:item_slug>/", nrftw_item_detail, name="questlog_web_database_nrftw_item_detail"),
    path("soulslike/database/no-rest-for-the-wicked/bosses/<slug:boss_slug>/", nrftw_boss_detail, name="questlog_web_database_nrftw_boss_detail"),
]

database_root_urlpatterns = [
    path("soulslike/database/no-rest-for-the-wicked/", soulslike_database, {"game_slug": "no-rest-for-the-wicked"}, name="questlog_web_database_nrftw"),
]
