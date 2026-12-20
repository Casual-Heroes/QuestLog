"""Presentation registry for QuestLog's external account connections.

This module deliberately reads the existing WebUser/WebCreatorProfile fields.  It
does not authenticate, refresh credentials, or write account data.  That makes it
a safe first step toward a normalized ExternalIdentity model while the current
provider flows remain in place.
"""

from datetime import datetime, timezone


PROVIDER_DEFINITIONS = (
    {
        "key": "steam",
        "name": "Steam",
        "kind": "Gaming account",
        "icon_class": "fab fa-steam",
        "connect_route": "questlog_web_steam_link",
        "disconnect_route": "questlog_web_steam_unlink",
        "description": "Bring in the games and progress you choose to track.",
        "enables": (
            "Identify your Steam account",
            "Read your public profile and library when Steam privacy allows it",
            "Track achievements, playtime, and current game only when you opt in",
        ),
        "stored": (
            "Steam ID, display name, avatar, and profile link",
            "Opt-in tracking settings and the game progress QuestLog has synced",
            "No Steam password or Steam login token",
        ),
    },
    {
        "key": "discord",
        "name": "Discord",
        "kind": "Community identity",
        "icon_class": "fab fa-discord",
        "connect_route": "questlog_web_discord_link",
        "disconnect_route": "questlog_web_discord_unlink",
        "description": "Match your QuestLog profile with communities you already share.",
        "enables": (
            "Identify your Discord account",
            "See shared Discord servers that are connected to QuestLog",
            "Use Discord to create or sign in to your QuestLog",
        ),
        "stored": (
            "Discord ID and display name",
            "Encrypted authorization credentials and expiration only when the separate account-link flow needs them",
            "QuestLog community memberships matched from connected servers",
        ),
    },
    {
        "key": "fluxer",
        "name": "Fluxer",
        "kind": "Community identity",
        "icon_static": "img/siteassets/fluxer-favicon.png",
        "connect_route": "questlog_web_fluxer_link",
        "disconnect_route": "questlog_web_fluxer_unlink",
        "description": "Connect your Fluxer identity and the communities you share.",
        "enables": (
            "Identify your Fluxer account",
            "Match communities and activity already connected to QuestLog",
            "Merge eligible community progress into your QuestLog once",
        ),
        "stored": (
            "Fluxer ID and display name",
            "Encrypted authorization credentials and expiration only when the account-link flow needs them",
            "QuestLog community memberships matched from connected servers",
        ),
    },
    {
        "key": "twitch",
        "name": "Twitch",
        "kind": "Creator channel",
        "icon_class": "fab fa-twitch",
        "connect_route": "questlog_web_twitch_link",
        "disconnect_route": "questlog_web_twitch_unlink",
        "description": "Show your channel and keep its public creator stats current.",
        "enables": (
            "Read your Twitch identity and email scope",
            "Read channel subscription information and public channel stats",
            "Receive chat commands for stream arena encounters when you enable that feature",
            "Show your channel and live presence on QuestLog",
        ),
        "stored": (
            "Twitch user ID, display name, channel link, and follower count",
            "Encrypted authorization credentials and their expiration time",
            "Provider message and viewer IDs for recognized arena commands; ordinary chat is not retained",
            "The last successful sync time",
        ),
    },
    {
        "key": "youtube",
        "name": "YouTube",
        "kind": "Creator channel",
        "icon_class": "fab fa-youtube",
        "connect_route": "questlog_web_youtube_link",
        "disconnect_route": "questlog_web_youtube_unlink",
        "description": "Add your channel, videos, and live presence to QuestLog.",
        "enables": (
            "Read your YouTube channel through the read-only YouTube scope",
            "Read public channel, subscriber, video, and live-stream information",
            "Show your YouTube channel and live presence on QuestLog",
        ),
        "stored": (
            "Channel ID, name, link, subscriber count, and video count",
            "Encrypted authorization credentials and their expiration time",
            "The last successful sync time",
        ),
    },
    {
        "key": "kick",
        "name": "Kick",
        "kind": "Creator channel",
        "icon_class": "fas fa-video",
        "connect_route": "questlog_web_kick_link",
        "disconnect_route": "questlog_web_kick_unlink",
        "description": "Show your Kick channel and keep its public creator stats current.",
        "enables": (
            "Read your Kick identity and channel information",
            "Read public channel and follower information",
            "Show your Kick channel and live presence on QuestLog",
        ),
        "stored": (
            "Kick user ID, display name, channel slug, link, and follower count",
            "Encrypted authorization credentials and their expiration time",
            "The last successful sync time",
        ),
    },
)


def _value(obj, name, default=None):
    return getattr(obj, name, default) if obj is not None else default


def _sync_label(timestamp):
    if not timestamp:
        return ""
    try:
        value = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return ""
    return value.strftime("%b %d, %Y")


def _account_state(provider, web_user, creator_profile):
    key = provider["key"]
    if key == "steam":
        return bool(_value(web_user, "steam_id")), _value(web_user, "steam_username") or "Connected Steam account", "", "", ""
    if key == "discord":
        return bool(_value(web_user, "discord_id")), _value(web_user, "discord_username") or _value(web_user, "discord_id"), "", "", ""
    if key == "fluxer":
        return bool(_value(web_user, "fluxer_id")), _value(web_user, "fluxer_username") or _value(web_user, "fluxer_id"), "", "", ""
    if key == "twitch":
        connected = bool(_value(creator_profile, "twitch_user_id"))
        label = _value(creator_profile, "twitch_display_name") or ""
        legacy = ""
        if not connected and _value(web_user, "twitch_username"):
            legacy = f"Saved profile: {_value(web_user, 'twitch_username')}  -  connect Twitch to enable sync."
        synced = _sync_label(_value(creator_profile, "twitch_last_synced"))
        stats = ""
        if connected:
            stats = f"{int(_value(creator_profile, 'twitch_follower_count', 0) or 0):,} followers"
        return connected, label, legacy, stats, synced
    if key == "youtube":
        connected = bool(_value(creator_profile, "youtube_channel_id"))
        label = _value(creator_profile, "youtube_channel_name") or ""
        legacy = ""
        legacy_name = _value(web_user, "youtube_channel_name")
        legacy_id = _value(web_user, "youtube_channel_id")
        if not connected and (legacy_name or legacy_id):
            legacy = f"Saved channel: {legacy_name or legacy_id}  -  connect YouTube to enable sync."
        synced = _sync_label(_value(creator_profile, "youtube_last_synced"))
        stats = ""
        if connected:
            stats = f"{int(_value(creator_profile, 'youtube_subscriber_count', 0) or 0):,} subscribers"
        return connected, label, legacy, stats, synced
    if key == "kick":
        connected = bool(_value(creator_profile, "kick_user_id"))
        label = _value(creator_profile, "kick_display_name") or _value(creator_profile, "kick_slug") or ""
        synced = _sync_label(_value(creator_profile, "kick_last_synced"))
        stats = ""
        if connected:
            stats = f"{int(_value(creator_profile, 'kick_follower_count', 0) or 0):,} followers"
        return connected, label, "", stats, synced
    return False, "", "", "", ""


def build_connected_account_groups(web_user, creator_profile=None):
    """Return template-safe provider cards grouped by their product purpose."""
    grouped = {
        "Gaming account": [],
        "Community identity": [],
        "Creator channel": [],
    }
    for definition in PROVIDER_DEFINITIONS:
        connected, account_label, legacy_note, detail_label, last_synced_label = _account_state(
            definition, web_user, creator_profile
        )
        card = dict(definition)
        card.update({
            "connected": connected,
            "account_label": account_label or "Not connected",
            "legacy_note": legacy_note,
            "detail_label": detail_label,
            "last_synced_label": last_synced_label,
        })
        grouped[definition["kind"]].append(card)

    descriptions = {
        "Gaming account": "Your games and the progress you choose to bring into QuestLog.",
        "Community identity": "Accounts used to find shared communities and people.",
        "Creator channel": "Channels QuestLog can display and keep up to date for creators.",
    }
    return [
        {"label": label, "description": descriptions[label], "accounts": accounts}
        for label, accounts in grouped.items()
    ]


def connected_account_summary(groups):
    """Flatten the connected cards for the profile overview badges."""
    return [card for group in groups for card in group["accounts"] if card["connected"]]
