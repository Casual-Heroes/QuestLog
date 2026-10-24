"""Central QuestLog Labs capability policy.

Navigation is never an authorization boundary. Every Labs page and
authenticated Labs API must call this policy after authentication has resolved
``request.web_user``. Machine-facing Stream Arena scene endpoints use their
separate signed capability boundary and are intentionally outside this module.
"""

from __future__ import annotations

from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect


LABS_FEATURES = {
    "creator_os": {
        "name": "CreatorOS",
        "problem": "Help creators turn streams and ideas into repeatable work.",
        "status": "Controlled test",
        "limitations": "Available only to approved QuestLog Labs members.",
        "route_name": "questlog_web_creator_os",
        "icon": "layer-group",
        "tone": "fuchsia",
    },
    "learning_os": {
        "name": "LearningOS",
        "problem": "Help players organize deliberate learning and practice.",
        "status": "Controlled test",
        "limitations": "Available only to approved QuestLog Labs members.",
        "route_name": "questlog_web_learning_os",
        "icon": "graduation-cap",
        "tone": "indigo",
    },
    "stream_arena": {
        "name": "Stream Arena",
        "problem": "Test interactive stream encounters powered by QuestLink.",
        "status": "Controlled test",
        "limitations": "Requires an approved stream setup and supported game connection.",
        "route_name": "questlog_web_stream_arena_control",
        "icon": "tower-broadcast",
        "tone": "purple",
    },
}


def labs_user_allowed(user) -> bool:
    """Return the fail-closed base Labs decision for one QuestLog member."""
    if not user:
        return False
    if bool(getattr(user, "is_banned", False)) or bool(
        getattr(user, "is_disabled", False)
    ):
        return False
    return any(bool(getattr(user, field, False)) for field in (
        "is_vip", "is_mod", "is_admin",
    ))


def labs_feature_allowed(user, feature_key: str) -> bool:
    """Apply the base role policy plus an optional per-feature grant list."""
    if feature_key not in LABS_FEATURES or not labs_user_allowed(user):
        return False
    grants = getattr(settings, "QUESTLOG_LABS_FEATURE_GRANTS", {}) or {}
    feature_grants = grants.get(feature_key)
    if not feature_grants:
        return True
    identities = {
        str(getattr(user, "id", "")).casefold(),
        str(getattr(user, "username", "")).casefold(),
    }
    return bool(identities & {str(value).casefold() for value in feature_grants})


def labs_catalog_for(user):
    """Return only Labs experiments the member may open."""
    return [
        {"key": key, **definition}
        for key, definition in LABS_FEATURES.items()
        if labs_feature_allowed(user, key)
    ]


def labs_required(view_func):
    """Authorize the shared catalogue for any Labs-eligible member."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if labs_user_allowed(getattr(request, "web_user", None)):
            return view_func(request, *args, **kwargs)
        messages.error(request, "QuestLog Labs access is required.")
        return redirect("questlog_web_my_questlog")
    return wrapper


def labs_feature_required(feature_key: str, *, api: bool = False):
    """Authorize an already authenticated page or JSON endpoint."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if labs_feature_allowed(
                getattr(request, "web_user", None), feature_key,
            ):
                return view_func(request, *args, **kwargs)
            if api:
                return JsonResponse({
                    "ok": False,
                    "error": "QuestLog Labs access required.",
                }, status=403)
            messages.error(request, "QuestLog Labs access is required.")
            return redirect("questlog_web_my_questlog")
        return wrapper
    return decorator
