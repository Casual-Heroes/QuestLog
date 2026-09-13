"""BloodyBoss encounter configuration for Quest Control.

The website never mounts or edits the game server filesystem directly.  All
reads and writes travel through the existing authenticated AMP connection.
Encounter writes are revision checked, backed up, verified, and then renamed
into place so a failed upload cannot leave a partial Bosses.json behind.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import re
import time
import uuid
from copy import deepcopy
from pathlib import Path, PurePosixPath

from .quest_control_mods import (
    ModManagerError,
    _amp_file_call,
    _connect_amp_instance,
    _ensure_remote_directory,
    _remote_listing,
    _remote_exists,
    _restart_is_required,
    _set_restart_required,
    _trash_file_if_present,
)
from .quest_control_rcon import vrising_rcon_configured


BOSSES_PATH = "BepInEx/config/BloodyBoss/Bosses.json"
CONFIG_PATH = "BepInEx/config/BloodyBoss.cfg"
LOCATION_CATALOG_PATH = "BepInEx/config/QuestLogQL/EncounterLocations.json"
BEPINEX_LOG_PATH = "BepInEx/LogOutput.log"
BACKUP_ROOT = "QuestLogMods/backups/BloodyBoss"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_LOG_TAIL_BYTES = 512 * 1024
MAX_LOG_LINES = 200
MAX_BOSSES = 200
MAX_REWARDS = 100
MAX_MECHANICS = 50
TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
LOCATION_ID_RE = re.compile(r"^[a-zA-Z0-9-]{8,32}$")

UNIT_STAT_KEYS = (
    "PhysicalPower",
    "SpellPower",
    "ResourcePower",
    "SiegePower",
    "PhysicalResistance",
    "SpellResistance",
    "FireResistance",
    "PassiveHealthRegen",
    "CCReduction",
    "HealthRecovery",
    "DamageReduction",
    "HealingReceived",
)
INTEGER_UNIT_STAT_KEYS = {"FireResistance", "CCReduction"}

RUNTIME_FIELDS = (
    "bossSpawn",
    "ConsecutiveSpawns",
    "LastSuccessfulKill",
    "CurrentDifficultyMultiplier",
    "IsPaused",
    "PausedAt",
    "LastSpawn",
    "LastAnnouncedPhase",
)

CONFIG_FIELDS = {
    "Main.Enabled": ("bool", None, None),
    "Main.SpawnMessageBossTemplate": ("string", 1, 240),
    "Main.PlayersOnlineMultiplier": ("bool", None, None),
    "Main.ClearDropTable": ("bool", None, None),
    "Main.MinionDamage": ("bool", None, None),
    "Main.RandomBoss": ("bool", None, None),
    "Main.TeamBossEnable": ("bool", None, None),
    "Dynamic Scaling.Enable": ("bool", None, None),
    "Dynamic Scaling.BaseHealthMultiplier": ("float", 0.1, 10.0),
    "Dynamic Scaling.HealthPerPlayer": ("float", 0.0, 5.0),
    "Dynamic Scaling.DamagePerPlayer": ("float", 0.0, 5.0),
    "Dynamic Scaling.MaxPlayersForScaling": ("int", 1, 100),
    "Progressive Difficulty.Enable": ("bool", None, None),
    "Progressive Difficulty.DifficultyIncrease": ("float", 0.0, 5.0),
    "Progressive Difficulty.MaxDifficultyMultiplier": ("float", 1.0, 20.0),
    "Progressive Difficulty.ResetDifficultyOnKill": ("bool", None, None),
    "Castle Detection.Enable": ("bool", None, None),
    "Phase Announcements.Enable": ("bool", None, None),
}

DEFAULT_CONFIG = {
    "Main.Enabled": True,
    "Main.SpawnMessageBossTemplate": (
        "A world boss, #worldbossname#, has awakened. "
        "You have #time# minutes to defeat it!"
    ),
    "Main.PlayersOnlineMultiplier": False,
    "Main.ClearDropTable": False,
    "Main.MinionDamage": True,
    "Main.RandomBoss": False,
    "Main.TeamBossEnable": False,
    "Dynamic Scaling.Enable": False,
    "Dynamic Scaling.BaseHealthMultiplier": 1.0,
    "Dynamic Scaling.HealthPerPlayer": 0.25,
    "Dynamic Scaling.DamagePerPlayer": 0.15,
    "Dynamic Scaling.MaxPlayersForScaling": 10,
    "Progressive Difficulty.Enable": False,
    "Progressive Difficulty.DifficultyIncrease": 0.1,
    "Progressive Difficulty.MaxDifficultyMultiplier": 2.0,
    "Progressive Difficulty.ResetDifficultyOnKill": True,
    "Castle Detection.Enable": True,
    "Phase Announcements.Enable": True,
}


class BloodyBossError(RuntimeError):
    """A safe error that may be displayed in Quest Control."""


class BloodyBossConflict(BloodyBossError):
    """The server file changed after the browser loaded it."""


def _revision(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _number(value, label, minimum=None, maximum=None, integer=False):
    if isinstance(value, bool):
        raise BloodyBossError(f"{label} must be a number.")
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise BloodyBossError(f"{label} must be a number.") from exc
    if not math.isfinite(parsed):
        raise BloodyBossError(f"{label} must be finite.")
    if integer and not parsed.is_integer():
        raise BloodyBossError(f"{label} must be a whole number.")
    number = int(parsed) if integer else parsed
    if minimum is not None and number < minimum:
        raise BloodyBossError(f"{label} must be at least {minimum}.")
    if maximum is not None and number > maximum:
        raise BloodyBossError(f"{label} cannot exceed {maximum}.")
    return number


def parse_location_catalog(payload):
    """Validate the bridge-generated location cache before exposing it to a browser."""
    if not payload:
        return {
            "schema_version": 1,
            "generated_utc": "",
            "scanned_spawn_regions": 0,
            "scanned_spawn_points": 0,
            "scan_diagnostics": {},
            "locations": [],
        }
    try:
        raw = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BloodyBossError("The encounter-location catalog is not valid JSON.") from exc
    if not isinstance(raw, dict) or raw.get("schemaVersion") != 1:
        raise BloodyBossError("The encounter-location catalog schema is unsupported.")
    rows = raw.get("locations")
    if not isinstance(rows, list) or len(rows) > 300:
        raise BloodyBossError("The encounter-location catalog has an invalid size.")
    locations = []
    identifiers = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BloodyBossError(f"Encounter location {index + 1} is invalid.")
        identifier = str(row.get("id") or "").strip()
        if not LOCATION_ID_RE.fullmatch(identifier) or identifier in identifiers:
            raise BloodyBossError(f"Encounter location {index + 1} has an invalid identifier.")
        identifiers.add(identifier)
        region = _clean_text(row.get("region"), f"Encounter location {index + 1} region", 64)
        grade = str(row.get("grade") or "").strip().upper()
        if grade not in {"A", "B", "C"}:
            raise BloodyBossError(f"Encounter location {index + 1} has an invalid grade.")
        locations.append({
            "id": identifier,
            "region": region,
            "x": _number(row.get("x"), "Location X", -10000, 10000),
            "y": _number(row.get("y"), "Location Y", -1000, 1000),
            "z": _number(row.get("z"), "Location Z", -10000, 10000),
            "score": _number(row.get("score"), "Location score", 0, 100, True),
            "grade": grade,
            "arena_radius": _number(row.get("arenaRadius"), "Arena radius", 0, 1000),
            "nearby_spawn_points": _number(
                row.get("nearbySpawnPoints"), "Nearby spawn points", 0, 100000, True
            ),
            "elevation_spread": _number(row.get("elevationSpread"), "Elevation spread", 0, 1000),
            "nearest_protected_distance": _number(
                row.get("nearestProtectedDistance"), "Protected distance", 0, 100000
            ),
            "source": _clean_text(
                row.get("source"), "Location source", 96, required=False
            ) or "game-authored spawn region",
            "admin_approved": bool(row.get("adminApproved", False)),
        })
    raw_diagnostics = raw.get("scanDiagnostics")
    raw_diagnostics = raw_diagnostics if isinstance(raw_diagnostics, dict) else {}
    diagnostic_fields = {
        "spawnRegionEntities": "spawn_region_entities",
        "spawnPointBuffers": "spawn_point_buffers",
        "rawSpawnPoints": "raw_spawn_points",
        "uniqueSpawnPoints": "unique_spawn_points",
        "regionPolygons": "region_polygons",
        "protectedEntities": "protected_entities",
        "rejectedUnmappedRegion": "rejected_unmapped_region",
        "rejectedProtectedArea": "rejected_protected_area",
        "rejectedLowDensity": "rejected_low_density",
        "rejectedNarrowLayout": "rejected_narrow_layout",
        "rejectedUnevenTerrain": "rejected_uneven_terrain",
        "rejectedLowScore": "rejected_low_score",
        "rankedBeforeSeparation": "ranked_before_separation",
        "selectedLocations": "selected_locations",
    }
    diagnostics = {
        output_key: _number(
            raw_diagnostics.get(input_key, 0),
            f"Location scan diagnostic {output_key}",
            0,
            10000000,
            True,
        )
        for input_key, output_key in diagnostic_fields.items()
    }
    return {
        "schema_version": 1,
        "generated_utc": _clean_text(
            raw.get("generatedUtc"), "Location scan date", 64, required=False
        ),
        "scanned_spawn_regions": _number(
            raw.get("scannedSpawnRegions", 0), "Scanned spawn regions", 0, 100000, True
        ),
        "scanned_spawn_points": _number(
            raw.get("scannedSpawnPoints", 0), "Scanned spawn points", 0, 1000000, True
        ),
        "scan_diagnostics": diagnostics,
        "locations": locations,
    }


def _clean_text(value, label, maximum=128, required=True):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if required and not text:
        raise BloodyBossError(f"{label} is required.")
    if len(text) > maximum:
        raise BloodyBossError(f"{label} cannot exceed {maximum} characters.")
    return text


def _normalize_reward(raw, boss_name, index):
    if not isinstance(raw, dict):
        raise BloodyBossError(f"{boss_name}: reward {index + 1} is invalid.")
    label = f"{boss_name}: reward {index + 1}"
    color = str(raw.get("Color") or "#daa520").strip()
    if not HEX_COLOR_RE.fullmatch(color):
        raise BloodyBossError(f"{label} color must be a six-digit hex color.")
    return {
        "name": _clean_text(raw.get("name"), f"{label} name", 128),
        "ItemID": _number(raw.get("ItemID"), f"{label} item ID", -(2**31), 2**31 - 1, True),
        "Stack": _number(raw.get("Stack"), f"{label} quantity", 1, 100000, True),
        "Chance": _number(raw.get("Chance"), f"{label} chance", 0, 100, True),
        "Color": color.lower(),
    }


def _normalize_trigger(raw, boss_name, index):
    raw = raw if isinstance(raw, dict) else {}
    trigger_type = str(raw.get("Type") or "hp_threshold").strip().lower()
    if trigger_type not in {"hp_threshold", "time", "player_count", "players", "add_death", "damage_taken"}:
        raise BloodyBossError(f"{boss_name}: mechanic {index + 1} has an unsupported trigger.")
    comparison = str(raw.get("Comparison") or "less_than").strip().lower()
    if comparison not in {
        "less_than", "greater_than", "equals", "less_than_or_equals", "greater_than_or_equals"
    }:
        raise BloodyBossError(f"{boss_name}: mechanic {index + 1} has an unsupported comparison.")
    return {
        "Type": trigger_type,
        "Value": _number(raw.get("Value", 50), f"{boss_name}: mechanic trigger value", -100000, 100000),
        "Comparison": comparison,
        "OneTime": bool(raw.get("OneTime", True)),
        "RepeatInterval": _number(raw.get("RepeatInterval", 0), f"{boss_name}: mechanic repeat interval", 0, 86400),
        "CompoundConditions": raw.get("CompoundConditions") if isinstance(raw.get("CompoundConditions"), list) else None,
        "CompoundOperator": "OR" if str(raw.get("CompoundOperator")).upper() == "OR" else "AND",
        "TimeWindow": _number(raw.get("TimeWindow", 0), f"{boss_name}: mechanic time window", 0, 86400),
        "AddName": _clean_text(raw.get("AddName"), "Add name", 128, required=False) or None,
        "AddCount": _number(raw.get("AddCount", 1), f"{boss_name}: mechanic add count", 1, 1000, True),
    }


def _normalize_mechanic(raw, boss_name, index):
    if not isinstance(raw, dict):
        raise BloodyBossError(f"{boss_name}: mechanic {index + 1} is invalid.")
    mechanic_type = _clean_text(raw.get("Type"), f"{boss_name}: mechanic type", 64).lower()
    parameters = raw.get("Parameters") or {}
    if not isinstance(parameters, dict):
        raise BloodyBossError(f"{boss_name}: mechanic {index + 1} parameters must be an object.")
    encoded_parameters = json.dumps(parameters, ensure_ascii=False)
    if len(encoded_parameters.encode("utf-8")) > 64 * 1024:
        raise BloodyBossError(f"{boss_name}: mechanic {index + 1} parameters are too large.")
    return {
        "Id": _clean_text(raw.get("Id") or uuid.uuid4().hex, "Mechanic ID", 64),
        "Type": mechanic_type,
        "Enabled": bool(raw.get("Enabled", True)),
        "Trigger": _normalize_trigger(raw.get("Trigger"), boss_name, index),
        "Parameters": deepcopy(parameters),
        "HasTriggered": False,
        "LastTriggered": None,
        "TriggerCount": 0,
    }


def _default_unit_stats():
    return {key: 0 for key in UNIT_STAT_KEYS}


def _normalize_boss(raw, current=None):
    if not isinstance(raw, dict):
        raise BloodyBossError("Each encounter must be an object.")
    name = _clean_text(raw.get("name"), "Encounter name", 64)
    if any(character in name for character in ('"', "\\")):
        raise BloodyBossError("Encounter names cannot contain quotes or backslashes.")
    hour = str(raw.get("Hour") or "").strip()
    if hour and not TIME_RE.fullmatch(hour):
        raise BloodyBossError(f"{name}: schedule must use HH:MM in 24-hour time.")
    rewards = raw.get("items") or []
    mechanics = raw.get("Mechanics") or []
    if not isinstance(rewards, list) or len(rewards) > MAX_REWARDS:
        raise BloodyBossError(f"{name}: no more than {MAX_REWARDS} rewards are allowed.")
    if not isinstance(mechanics, list) or len(mechanics) > MAX_MECHANICS:
        raise BloodyBossError(f"{name}: no more than {MAX_MECHANICS} mechanics are allowed.")

    stats_source = raw.get("unitStats") if isinstance(raw.get("unitStats"), dict) else {}
    stats = _default_unit_stats()
    for key in UNIT_STAT_KEYS:
        stats[key] = _number(
            stats_source.get(key, 0),
            f"{name}: {key}",
            -100000,
            100000,
            integer=key in INTEGER_UNIT_STAT_KEYS,
        )

    normalized = {
        "name": name,
        "nameHash": _clean_text(raw.get("nameHash") or uuid.uuid4().hex, "Encounter ID", 64),
        "AssetName": _clean_text(raw.get("AssetName") or name, f"{name}: asset name", 256),
        "Hour": hour,
        "HourDespawn": str(raw.get("HourDespawn") or "").strip()[:16],
        "PrefabGUID": _number(raw.get("PrefabGUID"), f"{name}: VBlood PrefabGUID", -(2**31), 2**31 - 1, True),
        "level": _number(raw.get("level"), f"{name}: level", 1, 250, True),
        "multiplier": _number(raw.get("multiplier", 1), f"{name}: health multiplier", 1, 25, True),
        "items": [_normalize_reward(item, name, index) for index, item in enumerate(rewards)],
        "bossSpawn": False,
        "Lifetime": _number(raw.get("Lifetime"), f"{name}: lifetime", 60, 86400),
        "x": _number(raw.get("x", 0), f"{name}: X coordinate", -20000, 20000),
        "y": _number(raw.get("y", 0), f"{name}: Y coordinate", -2000, 2000),
        "z": _number(raw.get("z", 0), f"{name}: Z coordinate", -20000, 20000),
        # BloodyBoss uses null as the signal to copy combat stats from the
        # source prefab. Persisting an all-zero object instead produces a boss
        # with zero PhysicalPower and SpellPower whose attacks deal no damage.
        "unitStats": stats if any(float(value) for value in stats.values()) else None,
        "ConsecutiveSpawns": 0,
        "LastSuccessfulKill": None,
        "CurrentDifficultyMultiplier": 1.0,
        "IsPaused": False,
        "PausedAt": None,
        # BloodyBoss deserializes this as a non-nullable DateTime. Sending null
        # makes loadDatabase reject the entire file and replace it with [].
        "LastSpawn": "0001-01-01T00:00:00",
        "LastAnnouncedPhase": 0,
        "Mechanics": [_normalize_mechanic(item, name, index) for index, item in enumerate(mechanics)],
        "AbilitySwaps": deepcopy(raw.get("AbilitySwaps")) if isinstance(raw.get("AbilitySwaps"), dict) else {},
    }
    if current:
        for field in RUNTIME_FIELDS:
            if field in current:
                normalized[field] = deepcopy(current[field])
        # Preserve server-generated unit stats unless the editor explicitly sent
        # non-zero values. Newly authored encounters receive stats on restart.
        if not any(float(value) for value in stats.values()):
            existing_stats = current.get("unitStats")
            if isinstance(existing_stats, dict) and any(
                float(existing_stats.get(key) or 0) for key in UNIT_STAT_KEYS
            ):
                normalized["unitStats"] = deepcopy(existing_stats)
    return normalized


def normalize_bosses(raw_bosses, current_bosses=None):
    if not isinstance(raw_bosses, list):
        raise BloodyBossError("Encounter configuration must be a JSON list.")
    if len(raw_bosses) > MAX_BOSSES:
        raise BloodyBossError(f"No more than {MAX_BOSSES} encounters are allowed.")
    current_bosses = current_bosses if isinstance(current_bosses, list) else []
    by_hash = {
        str(item.get("nameHash")): item for item in current_bosses
        if isinstance(item, dict) and item.get("nameHash")
    }
    by_name = {
        str(item.get("name", "")).casefold(): item for item in current_bosses
        if isinstance(item, dict) and item.get("name")
    }
    normalized = []
    names = set()
    hashes = set()
    retained_hashes = set()
    for raw in raw_bosses:
        current = None
        if isinstance(raw, dict):
            current = by_hash.get(str(raw.get("nameHash"))) or by_name.get(str(raw.get("name", "")).casefold())
        item = _normalize_boss(raw, current)
        name_key = item["name"].casefold()
        if name_key in names:
            raise BloodyBossError(f'Encounter name "{item["name"]}" is duplicated.')
        if item["nameHash"] in hashes:
            raise BloodyBossError(f'Encounter ID for "{item["name"]}" is duplicated.')
        names.add(name_key)
        hashes.add(item["nameHash"])
        retained_hashes.add(item["nameHash"])
        normalized.append(item)
    active_removed = [
        str(item.get("name") or "Unnamed encounter") for item in current_bosses
        if isinstance(item, dict) and item.get("bossSpawn")
        and str(item.get("nameHash")) not in retained_hashes
    ]
    if active_removed:
        raise BloodyBossError(
            "Despawn active encounters before deleting them: " + ", ".join(active_removed)
        )
    encoded = json.dumps(normalized, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    if len(encoded) > MAX_FILE_BYTES:
        raise BloodyBossError("The generated BloodyBoss encounter file is too large.")
    return normalized, encoded


def parse_config(raw_text):
    values = dict(DEFAULT_CONFIG)
    section = ""
    for raw_line in str(raw_text or "").splitlines():
        line = raw_line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        full_key = f"{section}.{key}"
        if full_key not in CONFIG_FIELDS:
            continue
        kind, _minimum, _maximum = CONFIG_FIELDS[full_key]
        try:
            if kind == "bool":
                values[full_key] = value.casefold() == "true"
            elif kind == "int":
                values[full_key] = int(value)
            elif kind == "string":
                values[full_key] = value
            else:
                values[full_key] = float(value)
        except (TypeError, ValueError):
            continue
    return values


def normalize_config(raw_values):
    if not isinstance(raw_values, dict):
        raise BloodyBossError("BloodyBoss settings must be an object.")
    values = {}
    for full_key, (kind, minimum, maximum) in CONFIG_FIELDS.items():
        value = raw_values.get(full_key, DEFAULT_CONFIG[full_key])
        if kind == "bool":
            if not isinstance(value, bool):
                raise BloodyBossError(f"{full_key} must be true or false.")
            values[full_key] = value
        elif kind == "string":
            value = str(value or "").strip()
            if any(character in value for character in ("\r", "\n", "\x00")):
                raise BloodyBossError(f"{full_key} must be a single line.")
            if minimum is not None and len(value) < minimum:
                raise BloodyBossError(f"{full_key} cannot be empty.")
            if maximum is not None and len(value) > maximum:
                raise BloodyBossError(
                    f"{full_key} cannot exceed {maximum} characters."
                )
            if full_key == "Main.SpawnMessageBossTemplate" and (
                "#worldbossname#" not in value or "#time#" not in value
            ):
                raise BloodyBossError(
                    "The spawn announcement must include #worldbossname# and #time#."
                )
            values[full_key] = value
        else:
            values[full_key] = _number(
                value, full_key, minimum, maximum, integer=(kind == "int")
            )
    return values


def update_config_text(raw_text, values):
    """Update only allowlisted keys while preserving comments and unknown fields."""
    normalized = normalize_config(values)
    lines = str(raw_text or "").splitlines()
    positions = {}
    section = ""
    for index, raw_line in enumerate(lines):
        line = raw_line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
        elif line and not line.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            positions[f"{section}.{key}"] = index

    def serialized(value):
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    missing_by_section = {}
    for full_key, value in normalized.items():
        section_name, key = full_key.rsplit(".", 1)
        if full_key in positions:
            lines[positions[full_key]] = f"{key} = {serialized(value)}"
        else:
            missing_by_section.setdefault(section_name, []).append((key, value))
    for section_name, entries in missing_by_section.items():
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section_name}]")
        lines.extend(f"{key} = {serialized(value)}" for key, value in entries)
    return "\n".join(lines).rstrip() + "\n", normalized


async def _read_remote_file(instance, path, missing=b""):
    if not await _remote_exists(instance, path, directory=False):
        return missing
    chunks = []
    offset = 0
    chunk_size = 256 * 1024
    while offset < MAX_FILE_BYTES + 1:
        result = await _amp_file_call(
            instance,
            "GetFileChunk",
            {"Filename": path, "Position": offset, "Length": chunk_size},
            f"read {PurePosixPath(path).name}",
        )
        encoded = str(result.get("base64_data") or result.get("Base64Data") or "")
        data = base64.b64decode(encoded, validate=True) if encoded else b""
        chunks.append(data)
        offset += len(data)
        if len(data) < chunk_size:
            break
    payload = b"".join(chunks)
    if len(payload) > MAX_FILE_BYTES:
        raise BloodyBossError(f"{PurePosixPath(path).name} is too large for the editor.")
    return payload


async def _read_remote_file_tail(instance, path, limit=MAX_LOG_TAIL_BYTES):
    """Read a bounded tail without downloading an indefinitely growing log."""
    normalized = str(PurePosixPath(path))
    parent, _, name = normalized.rpartition("/")
    entry = next(
        (
            item for item in await _remote_listing(instance, parent)
            if isinstance(item, dict)
            and str(item.get("filename") or item.get("Filename") or "") == name
            and not bool(item.get("is_directory", item.get("IsDirectory", False)))
        ),
        None,
    )
    if entry is None:
        return b"", False
    try:
        size = max(0, int(entry.get("size_bytes", entry.get("SizeBytes", 0)) or 0))
    except (TypeError, ValueError):
        size = 0
    start = max(0, size - limit)
    chunks = []
    position = start
    while position < start + limit:
        length = min(256 * 1024, start + limit - position)
        result = await _amp_file_call(
            instance,
            "GetFileChunk",
            {"Filename": normalized, "Position": position, "Length": length},
            f"read {name} tail",
        )
        encoded = str(result.get("base64_data") or result.get("Base64Data") or "")
        try:
            chunk = base64.b64decode(encoded, validate=True) if encoded else b""
        except (ValueError, TypeError) as exc:
            raise BloodyBossError("AMP returned an unreadable BepInEx log response.") from exc
        chunks.append(chunk)
        position += len(chunk)
        if len(chunk) < length:
            break
    payload = b"".join(chunks)
    return payload[-limit:], start > 0


def parse_bepinex_log(payload, byte_truncated=False):
    text = bytes(payload or b"").decode("utf-8-sig", errors="replace")
    # Remove terminal color escapes and controls while retaining useful spacing.
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    lines = []
    for raw_line in text.splitlines():
        line = "".join(
            character for character in raw_line
            if character == "\t" or ord(character) >= 32
        ).strip()
        if line:
            lines.append(line[:1000])
    line_truncated = len(lines) > MAX_LOG_LINES
    return {
        "path": BEPINEX_LOG_PATH,
        "lines": lines[-MAX_LOG_LINES:],
        "truncated": bool(byte_truncated or line_truncated),
    }


async def _load_bepinex_log(instance_name):
    instance = await _connect_amp_instance(instance_name)
    payload, truncated = await _read_remote_file_tail(instance, BEPINEX_LOG_PATH)
    result = parse_bepinex_log(payload, truncated)
    result["message"] = (
        f"Loaded {len(result['lines'])} recent BepInEx log lines."
        if result["lines"] else "BepInEx LogOutput.log is empty or has not been created yet."
    )
    return result


def load_bepinex_log(instance_name):
    try:
        return asyncio.run(asyncio.wait_for(_load_bepinex_log(instance_name), timeout=45))
    except BloodyBossError:
        raise
    except ModManagerError as exc:
        raise BloodyBossError(str(exc)) from exc
    except Exception as exc:
        raise BloodyBossError("AMP could not load the BepInEx log.") from exc


async def _write_remote_file(instance, path, payload):
    await _amp_file_call(
        instance,
        "WriteFileChunk",
        {
            "Filename": path,
            "Data": base64.b64encode(payload).decode("ascii"),
            "Offset": 0,
            "FinalChunk": True,
        },
        f"write {PurePosixPath(path).name}",
    )


async def _atomic_remote_write(instance, path, payload, previous_payload):
    parent = str(PurePosixPath(path).parent)
    filename = PurePosixPath(path).name
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    await _ensure_remote_directory(instance, BACKUP_ROOT)
    if previous_payload:
        backup_name = f"{PurePosixPath(filename).stem}-{stamp}-{uuid.uuid4().hex[:8]}{PurePosixPath(filename).suffix}"
        await _write_remote_file(instance, f"{BACKUP_ROOT}/{backup_name}", previous_payload)
    temporary = f"{parent}/.{filename}.questlog-{uuid.uuid4().hex}.tmp"
    await _write_remote_file(instance, temporary, payload)
    verified = await _read_remote_file(instance, temporary)
    if verified != payload:
        await _trash_file_if_present(instance, temporary)
        raise BloodyBossError(f"AMP could not verify the uploaded {filename}.")
    try:
        await _trash_file_if_present(instance, path)
        await _amp_file_call(
            instance,
            "RenameFile",
            {"Filename": temporary, "NewFilename": filename},
            f"activate {filename}",
        )
    except Exception:
        if previous_payload:
            await _write_remote_file(instance, path, previous_payload)
        raise


def _load_vblood_catalog():
    path = Path(__file__).with_name("data") / "bloodyboss_vbloods.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


async def _load_workspace(instance_name):
    instance = await _connect_amp_instance(instance_name)
    bosses_payload = await _read_remote_file(instance, BOSSES_PATH, b"[]")
    config_payload = await _read_remote_file(instance, CONFIG_PATH, b"")
    location_payload = await _read_remote_file(instance, LOCATION_CATALOG_PATH, b"")
    try:
        bosses = json.loads(bosses_payload.decode("utf-8-sig") or "[]")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BloodyBossError("The server's BloodyBoss/Bosses.json is not valid JSON.") from exc
    if not isinstance(bosses, list):
        raise BloodyBossError("The server's BloodyBoss/Bosses.json must contain a list.")
    config_text = config_payload.decode("utf-8-sig", errors="replace")
    return {
        "encounters": bosses,
        "revision": _revision(bosses_payload),
        "config": parse_config(config_text),
        "config_revision": _revision(config_payload),
        "vbloods": _load_vblood_catalog(),
        "location_catalog": parse_location_catalog(location_payload),
        "rcon_configured": vrising_rcon_configured(),
        "restart_required": _restart_is_required(instance_name),
        "paths": {
            "encounters": BOSSES_PATH,
            "config": CONFIG_PATH,
            "locations": LOCATION_CATALOG_PATH,
        },
    }


async def _load_location_catalog(instance_name):
    instance = await _connect_amp_instance(instance_name)
    payload = await _read_remote_file(instance, LOCATION_CATALOG_PATH, b"")
    return parse_location_catalog(payload)


def load_location_catalog(instance_name):
    try:
        return asyncio.run(asyncio.wait_for(_load_location_catalog(instance_name), timeout=45))
    except BloodyBossError:
        raise
    except ModManagerError as exc:
        raise BloodyBossError(str(exc)) from exc
    except Exception as exc:
        raise BloodyBossError("AMP could not load the encounter-location catalog.") from exc


def load_workspace(instance_name):
    try:
        return asyncio.run(asyncio.wait_for(_load_workspace(instance_name), timeout=45))
    except BloodyBossError:
        raise
    except ModManagerError as exc:
        raise BloodyBossError(str(exc)) from exc
    except Exception as exc:
        raise BloodyBossError("AMP could not load the BloodyBoss workspace.") from exc


async def _save_encounters(instance_name, raw_bosses, expected_revision):
    instance = await _connect_amp_instance(instance_name)
    current_payload = await _read_remote_file(instance, BOSSES_PATH, b"[]")
    if expected_revision and expected_revision != _revision(current_payload):
        raise BloodyBossConflict(
            "Bosses.json changed on the server. Reload the workspace before saving."
        )
    try:
        current_bosses = json.loads(current_payload.decode("utf-8-sig") or "[]")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BloodyBossError("The current server encounter file is invalid JSON.") from exc
    normalized, payload = normalize_bosses(raw_bosses, current_bosses)
    await _atomic_remote_write(instance, BOSSES_PATH, payload, current_payload)
    _set_restart_required(instance_name, True)
    return {
        "encounters": normalized,
        "revision": _revision(payload),
        "restart_required": True,
        "message": "Encounters deployed. Restart once when you are ready to load new definitions and base stats.",
    }


def save_encounters(instance_name, raw_bosses, expected_revision=""):
    try:
        return asyncio.run(asyncio.wait_for(
            _save_encounters(instance_name, raw_bosses, expected_revision), timeout=60
        ))
    except (BloodyBossError, BloodyBossConflict):
        raise
    except ModManagerError as exc:
        raise BloodyBossError(str(exc)) from exc
    except Exception as exc:
        raise BloodyBossError("AMP could not deploy the BloodyBoss encounters.") from exc


async def _save_config(instance_name, raw_values, expected_revision):
    instance = await _connect_amp_instance(instance_name)
    current_payload = await _read_remote_file(instance, CONFIG_PATH, b"")
    if expected_revision and expected_revision != _revision(current_payload):
        raise BloodyBossConflict(
            "BloodyBoss.cfg changed on the server. Reload the workspace before saving."
        )
    current_text = current_payload.decode("utf-8-sig", errors="replace")
    updated_text, normalized = update_config_text(current_text, raw_values)
    payload = updated_text.encode("utf-8")
    await _atomic_remote_write(instance, CONFIG_PATH, payload, current_payload)
    _set_restart_required(instance_name, True)
    return {
        "config": normalized,
        "config_revision": _revision(payload),
        "restart_required": True,
        "message": "BloodyBoss settings deployed. Restart once when you are ready to apply them.",
    }


def save_config(instance_name, raw_values, expected_revision=""):
    try:
        return asyncio.run(asyncio.wait_for(
            _save_config(instance_name, raw_values, expected_revision), timeout=60
        ))
    except (BloodyBossError, BloodyBossConflict):
        raise
    except ModManagerError as exc:
        raise BloodyBossError(str(exc)) from exc
    except Exception as exc:
        raise BloodyBossError("AMP could not deploy BloodyBoss.cfg.") from exc
