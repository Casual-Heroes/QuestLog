"""App-owned delegates for LFG administration."""

from functools import wraps

from app.questlog_web import views_admin as legacy_views


def _delegate(target):
    @wraps(target)
    def delegated(*args, **kwargs):
        return target(*args, **kwargs)

    delegated.__module__ = __name__
    return delegated


api_admin_lfg_games = _delegate(legacy_views.api_admin_lfg_games)
api_admin_lfg_game_detail = _delegate(legacy_views.api_admin_lfg_game_detail)
