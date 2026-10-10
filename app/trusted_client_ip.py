"""Canonical client address supplied by QuestLog's trusted reverse proxy."""


def trusted_client_ip(request, default=""):
    """Return nginx's validated address, falling back for direct/test calls."""
    return str(
        request.META.get("HTTP_X_REAL_IP")
        or request.META.get("HTTP_X_QUESTLOG_CLIENT_IP")
        or request.META.get("REMOTE_ADDR")
        or default
    ).strip()
