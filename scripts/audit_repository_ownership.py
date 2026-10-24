#!/usr/bin/env python3
"""Build a deterministic ownership inventory for QuestLog source artifacts."""

from __future__ import annotations

import csv
import subprocess
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "app" / "docs" / "questlog_repository_inventory.tsv"
SOURCE_PREFIXES = ("app/", "casualsite/", "core/", "scripts/", "services/")
SOURCE_TREES = (
    "app/templates",
    "app/static",
    "app/management",
    "app/questlog_web/templates",
    "app/questlog_web/static",
    "app/questlog_web/data",
    "app/questlog_web/management",
    "app/questlog_web/scripts",
    "scripts",
    "services",
)

OWNER_RULES = (
    ("helldivers_2", ("helldiver", "hd2")),
    ("fluxer_guild", ("fluxer",)),
    ("ffxiv", ("ffxiv", "triple_triad", "marketboard", "fieldops")),
    ("enshrouded", ("enshrouded", "shroudquest")),
    ("dragons_dogma_2", ("dd2", "dragons_dogma", "game_wiki")),
    ("remnant_2", ("remnant", "views_r2", "/r2_", "r2_")),
    ("mortal_shell_2", ("mortal_shell", "ms2")),
    ("crimson_desert", ("crimson_desert",)),
    ("no_rest_for_the_wicked", ("nrftw", "no_rest_for_the_wicked")),
    ("elden_ring_reforged", ("elden_ring_reforged", "err_")),
    ("elden_ring", ("elden_ring",)),
    ("soulslike", ("soulslike", "er_err", "nightreign", "eldentracker")),
    ("journeys", ("journey", "objective", "quest_queue")),
    ("lfg", ("lfg", "play_together")),
    ("creator_os", ("creator_os", "creator_gateway")),
    ("learning_os", ("learning_os",)),
    ("stream_arena", ("stream_arena", "stream_rewards", "stream_chaos")),
    ("questlink", ("questlink", "quest_control")),
    ("warden", ("warden",)),
    ("auth_security", ("views_auth", "webauthn", "2fa", "passkey", "security", "csrf")),
    ("communities_social", ("community", "communities", "social", "network", "profile")),
    ("discovery_library", ("discovery", "discover", "game_library", "steamquest")),
    ("game_servers", ("gameserver", "game_server", "palworld")),
    ("admin_operations", ("views_admin", "/admin", "operations", "monitoring")),
    ("shared_web", ("base.html", "base_web", "navigation", "landing", "home", "helpers")),
)


def repository_paths() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    paths = {
        path for path in result.stdout.splitlines()
        if path.startswith(SOURCE_PREFIXES)
        and (ROOT / path).is_file()
        and "/__pycache__/" not in path
        and "/node_modules/" not in path
        and not path.endswith((".pyc", ".pyo"))
    }
    # Several source asset types are intentionally gitignored globally. They
    # still need ownership coverage, so include the known source trees from
    # disk while excluding runtime, collected-static, cache and virtualenv
    # trees by construction.
    source_trees = set(SOURCE_TREES)
    for package in (ROOT / "app").iterdir():
        if not package.is_dir():
            continue
        for child in ("templates", "static", "data", "management", "scripts"):
            source_trees.add((package / child).relative_to(ROOT).as_posix())
    for relative_tree in sorted(source_trees):
        tree = ROOT / relative_tree
        if not tree.exists():
            continue
        for candidate in tree.rglob("*"):
            if not candidate.is_file():
                continue
            relative = candidate.relative_to(ROOT).as_posix()
            if (
                "/__pycache__/" in relative
                or "/node_modules/" in relative
                or relative.endswith((".pyc", ".pyo"))
            ):
                continue
            paths.add(relative)
    return sorted(paths)


def artifact_kind(path: str) -> str | None:
    name = Path(path).name
    suffix = Path(path).suffix.casefold()
    if "/templates/" in path and suffix == ".html":
        return "template"
    if "/static/" in path:
        return "static"
    if "/data/" in path or suffix in {".csv", ".json", ".jsonc", ".geojson"}:
        return "data"
    if name == "urls.py":
        return "routes"
    if name.startswith("views") and suffix == ".py":
        return "view"
    if name == "models.py" or name.endswith("_models.py"):
        return "model"
    if (
        ("service" in name or "webhook" in name)
        and suffix == ".py"
        or "/services/" in path
    ):
        return "service"
    if "/management/commands/" in path and suffix == ".py":
        return "command"
    if path.startswith("scripts/") or "/scripts/" in path:
        return "script"
    if name.startswith("test") and suffix == ".py":
        return "test"
    return None


def proposed_owner(path: str) -> tuple[str, str]:
    lowered = path.casefold()
    for owner, _needles in OWNER_RULES:
        if lowered.startswith(f"app/{owner}/"):
            return owner, "high"
    if path in {
        "app/management/commands/repair_elden_ring_dlc_boss_catalog.py",
        "app/questlog_web/data/elden_ring_dlc_bosses_v1.json",
        "app/test_elden_ring_dlc_boss_catalog.py",
    }:
        return "soulslike", "high"
    matches = [owner for owner, needles in OWNER_RULES if any(n in lowered for n in needles)]
    if len(matches) == 1:
        return matches[0], "high"
    if len(matches) > 1:
        return "+".join(matches), "review"
    return "unassigned", "review"


def main() -> None:
    rows = []
    for path in repository_paths():
        kind = artifact_kind(path)
        if not kind:
            continue
        owner, confidence = proposed_owner(path)
        rows.append((path, kind, owner, confidence))

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, dialect="excel-tab")
        writer.writerow(("path", "kind", "proposed_owner", "confidence"))
        writer.writerows(rows)

    kinds = Counter(row[1] for row in rows)
    owners = Counter(row[2] for row in rows)
    print(f"Wrote {len(rows)} artifacts to {OUTPUT.relative_to(ROOT)}")
    print("Kinds:", ", ".join(f"{key}={value}" for key, value in sorted(kinds.items())))
    print("Needs review:", sum(value for key, value in owners.items() if key == "unassigned" or "+" in key))


if __name__ == "__main__":
    main()
