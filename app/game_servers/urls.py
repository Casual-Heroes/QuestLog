from django.shortcuts import redirect
from django.urls import path

from .hosted_views import (
    api_gameservers_discover_strip,
    api_gameservers_status,
    game_servers_ql,
)


hosted_urlpatterns = [
    path("hosted-games/", game_servers_ql, name="questlog_web_gameservers"),
    path("gameservers/", lambda request: redirect("/hosted-games/", permanent=True), name="questlog_web_gameservers_legacy_redirect"),
]

api_urlpatterns = [
    path("api/gameservers/status/", api_gameservers_status, name="api_gameservers_status"),
    path("api/gameservers/discover-strip/", api_gameservers_discover_strip, name="api_gameservers_discover_strip"),
]
