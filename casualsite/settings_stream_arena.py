"""Minimal production settings for the isolated stream-arena API sidecar."""

from .settings import *  # noqa: F401,F403


ROOT_URLCONF = "casualsite.stream_arena_urls"
WSGI_APPLICATION = "casualsite.wsgi_stream_arena.application"
CSRF_FAILURE_VIEW = "django.views.csrf.csrf_failure"

# The arena uses SQLAlchemy directly and renders no templates. Keeping the app
# registry and middleware narrow prevents unrelated in-progress site modules
# from loading when this sidecar starts.
INSTALLED_APPS = []
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]
