"""Temporary, aggregate-only Steam usage measurement. Never authorizes a request."""
from __future__ import annotations

import fcntl
import hashlib
import logging
import os
from pathlib import Path
import stat
import struct
import time

_FOLDER = Path("/srv/ch-webserver/cache/steam-measure-v1")
_LIVE = Path(__file__).resolve() == Path("/srv/ch-webserver/app/utils/steam_measurement.py")
_OWNER = 0
# Start hour, last heartbeat (UTC seconds), and hourly dispatch totals.
_HOURS = 72
_RECORD = struct.Struct(f"!QQ{_HOURS}Q")
_SIZE = _RECORD.size + 32
_LOG = logging.getLogger(__name__)


def _encode(first: int, heartbeat: int, counts: list[int]) -> bytes:
    body = _RECORD.pack(first, heartbeat, *counts)
    return body + hashlib.sha256(body).digest()


def initial(now: int) -> bytes:
    """Discard the partial start hour before collecting 25 full hours."""
    return _encode(now // 3600 + 1, now, [0] * _HOURS)


def _lock(fd: int) -> None:
    deadline = time.monotonic() + 0.1
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.001)


def _trusted_folder() -> bool:
    info = _FOLDER.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid == _OWNER and not info.st_mode & 0o022


def _update(*, dispatch: bool, pulse: bool) -> tuple[int, int, list[int]]:
    if not _trusted_folder():
        raise ValueError("untrusted measurement directory")
    fd = os.open(_FOLDER / "counts", os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        _lock(fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != _SIZE or info.st_nlink != 1:
            raise ValueError("invalid counter file")
        raw = os.read(fd, _SIZE)
        if len(raw) != _SIZE or hashlib.sha256(raw[:-32]).digest() != raw[-32:]:
            raise ValueError("damaged counter")
        first, beat, *counts = _RECORD.unpack(raw[:-32])
        now = int(time.time())
        index = now // 3600 - first
        if index >= _HOURS:
            if dispatch:
                return first, index, counts
            raise ValueError("measurement expired")
        if index < -1 or not 0 <= now - beat <= 150:
            raise ValueError("clock or heartbeat gap")
        if dispatch and index >= 0:
            counts[index] += 1
        if pulse or (dispatch and index >= 0):
            data = _encode(first, now if pulse else beat, counts)
            if os.pwrite(fd, data, 0) != _SIZE:
                raise OSError("short counter write")
            if pulse:
                os.fsync(fd)
        return first, index, counts
    finally:
        os.close(fd)


def record_attempt() -> None:
    """Observe one validated dispatch. Never take a URL, key, ID or payload."""
    if not _LIVE:
        return
    try:
        _update(dispatch=True, pulse=False)
    except (OSError, ValueError, struct.error):
        # A missing directory is the normal disabled state. Never reset evidence.
        try:
            if not _trusted_folder():
                _LOG.error("Steam usage measurement directory rejected")
                return
        except FileNotFoundError:
            return
        except OSError:
            _LOG.error("Steam usage measurement inaccessible")
            return
        try:
            fd = os.open(_FOLDER / "gap", os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                if os.pwrite(fd, b"1", 0) != 1:
                    raise OSError("gap marker failed")
            finally:
                os.close(fd)
        except OSError:
            _LOG.error("Steam usage measurement gap marker failed")
        _LOG.error("Steam usage measurement incomplete")


def status(*, pulse: bool = False) -> dict:
    """Report complete hours and the current partial hour. Never seed a quota."""
    first, index, counts = _update(dispatch=False, pulse=pulse)
    if (_FOLDER / "gap").read_bytes() != b"0":
        raise ValueError("measurement incomplete")
    return {
        "first_utc_hour": first,
        "complete_hours": max(0, index),
        "window_elapsed": index >= 25,
        "completed": [[first + i, counts[i]] for i in range(max(0, index - 25), index)],
        "partial": [first + index, counts[index]] if index >= 0 else None,
        # The quota uses only H-24 through H. Never double-count the overlap.
        "hourly": [[first + i, counts[i]] for i in range(max(0, index - 24), index + 1)],
    }
