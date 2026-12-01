"""App-owned community and social directory pages."""

import json
import logging
import posixpath
import re
from datetime import datetime
from functools import wraps
from urllib.parse import urlsplit

from django.conf import settings as django_settings
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_safe

from app.questlog_web import views_pages as legacy_views
from app.db import get_db_session
from app.questlog_web.helpers import (
    add_web_user_context,
    is_blocked,
    public_game_label,
    web_login_required,
    web_verified_required,
)
from app.questlog_web.models import WebCommunity, WebCreatorProfile, WebUser


logger = logging.getLogger(__name__)


def _delegate(target):
    @wraps(target)
    def delegated(*args, **kwargs):
        return target(*args, **kwargs)

    delegated.__module__ = __name__
    return delegated


network = _delegate(legacy_views.network)
network_leaderboard = _delegate(legacy_views.network_leaderboard)
creators = _delegate(legacy_views.creators)
gamers = _delegate(legacy_views.gamers)
communities = _delegate(legacy_views.communities)
community_register = _delegate(legacy_views.community_register)
community_detail = _delegate(legacy_views.community_detail)
community_detail_slug = _delegate(legacy_views.community_detail_slug)
community_guidelines = _delegate(legacy_views.community_guidelines)
profile = _delegate(legacy_views.profile)
profile_edit = _delegate(legacy_views.profile_edit)


@web_login_required
@add_web_user_context
@require_GET
def community_settings(request, community_id):
    """Render the same editor for both the directory and community home."""
    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(
            id=community_id, owner_id=request.web_user.id, is_active=True, is_banned=False,
        ).first()
        if community is None:
            raise Http404
        from app.communities_social.gamer_hubs import KINDS, hub_for
        hub = hub_for(db, community)
        settings = {'id': community.id, 'name': community.name,
                    'kind': hub.kind if hub else None, 'kinds': KINDS}
    response = render(request, 'questlog_web/communities.html', {
        'web_user': request.web_user,
        'active_page': 'communities',
        'community_settings_id': settings['id'],
        'community_settings_name': settings['name'],
        'community_hub_kind': settings['kind'],
        'community_hub_kinds': settings['kinds'],
    })
    response['Cache-Control'] = 'private, no-store'
    return response


_CREATOR_TYPE_CHOICES = (
    ("Streamer", "fas fa-broadcast-tower"),
    ("Video Creator", "fas fa-video"),
    ("Guide Maker", "fas fa-book-open"),
    ("Build Creator", "fas fa-hammer"),
    ("Mod Creator", "fas fa-code-branch"),
    ("Community Host", "fas fa-users"),
    ("Variety Creator", "fas fa-shapes"),
)

_CREATOR_PUBLIC_LINK_FIELDS = (
    "twitch_url", "youtube_url", "kick_url", "discord_url", "fluxer_url",
    "root_url", "twitter_url", "bluesky_url", "tiktok_url", "instagram_url",
    "facebook_url", "website_url", "valor_url", "kloak_url", "teamspeak_url",
    "revolt_url",
)


_CREATOR_LINKS = (
    ("twitch", "Twitch", "fab fa-twitch", ("twitch.tv",)),
    ("youtube", "YouTube", "fab fa-youtube", ("youtube.com", "youtu.be")),
    ("kick", "Kick", "fas fa-bolt", ("kick.com",)),
    ("discord", "Discord", "fab fa-discord", ("discord.gg", "discord.com")),
    ("fluxer", "Fluxer", "fas fa-comments", ("fluxer.gg",)),
    ("root", "Root", "fas fa-leaf", ("rootapp.gg", "root.gg")),
    ("twitter", "X / Twitter", "fab fa-x-twitter", ("twitter.com", "x.com")),
    ("bluesky", "Bluesky", "fas fa-cloud", ("bsky.app", "bsky.social", "bluesky.social")),
    ("tiktok", "TikTok", "fab fa-tiktok", ("tiktok.com",)),
    ("instagram", "Instagram", "fab fa-instagram", ("instagram.com",)),
    ("facebook", "Facebook", "fab fa-facebook", ("facebook.com",)),
    ("valor", "Valor", "fas fa-comment-dots", ("valour.gg", "valor.gg")),
    ("kloak", "Kloak", "fas fa-user-secret", ("kloak.app",)),
    ("teamspeak", "TeamSpeak", "fas fa-headset", ("teamspeak.com",)),
    ("revolt", "Stoat", "fas fa-comment", ("stoat.chat", "stoat.gg", "revolt.chat")),
    ("website", "Website", "fas fa-globe", ()),
)


def _safe_https_url(value, allowed_hosts=()):
    """Return an HTTPS URL only when its destination matches the allowlist."""
    value = str(value or "").strip()
    if (
        not value
        or "\\" in value
        or any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        return None
    try:
        parsed = urlsplit(value)
    except (TypeError, ValueError):
        return None
    host = (parsed.hostname or "").lower().rstrip(".").removeprefix("www.")
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        return None
    if allowed_hosts and not any(
        host == allowed or host.endswith(f".{allowed}")
        for allowed in allowed_hosts
    ):
        return None
    return value


def _safe_media_path(value):
    """Accept only canonical application media paths, never browser-normalized escapes."""
    value = str(value or "").strip()
    lowered = value.casefold()
    if (
        not value.startswith("/media/")
        or "\\" in value
        or "//" in value
        or "?" in value
        or "#" in value
        or "%2e" in lowered
        or "%2f" in lowered
        or "%5c" in lowered
        or any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        return None
    segments = value.split("/")
    if any(segment in {".", ".."} for segment in segments):
        return None
    normalized = posixpath.normpath(value)
    if normalized != value or not normalized.startswith("/media/"):
        return None
    return value


def _safe_creator_image(value, *, banner=False):
    value = str(value or "").strip()
    if value.startswith("/media/"):
        return _safe_media_path(value)
    safe = _safe_https_url(value)
    if not safe:
        return None
    host = (urlsplit(safe).hostname or "").lower()
    if banner and (host == "fluxerusercontent.com" or host.endswith(".fluxerusercontent.com")):
        return None
    return safe


def _json_strings(value, *, game_labels=False):
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    cleaned = []
    for item in parsed:
        label = public_game_label(item) if game_labels else str(item or "").strip()
        if label and label not in cleaned:
            cleaned.append(label[:100])
    return cleaned


def _schedule(value):
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    slots = []
    for item in parsed[:14]:
        if not isinstance(item, dict):
            continue
        day, start, end = item.get("day"), item.get("start"), item.get("end")
        if not (isinstance(day, int) and not isinstance(day, bool) and 0 <= day <= 6):
            continue
        if not (
            isinstance(start, str)
            and isinstance(end, str)
            and re.fullmatch(r"\d{2}:\d{2}", start)
            and re.fullmatch(r"\d{2}:\d{2}", end)
        ):
            continue
        try:
            start_time = datetime.strptime(start, "%H:%M")
            end_time = datetime.strptime(end, "%H:%M")
        except (TypeError, ValueError):
            continue
        slots.append({
            "day": day,
            "day_label": ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")[day],
            "start": start,
            "end": end,
            "start_label": start_time.strftime("%-I:%M %p"),
            "end_label": end_time.strftime("%-I:%M %p"),
        })
    return sorted(slots, key=lambda slot: (slot["day"], slot["start"]))


def _creator_studio_progress(profile, categories, games):
    """Return transparent page-completion guidance without inventing metrics."""
    if not profile:
        checks = (
            ("Create your creator profile", False),
            ("Add a bio", False),
            ("Add a profile image", False),
            ("Add a banner", False),
            ("Choose creator types", False),
            ("List your games", False),
            ("Connect or link a channel", False),
            ("Add a stream schedule", False),
        )
    else:
        has_channel = any(
            getattr(profile, field, None) for field in _CREATOR_PUBLIC_LINK_FIELDS
        )
        checks = (
            ("Create your creator profile", bool(profile.display_name)),
            ("Add a bio", bool(profile.bio)),
            ("Add a profile image", bool(profile.avatar_url)),
            ("Add a banner", bool(profile.banner_url)),
            ("Choose creator types", bool(categories)),
            ("List your games", bool(games)),
            ("Connect or link a channel", has_channel),
            ("Add a stream schedule", bool(profile.stream_schedule and profile.stream_timezone)),
        )
    complete = sum(1 for _, done in checks if done)
    return {
        "percent": round((complete / len(checks)) * 100),
        "complete": complete,
        "total": len(checks),
        "checks": tuple({"label": label, "done": done} for label, done in checks),
    }


@web_verified_required
@add_web_user_context
@require_GET
def creator_studio(request):
    """Private creator-owned workspace for managing the public creator page."""
    categories = []
    games = []
    with get_db_session() as db:
        profile = (
            db.query(WebCreatorProfile)
            .filter_by(user_id=request.web_user.id)
            .first()
        )
        if profile:
            categories = _json_strings(profile.categories)
            games = _json_strings(profile.games, game_labels=True)
            db.expunge(profile)

    connected_platforms = []
    if profile:
        connected_platforms = [
            {
                "name": "Twitch",
                "icon": "fab fa-twitch",
                "color": "text-purple-400",
                "connected": bool(profile.twitch_user_id),
                "label": profile.twitch_display_name or "Twitch",
            },
            {
                "name": "YouTube",
                "icon": "fab fa-youtube",
                "color": "text-red-400",
                "connected": bool(profile.youtube_channel_id),
                "label": profile.youtube_channel_name or "YouTube",
            },
            {
                "name": "Kick",
                "icon": "fas fa-bolt",
                "color": "text-green-400",
                "connected": bool(profile.kick_user_id),
                "label": profile.kick_display_name or "Kick",
            },
        ]

    context = {
        "web_user": request.web_user,
        "active_page": "creator_studio",
        "profile": profile,
        "creator_categories": categories,
        "creator_games": games,
        "creator_games_text": ", ".join(games),
        "creator_type_choices": _CREATOR_TYPE_CHOICES,
        "studio_progress": _creator_studio_progress(profile, categories, games),
        "connected_platforms": connected_platforms,
        "connected_platform_count": sum(
            1 for platform in connected_platforms if platform["connected"]
        ),
        "public_link_count": sum(
            1 for field in _CREATOR_PUBLIC_LINK_FIELDS
            if profile and getattr(profile, field, None)
        ),
        "twitch_configured": bool(django_settings.TWITCH_CLIENT_ID),
        "youtube_configured": bool(django_settings.YOUTUBE_CLIENT_ID),
        "kick_configured": bool(getattr(django_settings, "KICK_CLIENT_ID", "")),
    }
    return render(request, "questlog_web/creator_register.html", context)


@web_verified_required
@require_GET
def creator_register(request):
    """Compatibility redirect for the former creator registration URL."""
    return redirect("questlog_web_creator_studio", permanent=True)


@add_web_user_context
@require_safe
def creator_profile(request, username):
    """Render a creator-first public page without exposing private workspace data."""
    with get_db_session() as db:
        row = (
            db.query(WebCreatorProfile, WebUser)
            .join(WebUser, WebUser.id == WebCreatorProfile.user_id)
            .filter(WebUser.username == username)
            .first()
        )
        if not row:
            raise Http404
        creator, creator_user = row
        viewer = request.web_user
        is_owner = bool(viewer and viewer.id == creator_user.id)
        is_staff = bool(viewer and (viewer.is_admin or viewer.is_mod))
        hidden = (
            creator_user.is_banned
            or creator_user.is_disabled
            or creator_user.is_hidden
            or not creator_user.allow_discovery
            or not creator.allow_discovery
        )
        if hidden and not (is_owner or is_staff):
            raise Http404
        if viewer and not is_owner and is_blocked(db, viewer.id, creator_user.id):
            raise Http404

        from app.communities_social.views_profile import (
            _is_game_nsfw,
            _public_current_game,
        )

        creator_current_game = None
        if getattr(creator_user, "show_playing_status", False):
            creator_current_game = _public_current_game(
                creator_user.current_game,
                steam_id=creator_user.steam_id,
                appid=creator_user.current_game_appid,
            )
            if creator_current_game and _is_game_nsfw(
                db, creator_user.current_game_appid
            ):
                creator_current_game = None

        avatar_url = next((image for image in (
            _safe_creator_image(creator.avatar_url),
            _safe_creator_image(creator_user.avatar_url),
            _safe_creator_image(creator.twitch_avatar_url),
            _safe_creator_image(creator.youtube_avatar_url),
        ) if image), None)
        platform_links = []
        for key, label, icon, hosts in _CREATOR_LINKS:
            url = _safe_https_url(getattr(creator, f"{key}_url", None), hosts)
            if url:
                platform_links.append({
                    "key": key, "label": label, "icon": icon, "url": url,
                })

        live_url = _safe_https_url(creator_user.live_url)
        latest_video_id = str(creator.latest_youtube_video_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", latest_video_id):
            latest_video_id = ""
        creator_public = {
            "display_name": creator.display_name,
            "bio": creator.bio,
            "is_verified": bool(creator.is_verified),
            "is_current_cotw": bool(creator.is_current_cotw),
            "is_current_cotm": bool(creator.is_current_cotm),
            "twitch_follower_count": creator.twitch_follower_count or 0,
            "youtube_subscriber_count": creator.youtube_subscriber_count or 0,
            "kick_follower_count": creator.kick_follower_count or 0,
            "latest_youtube_video_title": creator.latest_youtube_video_title,
            "latest_stream_title": creator.latest_stream_title,
            "latest_stream_platform": creator.latest_stream_platform,
        }
        creator_user_public = {
            "username": creator_user.username,
            "is_live": bool(creator_user.is_live),
            "live_platform": creator_user.live_platform,
            "live_title": creator_user.live_title,
            "current_game": creator_current_game,
            "follower_count": creator_user.follower_count or 0,
            "avatar_identity": {
                "border": creator_user.profile_avatar_border,
                "glow": creator_user.profile_avatar_glow,
                "border_width": creator_user.profile_avatar_border_width,
                "glow_strength": creator_user.profile_avatar_glow_strength,
            },
        }
        banner_url = _safe_creator_image(creator.banner_url, banner=True)
        og_image_url = avatar_url
        if og_image_url and og_image_url.startswith("/"):
            og_image_url = request.build_absolute_uri(og_image_url)
        context = {
            "web_user": viewer,
            "active_page": "creators",
            "creator": creator_public,
            "creator_user": creator_user_public,
            "creator_avatar_url": avatar_url,
            "creator_og_image_url": og_image_url,
            "creator_banner_url": banner_url,
            "creator_categories": _json_strings(creator.categories),
            "creator_games": _json_strings(creator.games, game_labels=True),
            "creator_schedule": _schedule(creator.stream_schedule),
            "creator_timezone": creator.stream_timezone or "UTC",
            "platform_links": platform_links,
            "is_own_creator": is_owner,
            "is_preview": bool(hidden),
            "is_live": bool(creator_user.is_live and live_url),
            "live_url": live_url,
            "latest_video_id": latest_video_id,
            "latest_video_url": (
                f"https://www.youtube.com/watch?v={latest_video_id}"
                if latest_video_id else None
            ),
            "latest_video_thumbnail_url": _safe_creator_image(
                creator.latest_youtube_thumbnail_url
            ),
            "latest_stream_thumbnail_url": _safe_creator_image(
                creator.latest_stream_thumbnail_url
            ),
        }
        try:
            from app.highlight_hunter.core import public_feed_status
            from app.highlight_hunter.schema import schema_available as highlight_schema_available
            context["highlight_feed"] = (
                public_feed_status(db, creator_user.id, 5)
                if highlight_schema_available(db)
                else {"session": None, "clips": [], "processing": 0, "unavailable": 0}
            )
        except Exception:
            # Public creator pages remain available during additive schema rollout.
            logger.exception("Unable to load Highlight Hunter public feed", extra={
                "creator_user_id": creator_user.id,
            })
            context["highlight_feed"] = {
                "session": None, "clips": [], "processing": 0, "unavailable": 0,
            }
    return render(request, "questlog_web/creator_public_profile.html", context)
