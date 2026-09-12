"""Build-scoped Mortal Shell II release metadata.

The extracted normalized package is a runtime artifact, not application source.
Until a release has passed the manifest/hash importer and an ``active.json``
pointer exists, public views expose only the reviewed handoff status below.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from django.conf import settings


GAME_KEY = "mortal_shell_2"
GAME_NAME = "Mortal Shell II"
STEAM_APP_ID = 2584270
STEAM_BUILD_ID = "25005568"
INTERNAL_BUILD_ID = "++Sparta-Depot+Main+CL92935+1279-CL-0"

HANDOFF_SUMMARY = {
    "steam_app_id": STEAM_APP_ID,
    "steam_build_id": STEAM_BUILD_ID,
    "internal_build_id": INTERNAL_BUILD_ID,
    "engine": "Unreal Engine 5.6",
    "dataset_count": 250,
    "normalized_rows": 4806,
    "weapon_count": 16,
    "weapon_level_rows": 336,
    "locale_count": 15,
    "locale_keys": 9751,
    "typed_runtime_assets": 11062,
    "media_sources": 357,
}


# These joins are intentionally explicit. The spawn tables do not contain an
# attribute-table foreign key, and several enemies have both normal and
# miniboss variants. A fuzzy filename match would quietly put the wrong health
# and resistance values on a fight. Entries stay absent until the extracted
# character identity has one unambiguous table in the pinned retail build.
_BOSS_ATTRIBUTE_DATASETS = {
    "TarGolemBase": "targolem",
    "LadyOfTheWoods": "ladyofthewoods",
    "Hexapod": "hexapod",
    "MothKnight": "mothknight",
    "HeadBoss": "headboss",
    "Sword_Man": "swordman",
    "Monolith": "monolith",
    "DwarfBoss": "dwarfboss",
    "ParasiteGolem": "parasitegolem",
    "Offspring": "offspring",
    "FinalBoss": "finalboss",
    "TarGolemParasite": "targolemheadless",
    "Sicario": "sicariominiboss",
    "CannibalKnight": "cannibalknightminiboss",
    "BrigandElite": "brigand_elite_fire_miniboss",
    "StoneCrab": "stonecrabminiboss",
    "Miner": "miner_miniboss",
    "Hutchback": "hutchback_miniboss",
    "Vampire": "vampire_miniboss",
    "TarredVestige": "tarredvestige_miniboss",
    "HeavyBrigand": "brigand_heavy_miniboss",
    "BallBoy": "ballboy_miniboss_memory",
    "Batushka": "batushka_miniboss",
    "HeavyCultist": "heavycultist_miniboss",
    "Aristocrat": "aristocrat_miniboss",
    "GrishaHunterAxe": "grishahunter_axe_miniboss",
    "GrishaHunterSpear": "grishahunter_spear_miniboss",
    "GrishaHunterBow": "grishahunter_bow_miniboss",
    "PaleGrisha": "grisha_pale_miniboss",
    "Wraith": "wraith_miniboss",
    "TwinSisterDaggers": "twinsister_daggers_miniboss",
    "TwinSisterCrossbow": "twinsister_crossbow_miniboss",
    "TwinSisterSpear": "twinsister_speardagger_miniboss",
    "HeavyBrigandEliteWinter": "brigand_elite_winter_miniboss",
    "SesterSecundus": "cultistspearlady_miniboss",
    "LordVellen": "lordvellen_mb",
    "BallistaHead": "ballistahead_mb",
    "MultiHeadedHarpy": "multiheadedharpy",
    "TheHead": "thehead_miniboss",
    "Shepherd": "shepherd",
    "Sheep": "sheep",
    "CagedGrisha": "grisha_caged_miniboss",
    "CentipedeGhost": "centipedeghost_miniboss",
    "DungeonChampion": "dungeonchampion",
    "TarredStoner": "tarredstoner",
    "TarredCorpse_Necromancer": "tarredcorpsenecromancer",
    "Vampire_Part2": "vampire_miniboss_part_2",
    "GrishaBase": "grisha_miniboss",
    "AlienGrisha": "grisha_alien_miniboss",
    # Zmee is the Cannibal Knight fought inside the Shell-memory encounter.
    # The spawn row points at the memory-specific character asset while the
    # retail build supplies its combat values through the miniboss table.
    "RoyalGuard": "cannibalknightminiboss",
}


# DT_BossSpawnTypes still contains several development labels.  These are the
# matching English names from ST_Core_Bosses in the same pinned retail build.
# Keep this source-ID based so a translated or similarly named encounter can
# never inherit another boss's identity.
_BOSS_DISPLAY_NAMES = {
    "TarGolemBase": "Orrem, the Discarded Golem",
    "LadyOfTheWoods": "Magdalena, the Lady of the Woods",
    "Hexapod": "Hexapod",
    "MothKnight": "Sir Isaac, the Scholar-Prince",
    "HeadBoss": "The Lost Child",
    "Sword_Man": "The Nameless Captive",
    "Monolith": "The Monolith",
    "DwarfBoss": "Droeg, the Conquerer",
    "ParasiteGolem": "Orrem, the Reclaimed",
    "Offspring": "Malborn Offspring",
    "FinalBoss": "Zmey, the Unbidden",
    "TarGolemParasite": "Orrem, the Headless",
}

_BOSS_RESISTANCE_ROWS = (
    ("bleed", "Bleed", "SpartaHealthSet.BleedResistance"),
    ("frost", "Frost", "SpartaHealthSet.FrostResistance"),
    ("shock", "Shock", "SpartaHealthSet.ShockResistance"),
    ("curse", "Curse", "SpartaHealthSet.CurseResistance"),
)


def _integer(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _display_number(value):
    if value is None:
        return " - "
    if float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _boss_combat_profile(source_id, release):
    """Read verified combat values for one explicitly joined encounter."""
    dataset = _BOSS_ATTRIBUTE_DATASETS.get(source_id)
    if not dataset:
        return {}
    envelope = load_release_artifact_json(
        f"datasets/attributes_{dataset}.json", release=release,
    )
    rows = envelope.get("rows") if isinstance(envelope, dict) else None
    if not isinstance(rows, list):
        return {}
    values = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
        value = _number(fields.get("BaseValue"))
        if value is not None:
            values[str(row.get("row_id") or "")] = value

    def value(row_id):
        return values.get(row_id)

    resistances = [
        {
            "key": key,
            "label": label,
            "value": value(row_id),
            "display": _display_number(value(row_id)),
        }
        for key, label, row_id in _BOSS_RESISTANCE_ROWS
        if value(row_id) is not None
    ]
    lowest = min(resistances, key=lambda row: row["value"]) if resistances else None
    maximum_health = value("SpartaHealthSet.MaxHealth")
    maximum_poise = value("SpartaHealthSet.MaxPoise")
    break_resistance = (
        value("SpartaHealthSet.MaxBreakResistance")
        if value("SpartaHealthSet.MaxBreakResistance") is not None
        else value("SpartaHealthSet.BreakResistance")
    )
    parry_resistance = (
        value("SpartaHealthSet.MaxParryResistance")
        if value("SpartaHealthSet.MaxParryResistance") is not None
        else value("SpartaHealthSet.ParryResistance")
    )
    return {
        "combat_profile_available": maximum_health is not None,
        "health": maximum_health,
        "health_display": _display_number(maximum_health),
        "poise": maximum_poise,
        "poise_display": _display_number(maximum_poise),
        "break_resistance": break_resistance,
        "break_resistance_display": _display_number(break_resistance),
        "parry_resistance": parry_resistance,
        "parry_resistance_display": _display_number(parry_resistance),
        "resistances": resistances,
        "lowest_resistance": lowest,
        "stasis_weakness": value("SpartaHealthSet.StasisWeakness"),
        "stasis_weakness_display": _display_number(
            value("SpartaHealthSet.StasisWeakness")
        ),
        "stone_stun_time": value("SpartaHealthSet.StoneStunTime"),
        "stone_stun_time_display": _display_number(
            value("SpartaHealthSet.StoneStunTime")
        ),
    }


def release_root():
    configured = getattr(settings, "MORTAL_SHELL_2_RELEASE_ROOT", None)
    return Path(
        configured
        or (Path(settings.BASE_DIR) / "app" / "runtime_data" / "mortal_shell_2")
    )


def active_release():
    """Return an activated, identity-checked release or ``None``.

    This deliberately does not infer readiness from loose files. Activation is
    a separate importer responsibility and must happen only after every hash in
    the source release manifest has been checked.
    """
    root = release_root().resolve()
    releases_root = (root / "releases").resolve()
    try:
        pointer = json.loads((root / "active.json").read_text(encoding="utf-8"))
        release_id = str(pointer["release_id"])
        release_dir = (releases_root / release_id).resolve()
        release_dir.relative_to(releases_root)
        metadata = json.loads(
            (release_dir / "release.json").read_text(encoding="utf-8")
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    if (
        metadata.get("release_id") != release_id
        or str(metadata.get("steam_build_id")) != STEAM_BUILD_ID
        or metadata.get("internal_build_id") != INTERNAL_BUILD_ID
        or metadata.get("manifest_verified") is not True
    ):
        return None
    metadata["_directory"] = release_dir
    return metadata


def installed_releases():
    """Return valid immutable imports, newest first."""
    releases_dir = (release_root() / "releases").resolve()
    try:
        candidates = list(releases_dir.iterdir())
    except OSError:
        return []
    releases = []
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        try:
            resolved = candidate.resolve()
            resolved.relative_to(releases_dir)
            metadata = json.loads(
                (resolved / "release.json").read_text(encoding="utf-8")
            )
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            continue
        if (
            metadata.get("release_id") != candidate.name
            or str(metadata.get("steam_build_id")) != STEAM_BUILD_ID
            or metadata.get("internal_build_id") != INTERNAL_BUILD_ID
            or metadata.get("manifest_verified") is not True
        ):
            continue
        releases.append({**metadata, "_directory": resolved})
    releases.sort(
        key=lambda item: (
            str(item.get("imported_at") or ""),
            str(item.get("release_id") or ""),
        ),
        reverse=True,
    )
    return releases


@lru_cache(maxsize=64)
def _load_json(path, modified_ns):
    del modified_ns
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_release_json(relative_path, release=None):
    """Read one JSON artifact without allowing release-directory escapes."""
    release = release or active_release()
    if not release:
        return None
    release_dir = Path(release["_directory"]).resolve()
    path = (release_dir / str(relative_path or "")).resolve()
    try:
        path.relative_to(release_dir)
        stat = path.stat()
        return _load_json(str(path), stat.st_mtime_ns)
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _load_verified_json(path, modified_ns, expected_sha256, expected_bytes):
    # Immutable releases are small enough that integrity is more important
    # than trusting filesystem timestamps. Re-read and re-hash on every public
    # adapter load so a file changed with a preserved timestamp still fails.
    del modified_ns
    content = Path(path).read_bytes()
    if len(content) != expected_bytes:
        raise ValueError("Mortal Shell II derived artifact length changed")
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ValueError("Mortal Shell II derived artifact hash changed")
    return json.loads(content.decode("utf-8"))


def reference_catalog(release=None):
    """Return the importer-generated normalized dataset index.

    This index contains source-faithful table metadata, not transformed player
    records. Page-specific adapters still have to validate their joins before a
    reference domain can be marked ready.
    """
    release = release or active_release()
    artifact = ((release or {}).get("derived") or {}).get("reference_catalog")
    if not release or not isinstance(artifact, dict):
        return []
    if artifact.get("filename") != "reference_catalog.json":
        return []
    try:
        expected_bytes = int(artifact["bytes"])
        expected_sha256 = str(artifact["sha256"])
        if expected_bytes <= 0 or expected_bytes > 16 * 1024 * 1024:
            return []
        if len(expected_sha256) != 64:
            return []
        derived_root = (Path(release["_directory"]) / "derived").resolve()
        path = (derived_root / artifact["filename"]).resolve()
        path.relative_to(derived_root)
        stat = path.stat()
        payload = _load_verified_json(
            str(path), stat.st_mtime_ns, expected_sha256, expected_bytes,
        )
    except (
        OSError, KeyError, TypeError, ValueError, UnicodeDecodeError,
        json.JSONDecodeError,
    ):
        return []
    if (
        not isinstance(payload, dict)
        or payload.get("game") != GAME_NAME
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
        or not isinstance(payload.get("datasets"), list)
    ):
        return []
    return [row for row in payload["datasets"] if isinstance(row, dict)]


def load_release_artifact_json(relative_path, release=None):
    """Load one manifest-declared JSON file and recheck it at read time."""
    release = release or active_release()
    if not release:
        return None
    relative = str(relative_path or "").replace("\\", "/").strip("/")
    artifact = (release.get("artifacts") or {}).get(relative)
    if not relative or not isinstance(artifact, dict):
        return None
    try:
        expected_bytes = int(artifact["bytes"])
        expected_sha256 = str(artifact["sha256"])
        if expected_bytes < 0 or expected_bytes > 256 * 1024 * 1024:
            return None
        if len(expected_sha256) != 64:
            return None
        release_dir = Path(release["_directory"]).resolve()
        path = (release_dir / relative).resolve()
        path.relative_to(release_dir)
        stat = path.stat()
        return _load_verified_json(
            str(path), stat.st_mtime_ns, expected_sha256, expected_bytes,
        )
    except (
        OSError, KeyError, TypeError, ValueError, UnicodeDecodeError,
        json.JSONDecodeError,
    ):
        return None


def load_dataset_envelope(catalog_row, release=None):
    """Load one indexed table envelope while preserving its source identity."""
    if not isinstance(catalog_row, dict):
        return None
    release = release or active_release()
    payload = load_release_artifact_json(
        catalog_row.get("relative_path"), release=release,
    )
    if not isinstance(payload, dict):
        return None
    rows = payload.get("rows")
    if (
        payload.get("dataset") != catalog_row.get("dataset")
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
        or payload.get("game") != GAME_NAME
        or payload.get("source_table", "") != catalog_row.get("source_table", "")
        or not isinstance(rows, list)
        or payload.get("row_count") != len(rows)
        or len(rows) != catalog_row.get("row_count")
    ):
        return None
    return payload


def integration_status():
    release = active_release()
    from .mortal_shell_2_reference import (
        item_reference_rows,
        shell_reference_rows,
        tarstone_reference_rows,
    )

    weapon_summary = (release or {}).get("weapon_progression_summary") or {}
    weapons_ready = bool(
        release
        and int(weapon_summary.get("weapon_count") or 0) == 16
        and int(weapon_summary.get("level_row_count") or 0) == 336
    )
    boss_count = len(mortal_shell_2_boss_registry()) if release else 0
    bosses_ready = boss_count == 52
    shell_count = len(shell_reference_rows(release)) if release else 0
    tarstone_count = len(tarstone_reference_rows(release)) if release else 0
    item_count = len(item_reference_rows(release)) if release else 0
    reference_ready = bool(
        release and release.get("reference_status") == "ready"
    )
    return {
        **HANDOFF_SUMMARY,
        "release_active": bool(release),
        "release": release,
        "reference_index_ready": bool(release and reference_catalog(release)),
        "weapons_ready": weapons_ready,
        "bosses_ready": bosses_ready,
        "boss_count": boss_count,
        "shells_ready": shell_count == 8,
        "shell_count": shell_count,
        "tarstones_ready": tarstone_count == 77,
        "tarstone_count": tarstone_count,
        "items_ready": item_count == 22,
        "item_count": item_count,
        "any_reference_ready": bool(
            weapons_ready or bosses_ready or shell_count or tarstone_count
            or item_count
        ),
        # Importing a verified package and wiring its canonical tables into the
        # site are separate gates. An active release must not expose empty or
        # partially joined reference pages as if they were finished.
        "reference_ready": reference_ready,
        "calculator_ready": bool(
            release and release.get("formula_validation_status") == "validated"
        ),
        "media_ready": bool(
            release and release.get("media_derivative_status") == "ready"
        ),
    }


def mortal_shell_2_boss_registry():
    """Return source-identified bosses and minibosses for the shared tracker."""
    release = active_release()
    if not release:
        return []
    encounters = []
    seen = set()
    sources = (
        ("datasets/bossspawntypes.json", "boss", "Boss"),
        ("datasets/minibossspawntypes.json", "miniboss", "Miniboss"),
    )
    for relative_path, kind, tier in sources:
        envelope = load_release_artifact_json(relative_path, release=release)
        rows = envelope.get("rows") if isinstance(envelope, dict) else None
        if (
            not isinstance(rows, list)
            or envelope.get("row_count") != len(rows)
            or str(envelope.get("steam_build_id")) != STEAM_BUILD_ID
        ):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            source_id = str(row.get("row_id") or "").strip()
            fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
            name = (
                _BOSS_DISPLAY_NAMES.get(source_id)
                or str(fields.get("EnemyName") or "").strip()
            )
            key = f"ms2:{kind}:{source_id}"
            if not source_id or not name or key in seen:
                continue
            seen.add(key)
            gloom_reward = max(0, _integer(fields.get("GloomOnDeath")))
            gold_reward = max(0, _integer(fields.get("GoldOnDeath")))
            drop_table = fields.get("ItemDropTable")
            combat_profile = _boss_combat_profile(source_id, release)
            encounters.append({
                "key": key,
                "name": name,
                "location": "",
                "region": "",
                "tier": tier,
                "source_id": source_id,
                "source_table": str(envelope.get("source_table") or ""),
                "coverage": "source_identity",
                "gloom_reward": gloom_reward,
                "gloom_reward_display": f"{gloom_reward:,}",
                "gold_reward": gold_reward,
                "gold_reward_display": f"{gold_reward:,}",
                "drop_count": len(drop_table) if isinstance(drop_table, list) else 0,
                **combat_profile,
            })
    encounters.sort(key=lambda row: (
        0 if row["tier"] == "Boss" else 1,
        row["name"].casefold(),
        row["source_id"],
    ))
    return encounters
