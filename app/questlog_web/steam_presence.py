"""Opt-in Steam presence cards delivered through the existing bot outboxes."""

import asyncio
import hashlib
import json
import logging
import re
import time
from types import SimpleNamespace
from urllib.parse import quote

from django.core.cache import cache
from sqlalchemy import bindparam, text

from app.db import get_db_session
from app.security_logging import safe_exception_summary
from app.utils.igdb import search_games


logger = logging.getLogger(__name__)
SOCIAL_GAME_MODES = {"multiplayer", "co-operative", "massively multiplayer"}


def _safe_embed_text(value, limit):
    """Bound provider text and neutralize markdown/link and mention syntax."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.replace("@", "@\u200b")
    for char in ("\\", "*", "_", "~", "`", "[", "]"):
        cleaned = cleaned.replace(char, "\\" + char)
    return cleaned[:limit]


def _display_name(user):
    return (
        (getattr(user, "steam_username", None) or "").strip()
        or (getattr(user, "display_name", None) or "").strip()
        or (getattr(user, "username", None) or "").strip()
        or "QuestLog member"
    )[:100]


def _questlog_profile_url(user):
    username = (getattr(user, "username", None) or "").strip()
    return f"https://questlog.casual-heroes.com/u/{quote(username, safe='')}/" if username else "https://questlog.casual-heroes.com/"


def _format_duration(seconds):
    total_minutes = max(0, int(seconds or 0) // 60)
    hours, minutes = divmod(total_minutes, 60)
    if hours and minutes:
        return f"{hours}h {minutes}m"
    if hours:
        return f"{hours}h"
    return f"{minutes}m"


def _session_time_value(
    started_at, ended_at=None, journey_duration_seconds=None, observed_at=None,
):
    parts = []
    started_at = int(started_at or 0)
    if started_at and ended_at:
        parts.append(f"Last session: {_format_duration(max(0, int(ended_at) - started_at))}")
    elif started_at:
        observed_at = int(observed_at or time.time())
        parts.append(f"Current session: {_format_duration(max(0, observed_at - started_at))}")
    if journey_duration_seconds is not None:
        parts.append(f"Run duration: {_format_duration(journey_duration_seconds)}")
    return " · ".join(parts)


async def _igdb_match(game_name, steam_appid):
    results = await search_games(game_name, limit=5)
    appid = int(steam_appid) if steam_appid else None
    for game in results:
        if appid and getattr(game, "steam_id", None) == appid:
            return game
    normalized = game_name.casefold().strip()
    return next(
        (game for game in results if (getattr(game, "name", "") or "").casefold().strip() == normalized),
        None,
    )


def enrich_game(game_name, steam_appid):
    """Best-effort IGDB enrichment; Steam data remains enough to send a card."""
    identity = str(int(steam_appid)) if steam_appid else hashlib.sha256(
        str(game_name or "").casefold().encode("utf-8")
    ).hexdigest()[:24]
    cache_key = f"steam_presence_igdb_{identity}"
    try:
        cached = cache.get(cache_key)
    except OSError as error:
        logger.warning(
            "Steam presence enrichment cache unavailable: %s",
            safe_exception_summary(error),
        )
        cached = None
    if isinstance(cached, dict):
        return SimpleNamespace(**cached) if cached else None
    try:
        game = asyncio.run(_igdb_match(game_name, steam_appid))
        presentation = ({
            "summary": getattr(game, "summary", ""),
            "game_modes": list(getattr(game, "game_modes", []) or []),
            "cover_url": getattr(game, "cover_url", None),
        } if game else {})
        try:
            cache.set(cache_key, presentation, timeout=3600)
        except OSError as error:
            logger.warning(
                "Steam presence enrichment cache write unavailable: %s",
                safe_exception_summary(error),
            )
        return SimpleNamespace(**presentation) if presentation else None
    except Exception as error:
        logger.warning("Steam presence IGDB enrichment failed: %s", safe_exception_summary(error))
        return None


def build_game_presence_embed(
    user, game_name, steam_appid, igdb_game=None, friend_owner_count=0,
    journey=None, session_started_at=None, session_ended_at=None,
    observed_at=None,
):
    """Build one provider-neutral embed without exposing the linked Steam ID."""
    player_name = _safe_embed_text(_display_name(user), 100)
    safe_game_name = _safe_embed_text(game_name, 200) or "a game"
    appid = int(steam_appid) if steam_appid else None
    store_url = f"https://store.steampowered.com/app/{appid}/" if appid else _questlog_profile_url(user)
    modes = [
        _safe_embed_text(mode, 60)
        for mode in getattr(igdb_game, "game_modes", [])
        if str(mode).strip()
    ]
    social = bool({mode.casefold() for mode in modes} & SOCIAL_GAME_MODES)
    description = _safe_embed_text(getattr(igdb_game, "summary", ""), 260)
    friend_owner_count = max(0, int(friend_owner_count or 0))

    fields = []
    if modes:
        fields.append({"name": "Modes", "value": ", ".join(modes)[:300], "inline": False})
    if friend_owner_count:
        noun = "friend" if friend_owner_count == 1 else "friends"
        verb = "owns" if friend_owner_count == 1 else "own"
        fields.append({
            "name": "Friends",
            "value": f"{friend_owner_count} QuestLog {noun} also {verb} this game.",
            "inline": False,
        })
    session_value = _session_time_value(
        session_started_at,
        session_ended_at,
        journey.get("run_duration_sec") if journey else None,
        observed_at,
    )
    if session_value:
        fields.append({"name": "Session Time", "value": session_value, "inline": False})
    if journey:
        journey_name = _safe_embed_text(journey.get("name"), 150)
        journey_game = _safe_embed_text(journey.get("game_label"), 80)
        journey_url = str(journey.get("url") or "")
        journey_value = f"[{journey_name}]({journey_url})"
        if journey_game:
            journey_value += f" · {journey_game}"
        fields.append({"name": "Active Journey", "value": journey_value, "inline": False})
        current_objective = _safe_embed_text(journey.get("current_objective"), 300)
        up_next = _safe_embed_text(journey.get("up_next"), 300)
        if current_objective:
            fields.append({"name": "Current Objective", "value": current_objective, "inline": True})
        if up_next:
            fields.append({"name": "Up Next", "value": up_next, "inline": True})
        if "session_deaths" in journey or "total_deaths" in journey:
            session_deaths = max(0, int(journey.get("session_deaths") or 0))
            total_deaths = max(0, int(journey.get("total_deaths") or 0))
            fields.append({
                "name": "Deaths",
                "value": f"Session: {session_deaths} · Total: {total_deaths}",
                "inline": False,
            })
        current_boss = _safe_embed_text(journey.get("current_boss"), 200)
        last_boss = _safe_embed_text(journey.get("last_boss_defeated"), 200)
        if current_boss:
            fields.append({"name": "Current Boss Fighting", "value": current_boss, "inline": True})
        if last_boss:
            fields.append({"name": "Last Boss Defeated", "value": last_boss, "inline": True})
        last_item = _safe_embed_text(journey.get("last_item_collected"), 200)
        if last_item:
            collected_at = int(journey.get("last_item_collected_at") or 0)
            item_label = (
                "Just Picked Up"
                if session_started_at and collected_at >= int(session_started_at)
                else "Last Item Collected"
            )
            fields.append({"name": item_label, "value": last_item, "inline": False})
    buttons = []
    if appid:
        fields.append({"name": "Steam", "value": f"[Open store page]({store_url})", "inline": True})
        buttons.append({"kind": "steam", "url": store_url})
    if social and getattr(user, "id", None) and bool(
        getattr(user, "allow_play_together_requests", False)
    ):
        game_query = quote(str(game_name or "")[:100], safe="")
        request_url = (
            f"https://questlog.casual-heroes.com/play-together/request/{int(user.id)}/"
            f"?game={game_query}&appid={int(appid or 0)}"
            f"&session={int(session_started_at or 0)}"
        )
        fields.append({"name": "Play Together", "value": f"[Request to join on QuestLog]({request_url})", "inline": True})
        buttons.append({"kind": "play_together", "url": request_url})
    profile_url = _questlog_profile_url(user)
    fields.append({"name": "QuestLog", "value": f"[View player profile]({profile_url})", "inline": True})
    buttons.append({"kind": "questlog", "url": profile_url})

    cover = getattr(igdb_game, "cover_url", None)
    if not cover and appid:
        cover = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"
    return {
        "action": "direct",
        "title": (
            f"{player_name} finished playing {safe_game_name}"
            if session_ended_at else
            f"{player_name} started playing {safe_game_name}"
        )[:256],
        "description": description,
        "url": store_url,
        "color": 0x57F287,
        "thumbnail": cover,
        "fields": fields,
        # Fluxer keeps the fallback link fields until its public message API
        # accepts components. Warden validates these destinations and replaces
        # the fallback fields with native Discord URL buttons.
        "buttons": buttons,
        "footer": "Game Presence - Powered by QuestLog",
    }


def _friend_owner_count(db, user_id, steam_appid):
    """Count mutual QuestLog friends who opted into library sharing and own the game."""
    if not user_id or not steam_appid:
        return 0
    friends = db.execute(text(
        "SELECT DISTINCT friend.id, friend.steam_id "
        "FROM web_follows outbound "
        "JOIN web_follows reciprocal "
        "  ON reciprocal.follower_id = outbound.following_id "
        " AND reciprocal.following_id = outbound.follower_id "
        "JOIN web_users friend ON friend.id = outbound.following_id "
        "WHERE outbound.follower_id = :user "
        "AND friend.share_steam_library = 1 "
        "AND friend.steam_id IS NOT NULL AND friend.steam_id != '' "
        "AND friend.is_banned = 0 AND friend.is_disabled = 0 AND friend.is_hidden = 0"
    ), {"user": int(user_id)}).fetchall()
    if not friends:
        return 0

    friend_ids = [int(row[0]) for row in friends]
    owned_query = text(
        "SELECT DISTINCT web_user_id FROM web_user_games "
        "WHERE steam_app_id = :appid AND web_user_id IN :friend_ids"
    ).bindparams(bindparam("friend_ids", expanding=True))
    owner_ids = {
        int(row[0]) for row in db.execute(
            owned_query, {"appid": int(steam_appid), "friend_ids": friend_ids},
        ).fetchall()
    }

    # The scheduled Steam cache warmer refreshes opted-in libraries. Use it as
    # a read-only fallback when a friend has not imported Steam into My Games.
    for friend_id, steam_id in friends:
        if int(friend_id) in owner_ids:
            continue
        try:
            library = cache.get(f"steamquest_library_{steam_id}") or []
        except OSError as error:
            logger.warning(
                "Steam friend-library cache unavailable: %s",
                safe_exception_summary(error),
            )
            library = []
        if any(str(game.get("app_id")) == str(steam_appid) for game in library if isinstance(game, dict)):
            owner_ids.add(int(friend_id))
    return len(owner_ids)


def _active_journey(db, user_id, steam_appid, *, observed_at=None):
    """Return the last-used active public Journey in the launched game family."""
    if not user_id or not steam_appid:
        return None
    from app.questlog_web.soulslike_games import (
        get_soulslike_games, journey_game_label,
    )

    matching_keys = {
        profile.key for profile in get_soulslike_games()
        if profile.steam_app_id and int(profile.steam_app_id) == int(steam_appid)
    }
    storage_games = set(matching_keys)
    if matching_keys & {"elden_ring", "err"}:
        storage_games.update({"elden_ring", "err"})
    if "no_rest_for_the_wicked" in matching_keys:
        storage_games.update({"nrftw", "no_rest_for_the_wicked"})
    if not storage_games:
        return None

    statement = text(
        "SELECT s.id, s.session_token, s.build_name, s.game, "
        "COALESCE(s.game_mode, 'vanilla'), "
        "COALESCE(s.death_count, 0), COALESCE(s.session_death_count, 0), "
        "s.last_attempted_boss, "
        "(SELECT bosses.boss_name FROM sl_session_bosses bosses "
        " WHERE bosses.session_id=s.id AND bosses.is_defeated=1 "
        " ORDER BY COALESCE(bosses.defeated_at,0) DESC, bosses.id DESC LIMIT 1), "
        "(SELECT items.item_name FROM sl_collection_item_status items "
        " WHERE items.session_id=s.id AND items.is_collected=1 "
        " AND items.collected_at IS NOT NULL "
        " ORDER BY items.collected_at DESC, items.id DESC LIMIT 1), "
        "(SELECT items.collected_at FROM sl_collection_item_status items "
        " WHERE items.session_id=s.id AND items.is_collected=1 "
        " AND items.collected_at IS NOT NULL "
        " ORDER BY items.collected_at DESC, items.id DESC LIMIT 1), "
        "CASE WHEN COALESCE(state.share_current_goal,0)=1 "
        " THEN state.current_goal ELSE NULL END, "
        "CASE WHEN COALESCE(state.share_next_action,0)=1 "
        " THEN state.next_action ELSE NULL END, "
        "COALESCE(s.lifetime_playtime_sec,0), "
        "COALESCE(s.listener_game_running,0), s.listener_last_ping, "
        "s.game_stopped_at "
        "FROM sl_collection_sessions s "
        "LEFT JOIN ("
        " SELECT user_id, journey_token, MAX(updated_at) AS updated_at "
        " FROM sl_wiki_player_records GROUP BY user_id, journey_token"
        ") records ON records.user_id=s.user_id "
        "AND BINARY records.journey_token=BINARY CAST(s.session_token AS CHAR) "
        "LEFT JOIN web_journey_states state ON state.user_id=s.user_id "
        "AND state.source_type='soulslike_run' "
        "AND BINARY state.source_id=BINARY CAST(s.session_token AS CHAR) "
        "WHERE s.user_id=:user AND s.game IN :games AND s.ended_at IS NULL "
        "AND COALESCE(s.is_archived, 0) != 2 AND s.is_public=1 "
        "ORDER BY GREATEST(COALESCE(s.listener_last_ping,0), "
        "COALESCE(s.game_stopped_at,0), COALESCE(s.session_start_ts,0), "
        "COALESCE(records.updated_at,0), COALESCE(state.updated_at,0), "
        "COALESCE(s.started_at,0)) DESC, s.id DESC LIMIT 1"
    ).bindparams(bindparam("games", expanding=True))
    row = db.execute(statement, {
        "user": int(user_id), "games": sorted(storage_games),
    }).fetchone()
    if not row:
        return None
    (
        _session_id, token, name, game, game_mode,
        total_deaths, session_deaths, current_boss,
        last_boss_defeated, last_item_collected, last_item_collected_at,
        current_objective, up_next, run_duration_sec, listener_game_running,
        listener_last_ping, game_stopped_at,
    ) = row
    # The desktop may disappear without sending a final game_running=false
    # heartbeat. Apply the same five-minute sitting boundary used by the
    # Journey status endpoint so bot cards do not preserve stale session deaths
    # until a future reconnect happens to persist the reset.
    from app.questlog_web.views_soulslike import (
        _listener_session_boundary_expired,
    )
    if _listener_session_boundary_expired(
        now=int(observed_at or time.time()),
        was_game_running=bool(listener_game_running),
        last_ping=listener_last_ping,
        game_stopped_at=game_stopped_at,
    ):
        session_deaths = 0
    safe_token = quote(str(token or ""), safe="")
    if not safe_token:
        return None
    return {
        "name": str(name or "Journey")[:150],
        "game_label": journey_game_label(game, game_mode),
        "url": f"https://questlog.casual-heroes.com/soulslike/runs/{safe_token}/",
        "session_deaths": max(0, int(session_deaths or 0)),
        "total_deaths": max(0, int(total_deaths or 0)),
        "current_boss": current_boss,
        "last_boss_defeated": last_boss_defeated,
        "last_item_collected": last_item_collected,
        "last_item_collected_at": int(last_item_collected_at or 0),
        "current_objective": current_objective,
        "up_next": up_next,
        "run_duration_sec": max(0, int(run_duration_sec or 0)),
    }


def _member_of_destination(db, user, platform, guild_id):
    if platform == "discord" and getattr(user, "discord_id", None):
        row = db.execute(text(
            "SELECT 1 FROM guild_members WHERE guild_id=:guild AND user_id=:user "
            "AND left_at IS NULL LIMIT 1"
        ), {"guild": int(guild_id), "user": int(user.discord_id)}).fetchone()
        return bool(row)
    if platform == "fluxer" and getattr(user, "fluxer_id", None):
        row = db.execute(text(
            "SELECT 1 FROM web_fluxer_members WHERE guild_id=:guild AND user_id=:user "
            "AND left_at IS NULL LIMIT 1"
        ), {"guild": str(guild_id), "user": str(user.fluxer_id)}).fetchone()
        return bool(row)
    return False


def queue_game_presence(
    user_id, game_name, steam_appid, igdb_game=None, *,
    session_started_at=None, session_ended_at=None, observed_at=None,
):
    """Queue cards only where both the member and server administrator opted in."""
    from app.questlog_web.models import WebCommunityBotConfig, WebUser

    queued = 0
    now = int(observed_at or time.time())
    with get_db_session() as db:
        user = db.query(WebUser).filter_by(id=user_id).first()
        if not user or not user.show_playing_status or not user.announce_game_launches:
            return 0
        session_started_at = int(
            session_started_at or getattr(user, "current_game_started_at", 0) or 0
        )
        friend_count = _friend_owner_count(db, user.id, steam_appid)
        journey = _active_journey(
            db, user.id, steam_appid, observed_at=now,
        )
        embed = build_game_presence_embed(
            user, game_name, steam_appid, igdb_game,
            friend_owner_count=friend_count,
            journey=journey,
            session_started_at=session_started_at,
            session_ended_at=session_ended_at,
            observed_at=now,
        )
        embed["action"] = "upsert_direct"
        embed["message_key"] = (
            f"game_presence:{int(user.id)}:{int(steam_appid or 0)}:"
            f"{session_started_at}"
        )
        payload = json.dumps(embed, separators=(",", ":"))
        configs = db.query(WebCommunityBotConfig).filter_by(
            event_type="game_presence", is_enabled=True,
        ).all()
        for config in configs:
            platform = str(config.platform)
            if platform not in {"discord", "fluxer"} or not config.channel_id:
                continue
            try:
                if not _member_of_destination(db, user, platform, config.guild_id):
                    continue
                table = "discord_pending_broadcasts" if platform == "discord" else "fluxer_pending_broadcasts"
                db.execute(text(
                    f"INSERT INTO {table} (guild_id, channel_id, payload, created_at) "
                    "VALUES (:guild, :channel, :payload, :now)"
                ), {
                    "guild": int(config.guild_id) if platform == "discord" else str(config.guild_id),
                    "channel": int(config.channel_id) if platform == "discord" else str(config.channel_id),
                    "payload": payload,
                    "now": now,
                })
                queued += 1
            except (TypeError, ValueError):
                logger.warning("Ignoring invalid %s game-presence destination id", platform)
        db.commit()
    return queued
