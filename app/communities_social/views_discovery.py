"""App-owned delegates for community discovery APIs.

Discovery remains a shared service while its community endpoints are routed
through this application boundary.
"""

from functools import wraps

from app.questlog_web import views_discovery as legacy_views


def _delegate(target):
    @wraps(target)
    def delegated(*args, **kwargs):
        return target(*args, **kwargs)

    delegated.__module__ = __name__
    return delegated


api_communities = _delegate(legacy_views.api_communities)
api_community_detail = _delegate(legacy_views.api_community_detail)
api_community_wall = _delegate(legacy_views.api_community_wall)
api_community_post_action = _delegate(legacy_views.api_community_post_action)
api_community_members_list = _delegate(legacy_views.api_community_members_list)
api_community_membership = _delegate(legacy_views.api_community_membership)
api_community_events = _delegate(legacy_views.api_community_events)
api_community_event_rsvp = _delegate(legacy_views.api_community_event_rsvp)
api_community_integrations = _delegate(legacy_views.api_community_integrations)
api_community_lfg_delivery_status = _delegate(
    legacy_views.api_community_lfg_delivery_status
)
api_community_lfg_schemas = _delegate(legacy_views.api_community_lfg_schemas)
api_community_connections = _delegate(legacy_views.api_community_connections)
api_community_network_feed = _delegate(legacy_views.api_community_network_feed)
api_community_search = _delegate(legacy_views.api_community_search)
api_community_leave_network = _delegate(legacy_views.api_community_leave_network)
api_community_rejoin_network = _delegate(legacy_views.api_community_rejoin_network)
api_community_set_primary = _delegate(legacy_views.api_community_set_primary)
api_creators = _delegate(legacy_views.api_creators)
api_gamers = _delegate(legacy_views.api_gamers)
