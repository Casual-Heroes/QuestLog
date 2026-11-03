from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Config:
    state_path: Path
    output_dir: Path
    questlog_url: str
    questlog_token: str
    creator_username: str
    capture_adapter: str
    streamerbot_url: str
    streamerbot_action: str
    streamerbot_notify_action: str
    drive_access_token: str
    drive_client_id: str
    drive_client_secret: str
    drive_refresh_token: str
    drive_root_folder_id: str
    feed_limit: int
    score_threshold: float
    cooldown_seconds: int
    stable_file_seconds: int
    minimum_file_bytes: int
    retention_days: int
    trash_grace_days: int
    permanent_delete_enabled: bool
    review_host: str
    review_port: int
    processing_timeout_seconds: int = 21600
    source_scores: dict[str, float] = field(default_factory=dict)
    keyword_scores: dict[str, float] = field(default_factory=dict)


def _secret(name):
    """Secrets are accepted only from the process environment."""
    return os.getenv(name, "").strip()


def _https_url(value, label):
    parsed = urlsplit(str(value or "").strip())
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError(f"{label} must be an HTTPS URL without credentials.")
    return str(value).rstrip("/")


def _loopback_http(value):
    parsed = urlsplit(str(value or "").strip())
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Streamer.bot URL must use loopback HTTP.")
    return str(value).rstrip("/")


def load_config(path):
    source = Path(path).expanduser().resolve()
    data = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Configuration must be a JSON object.")
    output_dir = Path(data.get("output_dir") or "").expanduser().resolve()
    if not output_dir.is_dir():
        raise ValueError("output_dir must be an existing directory.")
    state_path = Path(data.get("state_path") or source.with_name("highlight-hunter.sqlite3")).expanduser().resolve()
    if state_path == output_dir or output_dir in state_path.parents:
        raise ValueError("State database must not be inside the watched clip directory.")
    adapter = str(data.get("capture_adapter") or "manual").lower()
    if adapter not in {"manual", "streamerbot"}:
        raise ValueError("capture_adapter must be manual or streamerbot.")
    streamerbot_url = str(data.get("streamerbot_url") or "http://127.0.0.1:7474")
    if adapter == "streamerbot":
        streamerbot_url = _loopback_http(streamerbot_url)
        if not str(data.get("streamerbot_action") or "").strip():
            raise ValueError("streamerbot_action is required for Streamer.bot capture.")
    questlog_url = _https_url(data.get("questlog_url"), "questlog_url")
    token = _secret("HIGHLIGHT_HUNTER_QUESTLOG_TOKEN")
    drive_token = _secret("HIGHLIGHT_HUNTER_DRIVE_ACCESS_TOKEN")
    review_host = str(data.get("review_host") or "127.0.0.1")
    if review_host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("The local review server must bind to loopback.")
    creator_username = str(data.get("creator_username") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", creator_username):
        raise ValueError("creator_username is required and contains unsupported characters.")
    drive_root_folder_id = str(data.get("drive_root_folder_id") or "").strip()
    if drive_root_folder_id and not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", drive_root_folder_id):
        raise ValueError("drive_root_folder_id is invalid.")
    source_scores = data.get("source_scores") or {}
    keyword_scores = data.get("keyword_scores") or {}
    if not isinstance(source_scores, dict) or not isinstance(keyword_scores, dict):
        raise ValueError("source_scores and keyword_scores must be objects.")
    source_scores = {
        str(key).strip().lower()[:32]: max(0.0, min(100.0, float(value)))
        for key, value in source_scores.items() if str(key).strip()
    }
    keyword_scores = {
        str(key).strip().lower()[:80]: max(-25.0, min(25.0, float(value)))
        for key, value in keyword_scores.items() if str(key).strip()
    }
    return Config(
        state_path=state_path,
        output_dir=output_dir,
        questlog_url=questlog_url,
        questlog_token=token,
        creator_username=creator_username,
        capture_adapter=adapter,
        streamerbot_url=streamerbot_url,
        streamerbot_action=str(data.get("streamerbot_action") or "").strip(),
        streamerbot_notify_action=str(data.get("streamerbot_notify_action") or "").strip(),
        drive_access_token=drive_token,
        drive_client_id=_secret("HIGHLIGHT_HUNTER_DRIVE_CLIENT_ID"),
        drive_client_secret=_secret("HIGHLIGHT_HUNTER_DRIVE_CLIENT_SECRET"),
        drive_refresh_token=_secret("HIGHLIGHT_HUNTER_DRIVE_REFRESH_TOKEN"),
        drive_root_folder_id=drive_root_folder_id,
        feed_limit=max(1, min(5, int(data.get("feed_limit", 5)))),
        score_threshold=max(0.0, min(100.0, float(data.get("score_threshold", 65)))),
        cooldown_seconds=max(0, min(3600, int(data.get("cooldown_seconds", 90)))),
        stable_file_seconds=max(1, min(300, int(data.get("stable_file_seconds", 5)))),
        minimum_file_bytes=max(1024, int(data.get("minimum_file_bytes", 65536))),
        retention_days=max(1, int(data.get("retention_days", 30))),
        trash_grace_days=max(1, int(data.get("trash_grace_days", 14))),
        permanent_delete_enabled=bool(data.get("permanent_delete_enabled", False)),
        review_host=review_host,
        review_port=max(1024, min(65535, int(data.get("review_port", 8765)))),
        processing_timeout_seconds=max(300, int(data.get("processing_timeout_seconds", 21600))),
        source_scores=source_scores,
        keyword_scores=keyword_scores,
    )
