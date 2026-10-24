"""Read-only, bounded adapter for Drecq's Helldivers 2 Command Center."""

from __future__ import annotations

import json
import logging
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests
from django.core.cache import cache
from django.utils.dateparse import parse_datetime


logger = logging.getLogger(__name__)

_API_BASE = "https://api.helldivers2.dev/api/v1"
_API_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "en-US",
    "User-Agent": "QuestLog-Helldivers-Hub/1.0",
    "X-Super-Client": "questlog-helldivers-hub",
    "X-Super-Contact": "casual-heroes.com",
}
_SNAPSHOT_CACHE_KEY = "questlog:helldivers-2:galactic-snapshot:v2"
_SNAPSHOT_STALE_CACHE_KEY = f"{_SNAPSHOT_CACHE_KEY}:stale"
_SNAPSHOT_LOCK_KEY = f"{_SNAPSHOT_CACHE_KEY}:refresh-lock"
_SNAPSHOT_SECONDS = 30
_STALE_SECONDS = 15 * 60
# Compatibility aliases retained for callers and older focused tests.
_CACHE_KEY = _SNAPSHOT_CACHE_KEY
_STALE_CACHE_KEY = _SNAPSHOT_STALE_CACHE_KEY
_PLANETS_CACHE_KEY = _SNAPSHOT_CACHE_KEY
_PLANETS_STALE_CACHE_KEY = _SNAPSHOT_STALE_CACHE_KEY
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_GAME_TAG_RE = re.compile(r"</?i(?:=\d+)?>", re.IGNORECASE)

_BIOME_IMAGES = {
    "super_earth": "https://media.base44.com/images/public/6ab8753b8e2cf7418ac6c2c8/67007b7a1_generated_image.png",
    "desert": "https://media.base44.com/images/public/6ab8753b8e2cf7418ac6c2c8/c586ba20b_generated_image.png",
    "jungle": "https://media.base44.com/images/public/6ab8753b8e2cf7418ac6c2c8/fba3c8234_generated_image.png",
    "plains": "https://media.base44.com/images/public/6ab8753b8e2cf7418ac6c2c8/ec0735361_generated_image.png",
    "moon": "https://media.base44.com/images/public/6ab8753b8e2cf7418ac6c2c8/a45ce8857_generated_image.png",
    "ice": "https://media.base44.com/images/public/6ab8753b8e2cf7418ac6c2c8/6dc53b253_generated_image.png",
    "swamp": "https://media.base44.com/images/public/6ab8753b8e2cf7418ac6c2c8/63f3a98c9_generated_image.png",
    "alien": "https://media.base44.com/images/public/6ab8753b8e2cf7418ac6c2c8/0c8dadd2c_generated_image.png",
}
_BIOME_FAMILIES = {
    "Super Earth": "super_earth",
    "Desert Dunes": "desert", "Desert Cliffs": "desert",
    "Desert Oasis": "desert", "Scorched Moor": "desert",
    "Acidic Badlands": "desert",
    "Ionic Jungle": "jungle", "Ethereal Jungle": "jungle",
    "Volcanic Jungle": "jungle", "Deciduous Forest": "jungle",
    "Deciduous Autumn Forest": "jungle",
    "Plains": "plains",
    "Moon": "moon", "Rocky Canyons": "moon", "Deadlands": "moon",
    "Boneyard": "moon", "ACCESS DENIED": "moon",
    "Tundra": "ice", "Icy Glaciers": "ice",
    "Basic Swamp": "swamp", "Haunted Swamp": "swamp",
    "Ionic Crimson": "alien", "Magma": "alien", "Hive World": "alien",
    "Supercolony": "alien", "Cyberstan Megafactory": "alien",
}
_FACTION_CLASSES = {
    "Terminids": "hd2-faction-terminids",
    "Automaton": "hd2-faction-automaton",
    "Illuminate": "hd2-faction-illuminate",
    "Humans": "hd2-faction-humans",
}


class HelldiversDataError(RuntimeError):
    """The upstream war-status feed could not be safely consumed."""


class HelldiversTransientError(HelldiversDataError):
    """The upstream feed failed in a way that is safe to retry once."""


def _text(value, *, limit=4000):
    if value is None:
        return ""
    return _GAME_TAG_RE.sub("", str(value)).strip()[:limit]


def _number(value, *, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _integer(value, *, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _datetime(value):
    if not value:
        return None
    parsed = parse_datetime(str(value))
    return parsed if isinstance(parsed, datetime) else None


def _cache_get(key):
    try:
        return cache.get(key)
    except Exception:
        logger.warning("Helldivers 2 cache read failed", exc_info=True)
        return None


def _cache_set(key, value, timeout):
    try:
        cache.set(key, value, timeout)
    except Exception:
        logger.warning("Helldivers 2 cache write failed", exc_info=True)


def _get_json_once(endpoint):
    # endpoint is selected by this module, never from request input. Redirects
    # are disabled so the fixed HTTPS authority remains the only network sink.
    response = requests.get(
        f"{_API_BASE}/{endpoint}",
        headers=_API_HEADERS,
        timeout=(3.05, 7),
        allow_redirects=False,
        stream=True,
    )
    try:
        if response.status_code >= 500:
            raise HelldiversTransientError(
                f"Helldivers API {endpoint} returned {response.status_code}"
            )
        # Retrying a rate limit after 150 ms only consumes more of the
        # provider's allowance. Let the shared stale snapshot handle it.
        if response.status_code == 429:
            raise HelldiversDataError(
                f"Helldivers API {endpoint} returned 429"
            )
        if response.status_code != 200:
            raise HelldiversDataError(
                f"Helldivers API {endpoint} returned {response.status_code}"
            )
        length = response.headers.get("Content-Length")
        if length and _integer(length, default=_MAX_RESPONSE_BYTES + 1) > _MAX_RESPONSE_BYTES:
            raise HelldiversDataError(f"Helldivers API {endpoint} response is too large")
        body = bytearray()
        for chunk in response.iter_content(64 * 1024):
            body.extend(chunk)
            if len(body) > _MAX_RESPONSE_BYTES:
                raise HelldiversDataError(f"Helldivers API {endpoint} response is too large")
        payload = json.loads(body.decode("utf-8"))
        if not isinstance(payload, list):
            raise HelldiversDataError(f"Helldivers API {endpoint} returned an invalid payload")
        return payload
    except (ValueError, requests.JSONDecodeError) as exc:
        raise HelldiversDataError(
            f"Helldivers API {endpoint} returned invalid JSON"
        ) from exc
    finally:
        response.close()


def _get_json(endpoint):
    """Fetch a fixed feed, retrying one transient network/upstream failure."""
    for attempt in range(2):
        try:
            return _get_json_once(endpoint)
        except (HelldiversTransientError, requests.RequestException):
            if attempt:
                raise
            time.sleep(0.15)


def _normalize(assignments, campaigns, dispatches):
    orders = []
    for raw in assignments[:20]:
        if not isinstance(raw, dict):
            continue
        progress = raw.get("progress") if isinstance(raw.get("progress"), list) else []
        tasks = raw.get("tasks") if isinstance(raw.get("tasks"), list) else []
        reward = raw.get("reward") if isinstance(raw.get("reward"), dict) else {}
        total = len(tasks) or len(progress)
        orders.append({
            "id": _text(raw.get("id"), limit=100),
            "title": _text(raw.get("title"), limit=200) or "Major Order",
            "briefing": _text(raw.get("briefing")),
            "description": _text(raw.get("description")),
            "expiration": _datetime(raw.get("expiration")),
            "reward_amount": max(0, _integer(reward.get("amount"))),
            "objectives_done": sum(1 for value in progress if _number(value) >= 1),
            "objectives_total": min(total, 50),
        })

    fronts = []
    for raw in campaigns[:100]:
        if not isinstance(raw, dict):
            continue
        planet = raw.get("planet") if isinstance(raw.get("planet"), dict) else {}
        event = planet.get("event") if isinstance(planet.get("event"), dict) else None
        stats = planet.get("statistics") if isinstance(planet.get("statistics"), dict) else {}
        biome = planet.get("biome") if isinstance(planet.get("biome"), dict) else {}
        health_source = event or planet
        health = max(0.0, _number(health_source.get("health")))
        maximum = max(0.0, _number(health_source.get("maxHealth")))
        liberation = max(0.0, min(100.0, (1 - health / maximum) * 100)) if maximum else 0.0
        fronts.append({
            "id": _text(raw.get("id"), limit=100),
            "enemy": _text((event or {}).get("faction") or planet.get("currentOwner"), limit=40) or "Humans",
            "planet": _text(planet.get("name"), limit=120) or "Unknown Planet",
            "sector": _text(planet.get("sector"), limit=120),
            "biome": _text(biome.get("name"), limit=120),
            "players": max(0, _integer(stats.get("playerCount"))),
            "is_defense": event is not None,
            "liberation": liberation,
        })
    fronts.sort(key=lambda front: front["players"], reverse=True)

    news = []
    for raw in dispatches[:100]:
        if not isinstance(raw, dict):
            continue
        news.append({
            "id": _text(raw.get("id"), limit=100),
            "published": _datetime(raw.get("published")),
            "message": _text(raw.get("message")),
        })
    news.sort(
        key=lambda item: item["published"].timestamp() if item["published"] else 0,
        reverse=True,
    )
    return {"orders": orders, "fronts": fronts, "news": news[:25]}


def _format_duration(seconds):
    seconds = max(0, _integer(seconds))
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _planet_eta(*, event, in_campaign, health, maximum, players, regen):
    if event and event.get("endTime"):
        end = _datetime(event.get("endTime"))
        if end:
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            seconds = (end - datetime.now(timezone.utc)).total_seconds()
            return (
                f"Defense ends in {_format_duration(seconds)}"
                if seconds > 0 else "Defense concluded"
            )
    if in_campaign and maximum:
        rate_cap = (0.05 * maximum) / 3600
        gross = min(players * 0.00028, rate_cap)
        net = gross - regen
        if net <= 0:
            return "Liberation stalled"
        return f"Est. liberation in {_format_duration(health / net)}"
    return ""


def _normalize_planets(planets, campaigns, assignments):
    campaign_indices = {
        _integer(campaign.get("planet", {}).get("index"), default=-1)
        for campaign in campaigns
        if isinstance(campaign, dict) and isinstance(campaign.get("planet"), dict)
    }
    major_order_planets = {}
    for assignment in assignments[:20]:
        if not isinstance(assignment, dict):
            continue
        title = _text(assignment.get("title"), limit=200) or "Major Order"
        tasks = assignment.get("tasks") if isinstance(assignment.get("tasks"), list) else []
        for task in tasks[:50]:
            if not isinstance(task, dict):
                continue
            value_types = task.get("valueTypes") if isinstance(task.get("valueTypes"), list) else []
            values = task.get("values") if isinstance(task.get("values"), list) else []
            for position, value in enumerate(values[:50]):
                value_type = value_types[position] if position < len(value_types) else None
                if value_type in (6, "PlanetIndex"):
                    index = _integer(value, default=-1)
                    if index >= 0:
                        major_order_planets[index] = title
                elif value_type == "Planet":
                    major_order_planets[_text(value, limit=120)] = title

    normalized = []
    for raw in planets[:500]:
        if not isinstance(raw, dict):
            continue
        index = _integer(raw.get("index"), default=-1)
        if index < 0:
            continue
        biome = raw.get("biome") if isinstance(raw.get("biome"), dict) else {}
        statistics = raw.get("statistics") if isinstance(raw.get("statistics"), dict) else {}
        event = raw.get("event") if isinstance(raw.get("event"), dict) else None
        owner = _text(raw.get("currentOwner"), limit=40) or "Humans"
        enemy = _text((event or {}).get("faction"), limit=40) or owner
        health_source = event or raw
        health = max(0.0, _number(health_source.get("health")))
        maximum = max(0.0, _number(health_source.get("maxHealth")))
        players = max(0, _integer(statistics.get("playerCount")))
        regen = max(0.0, _number(raw.get("regenPerSecond")))
        in_campaign = index in campaign_indices
        if event or in_campaign:
            liberation = max(0.0, min(100.0, (1 - health / maximum) * 100)) if maximum else 0.0
        else:
            liberation = 100.0 if owner == "Humans" else 0.0
        name = _text(raw.get("name"), limit=120) or "Unknown Planet"
        major_order_title = major_order_planets.get(index) or major_order_planets.get(name)
        biome_name = _text(biome.get("name"), limit=120) or "Unknown"
        hazards = []
        for hazard in raw.get("hazards", [])[:20] if isinstance(raw.get("hazards"), list) else []:
            if not isinstance(hazard, dict):
                continue
            hazard_name = _text(hazard.get("name"), limit=120)
            if hazard_name and hazard_name != "None":
                hazards.append({
                    "name": hazard_name,
                    "description": _text(hazard.get("description"), limit=600),
                })
        regions = []
        for region in raw.get("regions", [])[:50] if isinstance(raw.get("regions"), list) else []:
            if isinstance(region, dict) and _text(region.get("name"), limit=120):
                regions.append({
                    "name": _text(region.get("name"), limit=120),
                    "size": _text(region.get("size"), limit=40),
                })
        normalized.append({
            "index": index,
            "name": name,
            "sector": _text(raw.get("sector"), limit=120),
            "biome": biome_name,
            "biome_description": _text(biome.get("description"), limit=1200),
            "biome_image": _BIOME_IMAGES[_BIOME_FAMILIES.get(biome_name, "moon")],
            "hazards": hazards,
            "regions": regions,
            "owner": owner,
            "enemy": enemy,
            "faction_class": _FACTION_CLASSES.get(enemy, _FACTION_CLASSES["Humans"]),
            "players": players,
            "liberation": liberation,
            "is_defense": event is not None,
            "in_campaign": in_campaign,
            "in_major_order": bool(major_order_title),
            "major_order_title": major_order_title or "",
            "eta": _planet_eta(
                event=event, in_campaign=in_campaign, health=health,
                maximum=maximum, players=players, regen=regen,
            ),
        })
    normalized.sort(
        key=lambda planet: (
            not (planet["in_campaign"] or planet["is_defense"]),
            -planet["players"], planet["name"],
        )
    )
    return normalized


def _cache_add(key, value, timeout):
    try:
        return cache.add(key, value, timeout)
    except Exception:
        logger.warning("Helldivers 2 cache lock failed", exc_info=True)
        return True


def _cache_delete(key):
    try:
        cache.delete(key)
    except Exception:
        logger.warning("Helldivers 2 cache unlock failed", exc_info=True)


def _valid_snapshot(value):
    return (
        isinstance(value, dict)
        and isinstance(value.get("command"), dict)
        and isinstance(value.get("planets"), list)
    )


def _galactic_snapshot():
    """Fetch one shared, short-lived snapshot for every live-war page.

    The four fixed endpoints are fetched once per refresh window. A
    cross-worker cache lock prevents a cold cache from causing every Gunicorn
    worker to spend the provider's small request allowance simultaneously.
    """
    cached = _cache_get(_SNAPSHOT_CACHE_KEY)
    if _valid_snapshot(cached):
        return cached, False

    lock_token = secrets.token_urlsafe(18)
    owns_refresh = _cache_add(_SNAPSHOT_LOCK_KEY, lock_token, 15)
    if not owns_refresh:
        # A different worker is refreshing. Give it a brief chance to publish
        # before returning the last known-good snapshot.
        for _ in range(5):
            time.sleep(0.05)
            cached = _cache_get(_SNAPSHOT_CACHE_KEY)
            if _valid_snapshot(cached):
                return cached, False
        stale = _cache_get(_SNAPSHOT_STALE_CACHE_KEY)
        if _valid_snapshot(stale):
            return stale, True
        return {"command": {"orders": [], "fronts": [], "news": []}, "planets": []}, True

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                _get_json,
                ("assignments", "campaigns", "dispatches", "planets"),
            ))
        payload = {
            "command": _normalize(results[0], results[1], results[2]),
            "planets": _normalize_planets(results[3], results[1], results[0]),
        }
        _cache_set(_SNAPSHOT_CACHE_KEY, payload, _SNAPSHOT_SECONDS)
        _cache_set(_SNAPSHOT_STALE_CACHE_KEY, payload, _STALE_SECONDS)
        return payload, False
    except (HelldiversDataError, requests.RequestException):
        logger.warning("Helldivers 2 Galactic War refresh failed", exc_info=True)
        stale = _cache_get(_SNAPSHOT_STALE_CACHE_KEY)
        if _valid_snapshot(stale):
            return stale, True
        return {"command": {"orders": [], "fronts": [], "news": []}, "planets": []}, True
    finally:
        _cache_delete(_SNAPSHOT_LOCK_KEY)


def command_center_status():
    """Return the live-war portion of the shared Galactic snapshot."""
    snapshot, is_stale = _galactic_snapshot()
    return snapshot["command"], is_stale


def planetary_database_status():
    """Return the planet portion of the shared Galactic snapshot."""
    snapshot, is_stale = _galactic_snapshot()
    return snapshot["planets"], is_stale
