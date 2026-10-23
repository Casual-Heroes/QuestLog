"""Current Warden Discord dashboard routes with stable public identities."""

from django.urls import path

from . import views


_ROUTE_SPECS = (
    ("dashboard/discord/", "questlog_dashboard", "ql_discord_dashboard"),
    ("dashboard/discord/<str:guild_id>/", "guild_dashboard", "ql_discord_guild_dashboard"),
    ("dashboard/discord/<str:guild_id>/xp/", "guild_xp", "ql_discord_guild_xp"),
    ("dashboard/discord/<str:guild_id>/welcome/", "guild_welcome", "ql_discord_guild_welcome"),
    ("dashboard/discord/<str:guild_id>/levelup/", "guild_levelup", "ql_discord_guild_levelup"),
    ("dashboard/discord/<str:guild_id>/moderation/", "guild_moderation", "ql_discord_guild_moderation"),
    ("dashboard/discord/<str:guild_id>/moderation/settings/", "guild_moderation_settings", "ql_discord_guild_moderation_settings"),
    ("dashboard/discord/<str:guild_id>/roles/", "guild_roles", "ql_discord_guild_roles"),
    ("dashboard/discord/<str:guild_id>/reaction-roles/", "guild_reaction_roles", "ql_discord_guild_reaction_roles"),
    ("dashboard/discord/<str:guild_id>/verification/", "guild_verification", "ql_discord_guild_verification"),
    ("dashboard/discord/<str:guild_id>/raffles/", "guild_raffles", "ql_discord_guild_raffles"),
    ("dashboard/discord/<str:guild_id>/raffle-browser/", "guild_raffle_browser", "ql_discord_guild_raffle_browser"),
    ("dashboard/discord/<str:guild_id>/audit/", "guild_audit_logs", "ql_discord_guild_audit"),
    ("dashboard/discord/<str:guild_id>/templates/", "guild_templates", "ql_discord_guild_templates"),
    ("dashboard/discord/<str:guild_id>/messages/", "guild_messages", "ql_discord_guild_messages"),
    ("dashboard/discord/<str:guild_id>/settings/", "guild_settings", "ql_discord_guild_settings"),
    ("dashboard/discord/<str:guild_id>/rss-feeds/", "guild_rss_feeds", "ql_discord_guild_rss_feeds"),
    ("dashboard/discord/<str:guild_id>/rss-articles/", "guild_rss_articles", "ql_discord_guild_rss_articles"),
    ("dashboard/discord/<str:guild_id>/lfg/", "guild_lfg", "ql_discord_guild_lfg"),
    ("dashboard/discord/<str:guild_id>/lfg/browser/", "guild_lfg_browser", "ql_discord_guild_lfg_browser"),
    ("dashboard/discord/<str:guild_id>/attendance/", "guild_attendance", "ql_discord_guild_attendance"),
    ("dashboard/discord/<str:guild_id>/lfg/calendar/", "guild_lfg_calendar", "ql_discord_guild_lfg_calendar"),
    ("dashboard/discord/<str:guild_id>/trackers/", "guild_trackers", "ql_discord_guild_trackers"),
    ("dashboard/discord/<str:guild_id>/discovery/", "guild_discovery", "ql_discord_guild_discovery"),
    ("dashboard/discord/<str:guild_id>/leaderboards/", "guild_leaderboards", "ql_discord_guild_leaderboards"),
    ("dashboard/discord/<str:guild_id>/profile/", "member_profile", "ql_discord_guild_profile"),
    ("dashboard/discord/<str:guild_id>/flair-management/", "flair_management", "ql_discord_guild_flair_management"),
    ("dashboard/discord/<str:guild_id>/featured-creators/", "guild_featured_creators", "ql_discord_guild_featured_creators"),
    ("dashboard/discord/<str:guild_id>/bridge/", "guild_bridge", "ql_discord_guild_bridge"),
    ("dashboard/discord/<str:guild_id>/spotlight/", "guild_spotlight", "ql_discord_guild_spotlight"),
    ("dashboard/discord/<str:guild_id>/live-alerts/", "discord_guild_live_alerts", "ql_discord_guild_live_alerts"),
    ("api/discord/<str:guild_id>/streamer-subs/", "api_discord_guild_streamer_subs", "api_discord_guild_streamer_subs"),
    ("api/discord/<str:guild_id>/streamer-subs/<int:sub_id>/", "api_discord_guild_streamer_sub_detail", "api_discord_guild_streamer_sub_detail"),
    ("api/discord/<str:guild_id>/bridges/", "api_discord_guild_bridges", "api_discord_guild_bridges"),
    ("api/discord/<str:guild_id>/bridges/<int:bridge_id>/", "api_discord_guild_bridge_detail", "api_discord_guild_bridge_detail"),
)


urlpatterns = [
    path(route, getattr(views, view_name), name=name)
    for route, view_name, name in _ROUTE_SPECS
]
