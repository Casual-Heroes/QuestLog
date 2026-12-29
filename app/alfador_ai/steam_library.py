"""Owner-only Steam library reader. No library persistence."""
import asyncio
import json
import httpx
from datetime import UTC, datetime
import os
import re
from secrets import SystemRandom
import time
import unicodedata

from sqlalchemy import BigInteger, Boolean, Column, MetaData, String, Table, select, update

from app.utils import steam_measurement, steam_quota
from . import reminders, schema, service
from .protocol import digest, opaque

OP = "read_steam_library"
CONSENT = Table(
    "web_alfador_steam_library_consent", MetaData(),
    Column("owner_id", BigInteger, primary_key=True),
    Column("enabled", Boolean, nullable=False),
    Column("generation", String(64), nullable=True),
    Column("revision", BigInteger, nullable=False),
    mysql_engine="InnoDB", mysql_charset="utf8mb4",
)
ALIASES = {
    "grandtheftauto": "gta", "finalfantasy": "ff", "baldursgate": "bg",
    "reddeadredemption": "rdr", "theelderscrolls": "tes", "residentevil": "re",
}
ROMAN = {v: str(i) for i, v in enumerate(
    "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX".lower().split(), 1
)}
INVISIBLE = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")


def enabled() -> bool:
    return os.environ.get("ALFADOR_STEAM_LIBRARY_ENABLED") == "true"


def link(db, owner: int, *, initialize: bool = False) -> tuple[str | None, str | None]:
    from app.questlog_web.models import WebUser
    sid = db.execute(select(WebUser.steam_id).where(WebUser.id == owner).with_for_update()).scalar_one()
    if not sid:
        return None, None
    if not re.fullmatch("[0-9]{17}", sid):
        reminders.fail("permission_denied", 403)
    identity = digest("steam-identity:" + sid)
    table = schema.steam_links
    row = db.execute(select(table).where(table.c.owner_id == owner).with_for_update()).mappings().first()
    if row is None and initialize:
        # Only an explicit opt-in may initialize a legacy profile under the owner lock.
        generation = opaque()
        db.execute(table.insert().values(owner_id=owner, identity_digest=identity, generation=generation))
        return sid, generation
    if not row or row["identity_digest"] != identity:
        reminders.fail("permission_denied", 403)
    if not row["generation"]:
        reminders.fail("permission_denied", 403)
    return sid, row["generation"]


def binding(db, owner: int) -> tuple[str | None, str | None, int]:
    if not enabled():
        return None, None, 0
    row = db.execute(select(CONSENT).where(CONSENT.c.owner_id == owner)).mappings().first()
    if not row or not row["enabled"]:
        return None, None, 0
    sid, generation = link(db, owner)
    if sid and generation != row["generation"]:
        return None, None, 0
    return sid, generation, row["revision"]


def saved_opt_in(db, owner: int) -> bool:
    """Display withdrawal only. This flag cannot authorize a library read."""
    return db.scalar(select(CONSENT.c.enabled).where(CONSENT.c.owner_id == owner)) is True


def save(db, owner: int, allow: bool) -> None:
    service.account(db, owner)
    if allow and not enabled():
        reminders.fail("permission_denied", 403)
    generation = link(db, owner, initialize=True)[1] if allow else None
    if allow and not generation:
        reminders.fail("permission_denied", 403)
    row = db.execute(select(CONSENT).where(CONSENT.c.owner_id == owner).with_for_update()).mappings().first()
    if not allow and (not row or (not enabled() and not row["enabled"])):
        return
    stmt = update(CONSENT).where(CONSENT.c.owner_id == owner) if row else CONSENT.insert().values(owner_id=owner)
    db.execute(stmt.values(enabled=allow, generation=generation, revision=row["revision"] + 1 if row else 1))
    service.audit(db, "steam_library", "allow" if allow else "revoke", owner=owner)


def clean(text: str) -> str:
    if not isinstance(text, str) or len(text) > 1024:
        raise ValueError
    text = INVISIBLE.sub("", text)
    return " ".join("".join(" " if c.isspace() else c for c in text if c.isprintable() or c.isspace()).split())


def keys(text: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", clean(text).translate(str.maketrans("", "", "™®©℠"))).casefold()
    folded = "".join(c for c in folded if not unicodedata.category(c).startswith("M"))
    words = re.findall(r"[^\W_]+", folded)
    plain = "".join(words)
    numeric = "".join(ROMAN.get(w, w) for w in words)
    forms = {plain, numeric}
    for title, alias in ALIASES.items():
        for term in (plain, numeric):
            if term.startswith(title):
                forms.add(alias + term[len(title):])
    return forms


def options(args: dict) -> tuple:
    if type(args) is not dict or args.keys() - {"search", "order", "show", "limit"}:
        reminders.fail()
    show = args.get("show", "all")
    order = args.get("order", "most_played")
    limit = args.get("limit", 10)
    if (show not in ("all", "played", "unplayed", "recent")
            or order not in ("most_played", "most_recent", "least_recent", "random", "name")
            or type(limit) is not int or not 1 <= limit <= 25):
        reminders.fail()
    search = args.get("search", "")
    if "search" in args and (not isinstance(search, str) or not 1 <= len(search) <= 80 or "" in keys(search)):
        reminders.fail()
    return show, order, limit, keys(search) if search else None


def number(n: int, minimum: int = 0) -> int:
    if type(n) is not int or not minimum <= n <= 2**32 - 1:
        raise ValueError
    return n


def stamp(t: int) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat()


def recent_index(data: dict) -> dict | None:
    """Only a complete, independently verified recent list can establish absence."""
    if data.get("recent_complete") is not True:
        return None
    recent = data["recent"]["response"]
    entries = recent.get("games", [])
    if type(entries) is not list or number(recent["total_count"]) != len(entries) or len(entries) > 25000:
        raise ValueError
    index = {}
    for game in entries:
        app = number(game["appid"], 1)
        if app in index:
            raise ValueError
        index[app] = number(game["playtime_2weeks"])
    return index


def project(data: dict, query: tuple, now: int) -> dict:
    # Visibility is separate trusted adapter evidence, never a client argument.
    if data["visibility"] == "private":
        return {"status": "private"}
    if data["visibility"] != "verified":
        raise ValueError
    response = data["owned"]["response"]
    rows = response.get("games", [])
    if type(rows) is not list or number(response["game_count"]) != len(rows) or len(rows) > 25000:
        raise ValueError
    index = recent_index(data)
    show, order, limit, search = query
    total = unplayed = 0
    games = []
    seen = set()
    for row in rows:
        app = number(row["appid"], 1)
        if app in seen:
            raise ValueError
        seen.add(app)
        if data["public_apps"].get(app) is False:
            continue
        if data["public_apps"].get(app) is not True:
            raise ValueError
        name = clean(row["name"])
        if not name or len(name) > 200:
            raise ValueError
        minutes = number(row["playtime_forever"])
        recent = row.get("playtime_2weeks")
        if index is not None:
            observed = index.get(app, 0)
            if recent is not None and number(recent) != observed:
                raise ValueError
            recent = observed
        if recent is not None and number(recent) > minutes:
            raise ValueError
        last = number(row["rtime_last_played"]) if row.get("rtime_last_played") is not None else 0
        if last > now:
            raise ValueError
        total += 1
        unplayed += minutes == 0
        if show == "recent" and recent is None and minutes:
            raise ValueError
        if (show == "played" and not minutes or show == "unplayed" and minutes
                or show == "recent" and not recent):
            continue
        if search and not any(q in title for title in keys(name) for q in search):
            continue
        games.append(dict(app_id=app, name=name, minutes_total=minutes, minutes_two_weeks=recent,
                          last_played=stamp(last) if last else None))
    if rows and not total:
        raise ValueError
    matched = len(games)
    games.sort(key=lambda g: (g["name"].casefold(), g["app_id"]))
    if order == "most_played":
        field = "minutes_two_weeks" if show == "recent" else "minutes_total"
        games.sort(key=lambda g: g[field], reverse=True)
    elif order in ("most_recent", "least_recent"):
        games.sort(key=lambda g: g["last_played"] or (" " if order == "most_recent" else "~"),
                   reverse=order == "most_recent")
    elif order == "random":
        games = SystemRandom().sample(games, min(limit, matched))
    return dict(status="ready", fetched_at=stamp(now), total_games=total,
                unplayed_games=unplayed, matched=matched, games=games[:limit])




def load(bound: tuple, query: tuple, started: float) -> dict:
    if not bound[0]:
        return {"status": "not_linked"}

    async def bounded():
        async with asyncio.timeout(8 - (time.monotonic() - started)):
            return await fetch(bound[0], True) if query[0] == "recent" else await fetch(bound[0])

    try:
        if time.monotonic() - started >= 8:
            raise TimeoutError
        return project(asyncio.run(bounded()), query, int(time.time()))
    except (OSError, LookupError, ValueError, TypeError, AttributeError, OverflowError):
        return {"status": "unavailable"}

MAX_BYTES = 16 * 1024 * 1024


def unique(fields: list) -> dict:
    obj = dict(fields)
    if len(obj) != len(fields):
        raise ValueError
    return obj


async def request(sid: str, recent: bool = False) -> dict:
    key = os.environ.get("STEAM_API_KEY", "")
    if not key or not re.fullmatch(r"[0-9]{17}", sid):
        raise ValueError
    method = "GetRecentlyPlayedGames" if recent else "GetOwnedGames"
    params = {"steamid": sid, "include_appinfo": "true"}
    if not recent:
        params["include_played_free_games"] = "true"
    # Direct transport avoids client URL logging, redirects, environment proxies and cookies.
    req = httpx.Request("GET", f"https://api.steampowered.com/IPlayerService/{method}/v1/",
                        params=params, headers={"x-webapi-key": key, "Accept-Encoding": "identity"})
    buf = bytearray()
    try:
        async with httpx.AsyncHTTPTransport(retries=0, trust_env=False) as transport:
            await asyncio.to_thread(steam_quota.reserve)
            await asyncio.to_thread(steam_measurement.record_attempt)
            res = await transport.handle_async_request(req)
            try:
                if (res.status_code != 200 or res.headers.get("content-encoding", "identity") != "identity"
                        or res.headers.get("content-type", "").split(";")[0].lower() != "application/json"):
                    raise ValueError
                async for chunk in res.aiter_raw():
                    if len(buf) + len(chunk) > MAX_BYTES:
                        raise ValueError
                    buf.extend(chunk)
            finally:
                await res.aclose()
        data = json.loads(buf.decode("utf8"), object_pairs_hook=unique)
        if type(data) is not dict or set(data) != {"response"} or type(data["response"]) is not dict:
            raise ValueError
        return data
    except (httpx.HTTPError, RecursionError, UnicodeError):
        raise OSError("Steam unavailable") from None


def shared(row: dict) -> bool:
    # These are defensive exclusions, not a claim that Steam supplies flags.
    flags = [row[k] for k in ("private", "is_private", "is_private_game") if k in row]
    if not all(type(flag) is bool for flag in flags):
        raise ValueError
    return not any(flags)


def adapt(owned: dict) -> dict:
    reply = owned["response"]
    if reply == {"private": True} and reply["private"] is True:
        return {"visibility": "private"}
    rows = reply.get("games", [])
    if (not shared(reply) or type(rows) is not list or len(rows) > 25000
            or number(reply["game_count"]) != len(rows)):
        raise ValueError
    allowed = {number(row["appid"], 1): shared(row) for row in rows}
    if len(allowed) != len(rows):
        raise ValueError
    return dict(visibility="verified", public_apps=allowed, owned=owned)


async def fetch(steam_id: str, recent: bool = False) -> dict:
    if not enabled():
        raise OSError("Disabled")
    data = adapt(await request(steam_id))
    if recent and data["visibility"] == "verified":
        rows = data["owned"]["response"].get("games", [])
        if any(data["public_apps"][row["appid"]] and number(row["playtime_forever"])
               and row.get("playtime_2weeks") is None for row in rows):
            extra = await request(steam_id, True)
            if not shared(extra["response"]):
                raise ValueError
            data.update(recent=extra, recent_complete=True)
            recent_index(data)
            for row in extra["response"].get("games", []):
                if not shared(row):
                    data["public_apps"][row["appid"]] = False
    return data
