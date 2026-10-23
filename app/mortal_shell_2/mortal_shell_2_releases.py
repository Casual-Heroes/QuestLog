"""Build-scoped Mortal Shell II release metadata.

The extracted normalized package is a runtime artifact, not application source.
Until a release has passed the manifest/hash importer and an ``active.json``
pointer exists, public views expose only the reviewed handoff status below.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

from django.conf import settings


GAME_KEY = "mortal_shell_2"
GAME_NAME = "Mortal Shell II"
STEAM_APP_ID = 2584270
STEAM_BUILD_ID = "26073152"
BASELINE_BUILD_ID = "25478144"
INTERNAL_BUILD_ID = "++Sparta-Depot+Main+CL97291+1855-CL-0"
_SITE_RUNTIME_PATH = (
    Path(__file__).resolve().parent
    / "data" / f"mortal_shell_2_site_runtime_{STEAM_BUILD_ID}.json"
)

HANDOFF_SUMMARY = {
    "steam_app_id": STEAM_APP_ID,
    "steam_build_id": STEAM_BUILD_ID,
    "internal_build_id": INTERNAL_BUILD_ID,
    "engine": "Unreal Engine 5.6",
    "baseline_build_id": BASELINE_BUILD_ID,
    "dataset_count": 258,
    "normalized_rows": 5023,
    "weapon_count": 19,
    "weapon_level_rows": 399,
    "locale_count": 15,
    "locale_keys": 10218,
    "typed_runtime_assets": 74927,
    "media_sources": 358,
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


def _display_identifier(value):
    text = str(value or "").replace("_", " ").strip()
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)


def _published_status_rows(profile):
    rows = []
    for item in profile.get("status_resistances") or []:
        if not isinstance(item, dict):
            continue
        value = _number(item.get("resistance"))
        mitigation = _number(item.get("mitigation")) or 0.0
        label = str(item.get("status") or "").strip()
        if value is None or not label:
            continue
        immune = bool(item.get("immune")) or mitigation >= 1.0
        rows.append({
            "key": label.casefold().replace(" ", "_"),
            "label": label,
            "value": value,
            "display": (
                f"Immune · {_display_number(value)} buildup threshold"
                if immune else f"{_display_number(value)} buildup"
            ),
            "mitigation": mitigation,
            "mitigation_display": _display_number(mitigation),
            "immune": immune,
            "triggerable": bool(item.get("triggerable", not immune)) and not immune,
            "source_resistance_attribute": str(
                item.get("source_resistance_attribute") or ""
            ),
            "source_mitigation_attribute": str(
                item.get("source_mitigation_attribute") or ""
            ),
            "interpretation": str(item.get("interpretation") or ""),
        })
    known = {
        str(row.get("label") or "").strip().casefold()
        for row in rows
    }
    for status in profile.get("immune_statuses") or []:
        label = str(status or "").strip()
        if not label or label.casefold() in known:
            continue
        rows.append({
            "key": label.casefold().replace(" ", "_"),
            "label": _display_identifier(label),
            "value": None,
            "display": "Immune",
            "mitigation": 1.0,
            "mitigation_display": "1",
            "immune": True,
            "triggerable": False,
            "source_resistance_attribute": "",
            "source_mitigation_attribute": "",
            "interpretation": "Verified immunity",
        })
        known.add(label.casefold())
    return rows


def _published_mitigations(profile):
    rows = []
    for item in profile.get("explicit_mitigations") or []:
        if not isinstance(item, dict):
            continue
        value = _number(item.get("mitigation_value"))
        rows.append({
            "key": str(item.get("damage_or_effect") or ""),
            "label": _display_identifier(item.get("damage_or_effect")),
            "value": value,
            "display": _display_number(value),
            "source_attribute": str(item.get("source_attribute") or ""),
        })
    return [row for row in rows if row["key"]]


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


def _published_target_profile_index(release):
    """Index reviewed boss and miniboss profiles by declared lookup keys."""
    profile_sources = (
        (
            "datasets/target_profiles/published_target_profiles.json",
            "ms2_published_target_profiles",
        ),
        (
            "datasets/miniboss_profiles/published_miniboss_profiles.json",
            "ms2_published_miniboss_profiles",
        ),
    )
    index = {}
    for relative_path, dataset in profile_sources:
        payload = load_current_artifact_json(relative_path, release=release)
        profiles = payload.get("profiles") if isinstance(payload, dict) else None
        if payload is None:
            # Older immutable releases predate one or both reviewed feeds.
            continue
        if (
            not isinstance(profiles, list)
            or payload.get("dataset") != dataset
            or str(payload.get("steam_build_id"))
            != str(release.get("steam_build_id"))
            or payload.get("target_count") != len(profiles)
        ):
            continue
        published = [
            row for row in profiles
            if isinstance(row, dict) and row.get("published") is True
        ]
        if payload.get("published_target_count") != len(published):
            continue
        for profile in published:
            keys = [
                profile.get("target_id"), profile.get("internal_target_id"),
                *(profile.get("profile_lookup_keys") or []),
            ]
            for key in keys:
                if key:
                    index[str(key).casefold()] = profile
    return index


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


def artifact_build_is_compatible(payload, release=None):
    """Accept current data and explicitly inherited baseline derivatives."""
    if not isinstance(payload, dict):
        return False
    release = release or active_release()
    artifact_build = str(payload.get("steam_build_id") or "")
    return bool(
        release
        and artifact_build
        and artifact_build in {
            str(release.get("steam_build_id") or ""),
            str(release.get("baseline_build_id") or BASELINE_BUILD_ID),
        }
    )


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


@lru_cache(maxsize=16)
def _load_verified_csv(path, modified_ns, expected_sha256, expected_bytes):
    """Read a small manifest-bound CSV after rechecking its immutable bytes."""
    content = Path(path).read_bytes()
    if len(content) != expected_bytes:
        raise ValueError("CSV byte length changed")
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ValueError("CSV checksum changed")
    text = content.decode("utf-8-sig")
    return list(csv.DictReader(text.splitlines()))


def load_release_artifact_csv(relative_path, release=None):
    """Load one manifest-declared CSV file and recheck it at read time."""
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
        return _load_verified_csv(
            str(path), stat.st_mtime_ns, expected_sha256, expected_bytes,
        )
    except (OSError, KeyError, TypeError, ValueError, UnicodeDecodeError, csv.Error):
        return None


def load_shell_health_supplement(release=None):
    """Load the immutable progression add-on only when its build matches."""
    release = release or active_release()
    if not release or not release.get("_directory"):
        return {}

    def bundled_release_contract():
        # Build 25478144 includes this formerly separate supplement inside the
        # full manifest-bound release.
        progression = load_release_artifact_json(
            "datasets/shell_health_progression/shell_health_progression.json",
            release=release,
        )
        stacking = load_release_artifact_json(
            "datasets/shell_health_progression/stacking_rules.json",
            release=release,
        )
        if (
            not isinstance(progression, dict)
            or progression.get("dataset") != "ms2_shell_health_progression"
            or not artifact_build_is_compatible(progression, release)
            or not isinstance(stacking, dict)
            or not artifact_build_is_compatible(stacking, release)
        ):
            return {}
        return {"progression": progression, "stacking_rules": stacking}

    root = release_root().resolve()
    supplements = (root / "supplements" / "shell_health").resolve()
    try:
        pointer = json.loads((root / "shell_health.json").read_text(encoding="utf-8"))
        supplement_id = str(pointer["supplement_id"])
        directory = (supplements / supplement_id).resolve()
        directory.relative_to(supplements)
        metadata = json.loads((directory / "supplement.json").read_text(encoding="utf-8"))
        if (
            str(pointer.get("steam_build_id")) != str(release.get("steam_build_id"))
            or str(metadata.get("steam_build_id")) != str(release.get("steam_build_id"))
            or metadata.get("supplement_id") != supplement_id
            or metadata.get("manifest_verified") is not True
        ):
            return bundled_release_contract()
        loaded = {}
        for name in ("shell_health_progression.json", "stacking_rules.json"):
            artifact = (metadata.get("artifacts") or {}).get(name)
            if not isinstance(artifact, dict):
                return {}
            path = (directory / name).resolve()
            path.relative_to(directory)
            loaded[name] = _load_verified_json(
                str(path), path.stat().st_mtime_ns,
                str(artifact["sha256"]), int(artifact["bytes"]),
            )
    except (
        OSError, KeyError, TypeError, ValueError, UnicodeDecodeError,
        json.JSONDecodeError,
    ):
        try:
            return bundled_release_contract()
        except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError):
            return {}
    progression = loaded["shell_health_progression.json"]
    stacking = loaded["stacking_rules.json"]
    if (
        progression.get("dataset") != "ms2_shell_health_progression"
        or not artifact_build_is_compatible(progression, release)
        or not artifact_build_is_compatible(stacking, release)
    ):
        return {}
    return {"progression": progression, "stacking_rules": stacking}


def _status_weakness_artifact(relative_path, release=None, *, csv_file=False):
    """Read one verified artifact from the active status/weakness add-on."""
    release = release or active_release()
    if not release or not release.get("_directory"):
        return None
    relative = str(relative_path or "").replace("\\", "/").strip("/")
    if not relative.startswith("datasets/") or ".." in relative.split("/"):
        return None
    root = release_root().resolve()
    supplements = (root / "supplements" / "status_weakness").resolve()
    try:
        pointer = json.loads((root / "status_weakness.json").read_text(encoding="utf-8"))
        supplement_id = str(pointer["supplement_id"])
        directory = (supplements / supplement_id).resolve()
        directory.relative_to(supplements)
        metadata = json.loads((directory / "supplement.json").read_text(encoding="utf-8"))
        artifact = (metadata.get("artifacts") or {}).get(relative)
        if (
            str(pointer.get("steam_build_id")) != str(release.get("steam_build_id"))
            or str(metadata.get("steam_build_id")) != str(release.get("steam_build_id"))
            or metadata.get("supplement_id") != supplement_id
            or metadata.get("manifest_verified") is not True
            or not isinstance(artifact, dict)
        ):
            return None
        path = (directory / relative).resolve()
        path.relative_to(directory)
        loader = _load_verified_csv if csv_file else _load_verified_json
        return loader(
            str(path), path.stat().st_mtime_ns,
            str(artifact["sha256"]), int(artifact["bytes"]),
        )
    except (
        OSError, KeyError, TypeError, ValueError, UnicodeDecodeError,
        json.JSONDecodeError, csv.Error,
    ):
        return None


def load_status_weakness_artifact_json(relative_path, release=None):
    return _status_weakness_artifact(relative_path, release, csv_file=False)


def load_status_weakness_artifact_csv(relative_path, release=None):
    return _status_weakness_artifact(relative_path, release, csv_file=True)


def _target_matchup_artifact(relative_path, release=None, *, csv_file=False):
    """Read one manifest-bound artifact from the target matchup add-on."""
    release = release or active_release()
    if not release or not release.get("_directory"):
        return None
    relative = str(relative_path or "").replace("\\", "/").strip("/")
    if not relative.startswith("datasets/") or ".." in relative.split("/"):
        return None
    root = release_root().resolve()
    supplements = (root / "supplements" / "target_matchups").resolve()
    try:
        pointer = json.loads((root / "target_matchups.json").read_text(encoding="utf-8"))
        supplement_id = str(pointer["supplement_id"])
        directory = (supplements / supplement_id).resolve()
        directory.relative_to(supplements)
        metadata = json.loads((directory / "supplement.json").read_text(encoding="utf-8"))
        artifact = (metadata.get("artifacts") or {}).get(relative)
        if (
            str(pointer.get("steam_build_id")) != str(release.get("steam_build_id"))
            or str(metadata.get("steam_build_id")) != str(release.get("steam_build_id"))
            or metadata.get("supplement_id") != supplement_id
            or metadata.get("manifest_verified") is not True
            or not isinstance(artifact, dict)
        ):
            return None
        path = (directory / relative).resolve()
        path.relative_to(directory)
        loader = _load_verified_csv if csv_file else _load_verified_json
        return loader(
            str(path), path.stat().st_mtime_ns,
            str(artifact["sha256"]), int(artifact["bytes"]),
        )
    except (
        OSError, KeyError, TypeError, ValueError, UnicodeDecodeError,
        json.JSONDecodeError, csv.Error,
    ):
        return None


def load_target_matchup_artifact_json(relative_path, release=None):
    return _target_matchup_artifact(relative_path, release, csv_file=False)


def load_target_matchup_artifact_csv(relative_path, release=None):
    return _target_matchup_artifact(relative_path, release, csv_file=True)


def load_current_artifact_json(relative_path, release=None):
    """Load the newest verified build artifact with legacy add-on fallback.

    Named damage/boss releases already contain the reviewed target and status
    files.  They must win over older same-build supplements; otherwise a new
    activation can silently keep serving the previous calculation snapshot.
    """
    release = release or active_release()
    if (release or {}).get("damage_boss_profile"):
        current = load_release_artifact_json(relative_path, release=release)
        if current is not None:
            return current
    return (
        load_target_matchup_artifact_json(relative_path, release=release)
        or load_status_weakness_artifact_json(relative_path, release=release)
        or load_release_artifact_json(relative_path, release=release)
    )


def load_current_artifact_csv(relative_path, release=None):
    """CSV counterpart to :func:`load_current_artifact_json`."""
    release = release or active_release()
    if (release or {}).get("damage_boss_profile"):
        current = load_release_artifact_csv(relative_path, release=release)
        if current is not None:
            return current
    return (
        load_target_matchup_artifact_csv(relative_path, release=release)
        or load_status_weakness_artifact_csv(relative_path, release=release)
        or load_release_artifact_csv(relative_path, release=release)
    )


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
        or not artifact_build_is_compatible(payload, release)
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
    damage_profile = (release or {}).get("damage_boss_profile") or {}
    damage_coverage = damage_profile.get("coverage") or {}
    shell_health = load_shell_health_supplement(release)
    status_contract = load_current_artifact_json(
        "datasets/status_mitigation/status_mitigation_contract.json", release,
    ) or {}
    weakness_profiles = load_current_artifact_json(
        "datasets/target_weakness_profiles/target_weakness_profiles.json", release,
    ) or {}
    target_adjustments = load_current_artifact_json(
        "datasets/target_adjustments/target_adjustment_contract.json", release,
    ) or {}
    memory_achievements = memory_achievement_reference(release)
    from .mortal_shell_2_reference import (
        character_progression_reference,
        item_reference_rows,
        permanent_pickup_reference,
        shell_reference_rows,
        tarstone_reference_rows,
    )

    weapon_summary = (release or {}).get("weapon_progression_summary") or {}
    weapons_ready = bool(
        release
        and int(weapon_summary.get("weapon_count") or 0) == 19
        and int(weapon_summary.get("level_row_count") or 0) == 399
    )
    boss_count = len(mortal_shell_2_boss_registry()) if release else 0
    bosses_ready = boss_count == 55
    shell_count = len(shell_reference_rows(release)) if release else 0
    tarstone_count = len(tarstone_reference_rows(release)) if release else 0
    item_count = len(item_reference_rows(release)) if release else 0
    permanent_pickups = permanent_pickup_reference() if release else {}
    permanent_pickup_count = len(permanent_pickups.get("items") or [])
    character_progression = (
        character_progression_reference() if release else {}
    )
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
        # Eight retail Shells have full progression; Harros is additionally
        # published as a verified, base-only prologue profile.
        "shells_ready": shell_count == 10,
        "shell_count": shell_count,
        "shell_health_progression_ready": bool(
            len((shell_health.get("progression") or {}).get("shells", [])) == 8
        ),
        "shell_health_stack_rules_ready": bool(
            (shell_health.get("stacking_rules") or {}).get("leech")
            and (shell_health.get("stacking_rules") or {}).get("executioner")
        ),
        "status_mitigation_ready": bool(
            status_contract.get("dataset") == "ms2_status_mitigation_contract"
        ),
        "target_weakness_profiles_ready": bool(
            weakness_profiles.get("published_target_count") == 52
        ),
        "target_adjusted_matchups_ready": bool(
            target_adjustments.get("native_damage_order_verified") is True
            and target_adjustments.get("published_profile_count") == 52
        ),
        "tarstones_ready": tarstone_count == 89,
        "tarstone_count": tarstone_count,
        "items_ready": bool(item_count or permanent_pickup_count == 15),
        "item_count": item_count + permanent_pickup_count,
        "memory_achievements_ready": len(memory_achievements) == 32,
        "memory_achievement_count": len(memory_achievements),
        "permanent_pickups_ready": bool(
            permanent_pickup_count == 15
            and permanent_pickups.get("authored_stage_count") == 38
        ),
        "permanent_pickup_count": permanent_pickup_count,
        "character_progression_ready": bool(
            character_progression.get("maximum_level") == 160
            and len(character_progression.get("tracks") or []) == 7
        ),
        "character_level_costs_ready": bool(
            (character_progression.get("level_costs") or {}).get("ready")
        ),
        "any_reference_ready": bool(
            weapons_ready or bosses_ready or shell_count or tarstone_count
            or item_count
        ),
        # Importing a verified package and wiring its canonical tables into the
        # site are separate gates. An active release must not expose empty or
        # partially joined reference pages as if they were finished.
        "reference_ready": reference_ready,
        "calculator_ready": bool(
            release and release.get("formula_validation_status") in {
                "validated", "neutral_combat_validated",
            }
        ),
        "damage_boss_recommendations_ready": bool(
            release
            and (release.get("damage_boss_profile") or {}).get("profile_id")
            == "build-damage-boss-recommendations"
        ),
        "damage_boss_coverage": damage_coverage,
        "site_action_count": int(damage_coverage.get("site_actions") or 0),
        "site_contact_count": int(damage_coverage.get("site_contacts") or 0),
        "matchup_row_count": int(damage_coverage.get("matchup_rows") or 0),
        "shell_target_row_count": int(
            damage_coverage.get("shell_target_rows") or 0
        ),
        "neutral_base_hit_ready": bool(
            release
            and int(((release.get("base_hit_summary") or {}).get(
                "ready_weapon_count"
            ) or 0)) > 0
        ),
        "media_ready": bool(
            release
            and (
                release.get("media_derivative_status") == "ready"
                or any(
                    str(row.get("domain") or "").strip() in {"media", "ui_media"}
                    and str(row.get("site_ready") or "").strip().casefold() == "true"
                    for row in release.get("readiness") or []
                )
            )
        ),
    }


def memory_achievement_reference(release=None):
    """Return the build's verified Shell-memory achievement mappings."""
    release = release or active_release()
    envelope = load_release_artifact_json(
        "datasets/memoryachievement.json", release=release,
    )
    rows = envelope.get("rows") if isinstance(envelope, dict) else None
    if (
        not isinstance(rows, list)
        or envelope.get("dataset") != "memoryachievement"
        or envelope.get("source_table") != "DT_MemoryAchievement"
        or str(envelope.get("steam_build_id")) != STEAM_BUILD_ID
        or envelope.get("row_count") != 32
        or len(rows) != 32
    ):
        return []
    output = []
    for row in rows:
        fields = row.get("fields") if isinstance(row, dict) else None
        source_id = str((row or {}).get("row_id") or "").strip()
        shell = str((fields or {}).get("Shell") or "").strip()
        grabber_id = str((fields or {}).get("GrabberID") or "").strip()
        if not source_id or not shell or not grabber_id:
            return []
        output.append({
            "source_id": source_id,
            "name": _display_identifier(source_id),
            "shell": shell,
            "grabber_id": grabber_id,
        })
    return output


def mortal_shell_2_boss_registry():
    """Return source-identified bosses and minibosses for the shared tracker."""
    try:
        bundled = json.loads(_SITE_RUNTIME_PATH.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        bundled = {}
    bosses = bundled.get("boss_registry")
    if (
        bundled.get("schema") == "questlog.ms2.site-runtime.v1"
        and str(bundled.get("steam_build_id")) == STEAM_BUILD_ID
        and isinstance(bosses, list)
    ):
        return deepcopy(bosses)
    release = active_release()
    if not release:
        return []
    encounters = []
    seen = set()
    public_profiles = _published_target_profile_index(release)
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
            public_profile = public_profiles.get(source_id.casefold())
            name = (
                (public_profile or {}).get("display_name")
                or _BOSS_DISPLAY_NAMES.get(source_id)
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
            if public_profile:
                base_health = _number(public_profile.get("base_health"))
                max_poise = _number(public_profile.get("max_poise"))
                break_resistance = _number(public_profile.get("break_resistance"))
                published_resistances = _published_status_rows(public_profile)
                control = (
                    public_profile.get("control_and_break")
                    if isinstance(public_profile.get("control_and_break"), dict)
                    else {}
                )
                parry_resistance = _number(
                    control.get("MaxParryResistance")
                    if control.get("MaxParryResistance") is not None
                    else control.get("ParryResistance")
                )
                stasis_weakness = _number(control.get("StasisWeakness"))
                stasis_mitigation = _number(control.get("StasisMitigation"))
                riposte_weakness = _number(control.get("RiposteWeakness"))
                knockback_multiplier = _number(
                    control.get("BaseKnockbackMultiplier")
                )
                knockback_strength = _number(control.get("BaseKnockbackStrength"))
                combat_profile.update({
                    "combat_profile_available": base_health is not None,
                    "health": base_health,
                    "health_display": _display_number(base_health),
                    "poise": max_poise,
                    "poise_display": _display_number(max_poise),
                    "break_resistance": break_resistance,
                    "break_resistance_display": _display_number(break_resistance),
                    "public_target_id": str(public_profile.get("target_id") or ""),
                    "profile_status": str(public_profile.get("profile_status") or ""),
                    "profile_lookup_keys": list(
                        public_profile.get("profile_lookup_keys") or []
                    ),
                    "internal_target_id": str(
                        public_profile.get("internal_target_id") or ""
                    ),
                    "health_by_ng_plus": list(
                        public_profile.get("health_by_ng_plus") or []
                    ),
                    "damage_contexts": list(
                        public_profile.get("damage_contexts") or []
                    ),
                    "target_adjusted_damage_ready": bool(
                        public_profile.get("target_adjusted_damage_ready")
                    ),
                    "target_adjustment": dict(
                        public_profile.get("target_adjustment") or {}
                    ),
                    "damage_display_policy": str(
                        public_profile.get("damage_display_policy") or ""
                    ),
                    "initial_state": str(public_profile.get("initial_state") or ""),
                    "state_selector": str(public_profile.get("state_selector") or ""),
                    "manual_state_override_required": bool(
                        public_profile.get("manual_state_override_required")
                    ),
                    "location": str(public_profile.get("location_name") or ""),
                    "region": str(public_profile.get("region_name") or ""),
                    "region_id": str(public_profile.get("region_id") or ""),
                    "location_type": str(
                        public_profile.get("location_type") or ""
                    ),
                    "location_status": str(
                        public_profile.get("location_status") or ""
                    ),
                    "location_confidence": str(
                        public_profile.get("location_confidence") or ""
                    ),
                    "weakness_summary": str(
                        public_profile.get("weakness_summary") or ""
                    ),
                    "weakness_display": str(
                        public_profile.get("weakness_display") or ""
                    ),
                    "weakness_kind": str(
                        public_profile.get("weakness_kind") or ""
                    ),
                    "weakness_details": dict(
                        public_profile.get("weakness_details") or {}
                    ),
                    "status_susceptibility_display": str(
                        public_profile.get("status_susceptibility_display") or ""
                    ),
                    "immune_statuses": list(
                        public_profile.get("immune_statuses") or []
                    ),
                    "status_mitigations": list(
                        public_profile.get("status_mitigations") or []
                    ),
                    "control_response_display": str(
                        public_profile.get("control_response_display") or ""
                    ),
                    "interpretation_note": str(
                        public_profile.get("interpretation_note") or ""
                    ),
                    "detailed_stats_status": str(
                        public_profile.get("detailed_stats_status") or ""
                    ),
                    "baseline_incoming_damage_multiplier": _number(
                        public_profile.get("baseline_incoming_damage_multiplier")
                    ),
                    "direct_damage_weakness_status": str(
                        public_profile.get("direct_damage_weakness_status") or ""
                    ),
                    "direct_damage_weaknesses": list(
                        public_profile.get("direct_damage_weaknesses") or []
                    ),
                    "explicit_mitigations": _published_mitigations(public_profile),
                    "control_and_break": dict(control),
                    "stasis_mitigation": stasis_mitigation,
                    "stasis_mitigation_display": _display_number(
                        stasis_mitigation
                    ),
                    "riposte_weakness": riposte_weakness,
                    "riposte_weakness_display": _display_number(
                        riposte_weakness
                    ),
                    "knockback_multiplier": knockback_multiplier,
                    "knockback_multiplier_display": _display_number(
                        knockback_multiplier
                    ),
                    "knockback_strength": knockback_strength,
                    "knockback_strength_display": _display_number(
                        knockback_strength
                    ),
                })
                if published_resistances:
                    combat_profile["resistances"] = published_resistances
                    triggerable = [
                        item for item in published_resistances
                        if item.get("triggerable")
                    ]
                    combat_profile["lowest_resistance"] = (
                        min(triggerable, key=lambda item: item["value"])
                        if triggerable else None
                    )
                if parry_resistance is not None:
                    combat_profile["parry_resistance"] = parry_resistance
                    combat_profile["parry_resistance_display"] = _display_number(
                        parry_resistance
                    )
                if stasis_weakness is not None:
                    combat_profile["stasis_weakness"] = stasis_weakness
                    combat_profile["stasis_weakness_display"] = _display_number(
                        stasis_weakness
                    )
            encounters.append({
                "key": key,
                "name": name,
                "location": "",
                "region": "",
                "tier": tier,
                "source_id": source_id,
                "source_table": str(envelope.get("source_table") or ""),
                "coverage": (
                    "published_target_profile"
                    if public_profile else "source_identity"
                ),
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
