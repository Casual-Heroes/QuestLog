from django.urls import path
from . import views
from . import repair_views

urlpatterns=[
    path('api/v1/alfador-tracker/repair-manifest/',repair_views.manifest,name='alfador_tracker_repair_manifest'),
    path('api/v1/alfador-tracker/me/builds/<str:build_id>/repair/',repair_views.dispatch,name='alfador_tracker_build_repair'),
    path('alfador-tracker/build-repair/<str:build_id>/',repair_views.browser,name='alfador_tracker_browser_repair'),
    path('api/v1/alfador-tracker/journey-manifest/',views.journey_manifest,name='alfador_tracker_journey_manifest'),
    path('api/v1/alfador-tracker/me/journeys/<str:journey_id>/lifecycle/',views.journey_lifecycle_dispatch,name='alfador_tracker_journey_lifecycle'),
    path('alfador-tracker/authorize/',views.authorize,name='alfador_tracker_authorize'),
    path('alfador-tracker/devices/',views.devices,name='alfador_tracker_devices'),
    path('api/v1/alfador-tracker/manifest/',views.manifest,name='alfador_tracker_manifest'),
    path('api/v1/alfador-tracker/editor-manifest/',views.editor_manifest,name='alfador_tracker_editor_manifest'),
    path('api/v1/alfador-tracker/openapi/',views.openapi_document,name='alfador_tracker_openapi'),
    path('api/v1/alfador-tracker/token/',views.token,name='alfador_tracker_token'),
    path('api/v1/alfador-tracker/revoke/',views.revoke,name='alfador_tracker_revoke'),
    path('api/v1/alfador-tracker/me/profile/',views.profile,name='alfador_tracker_profile'),
    path('api/v1/alfador-tracker/me/builds/',views.builds,name='alfador_tracker_builds'),
    path('api/v1/alfador-tracker/me/builds/<str:build_id>/',views.build,name='alfador_tracker_build'),
    path('api/v1/alfador-tracker/me/builds/<str:build_id>/editor/',views.build_editor,name='alfador_tracker_build_editor'),
    path('api/v1/alfador-tracker/me/builds/<str:build_id>/save/',views.build_update,name='alfador_tracker_build_update'),
    path('api/v1/alfador-tracker/catalog/',views.catalog,name='alfador_tracker_catalog'),
    path('api/v1/alfador-tracker/me/journeys/',views.journeys,name='alfador_tracker_journeys'),
    path('api/v1/alfador-tracker/me/journeys/<str:journey_id>/',views.journey,name='alfador_tracker_journey'),
    path('api/v1/alfador-tracker/me/journeys/<str:journey_id>/bosses/',views.bosses,name='alfador_tracker_bosses'),
]
