from django.urls import path

from app.questlog_web.views_stream_arena import (
    api_stream_arena_command,
    api_stream_arena_events,
    api_stream_arena_scene_mode,
    api_stream_arena_session,
    api_stream_arena_twitch_eventsub,
)


urlpatterns = [
    path(
        "api/stream/v1/sessions/<str:public_id>/",
        api_stream_arena_session,
    ),
    path(
        "api/stream/v1/sessions/<str:public_id>/events/",
        api_stream_arena_events,
    ),
    path(
        "api/stream/v1/sessions/<str:public_id>/scene-mode/",
        api_stream_arena_scene_mode,
    ),
    path(
        "api/stream/v1/sessions/<str:public_id>/commands/",
        api_stream_arena_command,
    ),
    path(
        "api/stream/v1/twitch/eventsub/",
        api_stream_arena_twitch_eventsub,
    ),
]
