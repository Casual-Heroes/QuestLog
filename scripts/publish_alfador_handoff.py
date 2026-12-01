#!/usr/bin/env python3
"""Publish immutable handoff artifacts to the shared Linux exchange.

This performs transport staging only. It never installs, deploys, activates,
commits, pushes, restarts, or deletes an artifact.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


ALLOWED_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
ALLOWED_SUFFIXES = {".zip", ".json", ".md", ".txt", ".sha256"}
FORBIDDEN_PARTS = (
    ".env",
    "credential",
    "private-key",
    "private_key",
    "password",
    "secret",
    "token",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_name(path: Path) -> None:
    name = path.name
    lower = name.lower()
    if not ALLOWED_NAME.fullmatch(name):
        raise ValueError(f"unsafe artifact filename: {name!r}")
    if path.suffix.lower() not in ALLOWED_SUFFIXES:
        raise ValueError(f"unsupported artifact suffix: {path.suffix!r}")
    if any(part in lower for part in FORBIDDEN_PARTS):
        raise ValueError(f"refusing secret-like artifact filename: {name!r}")


def publication_plan(artifacts,recipients):
    """Reject the entire batch before writing anything if any intent is missing.

    Existing review-description schema is deliberately reused, not another
    incompatible envelope. Instructions describe an action; they never execute.
    """
    from questlog_handoff_reviews.context import validate_descriptor
    from questlog_handoff_reviews.store import decode
    prepared=[];names=set()
    for supplied in artifacts:
        if supplied.is_symlink() or not supplied.is_file():
            raise ValueError('handoff_artifact_must_be_regular_file')
        source=supplied.resolve(strict=True);safe_name(source)
        if source.name.endswith(('.review.json','.handoff.json')):
            raise ValueError('publish_artifact_not_standalone_metadata')
        if source.name in names:raise ValueError('duplicate_artifact_in_batch')
        names.add(source.name)
        description=source.with_name(source.name+'.review.json')
        if description.is_symlink() or not description.is_file():
            raise ValueError('sender_instructions_required_for_'+source.name)
        raw=description.read_bytes()
        if len(raw)>12288:raise ValueError('sender_instructions_too_large')
        digest=sha256(source)
        try:value=validate_descriptor(decode(raw),digest)
        except Exception:raise ValueError('invalid_sender_instructions_for_'+source.name) from None
        required=('handoff_id','title','summary','publisher','recipients','target')
        if any(not value[key] for key in required):raise ValueError('incomplete_sender_identity_or_intention')
        if set(value['recipients'])!=set(recipients):raise ValueError('sender_recipients_must_match_publication')
        if value['kind']=='action_request':
            if value['target']=='none' or value['requested_action'] not in ('install','activate','restart','rollback','update','review_only','implement','test','package'):
                raise ValueError('explicit_action_and_target_required')
            for key in ('install_location','changes','prerequisites','restart_impact','rollback','proposed_command'):
                if not value[key]:raise ValueError('complete_action_instructions_required')
            if value['reported_status'].lower() in ('installed','superseded','withdrawn'):
                raise ValueError('historical_package_is_not_current_action_request')
        elif value['requested_action'] not in ('review_only','acknowledge'):
            raise ValueError('evidence_cannot_request_installation')
        # A review/receipt must also say what the recipient should do with it.
        if value['requested_action']=='review_only' and not value['proposed_command']:
            raise ValueError('explicit_review_steps_required')
        if value['target']=='none' and value['kind']=='action_request':raise ValueError('explicit_target_required')
        prepared.append((source,digest,description,sha256(description)))
    return prepared


def atomic_copy(source: Path, destination: Path, expected: str) -> str:
    if destination.exists():
        actual = sha256(destination)
        if actual != expected:
            raise FileExistsError(
                f"immutable destination collision: {destination} has {actual}, expected {expected}"
            )
        return "already_present"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".partial", dir=destination.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as output, source.open("rb") as incoming:
            shutil.copyfileobj(incoming, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        if sha256(temporary) != expected:
            raise OSError("temporary copy checksum mismatch")
        os.chmod(temporary, 0o644)
        os.link(temporary, destination)
        return "published"
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("artifacts", nargs="+", type=Path)
    parser.add_argument("--team", required=True, choices=("server-a", "server-b", "fomo", "ffxiv"))
    parser.add_argument("--recipient", action="append", required=True)
    parser.add_argument(
        "--exchange-root",
        type=Path,
        default=Path(os.environ.get("ALFADOR_HANDOFF_ROOT", "/home/fulldata/ServerHandoffs")),
    )
    parser.add_argument("--source-revision", default="working-tree")
    parser.add_argument("--note", default="")
    args = parser.parse_args()

    # Do not create an empty outbox or partially publish a valid first file when
    # another file has no actionable sender instructions.
    prepared=publication_plan(args.artifacts,args.recipient)

    outbox = args.exchange_root.resolve() / "outbox"
    outbox.mkdir(mode=0o755, parents=True, exist_ok=True)
    results = []
    for source,digest,description,description_digest in prepared:
        destination = outbox / source.name
        # Publish routing/instructions before the artifact becomes visible.
        atomic_copy(description,outbox/description.name,description_digest)
        state = atomic_copy(source, destination, digest)
        sidecar = destination.with_name(destination.name + ".handoff.json")
        metadata = {
            "schema": "alfador.shared-handoff.v1",
            "artifact": destination.name,
            "bytes": source.stat().st_size,
            "sha256": digest,
            "source_team": args.team,
            "source_revision": args.source_revision,
            "recipients": sorted(set(args.recipient)),
            "published_at_utc": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "transport_only": True,
            "installed": False,
            "deployed": False,
            "activated": False,
            "live_accepted": False,
            "note": args.note,
        }
        encoded = (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode()
        if sidecar.exists():
            existing = json.loads(sidecar.read_text())
            stable = {k: v for k, v in existing.items() if k != "published_at_utc"}
            wanted = {k: v for k, v in metadata.items() if k != "published_at_utc"}
            if stable != wanted:
                raise FileExistsError(f"immutable metadata collision: {sidecar}")
        else:
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{sidecar.name}.", suffix=".partial", dir=sidecar.parent
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as output:
                    output.write(encoded)
                    output.flush()
                    os.fsync(output.fileno())
                os.chmod(temporary, 0o644)
                os.link(temporary, sidecar)
            finally:
                temporary.unlink(missing_ok=True)
        results.append({"artifact": str(destination), "sha256": digest, "state": state})

    print(json.dumps({"published": results}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"publish failed: {error}", file=sys.stderr)
        raise SystemExit(1)
