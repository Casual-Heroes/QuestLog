from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}


def safe_video_path(root, value):
    root = Path(root).resolve()
    path = Path(value)
    if path.is_symlink():
        raise ValueError("Symlink video files are not accepted.")
    resolved = path.resolve(strict=True)
    if root not in resolved.parents or resolved.suffix.lower() not in VIDEO_EXTENSIONS:
        raise ValueError("Video must be a supported file inside the configured output directory.")
    if not resolved.is_file():
        raise ValueError("Video path is not a file.")
    return resolved


def _header_valid(path):
    with path.open("rb") as handle:
        header = handle.read(16)
    if path.suffix.lower() in {".mp4", ".mov"}:
        return len(header) >= 12 and header[4:8] == b"ftyp"
    return header.startswith(b"\x1aE\xdf\xa3")


def inspect_video(root, value, minimum_bytes, ffprobe="ffprobe"):
    path = safe_video_path(root, value)
    stat = path.stat()
    if stat.st_size < minimum_bytes or not _header_valid(path):
        raise ValueError("Video file is incomplete or has an invalid container header.")
    duration = None
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "json", str(path)],
            check=True, capture_output=True, text=True, timeout=15,
        )
        duration = int(round(float(json.loads(result.stdout)["format"]["duration"])))
    except (FileNotFoundError, KeyError, ValueError, subprocess.SubprocessError, json.JSONDecodeError):
        duration = None
    if duration is not None and not 1 <= duration <= 600:
        raise ValueError("Video duration is outside the supported clip range.")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "duration": duration, "sha256": digest.hexdigest()}


def discover_completed_files(state, config, current_time=None):
    current_time = int(current_time or time.time())
    completed = []
    for path in config.output_dir.iterdir():
        if path.suffix.lower() not in VIDEO_EXTENSIONS or path.is_symlink() or not path.is_file():
            continue
        stat = path.stat()
        existing = state.one("SELECT * FROM file_observations WHERE path=?", (str(path.resolve()),))
        if not existing or existing["size_bytes"] != stat.st_size or existing["mtime_ns"] != stat.st_mtime_ns:
            state.execute(
                "INSERT INTO file_observations(path,size_bytes,mtime_ns,first_stable_at,updated_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET size_bytes=excluded.size_bytes,"
                "mtime_ns=excluded.mtime_ns,first_stable_at=NULL,updated_at=excluded.updated_at",
                (str(path.resolve()), stat.st_size, stat.st_mtime_ns, None, current_time),
            )
            continue
        first_stable = existing["first_stable_at"]
        if first_stable is None:
            state.execute("UPDATE file_observations SET first_stable_at=?,updated_at=? WHERE path=?",
                          (current_time, current_time, str(path.resolve())))
            continue
        if existing["matched_candidate_id"] or current_time - first_stable < config.stable_file_seconds:
            continue
        try:
            completed.append(inspect_video(config.output_dir, path, config.minimum_file_bytes))
        except ValueError:
            continue
    return completed
