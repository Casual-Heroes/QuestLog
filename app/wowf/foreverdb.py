"""Server-side ForeverDB quest browsing for QuestLog."""

import hashlib
import os
import re
from urllib.parse import urlsplit

import requests
from django.core.cache import cache

from .battlenet import BattleNetUnavailable, _read_json

API_URL = "https://api.foreverdb.net/api/v1/quests"
SOURCE_URL = "https://foreverdb.net"
PAGE_SIZE = 25
MAX_PAGE = 1000
COOLDOWN_KEY = "wowf:foreverdb:quota-pause"


def _text(value):
    return value if isinstance(value, str) and len(value) <= 160 and value.isprintable() else ""


def _level(value):
    return value if type(value) is int and 0 <= value <= 100 else None


def _quest(row):
    if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] <= 0 or not _text(row.get("name")):
        return None
    zone = row.get("zone")
    url = _text(row.get("url"))
    try:
        link = urlsplit(url)
    except ValueError:
        url = ""
    else:
        if (link.scheme, link.netloc) != ("https", "foreverdb.net") or not re.fullmatch(
            rf"/quest/{row['id']}(?:-[a-z0-9-]+)?", link.path, flags=re.IGNORECASE
        ) or link.query or link.fragment:
            url = ""
    return {
        "quest_id": row["id"],
        "name": row["name"],
        "quest_level": _level(row.get("level")),
        "minimum_level": _level(row.get("requiredLevel")),
        "zone_name": _text(zone.get("n")) if isinstance(zone, dict) else "",
        "known_in_forever": row.get("knownInForever") is True,
        "url": url,
    }


def search_quests(query, page):
    api_key = os.environ.get("FOREVER_DB", "").strip()
    if not api_key:
        return None
    exact_id = bool(re.fullmatch(r"[0-9]{1,10}", query))
    offset = 0 if exact_id else (page - 1) * PAGE_SIZE
    digest = hashlib.sha256(f"{offset}:{query.casefold()}".encode()).hexdigest()
    cache_key = f"wowf:foreverdb:quests:v1:{digest}"
    result = cache.get(cache_key)
    if result is not None:
        return result
    if cache.get(COOLDOWN_KEY):
        return None

    url = f"{API_URL}/{int(query)}" if exact_id else API_URL
    params = {} if exact_id else {"limit": PAGE_SIZE, "offset": offset}
    if query and not exact_id:
        params["q"] = query
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                url, params=params, headers={
                    "X-API-Key": api_key,
                    "User-Agent": "QuestLog/1.0 (+https://questlog.casual-heroes.com)",
                }, timeout=(2, 3), allow_redirects=False, stream=True,
            ) as response:
                if response.status_code in (402, 429):
                    retry = response.headers.get("Retry-After", "")
                    delay = min(3600, max(60, int(retry))) if re.fullmatch(r"[0-9]{1,8}", retry) else 60
                    cache.set(COOLDOWN_KEY, True, timeout=delay)
                    return None
                if response.status_code == 404 and exact_id:
                    result = {"quests": [], "build": "", "has_next": False}
                    cache.set(cache_key, result, timeout=300)
                    return result
                payload = _read_json(response)
    except (BattleNetUnavailable, requests.RequestException, ValueError, RecursionError):
        return None

    data = payload.get("data")
    meta = payload.get("meta")
    if not isinstance(meta, dict) or not (isinstance(data, dict) if exact_id else isinstance(data, list)):
        return None
    rows = [data] if exact_id else data[:PAGE_SIZE]
    quests = [quest for row in rows if (quest := _quest(row))]
    if rows and not quests:
        return None
    if exact_id and quests[0]["quest_id"] != int(query):
        return None
    result = {
        "quests": quests,
        "build": _text(meta.get("build")),
        "has_next": not exact_id and page < MAX_PAGE and bool(meta.get("next")),
    }
    cache.set(cache_key, result, timeout=600)
    return result
