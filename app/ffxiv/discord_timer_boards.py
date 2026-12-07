"""Configuration and server-rendered messages for Discord and Fluxer FFXIV timers."""
import json
import re
from functools import lru_cache
from pathlib import Path

GATHERING = "ffxiv_gathering"
RESETS = "ffxiv_resets"
OCEAN = "ffxiv_ocean"
BOARD_EVENTS = {GATHERING, RESETS, OCEAN}
GATHER_URL = "https://questlog.casual-heroes.com/ffxiv/tools/gathering/"
RESET_URL = "https://questlog.casual-heroes.com/ffxiv/tools/resets/"
OCEAN_URL = "https://questlog.casual-heroes.com/ffxiv/tools/ocean-fishing/"
DAY = 86400
ET_HOUR = 175
ET_DAY = 24 * ET_HOUR
GATHER_SECTIONS = ("spawned", "active", "upcoming")
RESET_SECTIONS = ("recent", "next")
RESET_INTERVALS = {"daily": (15 * 3600, DAY), "weekly": (5 * DAY + 8 * 3600, 7 * DAY)}
NODE_TYPES = ("Unspoiled", "Legendary", "Ephemeral")


def board_settings(event: str, raw: dict) -> dict:
    """Validate and canonicalize the settings posted by the authorized admin."""
    defaults = {"mode": "live", "fluxer_mode": "live"}
    if event == GATHERING:
        defaults.update(sections=["spawned", "active"], expansion=0, job="", kind="", items="")
    elif event == RESETS:
        defaults.update(sections=["recent", "next"], cadences=["daily", "weekly"])
    if not isinstance(raw, dict) or raw.keys() - defaults.keys():
        raise ValueError("Invalid FFXIV broadcast settings.")
    options = {**defaults, **raw}
    if any(options[key] not in ("live", "digest", "off") for key in ("mode", "fluxer_mode")):
        raise ValueError("Select a valid broadcast delivery mode.")
    if event == OCEAN:
        return options
    choices = GATHER_SECTIONS if event == GATHERING else RESET_SECTIONS
    options["sections"] = _selection(options["sections"], choices, "board sections")
    if event == RESETS:
        options["cadences"] = _selection(options["cadences"], RESET_INTERVALS, "reset types")
    else:
        if (type(options["expansion"]) is not int or options["expansion"] not in range(0, 8)
                or options["job"] not in ("", "BTN", "MIN", "FSH")
                or options["kind"] not in ("", *NODE_TYPES)):
            raise ValueError("Select a valid gathering filter.")
        items = options["items"]
        if not isinstance(items, str) or len(items) > 400 or len(items.split(",")) > 20:
            raise ValueError("Enter up to 20 comma-separated item names (400 characters total).")
        options["items"] = ", ".join(dict.fromkeys(item.strip() for item in items.split(",") if item.strip()))
    return options


def _selection(value: list, choices, label: str) -> list:
    if (not isinstance(value, list) or not value or len(value) > len(choices)
            or any(not isinstance(item, str) or item not in choices for item in value)):
        raise ValueError(f"Select at least one of the available {label}.")
    return [item for item in choices if item in value]


def stored_settings(event: str, stored: str | None, reset_flags: str | None, *, fluxer=False) -> dict:
    try:
        options = board_settings(event, json.loads(stored) if stored else {})
    except ValueError:
        return board_settings(event, {"mode": "off", "fluxer_mode": "off"})
    if fluxer:
        options["mode"] = options["fluxer_mode"]
    if event == RESETS and reset_flags and (fluxer or not stored):
        options["cadences"] = [kind for kind in RESET_INTERVALS if kind in reset_flags.split(",")]
    return options


@lru_cache(maxsize=1)
def gathering_nodes() -> tuple:
    path = Path(__file__).resolve().parent / "static/data/ffxiv_gathering_nodes.json"
    nodes = json.loads(path.read_text(encoding="utf-8"))
    return tuple(node for node in nodes if node.get("limitType") in NODE_TYPES and node.get("times"))


def _eligible(node: dict, options: dict, items: set) -> bool:
    return (
        options["expansion"] in (0, int(node["patch"] or 0))
        and options["job"] in ("", node["job"])
        and options["kind"] in ("", node["limitType"])
        and (not items or any(item.casefold() in items for item in node["items"]))
    )


def _markdown(text: str) -> str:
    return re.sub(r"([\\`*_~|<>\[\]@])", r"\\\1", text)


def _node_line(node: dict, timestamp: int, upcoming: bool) -> str:
    name = _markdown(node["name"])
    items = ", ".join(_markdown(item) for item in node["items"][:4])
    coords = node.get("coords") or []
    location = f" · ({coords[0]}, {coords[1]})" if len(coords) == 2 else ""
    timing = "Opens" if upcoming else "Closes"
    return (f"[{name}]({GATHER_URL}?node={node['id']}) · {node['job']} Lv{node['lvl']}{location}\n"
            f"{items} · {timing} <t:{timestamp}:R>")


def _node_field(name: str, rows: list, upcoming: bool, empty: str) -> dict:
    lines = []
    length = 0
    for timestamp, node in rows[:5]:
        line = _node_line(node, timestamp, upcoming)
        if length + len(line) + 2 > 940:
            break
        lines.append(line)
        length += len(line) + 2
    if len(rows) > len(lines):
        lines.append(f"[+{len(rows) - len(lines)} more]({GATHER_URL})")
    return _field(name, "\n\n".join(lines) or empty)


def _field(name: str, value: str) -> dict:
    return {"name": name, "value": value, "inline": False}


def gathering_snapshot(options: dict, now: int) -> tuple[dict, int] | None:
    spawned, active, upcoming = [], [], []
    day = now // ET_DAY * ET_DAY
    hour = now // ET_HOUR * ET_HOUR
    items = {item.strip().casefold() for item in options["items"].split(",") if item.strip()}
    for node in gathering_nodes():
        if not _eligible(node, options, items):
            continue
        times = [day + h * ET_HOUR for h in node["times"]]
        start = max(t if t <= now else t - ET_DAY for t in times)
        end = start + node["uptime"] * ET_HOUR // 60
        if now < end:
            (spawned if start == hour else active).append((end, node))
        upcoming.append((min(t if t > now else t + ET_DAY for t in times), node))
    order = lambda row: (row[0], row[1]["id"])
    spawned.sort(key=order)
    active.sort(key=order)
    upcoming.sort(key=order)
    digest = options["mode"] == "digest"
    if digest and (not spawned or now - hour >= 75):
        return None
    sections = ("spawned",) if digest else options["sections"]
    labels = {
        "spawned": ("Just Spawned", spawned, False, "No matching nodes just spawned."),
        "active": ("Still Active", active if "spawned" in sections else sorted(active + spawned, key=order),
                   False, "No other matching nodes are active."),
        "upcoming": ("Coming Up", upcoming, True, "No matching spawns."),
    }
    return ({
        "title": "FFXIV Gathering", "url": GATHER_URL,
        "description": f"[View all gathering timers]({GATHER_URL})",
        "color": 0x57C75E,
        "fields": [_node_field(*labels[section]) for section in sections],
        "footer": {"text": "QuestLog Gathering Timers"},
    }, hour)


def reset_snapshot(options: dict, now: int) -> tuple[dict, int] | None:
    digest = options["mode"] == "digest"
    sections = {section: [] for section in options["sections"]}
    latest = 0
    for kind in options["cadences"]:
        anchor, interval = RESET_INTERVALS[kind]
        last = now - (now - anchor) % interval
        upcoming = last + interval
        if digest and now - last >= 1800:
            continue
        latest = max(latest, last)
        if "recent" in sections:
            sections["recent"].append(f"**{kind.title()}** · <t:{last}:F> · <t:{last}:R>")
        if "next" in sections:
            sections["next"].append(f"**{kind.title()}** · <t:{upcoming}:F> · <t:{upcoming}:R>")
    if not latest:
        return None
    return ({
        "title": "FFXIV Daily / Weekly Resets", "url": RESET_URL,
        "description": f"[View reset schedule and activities]({RESET_URL})",
        "color": 0xAB8BFF,
        "fields": [_field("Just Reset" if section == "recent" else "Next Reset", "\n".join(lines))
                   for section, lines in sections.items()],
        "footer": {"text": "QuestLog FFXIV Resets"},
    }, latest)


def ocean_snapshot(options: dict, now: int) -> tuple[dict, int] | None:
    # Use the same rotation and fish catalog as the Ocean Fishing page.
    from app.ffxiv.views_ffxiv import (
        _OF_REGISTRATION_OFFSET, _OF_ROUTES, _get_window_index, _window_start,
    )

    _, current_window = _get_window_index(now)
    next_window = current_window + 1
    departure = _window_start(next_window)
    registration = departure - _OF_REGISTRATION_OFFSET
    is_open = registration <= now < departure
    if options["mode"] == "digest" and not is_open:
        return None

    route = _OF_ROUTES[next_window % len(_OF_ROUTES)]
    title = "Ocean Fishing · Registration Open" if is_open else "Ocean Fishing · Next Voyage"
    register = f"Open until <t:{departure}:t>" if is_open else f"Opens <t:{registration}:F> · <t:{registration}:R>"
    fields = [
        _field("Registration", register),
        _field("Departure", f"<t:{departure}:F> · <t:{departure}:R>"),
        _field("Stops", "\n".join(f"{stop} ({daylight})" for stop, daylight in zip(route["stops"], route["times"]))),
    ]
    if route["blue_fish"]:
        fields.append(_field("Blue Fish", ", ".join(route["blue_fish"])))
    if route["achievement_fish"]:
        fields.append(_field("Achievement Fish", ", ".join(fish["name"] for fish in route["achievement_fish"])))
    return ({
        "title": title,
        "url": OCEAN_URL,
        "description": f'**{route["name"]}** · Board at the Limsa Lominsa Lower Decks (hawker’s stall).',
        "color": 0x5865F2 if route["color"] == "indigo" else 0xED4245,
        "fields": fields,
        "footer": {"text": "QuestLog Ocean Fishing"},
    }, departure)
