"""App-owned delegate for trusted LFG delivery operations."""

from functools import wraps

from app.questlog_web import views_internal as legacy_views


def _delegate(target):
    @wraps(target)
    def delegated(*args, **kwargs):
        return target(*args, **kwargs)

    delegated.__module__ = __name__
    return delegated


api_internal_broadcast_lfg = _delegate(legacy_views.api_internal_broadcast_lfg)
