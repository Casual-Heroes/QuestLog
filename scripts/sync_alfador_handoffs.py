#!/usr/bin/env python3
"""Copy immutable handoff files from one Linux exchange to another over SSH."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import uuid


SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,239}$")


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def run(command: list[str], *, capture: bool = False, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        check=check,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--remote", required=True, help="SSH destination such as user@host")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    source = args.source.resolve(strict=True)
    if not source.is_dir():
        raise ValueError("source must be a directory")
    if not 1 <= args.port <= 65535:
        raise ValueError("invalid SSH port")

    ssh = [
        "ssh", "-p", str(args.port), "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10", args.remote,
    ]
    scp = [
        "scp", "-P", str(args.port), "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10",
    ]
    destination = args.destination.rstrip("/")
    run([*ssh, "mkdir -p " + shlex.quote(destination)])

    results = []
    for path in sorted(source.iterdir(), key=lambda item: item.name):
        if not path.is_file() or path.is_symlink() or path.name.endswith(".partial"):
            continue
        if not SAFE_NAME.fullmatch(path.name):
            results.append({"file": path.name, "state": "skipped_unsafe_name"})
            continue
        local_hash = digest(path)
        remote_path = destination + "/" + path.name
        quoted_remote = shlex.quote(remote_path)
        existing = run([*ssh, "test -f " + quoted_remote], check=False)
        if existing.returncode == 0:
            result = run([*ssh, "sha256sum -- " + quoted_remote], capture=True)
            remote_hash = result.stdout.split()[0] if result.stdout.split() else ""
            if remote_hash != local_hash:
                raise FileExistsError(
                    f"immutable remote collision for {path.name}: {remote_hash} != {local_hash}"
                )
            results.append({"file": path.name, "sha256": local_hash, "state": "already_present"})
            continue
        if args.dry_run:
            results.append({"file": path.name, "sha256": local_hash, "state": "would_upload"})
            continue

        temporary = destination + "/." + path.name + "." + uuid.uuid4().hex + ".partial"
        run([*scp, str(path), args.remote + ":" + temporary])
        quoted_temporary = shlex.quote(temporary)
        uploaded = run([*ssh, "sha256sum -- " + quoted_temporary], capture=True)
        uploaded_hash = uploaded.stdout.split()[0] if uploaded.stdout.split() else ""
        if uploaded_hash != local_hash:
            run([*ssh, "rm -f -- " + quoted_temporary], check=False)
            raise OSError(f"uploaded checksum mismatch for {path.name}")

        activation = (
            "if ln " + quoted_temporary + " " + quoted_remote + " 2>/dev/null; then :; "
            "else cmp " + quoted_temporary + " " + quoted_remote + "; fi; "
            "rm -f -- " + quoted_temporary + "; sha256sum -- " + quoted_remote
        )
        activated = run([*ssh, activation], capture=True)
        final_hash = activated.stdout.split()[0] if activated.stdout.split() else ""
        if final_hash != local_hash:
            raise OSError(f"final checksum mismatch for {path.name}")
        results.append({"file": path.name, "sha256": local_hash, "state": "uploaded"})

    print(json.dumps({"source": str(source), "destination": args.remote + ":" + destination,
                      "files": results}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"handoff sync failed: {error}", file=sys.stderr)
        raise SystemExit(1)
