from django.urls import path

from .views import (
    api_build_delete, api_build_save, api_record, api_search, build_planner,
    catalog_detail, catalog_index, wiki_home, wiki_search, world_map,
)


urlpatterns = [
    path("survival/enshrouded/builder/", build_planner, name="enshrouded_builder"),
    path("survival/enshrouded/wiki/", wiki_home, name="enshrouded_wiki_home"),
    path("survival/enshrouded/wiki/search/", wiki_search, name="enshrouded_wiki_search"),
    path("survival/enshrouded/map/", world_map, name="enshrouded_world_map"),
    path("survival/enshrouded/wiki/<slug:category>/", catalog_index, name="enshrouded_catalog_index"),
    path("survival/enshrouded/wiki/<slug:category>/<slug:route_key>/", catalog_detail, name="enshrouded_catalog_detail"),
    path("api/survival/enshrouded/search/", api_search, name="api_enshrouded_search"),
    path("api/survival/enshrouded/builds/save/", api_build_save, name="api_enshrouded_build_save"),
    path("api/survival/enshrouded/builds/<int:build_id>/delete/", api_build_delete, name="api_enshrouded_build_delete"),
    path("api/survival/enshrouded/<slug:category>/<slug:route_key>/", api_record, name="api_enshrouded_record"),
]
