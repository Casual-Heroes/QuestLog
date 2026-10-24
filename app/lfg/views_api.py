"""App-owned delegates for the browser-facing LFG API."""

from functools import wraps

from app.questlog_web import views_discovery as legacy_views


def _delegate(target):
    @wraps(target)
    def delegated(*args, **kwargs):
        return target(*args, **kwargs)

    delegated.__module__ = __name__
    return delegated


api_lfg_list = _delegate(legacy_views.api_lfg_list)
api_lfg_detail = _delegate(legacy_views.api_lfg_detail)
api_lfg_status = _delegate(legacy_views.api_lfg_status)
api_lfg_repost_feed = _delegate(legacy_views.api_lfg_repost_feed)
api_lfg_group_wall = _delegate(legacy_views.api_lfg_group_wall)
api_lfg_group_post_action = _delegate(legacy_views.api_lfg_group_post_action)
api_lfg_broadcast_network = _delegate(legacy_views.api_lfg_broadcast_network)
api_lfg_community_guilds = _delegate(legacy_views.api_lfg_community_guilds)
api_lfg_fluxer_edit = _delegate(legacy_views.api_lfg_fluxer_edit)
api_lfg_fluxer_close = _delegate(legacy_views.api_lfg_fluxer_close)
api_lfg_fluxer_mark_full = _delegate(legacy_views.api_lfg_fluxer_mark_full)
api_lfg_fluxer_guild_close = _delegate(legacy_views.api_lfg_fluxer_guild_close)
api_lfg_fluxer_guild_edit = _delegate(legacy_views.api_lfg_fluxer_guild_edit)
api_lfg_fluxer_guild_update_member = _delegate(
    legacy_views.api_lfg_fluxer_guild_update_member
)
api_lfg_fluxer_guild_reopen = _delegate(legacy_views.api_lfg_fluxer_guild_reopen)
api_lfg_fluxer_guild_my_closed = _delegate(
    legacy_views.api_lfg_fluxer_guild_my_closed
)
api_lfg_fluxer_guild_join = _delegate(legacy_views.api_lfg_fluxer_guild_join)
api_lfg_fluxer_guild_leave = _delegate(legacy_views.api_lfg_fluxer_guild_leave)
api_community_lfg_delivery_status = _delegate(
    legacy_views.api_community_lfg_delivery_status
)
api_community_lfg_schemas = _delegate(legacy_views.api_community_lfg_schemas)
api_lfg_resolved_schema = _delegate(legacy_views.api_lfg_resolved_schema)
