"""Bounded, read-only Enshrouded dedicated-server presentation helpers."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path


MAX_JSON_BYTES = 256 * 1024
KFC_CATALOG_REVISION = "1265863"
PROJECT_ROOT = Path(__file__).resolve().parents[2]


SETTING_GROUPS = (
    ("Player survival", "heart", (
        ("playerHealthFactor", "Player health", "factor"),
        ("playerManaFactor", "Player mana", "factor"),
        ("playerStaminaFactor", "Player stamina", "factor"),
        ("playerBodyHeatFactor", "Body heat", "factor"),
        ("playerDivingTimeFactor", "Diving time", "factor"),
        ("enableDurability", "Item durability", "toggle"),
        ("enableStarvingDebuff", "Starvation debuff", "toggle"),
        ("foodBuffDurationFactor", "Food buff duration", "factor"),
        ("fromHungerToStarving", "Hunger to starving", "duration"),
        ("shroudTimeFactor", "Shroud time", "factor"),
        ("tombstoneMode", "Tombstone drops", "enum"),
        ("enableGliderTurbulences", "Glider turbulence", "toggle"),
    )),
    ("Enemies and bosses", "dragon", (
        ("enemyDamageFactor", "Enemy damage", "factor"),
        ("enemyHealthFactor", "Enemy health", "factor"),
        ("enemyStaminaFactor", "Enemy stamina", "factor"),
        ("enemyPerceptionRangeFactor", "Enemy perception", "factor"),
        ("bossDamageFactor", "Boss damage", "factor"),
        ("bossHealthFactor", "Boss health", "factor"),
        ("threatBonus", "Threat bonus", "factor"),
        ("randomSpawnerAmount", "Enemy population", "enum"),
        ("aggroPoolAmount", "Aggro pool", "enum"),
        ("pacifyAllEnemies", "Pacify all enemies", "toggle"),
        ("curseModifier", "Curse difficulty", "enum"),
    )),
    ("Progression", "chart-line", (
        ("experienceCombatFactor", "Combat XP", "factor"),
        ("experienceMiningFactor", "Mining XP", "factor"),
        ("experienceExplorationQuestsFactor", "Exploration and quest XP", "factor"),
        ("perkCostFactor", "Perk cost", "factor"),
        ("perkUpgradeRecyclingFactor", "Perk recycling return", "factor"),
    )),
    ("World and resources", "earth-americas", (
        ("resourceDropStackAmountFactor", "Resource drops", "factor"),
        ("miningDamageFactor", "Mining damage", "factor"),
        ("plantGrowthSpeedFactor", "Plant growth", "factor"),
        ("factoryProductionSpeedFactor", "Production speed", "factor"),
        ("dayTimeDuration", "Day length", "duration"),
        ("nightTimeDuration", "Night length", "duration"),
        ("weatherFrequency", "Weather", "enum"),
        ("fishingDifficulty", "Fishing", "enum"),
        ("tamingStartleRepercussion", "Taming interruption", "enum"),
    )),
)

SENSITIVE_SETTING_FRAGMENT = re.compile(r"password|secret|token|credential|path|directory|ip|port", re.I)


def server_root_candidates() -> list[Path]:
    configured = os.getenv("ENSHROUDED_SERVER_ROOTS", "")
    roots = [
        Path(value.strip()).expanduser()
        for value in configured.split(os.pathsep)
        if value.strip()
    ]
    return list(dict.fromkeys(path.resolve(strict=False) for path in roots))


def find_server_root() -> Path | None:
    for root in server_root_candidates():
        try:
            if (root / "enshrouded_server.json").is_file() and (root / "savegame").is_dir():
                return root
        except OSError:
            # The dedicated-server mount can be temporarily unavailable or
            # unreadable after a service restart. Treat it like an unavailable
            # read-only source instead of taking down the public hub.
            continue
    return None


def _bounded_json(path: Path) -> dict:
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            return {}
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _humanize_identifier(value: str) -> str:
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(value or ""))
    return re.sub(r"[_-]+", " ", text).strip()


def _format_duration(value) -> str:
    try:
        seconds = float(value) / 1_000_000_000
    except (TypeError, ValueError, OverflowError):
        return str(value)[:80]
    if seconds >= 3600 and seconds % 3600 == 0:
        return f"{seconds / 3600:g} hr"
    if seconds >= 60:
        return f"{seconds / 60:g} min"
    return f"{seconds:g} sec"


def _format_setting(value, kind: str) -> str:
    if kind == "factor" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:g}×"
    if kind == "duration":
        return _format_duration(value)
    if kind == "toggle":
        return "Enabled" if bool(value) else "Disabled"
    if kind == "enum":
        return _humanize_identifier(str(value))[:80]
    if isinstance(value, bool):
        return "Enabled" if value else "Disabled"
    if isinstance(value, (int, float)):
        return f"{value:g}"
    return str(value)[:80]


def public_server_config(root: Path) -> dict:
    """Return an allowlisted public view; passwords and network data never leave here."""
    raw = _bounded_json(root / "enshrouded_server.json")
    settings = raw.get("gameSettings") if isinstance(raw.get("gameSettings"), dict) else {}
    represented = set()
    challenge_groups = []
    for title, icon, definitions in SETTING_GROUPS:
        entries = []
        for key, label, kind in definitions:
            if key not in settings:
                continue
            represented.add(key)
            entries.append({
                "key": key,
                "label": label,
                "value": _format_setting(settings[key], kind),
            })
        if entries:
            challenge_groups.append({"title": title, "icon": icon, "settings": entries})

    additional = []
    for key, value in settings.items():
        if (
            key in represented
            or SENSITIVE_SETTING_FRAGMENT.search(str(key))
            or not isinstance(value, (str, int, float, bool))
        ):
            continue
        additional.append({
            "key": str(key)[:80],
            "label": _humanize_identifier(str(key)).capitalize()[:80],
            "value": _format_setting(value, "value"),
        })
    if additional:
        challenge_groups.append({
            "title": "Additional server rules",
            "icon": "sliders",
            "settings": sorted(additional, key=lambda item: item["label"]),
        })

    challenge = [entry for group in challenge_groups for entry in group["settings"]]

    return {
        "name": str(raw.get("name") or "Enshrouded Realm")[:100],
        "slot_count": max(1, min(16, _safe_int(raw.get("slotCount"), 16))),
        "preset": str(raw.get("gameSettingsPreset") or "Default")[:30],
        "text_chat": bool(raw.get("enableTextChat")),
        "voice_chat": bool(raw.get("enableVoiceChat")),
        "voice_mode": str(raw.get("voiceChatMode") or "Off")[:30],
        "challenge": challenge,
        "challenge_groups": challenge_groups,
    }


def world_save_status(root: Path, *, now: int | None = None) -> dict | None:
    """Describe the active world save and its rolling copies without decoding it."""
    save_dir = root / "savegame"
    indexes = sorted(save_dir.glob("*-index"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not indexes:
        return None

    index_path = indexes[0]
    index = _bounded_json(index_path)
    world_name = index_path.name[:-6]
    latest = _safe_int(index.get("latest"), -1)

    candidates = []
    if 0 <= latest <= 99:
        candidates.append(save_dir / f"{world_name}-{latest}")
    candidates.append(save_dir / world_name)
    active = next((path for path in candidates if path.is_file()), None)
    if active is None:
        return None

    saved_at = max(int(active.stat().st_mtime), _safe_int(index.get("time")))
    age_seconds = max(0, int(now or time.time()) - saved_at)
    copies = [
        path for path in save_dir.glob(f"{world_name}-*")
        if path.is_file() and path.name.rsplit("-", 1)[-1].isdigit()
    ]
    if (save_dir / world_name).is_file():
        copies.append(save_dir / world_name)

    return {
        "saved_at": saved_at,
        "age_seconds": age_seconds,
        "state": "fresh" if age_seconds <= 15 * 60 else "aging" if age_seconds <= 60 * 60 else "stale",
        "size_bytes": active.stat().st_size,
        "rolling_copy_count": len(copies),
    }


def _server_game_revision(root: Path) -> str | None:
    try:
        with (root / "logs" / "enshrouded_server.log").open("rb") as handle:
            header = handle.read(128 * 1024).decode("utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r"Game Version \(SVN\):\s*(\d+)", header)
    return match.group(1) if match else None


def kfc_catalog(root: Path) -> dict:
    """Return facts from the audited KFC export only for the matching game revision."""
    revision = _server_game_revision(root)
    if revision != KFC_CATALOG_REVISION:
        return {
            "available": False,
            "revision": revision,
            "reason": "The server build changed and needs a fresh KFC export.",
        }
    return {
        "available": True,
        "revision": revision,
        "indexed_resources": 43_938,
        "item_records": 4_207,
        "player_level_max": 100,
        "player_level_cap": 50,
        "item_level_cap": 55,
        "skill_points_per_level": 2,
        "altars_per_flame_level": "1, 2, 4, 6, 8, 10, 11, 12, 13, 14, 15, then 16",
        "item_bands": [
            {"name": "Tier 3", "armor": "15", "weapons": "16", "tail": "17-18"},
            {"name": "Tier 4", "armor": "20", "weapons": "21", "tail": "22-25"},
            {"name": "Tier 5", "armor": "30", "weapons": "26", "tail": "27-35"},
            {"name": "Tier 6", "armor": "40", "weapons": "36", "tail": "38-44"},
            {"name": "Tier 7", "armor": "45", "weapons": "46", "tail": "47-50"},
        ],
        "expandable_catalogs": [
            "Items, categories, rarity, and level ranges",
            "Recipes, ingredients, crafting stations, and unlock relationships",
            "Loot tables and encounter rewards",
            "Building pieces, storage, and placeable objects",
            "Map, fog, glider, and world-balancing definitions",
            "Localized names and descriptions",
            "Static scene entities and spawn definitions",
        ],
    }


def _profile_value(source: str, key: str) -> int | None:
    match = re.search(rf"^\s*{re.escape(key)}\s*=\s*(\d+)\s*$", source, re.M)
    return int(match.group(1)) if match else None


def _progression_schedule() -> list[dict]:
    stages = []
    profile_root = PROJECT_ROOT / "enshrouded-mods" / "profiles"
    for week in range(1, 5):
        try:
            source = (profile_root / f"week-{week}.lua").read_text(encoding="utf-8")
        except OSError:
            continue
        player_cap = _profile_value(source, "PlayerLevelCap")
        item_cap = _profile_value(source, "ItemLevelCap")
        altar_cap = _profile_value(source, "MaxFlameAltars_Cap")
        if player_cap is None or item_cap is None:
            continue
        stages.append({
            "week": week,
            "player_cap": player_cap,
            "item_cap": item_cap,
            "altar_cap": altar_cap,
            "summary": {
                1: "Learn the world and complete the early gear band.",
                2: "Open the next progression band and stronger armor.",
                3: "Reach the late-game armor and material band.",
                4: "Remove the campaign ceiling and open the full level-50 endgame.",
            }.get(week, "Advance the shared campaign."),
        })
    return stages


def _log_has_runtime_patch(
    root: Path, expected_caps: dict | None = None, profile_path: Path | None = None,
) -> bool:
    """Verify the latest EML run, including the profile values it applied."""
    try:
        log_path = max(
            (root / "logs").glob("*.eml.log"),
            key=lambda path: path.stat().st_mtime,
        )
        with log_path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - (2 * 1024 * 1024)))
            raw_lines = handle.read().decode("utf-8", errors="replace").splitlines()
    except (OSError, ValueError):
        return False
    if profile_path is not None:
        try:
            if log_path.stat().st_mtime < profile_path.stat().st_mtime:
                return False
        except OSError:
            return False

    messages = []
    ember_loaded = False
    for raw_line in raw_lines:
        try:
            record = json.loads(raw_line)
        except (TypeError, ValueError):
            continue
        fields = record.get("fields") if isinstance(record, dict) else None
        if not isinstance(fields, dict):
            continue
        message = str(fields.get("message") or "")
        if message.startswith("Running lua with options:"):
            messages = []
            ember_loaded = False
        messages.append(message)
        if message == "Running mod" and fields.get("mod_id") == "EMBER":
            ember_loaded = True

    level_match = next((
        re.search(
            r"BalancingTable patchedFields=(\d+).*?playerLevelCap=(\d+).*?itemLevelCap=(\d+)",
            message,
        )
        for message in reversed(messages)
        if "BalancingTable patchedFields=" in message
    ), None)
    altar_match = next((
        re.search(
            r"altarsPerFlameLevel scanned=(\d+) changed=(\d+) skipped=(\d+) "
            r"failed=(\d+).*?cap=(\d+)",
            message,
        )
        for message in reversed(messages)
        if "altarsPerFlameLevel" in message
    ), None)
    altar_expected = bool(expected_caps and expected_caps.get("altar_cap") is not None)
    if not (
        ember_loaded and level_match
        and int(level_match.group(1)) > 0
        and any(message.startswith("Applied ") and message.endswith(" patches")
                for message in messages)
        and "Attaching runtime loader" in messages
    ):
        return False
    if altar_expected and not (
        altar_match
        and int(altar_match.group(1)) > 0
        and int(altar_match.group(4)) == 0
    ):
        return False
    if expected_caps:
        levels_match = (
            int(level_match.group(2)) == expected_caps.get("player_cap")
            and int(level_match.group(3)) == expected_caps.get("item_cap")
        )
        return levels_match and (
            not altar_expected
            or int(altar_match.group(5)) == expected_caps.get("altar_cap")
        )
    return True


def progression_status(root: Path, catalog: dict | None = None) -> dict:
    """Present player-facing campaign status without claiming staged mods are live."""
    loader_installed = (root / "dbghelp.dll").is_file()
    ember_root = root / "mods" / "Ember"
    ember_installed = (ember_root / "mod.json").is_file()
    override_path = ember_root / "src" / "User_Config_Overrides.lua"
    override_installed = override_path.is_file()
    active_caps = None
    if override_installed:
        try:
            source = override_path.read_text(encoding="utf-8")
        except OSError:
            source = ""
        player_cap = _profile_value(source, "PlayerLevelCap")
        item_cap = _profile_value(source, "ItemLevelCap")
        altar_cap = _profile_value(source, "MaxFlameAltars_Cap")
        if player_cap is not None and item_cap is not None:
            active_caps = {
                "player_cap": player_cap,
                "item_cap": item_cap,
                "altar_cap": altar_cap,
            }

    runtime_verified = (
        loader_installed and ember_installed and override_installed
        and active_caps is not None
        and _log_has_runtime_patch(root, active_caps, override_path)
    )

    if runtime_verified:
        state = "active"
        label = "Campaign progression active"
        detail = "The current server startup log confirms the level and gear progression rules loaded."
    elif loader_installed or ember_installed or override_installed:
        state = "pending"
        label = "Installed, verification pending"
        detail = "Mod files are present, but the current server startup log does not yet confirm that every patch loaded."
    else:
        state = "prepared"
        label = "Prepared, not active yet"
        detail = "The live server is still using its native custom challenge settings. The staged campaign profiles have not been installed."

    return {
        "state": state,
        "label": label,
        "detail": detail,
        "active_caps": active_caps,
        "schedule": _progression_schedule(),
        "catalog_verified": bool((catalog or {}).get("available")),
        "catalog_revision": (catalog or {}).get("revision"),
    }


def realm_snapshot(*, now: int | None = None) -> dict:
    root = find_server_root()
    if root is None:
        return {
            "available": False, "config": {}, "world_save": None,
            "kfc": {"available": False}, "progression": {"state": "unavailable"},
        }
    try:
        catalog = kfc_catalog(root)
        return {
            "available": True,
            "config": public_server_config(root),
            "world_save": world_save_status(root, now=now),
            "kfc": catalog,
            "progression": progression_status(root, catalog),
        }
    except OSError:
        return {
            "available": False, "config": {}, "world_save": None,
            "kfc": {"available": False}, "progression": {"state": "unavailable"},
        }
