#!/usr/bin/env python3
"""Generate the deterministic CycloneDX inventory used by the DD2 release gate."""

from __future__ import annotations

import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "app" / "docs" / "dd2_v7_sbom.cdx.json"


def python_components():
    components = []
    for raw in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"([A-Za-z0-9_.-]+)==([^;\s]+)", line)
        if not match:
            continue
        name, version = match.groups()
        normalized = name.casefold().replace("_", "-")
        components.append({
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:pypi/{normalized}@{version}",
            "properties": [{"name": "questlog:source", "value": "requirements.txt"}],
        })
    return components


def npm_components():
    lock = json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))
    components = []
    for package_path, row in sorted((lock.get("packages") or {}).items()):
        if not package_path or not package_path.startswith("node_modules/"):
            continue
        name = package_path.removeprefix("node_modules/")
        version = str(row.get("version") or "")
        if not version:
            continue
        component = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:npm/{name.replace('/', '%2F')}@{version}",
            "properties": [{"name": "questlog:source", "value": "package-lock.json"}],
        }
        integrity = str(row.get("integrity") or "")
        if integrity.startswith("sha512-"):
            component["hashes"] = [{"alg": "SHA-512", "content": integrity[7:]}]
        components.append(component)
    return components


def main():
    components = sorted(
        python_components() + npm_components(),
        key=lambda row: (row["purl"].casefold(), row["version"]),
    )
    document = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "questlog-dd2-game-hub",
                "version": "dd2-25290080-site-v7-master-join-corrected",
            },
            "properties": [
                {"name": "questlog:game_id", "value": "dragons_dogma_2"},
                {"name": "questlog:steam_build_id", "value": "25290080"},
            ],
        },
        "components": components,
    }
    OUTPUT.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )
    print(f"Wrote {len(components)} components to {OUTPUT}")


if __name__ == "__main__":
    main()
