"""Remnant II routes with their existing public identities."""

from django.urls import path

from .views import (
    api_r2_aberrations, api_r2_amulets, api_r2_archetypes,
    api_r2_armor, api_r2_bosses, api_r2_build_delete,
    api_r2_build_detail, api_r2_build_save, api_r2_builds_browse,
    api_r2_legendary_bonuses, api_r2_mods, api_r2_mutators,
    api_r2_prisms, api_r2_relic_fragments, api_r2_relics,
    api_r2_rings, api_r2_systems, api_r2_traits, api_r2_weapons,
    r2_database_detail, r2_my_builds, remnant_2_home,
)


database_urlpatterns = [
    path(
        "soulslike/database/remnant-2/<str:category>/<int:item_id>/",
        r2_database_detail,
        name="questlog_web_database_r2_detail",
    ),
]

hub_urlpatterns = [
    path("soulslike/r2/", remnant_2_home, name="questlog_web_soulslike_r2"),
    path("soulslike/r2/my-builds/", r2_my_builds, name="questlog_web_r2_my_builds"),
    path("api/r2/archetypes/", api_r2_archetypes, name="api_r2_archetypes"),
    path("api/r2/weapons/", api_r2_weapons, name="api_r2_weapons"),
    path("api/r2/bosses/", api_r2_bosses, name="api_r2_bosses"),
    path("api/r2/aberrations/", api_r2_aberrations, name="api_r2_aberrations"),
    path("api/r2/mods/", api_r2_mods, name="api_r2_mods"),
    path("api/r2/mutators/", api_r2_mutators, name="api_r2_mutators"),
    path("api/r2/armor/", api_r2_armor, name="api_r2_armor"),
    path("api/r2/rings/", api_r2_rings, name="api_r2_rings"),
    path("api/r2/amulets/", api_r2_amulets, name="api_r2_amulets"),
    path("api/r2/relics/", api_r2_relics, name="api_r2_relics"),
    path("api/r2/relic-fragments/", api_r2_relic_fragments, name="api_r2_relic_fragments"),
    path("api/r2/traits/", api_r2_traits, name="api_r2_traits"),
    path("api/r2/prisms/", api_r2_prisms, name="api_r2_prisms"),
    path("api/r2/legendary-bonuses/", api_r2_legendary_bonuses, name="api_r2_legendary_bonuses"),
    path("api/r2/systems/", api_r2_systems, name="api_r2_systems"),
    path("api/r2/builds/", api_r2_build_save, name="api_r2_build_save"),
    path("api/r2/builds/browse/", api_r2_builds_browse, name="api_r2_builds_browse"),
    path("api/r2/builds/<str:share_token>/", api_r2_build_detail, name="api_r2_build_detail"),
    path("api/r2/builds/<int:build_id>/delete/", api_r2_build_delete, name="api_r2_build_delete"),
]

urlpatterns = [*database_urlpatterns, *hub_urlpatterns]
