"""NWS projections for on-demand questions and the owner dashboard."""

import asyncio
from datetime import UTC, datetime, time, timedelta
import re
from zoneinfo import ZoneInfo

from . import weather_alerts as nws

WEEK = "read_weather_week"
AMOUNTS = "read_weather_hourly_amounts"
READS = frozenset((WEEK, AMOUNTS))
HOUR = timedelta(hours=1)


def label_ok(label: str) -> bool:
    return (
        isinstance(label, str)
        and 1 <= len(label) <= 214
        and (
            all(c.isalpha() or c in " ,.'’()-" for c in label)
            or label in nws.day.city_labels()
        )
    )


def interval(value: str) -> tuple[datetime, datetime]:
    when, duration = value.split("/")
    start = nws.instant(when)
    match = re.fullmatch(r"P(?:([0-9]{1,2})D)?(?:T([0-9]{1,3})H)?", duration)
    nws.require(match and not (start.minute or start.second or start.microsecond))
    hours = int(match[1] or 0) * 24 + int(match[2] or 0)
    nws.require(0 < hours <= 336)
    return start, start + HOUR * hours


def totals(layer: dict) -> list:
    """Preserve accumulation intervals. Never spread a multi-hour total over hours."""
    try:
        factor = {"wmoUnit:mm": 1, "wmoUnit:cm": 10, "wmoUnit:in": 25.4}[layer["uom"]]
        rows = layer["values"]
        nws.require(isinstance(rows, list) and len(rows) <= 512)
        result = []
        for row in rows:
            start, end = interval(row["validTime"])
            nws.require(not result or start >= result[-1][1])
            value = row["value"]
            result.append((start, end, None if value is None else nws.numeric(value, 0, 5000) * factor))
        return result
    except nws.BAD:
        return []


def amount(rows: list, start: datetime, end: datetime, divisor: int = 1) -> float | None:
    cursor, total = start, 0.0
    for left, right, value in rows:
        if right <= start or left >= end:
            continue
        if left != cursor or right > end or value is None:
            return None
        cursor, total = right, total + value
    return round(total / divisor, 3) if cursor == end else None


def rain_hours(layer: dict, first: datetime) -> set:
    """Accept explicit rain only. Unknown, ice and mixed hours cannot establish rain depth."""
    try:
        values = nws.grid_hours(layer, first, 169)
        return {
            t
            for t, items in values.items()
            if isinstance(items, list)
            and items
            and all(item["weather"] in ("rain", "rain_showers", "drizzle") for item in items)
        }
    except nws.BAD:
        return set()


def amounts(layers: dict, start: datetime, end: datetime) -> dict:
    # QPF includes liquid equivalent of frozen precipitation. It is not rain depth.
    precip = amount(layers["quantitativePrecipitation"], start, end)
    snow = amount(layers["snowfallAmount"], start, end, 10)
    ice = amount(layers["iceAccumulation"], start, end)
    rain = None
    if precip is not None and snow == ice == 0:
        if precip == 0 or all(start + i * HOUR in layers["rain"] for i in range((end - start) // HOUR)):
            rain = precip
    return dict(precipitation_mm=precip, rain_mm=rain, snow_cm=snow, ice_mm=ice)


def optional_fields(grid: dict, first: datetime) -> dict:
    output = {}
    for key, units, limit in (
        ("relativeHumidity", {"wmoUnit:percent": 1}, 100),
        ("visibility", {"wmoUnit:m": 0.001, "wmoUnit:km": 1}, 1000000),
        ("windGust", None, 500),
    ):
        try:
            layer = grid[key]
            factor = units[layer["uom"]] if units else 1
            rows = nws.grid_hours(layer, first, 169)
            output[key] = {
                t: nws.numeric(v, 0, limit) * factor for t, v in rows.items() if v is not None
            }
        except nws.BAD:
            output[key] = {}
    return output


def days(
    periods: list, grid: dict, first: datetime, zone: ZoneInfo, metric: bool, count: int, layers: dict
) -> list:
    today = first.astimezone(zone).date()
    midnight = datetime.combine(today, time.min, zone)
    stop = (midnight + timedelta(days=count)).astimezone(UTC)
    slots = {}
    nws.require(type(periods) is list and len(periods) <= 336)
    for period in periods:
        at = nws.instant(period["startTime"])
        if first <= at < stop:
            nws.require(at not in slots and not (at.minute or at.second or at.microsecond))
            nws.require(nws.local_instant(period["startTime"], zone) == at)
            nws.require(nws.local_instant(period["endTime"], zone) == at + HOUR)
            slots[at] = period
    extra = optional_fields(grid, first)
    output = []
    cursor = first
    for i in range(count):
        start = cursor
        end = (midnight + timedelta(days=i + 1)).astimezone(UTC)
        temperatures, labels, probabilities, gusts, humidity, visibility = [], [], [], [], [], []
        while cursor < end:
            row = slots[cursor]
            temperatures.append(nws.temperature(row["temperature"], row["temperatureUnit"], metric))
            try:
                labels.append(nws.condition(row["shortForecast"])[1])
            except (KeyError, ValueError):
                labels.append("Unknown")
            chance = row.get("probabilityOfPrecipitation")
            if chance and chance["value"] is not None:
                nws.require(chance["unitCode"] == "wmoUnit:percent")
                probabilities.append(round(nws.numeric(chance["value"], 0, 100)))
            wind = row.get("windGust")
            if wind is None and cursor in extra["windGust"]:
                wind = dict(unitCode=grid["windGust"]["uom"], value=extra["windGust"][cursor])
            speed = nws.gust(wind, metric)
            if speed is not None:
                gusts.append(speed)
            if cursor in extra["relativeHumidity"]:
                humidity.append(round(extra["relativeHumidity"][cursor]))
            if cursor in extra["visibility"]:
                visibility.append(round(extra["visibility"][cursor], 2))
            cursor += HOUR
        n = len(temperatures)
        nws.require(n and cursor == end)
        output.append(
            dict(
                date=(today + timedelta(days=i)).isoformat(),
                start=start.isoformat(),
                end=end.isoformat(),
                conditions=list(dict.fromkeys(labels)),
                high=max(temperatures),
                low=min(temperatures),
                peak_hourly_chance=max(probabilities) if len(probabilities) == n else None,
                peak_gust=max(gusts) if len(gusts) == n else None,
                peak_humidity=max(humidity) if len(humidity) == n else None,
                min_visibility_km=min(visibility) if len(visibility) == n else None,
                **amounts(layers, start, end),
            )
        )
    return output


def warning_coverage(event: str) -> str:
    # Only identify products that are marine by definition. A rounded point
    # cannot establish that the owner's home is inside an alert polygon.
    marine = {
        "Storm Warning",
        "Gale Warning",
        "Gale Watch",
        "Storm Watch",
        "Hurricane Force Wind Warning",
        "Hurricane Force Wind Watch",
        "Small Craft Advisory",
        "Special Marine Warning",
    }
    return "marine" if event in marine else "unverified"


def degrees_from(reading: dict, metric: bool) -> int:
    unit = {"wmoUnit:degC": "C", "wmoUnit:degF": "F"}[reading["unitCode"]]
    return nws.temperature(reading["value"], unit, metric)


def optional_degrees(reading: dict | None, metric: bool) -> int | None:
    if reading is None or reading.get("value") is None:
        return None
    return degrees_from(reading, metric)


async def observation(grid: str, metric: bool, now: int) -> dict:
    """Use the first NWS grid station, never an arbitrary URL from a response."""
    stations = await nws.fetch(grid + "/stations", {"limit": 1})
    station = stations["features"][0]["properties"]["stationIdentifier"]
    nws.require(re.fullmatch(r"[A-Z0-9]{3,10}", station))
    data = await nws.fetch(nws.NWS + "/stations/" + station + "/observations", {"limit": 12})
    reports = data["features"]
    nws.require(type(reports) is list and 0 < len(reports) <= 12)
    valid = []
    for feature in reports:
        try:
            sample = feature["properties"]
            at = nws.instant(sample["timestamp"])
            if 0 <= now - at.timestamp() <= 10800:
                valid.append((at, sample, degrees_from(sample["temperature"], metric)))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    nws.require(valid)
    when, record, temp = max(valid, key=lambda row: row[0])

    feels = optional_degrees(record.get("windChill"), metric)
    try:
        label = nws.condition(record.get("textDescription"))[1]
    except ValueError:
        label = "Unknown"
    return dict(
        temperature=temp,
        feels_like=optional_degrees(record.get("heatIndex"), metric) if feels is None else feels,
        condition=label,
        observed_at=when.isoformat(),
        units="°C" if metric else "°F",
    )


async def read(op: str, values: dict, now: int) -> dict:
    place = values.get("place")
    if not place:
        return {"status": "no_saved_city"}
    units = values.get("units", "fahrenheit")
    nws.require(units in ("celsius", "fahrenheit") and label_ok(place["label"]))
    metric = units == "celsius"
    point, zone, grid = await nws.location(place)
    if op == "observation":
        return await observation(grid, metric, now)
    first = datetime.fromtimestamp(now // 3600 * 3600, UTC)
    hourly, raw = await asyncio.gather(nws.fetch(grid + "/forecast/hourly", {}), nws.fetch(grid, {}))
    periods, data = hourly["properties"]["periods"], raw["properties"]
    issued = nws.instant(hourly["properties"]["updateTime"])
    nws.require(0 <= now - issued.timestamp() <= 86400)
    grid_issued = nws.instant(data["updateTime"])
    nws.require(0 <= now - grid_issued.timestamp() <= 86400)
    layers = {
        key: totals(data.get(key))
        for key in ("quantitativePrecipitation", "snowfallAmount", "iceAccumulation")
    }
    layers["rain"] = rain_hours(data.get("weather"), first)
    if op == AMOUNTS:
        result = nws.forecast(periods, data, values, zone, now)
        for row in result["hours"]:
            start = nws.instant(row["start"])
            row.update(amounts(layers, start, start + HOUR))
        status, warnings = await nws.official(point, now)
        for item in warnings:
            item["coverage"] = warning_coverage(item["event"])
        return dict(result, warnings_status=status, warnings=warnings)
    nws.require(op == WEEK)
    count = values["requested_days"]
    nws.require(type(count) is int and 1 <= count <= 7)
    return dict(
        status="ready",
        city=place["label"],
        source=nws.SOURCE,
        units=units,
        time_zone=zone,
        issued_at=min(issued, grid_issued).isoformat(),
        days=days(periods, data, first, ZoneInfo(zone), metric, count, layers),
    )
