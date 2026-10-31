from django.urls import path

from . import views


urlpatterns = [
    path("api/v1/corvus/manifest/", views.manifest, name="corvus_manifest"),
    path("api/v1/corvus/games/", views.games, name="corvus_games"),
    path("api/v1/corvus/knowledge/", views.knowledge, name="corvus_knowledge"),
    path("api/v1/corvus/err/manifest/", views.err_manifest, name="corvus_err_manifest"),
    path("api/v1/corvus/err/<slug:domain>/", views.err_domain, name="corvus_err_domain"),
    path("api/v1/corvus/games/<str:game>/categories/", views.game_categories, name="corvus_game_categories"),
    path("api/v1/corvus/games/<str:game>/search/", views.game_search, name="corvus_game_search"),
    path("api/v1/corvus/games/<str:game>/records/", views.game_records, name="corvus_game_records"),
    path("api/v1/corvus/games/<str:game>/records/<str:record_id>/", views.game_record, name="corvus_game_record"),
    path("api/v1/corvus/me/", views.me, name="corvus_me"),
    path(
        "api/v1/corvus/me/builds/<str:game>/<int:build_id>/analysis/",
        views.build_analysis_saved,
        name="corvus_build_analysis_saved",
    ),
    path(
        "api/v1/corvus/build-analysis/",
        views.build_analysis,
        name="corvus_build_analysis",
    ),
    path(
        "api/v1/corvus/build-compare/",
        views.build_compare,
        name="corvus_build_compare",
    ),
    path(
        "api/v1/corvus/boss-matchup/",
        views.boss_matchup,
        name="corvus_boss_matchup",
    ),
    path(
        "api/v1/corvus/boss-compare/",
        views.boss_compare,
        name="corvus_boss_compare",
    ),
    path(
        "api/v1/corvus/weapon-rankings/",
        views.weapon_rankings_view,
        name="corvus_weapon_rankings",
    ),
    path(
        "api/v1/corvus/weapon-compare/",
        views.weapon_compare,
        name="corvus_weapon_compare",
    ),
    path(
        "api/v1/corvus/catalyst-rankings/",
        views.catalyst_rankings_view,
        name="corvus_catalyst_rankings",
    ),
    path(
        "api/v1/corvus/spell-compare/",
        views.spell_compare,
        name="corvus_spell_compare",
    ),
    path(
        "api/v1/corvus/build-audit/",
        views.build_audit,
        name="corvus_build_audit",
    ),
    path(
        "api/v1/corvus/build-audit-compare/",
        views.build_audit_compare,
        name="corvus_build_audit_compare",
    ),
    path("api/v1/corvus/me/<str:resource>/", views.owned_resource, name="corvus_owned_resource"),
]
