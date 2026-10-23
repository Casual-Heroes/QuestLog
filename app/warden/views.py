"""Warden Discord dashboard view ownership boundary.

The established dashboard implementation remains callable through the root
compatibility module while the Warden app owns the current dashboard routes.
Keeping these delegates explicit preserves every decorated authorization and
rate-limit boundary during the structural extraction.
"""

from functools import wraps

from app import views as legacy_views
from app.fluxer_guild import views as shared_dashboard_views


def _delegate(target):
    @wraps(target)
    def delegated(*args, **kwargs):
        return target(*args, **kwargs)

    delegated.__module__ = __name__
    return delegated


questlog_dashboard = _delegate(legacy_views.questlog_dashboard)
guild_dashboard = _delegate(legacy_views.guild_dashboard)
guild_xp = _delegate(legacy_views.guild_xp)
guild_welcome = _delegate(legacy_views.guild_welcome)
guild_levelup = _delegate(legacy_views.guild_levelup)
guild_moderation = _delegate(legacy_views.guild_moderation)
guild_moderation_settings = _delegate(legacy_views.guild_moderation_settings)
guild_roles = _delegate(legacy_views.guild_roles)
guild_reaction_roles = _delegate(legacy_views.guild_reaction_roles)
guild_verification = _delegate(legacy_views.guild_verification)
guild_raffles = _delegate(legacy_views.guild_raffles)
guild_raffle_browser = _delegate(legacy_views.guild_raffle_browser)
guild_audit_logs = _delegate(legacy_views.guild_audit_logs)
guild_templates = _delegate(legacy_views.guild_templates)
guild_messages = _delegate(legacy_views.guild_messages)
guild_settings = _delegate(legacy_views.guild_settings)
guild_rss_feeds = _delegate(legacy_views.guild_rss_feeds)
guild_rss_articles = _delegate(legacy_views.guild_rss_articles)
guild_lfg = _delegate(legacy_views.guild_lfg)
guild_lfg_browser = _delegate(legacy_views.guild_lfg_browser)
guild_attendance = _delegate(legacy_views.guild_attendance)
guild_lfg_calendar = _delegate(legacy_views.guild_lfg_calendar)
guild_trackers = _delegate(legacy_views.guild_trackers)
guild_discovery = _delegate(legacy_views.guild_discovery)
guild_leaderboards = _delegate(legacy_views.guild_leaderboards)
member_profile = _delegate(legacy_views.member_profile)
flair_management = _delegate(legacy_views.flair_management)
guild_featured_creators = _delegate(legacy_views.guild_featured_creators)
guild_bridge = _delegate(legacy_views.guild_bridge)
guild_spotlight = _delegate(legacy_views.guild_spotlight)
api_discord_guild_bridges = _delegate(legacy_views.api_discord_guild_bridges)
api_discord_guild_bridge_detail = _delegate(
    legacy_views.api_discord_guild_bridge_detail
)

discord_guild_live_alerts = _delegate(
    shared_dashboard_views.discord_guild_live_alerts
)
api_discord_guild_streamer_subs = _delegate(
    shared_dashboard_views.api_discord_guild_streamer_subs
)
api_discord_guild_streamer_sub_detail = _delegate(
    shared_dashboard_views.api_discord_guild_streamer_sub_detail
)
