from django.urls import path
from . import views

urlpatterns = [
    path('api/v1/alfador-tracker/ffxiv/manifest/', views.manifest),
    path('api/v1/alfador-tracker/ffxiv/openapi/', views.openapi),
    path('api/v1/alfador-tracker/ffxiv/journeys/', views.journeys),
    path('api/v1/alfador-tracker/ffxiv/links/', views.begin_link),
    path('api/v1/alfador-tracker/ffxiv/links/<str:link_id>/', views.link_status),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/', views.detail),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/goals/', views.goals),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/operations/<str:operation_id>/', views.operation),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/watchlist/', views.watchlist),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/control/', views.control),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/events/', views.event),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/select-goals/', views.select_goals),
    path('api/v1/alfador-tracker/ffxiv/journeys/<str:journey_id>/watchlist-snapshots/', views.watch_snapshot),
    path('alfador-tracker/ffxiv/links/<str:link_id>/', views.browser),
    path('ffxiv/journeys/<str:journey_id>/', views.browser),
    path('ffxiv/journeys/', views.browser),
]
