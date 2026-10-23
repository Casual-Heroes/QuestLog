"""Dragon's Dogma 2 routes with their existing public identities."""

from django.urls import path

from .views import (
    api_dd2_build_delete,
    api_dd2_build_save,
    api_dd2_build_stats,
    api_dd2_builder_catalog,
    api_dd2_enemy_embed,
    api_dd2_enemy_map_image,
    api_dd2_map_focus,
    api_dd2_map_metadata,
    api_dd2_map_placements,
    api_dd2_matchup,
    api_dd2_record_embed,
    api_dd2_universal_embed,
    api_game_wiki_asset,
    api_game_wiki_search,
    dragons_dogma_2_home,
    game_wiki_entity_detail,
    game_wiki_entity_index,
    game_wiki_home,
    game_wiki_map,
    game_wiki_player_action,
    game_wiki_search,
    game_wiki_spoiler_preference,
)


landing_urlpatterns = [
    path(
        "soulslike/dragons-dogma-2/",
        dragons_dogma_2_home,
        name="questlog_web_soulslike_dragons_dogma_2",
    ),
]

database_urlpatterns = [
    path(
        "soulslike/database/dragons-dogma-2/",
        game_wiki_home,
        {"game_slug": "dragons-dogma-2"},
        name="questlog_web_database_dragons_dogma_2",
    ),
    path("soulslike/database/<slug:game_slug>/map/", game_wiki_map, name="questlog_web_wiki_map"),
    path("soulslike/database/<slug:game_slug>/spoilers/", game_wiki_spoiler_preference, name="questlog_web_wiki_spoilers"),
    path("soulslike/database/<slug:game_slug>/search/", game_wiki_search, name="questlog_web_wiki_search"),
    path("soulslike/database/<slug:game_slug>/<slug:entity_type>/<str:route_key>/progress/", game_wiki_player_action, name="questlog_web_wiki_player_action"),
    path("soulslike/database/<slug:game_slug>/<slug:entity_type>/<str:route_key>/", game_wiki_entity_detail, name="questlog_web_wiki_entity_detail"),
    path("soulslike/database/<slug:game_slug>/<slug:entity_type>/", game_wiki_entity_index, name="questlog_web_wiki_entity_index"),
    path("soulslike/database/<slug:game_slug>/", game_wiki_home, name="questlog_web_wiki_home"),
]

api_urlpatterns = [
    path("api/soulslike/wiki/<str:game_id>/search/", api_game_wiki_search, name="api_game_wiki_search"),
    path("api/soulslike/wiki/<str:game_id>/assets/<path:asset_key>/", api_game_wiki_asset, name="api_game_wiki_asset"),
    path("api/soulslike/dragons-dogma-2/map/metadata/", api_dd2_map_metadata, name="api_dd2_map_metadata"),
    path("api/soulslike/dragons-dogma-2/map/placements/", api_dd2_map_placements, name="api_dd2_map_placements"),
    path("api/soulslike/dragons-dogma-2/map/focus/", api_dd2_map_focus, name="api_dd2_map_focus"),
    path("api/soulslike/dragons-dogma-2/enemy/", api_dd2_enemy_embed, name="api_dd2_enemy_embed"),
    path("api/soulslike/dragons-dogma-2/lookup/", api_dd2_universal_embed, name="api_dd2_universal_embed"),
    path("api/soulslike/dragons-dogma-2/embed/<slug:category>/", api_dd2_record_embed, name="api_dd2_record_embed"),
    path("api/soulslike/dragons-dogma-2/enemy/<slug:entity_type>/<str:route_key>/map.png", api_dd2_enemy_map_image, name="api_dd2_enemy_map_image"),
    path("api/soulslike/dragons-dogma-2/builder/catalog/", api_dd2_builder_catalog, name="api_dd2_builder_catalog"),
    path("api/soulslike/dragons-dogma-2/builder/stats/", api_dd2_build_stats, name="api_dd2_build_stats"),
    path("api/soulslike/dragons-dogma-2/matchup/", api_dd2_matchup, name="api_dd2_matchup"),
    path("api/soulslike/dragons-dogma-2/builds/save/", api_dd2_build_save, name="api_dd2_build_save"),
    path("api/soulslike/dragons-dogma-2/builds/<int:build_id>/delete/", api_dd2_build_delete, name="api_dd2_build_delete"),
]

urlpatterns = [*landing_urlpatterns, *database_urlpatterns, *api_urlpatterns]
