"""One-way storage helpers for legacy desktop listener credentials."""

import hashlib

from django.core.cache import cache


_ISSUED_KEY_CACHE_PREFIX = "listener-auth-issued-key:"


def hash_listener_secret(value):
    """Return the fixed-width lookup digest stored in ``web_users``."""
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def remember_issued_api_key(auth_code, api_key, timeout=60):
    cache.set(
        _ISSUED_KEY_CACHE_PREFIX + hash_listener_secret(auth_code),
        str(api_key),
        timeout=timeout,
    )


def consume_issued_api_key(auth_code):
    cache_key = _ISSUED_KEY_CACHE_PREFIX + hash_listener_secret(auth_code)
    api_key = cache.get(cache_key)
    cache.delete(cache_key)
    return api_key
