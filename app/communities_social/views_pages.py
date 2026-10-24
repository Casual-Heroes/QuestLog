"""App-owned delegates for community and social directory pages."""

from functools import wraps

from app.questlog_web import views_pages as legacy_views


def _delegate(target):
    @wraps(target)
    def delegated(*args, **kwargs):
        return target(*args, **kwargs)

    delegated.__module__ = __name__
    return delegated


network = _delegate(legacy_views.network)
network_leaderboard = _delegate(legacy_views.network_leaderboard)
creators = _delegate(legacy_views.creators)
creator_profile = _delegate(legacy_views.creator_profile)
gamers = _delegate(legacy_views.gamers)
communities = _delegate(legacy_views.communities)
community_register = _delegate(legacy_views.community_register)
community_detail = _delegate(legacy_views.community_detail)
community_detail_slug = _delegate(legacy_views.community_detail_slug)
community_guidelines = _delegate(legacy_views.community_guidelines)
profile = _delegate(legacy_views.profile)
profile_edit = _delegate(legacy_views.profile_edit)
creator_register = _delegate(legacy_views.creator_register)
