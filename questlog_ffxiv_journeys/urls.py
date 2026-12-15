from django.urls import include, path
from . import views, collections_views, milestone_views, relic_milestones, companion_tracking, presentation
from . import death_producer, duty_producer, expanded_collections, watchlist_producer
from .middleware import NATIVE_TRACKER_NAMESPACE

native_tracker_urlpatterns = [
    path(expanded_collections.STATE.lstrip('/'), expanded_collections.binding_state),
    path(expanded_collections.OBSERVATIONS.lstrip('/'), expanded_collections.observations),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/verified-collections/', expanded_collections.read),
    path(death_producer.STATE_PATH.lstrip('/'), death_producer.binding_state),
    path(death_producer.EVENTS_PATH.lstrip('/'), death_producer.events),
    path(duty_producer.STATE_PATH.lstrip('/'), duty_producer.binding_state),
    path(duty_producer.EVENTS_PATH.lstrip('/'), duty_producer.events),
    path(watchlist_producer.STATE_PATH.lstrip('/'), watchlist_producer.binding_state),
    path(watchlist_producer.SNAPSHOT_PATH.lstrip('/'), watchlist_producer.snapshots),
    path('api/v1/alfador-tracker/ffxiv/companion/journeys/<str:journey_id>/presentation/', presentation.read),
    path('api/v1/alfador-tracker/ffxiv/companion/journeys/<str:journey_id>/state/', companion_tracking.read),
    path('api/v1/alfador-tracker/ffxiv/companion/journeys/<str:journey_id>/observations/', companion_tracking.write),
    path('api/v1/alfador-tracker/ffxiv/companion/journeys/<str:journey_id>/automatic-relics/', companion_tracking.automatic_relic),
    path("api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/relic-milestones/manifest/", relic_milestones.discovery),
    path("api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/relic-milestones/", relic_milestones.read),
    path("api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/collection-milestones/manifest/", milestone_views.discover),
    path("api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/collection-milestones/", milestone_views.collection),
    path('api/v1/alfador-tracker/ffxiv/companion/collections/openapi/', collections_views.discovery),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/collections/<str:category>/', collections_views.collection),
    path('api/v1/alfador-tracker/ffxiv/manifest/', views.manifest),
    path('api/v1/alfador-tracker/ffxiv/openapi/', views.openapi),
    path('api/v1/alfador-tracker/ffxiv/planning/v1/openapi/', views.planning_openapi_v1),
    path('api/v1/alfador-tracker/ffxiv/journeys/', views.journeys),
    path('api/v1/alfador-tracker/ffxiv/links/', views.begin_link),
    path('api/v1/alfador-tracker/ffxiv/links/<str:link_id>/', views.link_status),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/', views.detail),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/plan/', views.plan),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/moments/', views.moments),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/goals/', views.goals),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/operations/<str:operation_id>/', views.operation),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/watchlist/', views.watchlist),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/control/', views.control),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/events/', views.event),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/quest-journal/', views.quest_journal),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/select-goals/', views.select_goals),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/watchlist-snapshots/', views.watch_snapshot),
]

tracker_urlpatterns = [
    path('ffxiv/companion/assets/<str:kind>/<int:identity>/', presentation.asset, name='ffxiv_companion_presentation_asset'),
    path('', include((native_tracker_urlpatterns, NATIVE_TRACKER_NAMESPACE))),
    path('alfador-tracker/ffxiv/links/<str:link_id>/', views.browser),
]

urlpatterns = [
    *tracker_urlpatterns,
    path('ffxiv/journeys/<str:journey_id>/collections/', collections_views.browser_collection),
    path('ffxiv/journeys/<str:journey_id>/', views.browser),
    path('ffxiv/journeys/', views.browser),
]
