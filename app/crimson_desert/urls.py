from django.urls import path

from .views import (
    crimson_desert_build_delete,
    crimson_desert_build_detail,
    crimson_desert_build_save,
    crimson_desert_builder,
    crimson_desert_builder_catalog,
    crimson_desert_database,
    crimson_desert_item_detail,
    crimson_desert_home,
    crimson_desert_my_builds,
)


landing_urlpatterns = [
    path("soulslike/crimson-desert/", crimson_desert_home, name="questlog_web_soulslike_crimson_desert"),
    path("soulslike/crimson-desert/builder/", crimson_desert_builder, name="questlog_web_crimson_desert_builder"),
    path("soulslike/crimson-desert/builds/", crimson_desert_my_builds, name="questlog_web_crimson_desert_builds"),
    path("soulslike/crimson-desert/builds/<str:share_token>/", crimson_desert_build_detail, name="questlog_web_crimson_desert_build_detail"),
]

database_urlpatterns = [
    path("soulslike/database/crimson-desert/", crimson_desert_database, name="questlog_web_database_crimson_desert"),
    path("soulslike/database/crimson-desert/<slug:category>/<str:item_id>/", crimson_desert_item_detail, name="questlog_web_database_crimson_desert_item"),
    path("soulslike/database/crimson-desert/<slug:category>/", crimson_desert_database, name="questlog_web_database_crimson_desert_category"),
]

api_urlpatterns = [
    path("api/soulslike/crimson-desert/builder/catalog/", crimson_desert_builder_catalog, name="api_crimson_desert_builder_catalog"),
    path("api/soulslike/crimson-desert/builds/save/", crimson_desert_build_save, name="api_crimson_desert_build_save"),
    path("api/soulslike/crimson-desert/builds/<int:build_id>/delete/", crimson_desert_build_delete, name="api_crimson_desert_build_delete"),
]
