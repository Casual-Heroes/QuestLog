"""Assemble a new research root in private scratch. Never write to the website."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

SITE = Path("/srv/ch-webserver")
REV = "2710f6a9ec5de2a80cc8c4d6da0ed07fd6c04406"
REGISTRY = "3f0b25b7c1258dfcefb7c609edd19a6b82ae319849705aa972fc8e1d000ba330"
WORLD = "1ee93f005e622bdb3bb4a9b1b1e0450df04905455f5ba4c57722f7bb30d16b07"
VENV = "runtime_data/python-releases/20261229-questlog-nh3-b8cddf54/venv"
PYTHON = "runtime_data/python-releases/20261201-questlog-python31216-soupsieve40-candidate02/python"


EXTERNAL = {
    "app/management/commands/audit_activity_events.py",
    "app/management/commands/audit_discord_accounts.py",
    "app/management/commands/audit_erv_coverage.py",
    "app/management/commands/audit_lfg_templates.py",
    "app/management/commands/audit_soulslike_weapon_scaling.py",
    "app/management/commands/repair_duplicate_activity_events.py",
    "app/management/commands/repair_elden_ring_dlc_boss_catalog.py",
    "app/questlog_web/management/commands/audit_activity_events.py",
    "app/questlog_web/views_7dtd.py",
    "app/wsgi.py",
}


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise SystemExit(reason)


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def materialize(root: Path, relative: str, expected: str) -> Path:
    name = Path(relative)
    require(not name.is_absolute() and ".." not in name.parts, "Invalid release path")
    dest = root / name
    require(dest.resolve() == dest, "Unexpected release link")
    if not dest.exists():
        # The sealed registry also includes ten external Python files absent from Git.
        if name.suffix == ".py":
            require(relative in EXTERNAL, "Unexpected external Python source")
        src = SITE / name
        require(src.resolve() == src and src.is_file(), "Invalid data source")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    require(digest(dest) == expected, f"Release mismatch: {name}")
    return dest


def assemble(evidence: Path, scratch: Path) -> None:
    pins = evidence / "prepared-research" / "registry-after.json"
    world = evidence / "world.json"
    require(digest(pins) == REGISTRY and digest(world) == WORLD, "Unreviewed registry")
    root = scratch / "release"
    root.mkdir()
    archive = scratch / "source.tar"
    subprocess.run(["git", "-C", str(SITE), "archive", "-o", str(archive), REV], check=True)
    subprocess.run(["tar", "-xf", str(archive), "-C", str(root)], check=True)
    tree = evidence / (REV + ".tree")
    require(tree.read_bytes() == subprocess.check_output(
        ["git", "-C", str(SITE), "ls-tree", "-r", REV]), "Source inventory changed")
    subprocess.run([sys.executable, "-IB", str(Path(__file__).with_name("archive.py")),
                    str(root), str(tree)], check=True)
    copied = {}
    for raw in json.loads(pins.read_bytes()).values():
        for ref in json.loads(raw)["files"]:
            doc = materialize(root, ref["path"], ref["sha256"])
            for item in json.loads(doc.read_bytes())["files"]:
                key = item["path"]
                if key not in copied:
                    materialize(root, key, item["sha256"])
                    copied[key] = item["sha256"]
                require(copied[key] == item["sha256"], "Conflicting dependencies")
    data = json.loads(world.read_bytes())
    for key in ("catalog", "mappings", "quest_starts"):
        materialize(root, data[key]["path"], data[key]["sha256"])
    for name, expected in data["code"].items():
        materialize(root, name, expected)
    for name in (PYTHON, VENV):
        src = SITE / name
        require(src.resolve() == src and src.is_dir(), "Runtime path changed")
        shutil.copytree(src, root / name, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    launcher = root / VENV / "bin/python3.12"
    binary = Path(PYTHON) / "bin/python3.12"
    require(launcher.readlink() == SITE / binary, "Unexpected Python interpreter")
    launcher.unlink()
    launcher.symlink_to(os.path.relpath(root / binary, launcher.parent))
    (root / "chwebsiteprj").symlink_to(VENV)
    for name in ("cache", "logs"):
        (root / name).mkdir(exist_ok=True)
    for f in root.rglob("*"):
        if f.is_symlink():
            target = Path(os.readlink(f))
            if target.is_absolute():
                require(target.is_relative_to(SITE), "External absolute link")
                target = root / target.relative_to(SITE)
            else:
                target = f.parent / target
            require(target.resolve().is_relative_to(root), f"Escaping release link: {f.relative_to(root)}")
        else:
            require(f.is_file() or f.is_dir(), "Special file in release")
            f.chmod(0o755 if f.is_dir() or f.stat().st_mode & 0o111 else 0o644)
    root.chmod(0o755)
    print("PASS reviewed release", REV, "unique dependencies", len(copied))


if __name__ == "__main__":
    require(__debug__, "Assertions required")
    scratch = Path(os.environ["TMPDIR"]).resolve(strict=True)
    require(scratch.parent == Path("/mnt/gamestoreage2/DiscordBots/questlog-tmp/staging")
            and scratch.name.startswith("run."), "Use questlog-stage")
    assemble(Path(sys.argv[1]), scratch)
