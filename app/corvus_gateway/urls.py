from django.urls import path

from . import views


urlpatterns = [
    path("api/v1/corvus/manifest/", views.manifest, name="corvus_manifest"),
    path("api/v1/corvus/games/", views.games, name="corvus_games"),
    path("api/v1/corvus/games/<str:game>/search/", views.game_search, name="corvus_game_search"),
    path("api/v1/corvus/games/<str:game>/records/", views.game_records, name="corvus_game_records"),
    path("api/v1/corvus/me/", views.me, name="corvus_me"),
    path("api/v1/corvus/me/<str:resource>/", views.owned_resource, name="corvus_owned_resource"),
]
