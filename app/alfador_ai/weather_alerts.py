"""Isolated Personal projections. No scheduling, credentials in replies or location overrides."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import math
import re
import time
from zoneinfo import ZoneInfo, available_timezones

import httpx
from sqlalchemy import insert, select, update

from . import dashboard_day as day, reminders, schema
from .protocol import digest
from . import weather_week

ALERT = "read_weather_alerts"
HOURLY = "read_weather_hourly"
READS = frozenset({ALERT, HOURLY})
FAILED = {"status": "unavailable"}
BAD = (
    ValueError,
    TypeError,
    LookupError,
    OverflowError,
    ArithmeticError,
    AttributeError,
    RecursionError,
    OSError,
    httpx.HTTPError,
)


def require(valid: bool) -> None:
    if not valid:
        raise ValueError


def unique(pairs: list) -> dict:
    data = dict(pairs)
    require(len(data) == len(pairs))
    return data


def inputs(saved: dict) -> dict:
    return saved.get("day") or {}


def admission(db, owner: int, now: int) -> None:
    # The authenticated account is locked across all device grants.
    rates = schema.rates
    key = digest(f"personal:alert:{owner}")
    recent = db.execute(
        select(rates.c.window, rates.c.count).where(rates.c.key == key, rates.c.window >= now // 60 - 15)
    ).all()
    if any(window * 60 + offset > now for window, offset in recent):
        reminders.fail("rate_limited", 429)
    db.execute(insert(rates).values(key=key, window=now // 60, count=now % 60 + 900))


def retry_after_failure(db, owner: int, now: int) -> None:
    rates = schema.rates
    db.execute(
        update(rates)
        .where(rates.c.key == digest(f"personal:alert:{owner}"), rates.c.window == now // 60)
        .values(count=now % 60 + 300)
    )


def stamp(epoch: int) -> str:
    require(type(epoch) is int)
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def instant(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    require(dt.tzinfo is not None)
    return dt.astimezone(UTC)


async def fetch(url: str, params: dict, headers: dict | None = None) -> dict:
    # Direct transport avoids HTTP client INFO logging of provider query strings.
    request = httpx.Request(
        "GET",
        url,
        params=params,
        headers={
            "User-Agent": "QuestLog-Alfador/1.0 (https://questlog.casual-heroes.com/)",
            "Accept-Encoding": "identity",
            **(headers or {}),
        },
    )
    async with httpx.AsyncHTTPTransport(trust_env=False, retries=0) as transport:
        reply = await transport.handle_async_request(request)
        try:
            require(
                reply.status_code == 200
                and reply.headers.get("content-encoding", "identity") == "identity"
            )
            raw = bytearray()
            async for chunk in reply.aiter_raw():
                require(len(raw) + len(chunk) <= 524288)
                raw.extend(chunk)
            obj = json.loads(raw, object_pairs_hook=unique, parse_float=Decimal)
            require(type(obj) is dict)
            return obj
        finally:
            await reply.aclose()


NWS = "https://api.weather.gov"
SOURCE = "National Weather Service"
# Only emit known labels. Never pass provider prose to the model.
CONDITIONS = (
    ("thunderstorm", r"thunderstorms?|t-storms?", "Thunderstorm"),
    ("ice", r"freezing (?:rain|drizzle|spray)|sleet|ice pellets?|wintry mix|hail", "Ice"),
    ("snow", r"snow(?:fall)?|flurries|blizzard", "Snow"),
    ("rain", r"rain(?:fall)?|showers?|drizzle", "Rain"),
    ("fog", r"fog|mist", "Fog"),
    ("cloud", r"cloudy|clouds|overcast|partly sunny", "Cloudy"),
    ("clear", r"clear|sunny|fair", "Clear"),
)


def condition(text: str) -> tuple[str, str]:
    require(isinstance(text, str) and 0 < len(text) <= 200)
    for kind, pattern, label in CONDITIONS:
        if re.search(r"\b(?:" + pattern + r")\b", text, re.I):
            return kind, label
    raise ValueError


def numeric(value, low: float, high: float) -> float:
    require(type(value) in (int, float, Decimal) and math.isfinite(value) and low <= value <= high)
    return float(value)


def temperature(value, unit: str, metric: bool) -> int:
    v = numeric(value, -150, 150)
    require(unit in ("C", "F"))
    if metric != (unit == "C"):
        v = (v - 32) * 5 / 9 if metric else v * 9 / 5 + 32
    return round(numeric(v, -150, 150))


def gust(value: dict | None, metric: bool) -> int | None:
    if value is None or value["value"] is None:
        return None
    kph = (
        numeric(value["value"], 0, 500)
        * {
            "wmoUnit:km_h-1": 1,
            "wmoUnit:m_s-1": 3.6,
            "wmoUnit:mi_h-1": 1.609344,
            "wmoUnit:kt": 1.852,
            "wmoUnit:kn": 1.852,
        }[value["unitCode"]]
    )
    return round(numeric(kph if metric else kph / 1.609344, 0, 500))


def grid_hours(layer: dict, first: datetime, hours: int = 24) -> dict:
    # NWS collapses consecutive equal hours into half-open ISO intervals.
    result = {}
    for row in layer["values"]:
        when, duration = row["validTime"].split("/")
        start = instant(when)
        require(not (start.minute or start.second or start.microsecond))
        match = re.fullmatch(r"P(?:([0-9]{1,2})D)?(?:T([0-9]{1,3})H)?", duration)
        require(match is not None)
        length = int(match[1] or 0) * 24 + int(match[2] or 0)
        require(0 < length <= 336)
        end = min(first + timedelta(hours=hours), start + timedelta(hours=length))
        t = max(first, start)
        while t < end:
            require(t not in result)
            result[t] = row["value"]
            t += timedelta(hours=1)
    return result


def point_zone(name: str) -> ZoneInfo:
    require(isinstance(name, str) and 0 < len(name) <= 64 and name in available_timezones())
    return ZoneInfo(name)


def local_instant(text: str, zone: ZoneInfo) -> datetime:
    # Validate the supplied offset at the absolute instant, including both folds.
    require(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)", text))
    local = datetime.fromisoformat(text)
    utc = local.astimezone(UTC)
    require(utc.astimezone(zone).utcoffset() == local.utcoffset())
    return utc


def forecast(periods: list, grid: dict, settings: dict, zone: str, now: int) -> dict:
    units = settings.get("units", "fahrenheit")
    require(units in ("celsius", "fahrenheit"))
    metric = units == "celsius"
    city = settings["place"]["label"]
    require(weather_week.label_ok(city))
    first = datetime.fromtimestamp(now // 3600 * 3600, UTC)
    apparent = grid["apparentTemperature"]
    feels = grid_hours(apparent, first)
    unit = {"wmoUnit:degC": "C", "wmoUnit:degF": "F"}[apparent["uom"]]
    wind = grid.get("windGust")
    gusts = grid_hours(wind, first) if wind else {}
    location_zone = point_zone(zone)
    slots = {}
    for row in periods:
        t = instant(row["startTime"])
        if first <= t < first + timedelta(days=1):
            local_instant(row["startTime"], location_zone)
            require(
                t not in slots and local_instant(row["endTime"], location_zone) == t + timedelta(hours=1)
            )
            slots[t] = row
    require(len(slots) == 24)
    hours = []
    for i in range(24):
        t = first + timedelta(hours=i)
        h = slots[t]
        kind, label = condition(h["shortForecast"])
        chance = h.get("probabilityOfPrecipitation")
        probability = None
        if chance is not None and chance["value"] is not None:
            require(chance["unitCode"] == "wmoUnit:percent")
            probability = round(numeric(chance["value"], 0, 100))
        speed = h.get("windGust")
        if "windGust" not in h and gusts.get(t) is not None:
            speed = {"value": gusts[t], "unitCode": wind["uom"]}
        hours.append(
            dict(
                start=t.isoformat(),
                kind=kind,
                condition=label,
                temperature=temperature(h["temperature"], h["temperatureUnit"], metric),
                feels_like=temperature(feels[t], unit, metric),
                wind_gust=gust(speed, metric),
                precipitation_chance=probability,
            )
        )
    return dict(status="ready", city=city, units=units, time_zone=zone, source=SOURCE, hours=hours)


LEVELS = ("Extreme", "Severe", "Moderate", "Minor", "Unknown")
VTEC = re.compile(r"/O\.([A-Z]{3})\.([A-Z0-9]{4}\.[A-Z]{2}\.[A-Z]\.\d{4})\.(\d{6}T\d{4}Z)-\d{6}T\d{4}Z/")


def warnings(payload: dict, now: int) -> list:
    require(
        payload["type"] == "FeatureCollection"
        and type(payload["features"]) is list
        and not (payload.get("pagination") or {}).get("next")
    )
    latest = {}
    for feature in payload["features"]:
        p = feature["properties"]
        if p["status"] in ("Test", "Exercise", "System", "Draft"):
            continue
        require(p["status"] == "Actual" and p["messageType"] in ("Alert", "Update", "Cancel"))
        if p["messageType"] != "Cancel" and not p.get("parameters", {}).get("VTEC"):
            if (
                min(
                    instant(p.get("ends") or p["expires"]).timestamp(), instant(p["expires"]).timestamp()
                )
                <= now
            ):
                continue
        sent = instant(p["sent"])
        require(sent.timestamp() <= now)
        start = instant(p.get("onset") or p["effective"])
        end = instant(p.get("ends") or p["expires"])
        codes = p["parameters"]["VTEC"]
        require(isinstance(codes, list) and len(codes) == 1)
        action, key, begin = VTEC.fullmatch(codes[0]).groups()
        year = start.year if begin == "000000T0000Z" else datetime.strptime(begin, "%y%m%dT%H%MZ").year
        require(begin != "000000T0000Z" or p.get("onset"))
        identity = f"nws-{year}-{key}"
        retired = (
            action in ("CAN", "EXP", "UPG")
            or p["messageType"] == "Cancel"
            or end.timestamp() <= now
            or instant(p["expires"]).timestamp() <= now
        )
        require(retired or action in ("NEW", "CON", "EXT", "EXA", "EXB", "COR", "ROU"))
        item = None
        if not retired:
            require(
                end > start
                and p["severity"] in LEVELS
                and re.fullmatch(r"[A-Za-z][A-Za-z /()-]{1,79}", p["event"])
            )
            item = dict(
                id=identity,
                event=p["event"],
                severity=p["severity"],
                issuer="National Weather Service",
                starts_at=start.isoformat(timespec="seconds"),
                ends_at=end.isoformat(timespec="seconds"),
            )
        if identity in latest:
            previous, old = latest[identity]
            if previous > sent or (previous == sent and old is None):
                continue
            require(previous != sent or item is None or item == old)
        latest[identity] = (sent, item)
    return sorted(
        (w for _, w in latest.values() if w),
        key=lambda w: (LEVELS.index(w["severity"]), w["ends_at"], w["id"]),
    )[:20]


async def official(point: str, now: int) -> tuple:
    try:
        async with asyncio.timeout(3):
            data = await fetch(NWS + "/alerts/active", {"point": point})
            return "ready", warnings(data, now)
    except BAD:
        return "unavailable", []


async def location(place: dict) -> tuple[str, str, str]:
    lat, lon = day.coarse(place["latitude"], place["longitude"])
    if -20 < lon < 110 or lat < -30:
        raise ValueError
    point = f"{lat:.1f},{lon:.1f}"
    props = (await fetch(NWS + "/points/" + point, {}))["properties"]
    zone = point_zone(props["timeZone"]).key
    office, x, y = props["gridId"], props["gridX"], props["gridY"]
    require(re.fullmatch("[A-Z]{3}", office) and all(type(i) is int and 0 <= i <= 9999 for i in (x, y)))
    # Never follow a returned URL or redirect.
    grid_url = f"{NWS}/gridpoints/{office}/{x},{y}"
    return point, zone, grid_url


async def read(op: str, values: dict, now: int) -> dict:
    require(op in READS)
    place = values.get("place")
    if not place:
        return {"status": "no_saved_city"}
    point, zone, grid_url = await location(place)
    hourly, grid, (status, items) = await asyncio.gather(
        fetch(grid_url + "/forecast/hourly", {}), fetch(grid_url, {}), official(point, now)
    )
    result = forecast(hourly["properties"]["periods"], grid["properties"], values, zone, now)
    return dict(result, warnings_status=status, warnings=items)


def load(op: str, values: dict, now: int, started: float) -> dict:
    async def bounded():
        async with asyncio.timeout_at(
            asyncio.get_running_loop().time() + started + 8 - time.monotonic()
        ):
            require(time.monotonic() - started < 8)
            if op in weather_week.READS or op == "observation":
                return await weather_week.read(op, values, now)
            return await read(op, values, now)

    try:
        result = asyncio.run(bounded())
        require(time.monotonic() - started < 8 and len(json.dumps(result)) < 63000)
        return result
    except BAD:
        return FAILED


def current(op: str, result: dict, now: int, final: int) -> bool:
    if result["status"] != "ready":
        return True
    zone = ZoneInfo(result["time_zone"])
    return datetime.fromtimestamp(now, zone).date() == datetime.fromtimestamp(final, zone).date() and (
        op not in READS | weather_week.READS
        or (
            now // 3600 == final // 3600
            and all(instant(w["ends_at"]).timestamp() > final for w in result.get("warnings", []))
        )
    )
