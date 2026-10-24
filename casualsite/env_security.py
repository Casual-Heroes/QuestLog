"""Validation for files that supply QuestLog process credentials."""

from __future__ import annotations

import stat
import os
from io import TextIOWrapper
from pathlib import Path

from dotenv import load_dotenv


class UnsafeSecretFile(ValueError):
    """Raised when an environment file can expose or alter credentials."""


NON_PRODUCTION_ENVIRONMENTS = frozenset({
    "development", "dev", "test", "testing", "staging",
})


def repository_env_allowed(environment: str | None) -> bool:
    """Return whether a repository-local environment file may be loaded."""
    return str(environment or "").strip().lower() in NON_PRODUCTION_ENVIRONMENTS


def _validate_mode(path: Path, mode: int) -> None:
    # Secret files may be owner-only or readable by the service group. They
    # never need execute bits, group write, special bits, or world access.
    if stat.S_IMODE(mode) & ~0o640:
        raise UnsafeSecretFile(
            f"secret file permissions are unsafe: {path} "
            f"(mode {stat.S_IMODE(mode):04o})"
        )


def _validate_owner(
    path: Path, file_uid: int, parent_uid: int, allowed_uids: set[int],
) -> None:
    trusted = {0, *allowed_uids}
    if file_uid not in trusted or parent_uid not in trusted:
        raise UnsafeSecretFile(
            f"secret file ownership is unsafe: {path} "
            f"(file uid {file_uid}, parent uid {parent_uid})"
        )


def validate_secret_file(
    path: str | Path, *, allowed_uids: set[int] | None = None,
) -> Path:
    """Return a safe regular secret file or raise ``UnsafeSecretFile``.

    Group read is permitted for service deployments using a dedicated group.
    Group write and every permission for other users are rejected.
    """

    candidate = Path(path)
    approved_uids = set(allowed_uids or {os.geteuid()})
    if candidate.is_symlink():
        raise UnsafeSecretFile(f"secret file must not be a symlink: {candidate}")
    if not candidate.is_file():
        raise UnsafeSecretFile(f"secret file must be a regular file: {candidate}")

    parent = candidate.parent
    if parent.is_symlink() or not parent.is_dir():
        raise UnsafeSecretFile(f"secret file parent must be a real directory: {parent}")
    parent_details = parent.stat()
    parent_mode = parent_details.st_mode
    if parent_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise UnsafeSecretFile(
            f"secret file parent permissions are unsafe: {parent} "
            f"(mode {stat.S_IMODE(parent_mode):04o})"
        )

    details = candidate.stat()
    _validate_mode(candidate, details.st_mode)
    _validate_owner(candidate, details.st_uid, parent_details.st_uid, approved_uids)
    return candidate


def load_secret_env(
    path: str | Path, *, override: bool,
    allowed_uids: set[int] | None = None,
) -> Path:
    """Validate and load an environment file through the same open handle."""

    approved_uids = set(allowed_uids or {os.geteuid()})
    candidate = validate_secret_file(path, allowed_uids=approved_uids)
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(candidate, flags)
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode):
            raise UnsafeSecretFile(f"secret file must be a regular file: {candidate}")
        _validate_mode(candidate, details.st_mode)
        _validate_owner(
            candidate, details.st_uid, candidate.parent.stat().st_uid,
            approved_uids,
        )
        with TextIOWrapper(os.fdopen(descriptor, "rb", closefd=False), encoding="utf-8") as stream:
            load_dotenv(stream=stream, override=override)
    finally:
        os.close(descriptor)
    return candidate
