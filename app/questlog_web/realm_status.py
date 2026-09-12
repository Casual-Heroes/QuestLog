"""Read-only status helpers shared by Survival Realm pages and maintenance jobs."""

from __future__ import annotations

import glob
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from zoneinfo import ZoneInfo

import requests
from django.core.cache import cache

from app.utils.secure_http import InsecureTransportError, require_secure_transport


PALWORLD_INSTANCE_ROOT_FALLBACKS = {
    "CH-HeroesofPalpagos02": (
        "/home/amp/.ampdata/instances/CH-HeroesofPalpagos02",
        "/mnt/remote/serverb/ampdata/instances/CH-HeroesofPalpagos02",
    ),
}

BACKUP_STATUS_PATH = Path("/srv/ch-webserver/cache/game_instance_backup_status.json")
PALWORLD_WATCHDOG_STATUS_PATH = Path("/srv/ch-webserver/cache/palworld_amp_watchdog_state.json")
PALWORLD_REST_CACHE_SECONDS = 15
PALWORLD_REST_MAX_RESPONSE_BYTES = 128 * 1024

logger = logging.getLogger(__name__)


def _palworld_rest_base_url() -> str | None:
    """Return the configured Palworld REST base without credentials."""
    raw_url = os.getenv("PALWORLD_REST_URL", "").strip()
    if not raw_url:
        return None
    parsed = urlparse(raw_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None

    try:
        # This endpoint uses HTTP Basic authentication.  LAN HTTP is not a safe
        # exception: the password would be recoverable by anyone able to observe
        # that network segment.  Put TLS on the Palworld endpoint or a local
        # reverse proxy and configure an https:// URL.
        require_secure_transport(raw_url, allow_loopback_http=True)
    except InsecureTransportError:
        logger.error(
            "PALWORLD_REST_URL is blocked because credentialed LAN requests require HTTPS"
        )
        return None

    path = parsed.path.rstrip("/")
    if not path:
        path = "/v1/api"
    elif not path.endswith("/v1/api"):
        return None
    return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))


def _bounded_json_response(response) -> dict | None:
    """Decode a small JSON object without retaining or logging response data."""
    if response.status_code != 200:
        return None
    try:
        declared_size = int(response.headers.get("Content-Length") or 0)
    except (TypeError, ValueError):
        declared_size = 0
    if declared_size > PALWORLD_REST_MAX_RESPONSE_BYTES:
        return None
    body = response.content
    if len(body) > PALWORLD_REST_MAX_RESPONSE_BYTES:
        return None
    try:
        value = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _safe_int(value) -> int | None:
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return max(0, number)


def _safe_api_label(value, *, limit: int = 128) -> str:
    text_value = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))
    return re.sub(r"\s+", " ", text_value).strip()[:limit]


def palworld_rest_status(*, force_refresh: bool = False) -> dict | None:
    """Read and sanitize Palworld's official local REST health endpoints.

    The helper intentionally does not request ``/players`` or ``/game-data``.
    Those endpoints contain player identities, network addresses, locations,
    and other data that is unnecessary for a public server-health card.
    """
    base_url = _palworld_rest_base_url()
    password = os.getenv("PALWORLD_REST_PASSWORD", "")
    username = os.getenv("PALWORLD_REST_USERNAME", "admin").strip() or "admin"
    if not base_url or not password:
        return None

    cache_key = "palworld-rest-status:" + hashlib.sha256(base_url.encode("utf-8")).hexdigest()[:24]
    if not force_refresh:
        cached = cache.get(cache_key)
        if isinstance(cached, dict):
            return cached.get("status") if cached.get("available") else None

    request_kwargs = {
        "auth": (username, password),
        "headers": {"Accept": "application/json"},
        "timeout": (1.5, 2.5),
        "allow_redirects": False,
    }
    try:
        metrics_response = requests.get(f"{base_url}/metrics", **request_kwargs)
        metrics = _bounded_json_response(metrics_response)
        if metrics is None:
            cache.set(cache_key, {"available": False}, 5)
            return None

        info_response = requests.get(f"{base_url}/info", **request_kwargs)
        info = _bounded_json_response(info_response) or {}
    except requests.RequestException:
        logger.warning("Palworld REST health check is unavailable")
        cache.set(cache_key, {"available": False}, 5)
        return None

    status = {
        "state": "online",
        "label": "Online now",
        "online": _safe_int(metrics.get("currentplayernum")),
        "max": _safe_int(metrics.get("maxplayernum")),
        "uptime_seconds": _safe_int(metrics.get("uptime")),
        "server_fps": _safe_int(metrics.get("serverfps")),
        "base_camps": _safe_int(metrics.get("basecampnum")),
        "world_days": _safe_int(metrics.get("days")),
        "version": _safe_api_label(info.get("version")),
        "server_name": _safe_api_label(info.get("servername")),
        "source": "palworld_rest",
    }
    cache.set(cache_key, {"available": True, "status": status}, PALWORLD_REST_CACHE_SECONDS)
    return status


def instance_data_root(amp_log_dir: str | None) -> str:
    value = (amp_log_dir or "").rstrip("/")
    return value[:-9] if value.endswith("/AMP_Logs") else value


def instance_root_candidates(instance_name: str, amp_log_dir: str | None) -> list[str]:
    roots = [instance_data_root(amp_log_dir), *PALWORLD_INSTANCE_ROOT_FALLBACKS.get(instance_name, ())]
    return list(dict.fromkeys(os.path.normpath(root) for root in roots if root))


def resolve_instance_root(instance_name: str, amp_log_dir: str | None) -> str | None:
    return next((root for root in instance_root_candidates(instance_name, amp_log_dir) if os.path.isdir(root)), None)


def find_palworld_level_save(instance_name: str, amp_log_dir: str | None) -> Path | None:
    matches: list[Path] = []
    for root in instance_root_candidates(instance_name, amp_log_dir):
        pattern = os.path.join(root, "palworld", "*", "Pal", "Saved", "SaveGames", "0", "*", "Level.sav")
        matches.extend(Path(path) for path in glob.glob(pattern) if os.path.isfile(path))
    return max(matches, key=lambda path: path.stat().st_mtime, default=None)


def find_latest_backup_archive(instance_name: str, amp_log_dir: str | None) -> Path | None:
    matches: list[Path] = []
    for root in instance_root_candidates(instance_name, amp_log_dir):
        backup_root = Path(root) / "Backups"
        if not backup_root.is_dir():
            continue
        for path in backup_root.iterdir():
            if path.is_file() and path.suffix.lower() in {".zip", ".tar", ".tgz", ".gz", ".ampbackup"}:
                matches.append(path)
    return max(matches, key=lambda path: path.stat().st_mtime, default=None)


def backup_archive_status(path: Path | None, now: int | None = None) -> dict:
    if not path:
        return {"state": "unknown", "label": "No verified backup found", "last_success_at": None}
    now = int(now or time.time())
    stat = path.stat()
    last_success = int(stat.st_mtime)
    if stat.st_size <= 0:
        state, label = "failed", "Latest backup is empty"
    elif now - last_success > 36 * 3600:
        state, label = "stale", "Backup is overdue"
    else:
        state, label = "healthy", "Backup healthy"
    return {
        "state": state,
        "label": label,
        "last_success_at": last_success,
        "size_bytes": stat.st_size,
    }


def parse_schedule_days(raw_days) -> set[int]:
    """Convert QuestControl day names into Python weekday numbers."""
    if not raw_days:
        return set(range(7))
    values = raw_days
    if isinstance(raw_days, str):
        try:
            values = json.loads(raw_days)
        except json.JSONDecodeError:
            values = [part.strip() for part in raw_days.split(",")]
    if not isinstance(values, (list, tuple, set)):
        return set(range(7))
    lookup = {name.lower(): index for index, name in enumerate(
        ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    )}
    parsed = {lookup[str(value).strip().lower()] for value in values if str(value).strip().lower() in lookup}
    return parsed or set(range(7))


def next_schedule_utc(
    *,
    hour: int,
    minute: int,
    raw_days=None,
    timezone_name: str,
    now_utc: datetime | None = None,
) -> datetime:
    now_utc = now_utc or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    local_now = now_utc.astimezone(ZoneInfo(timezone_name))
    allowed_days = parse_schedule_days(raw_days)
    for offset in range(8):
        day = local_now.date() + timedelta(days=offset)
        candidate = datetime(day.year, day.month, day.day, int(hour), int(minute), tzinfo=local_now.tzinfo)
        if candidate.weekday() in allowed_days and candidate > local_now:
            return candidate.astimezone(timezone.utc)
    raise ValueError("No enabled schedule day found")


def read_json_file(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def backup_status_for(instance_name: str, now: int | None = None) -> dict:
    record = read_json_file(BACKUP_STATUS_PATH).get("instances", {}).get(instance_name, {})
    if not isinstance(record, dict) or not record:
        return {"state": "unknown", "label": "Awaiting backup report"}
    now = int(now or time.time())
    last_success = int(record.get("last_success_at") or 0)
    last_attempt = int(record.get("last_attempt_at") or 0)
    ok = bool(record.get("ok"))
    if not ok:
        state, label = "failed", "Backup needs attention"
    elif last_success and now - last_success > 36 * 3600:
        state, label = "stale", "Backup is overdue"
    else:
        state, label = "healthy", "Backup healthy"
    return {
        "state": state,
        "label": label,
        "last_success_at": last_success or None,
        "last_attempt_at": last_attempt or None,
    }


def palworld_watchdog_events(limit: int = 4) -> list[dict]:
    """Return active watchdog incidents, not routine health telemetry.

    The watchdog refreshes ``last_healthy_at`` on every successful poll and
    ``last_restart_at`` records an automatic recovery request.  Neither value
    is a durable activity log, so presenting them as recent events makes a
    healthy server look stale.  Closed incidents will be supplied by the
    persistent Realm event log once that exists.
    """
    state = read_json_file(PALWORLD_WATCHDOG_STATUS_PATH)
    events = []
    if state.get("incident_open") and state.get("incident_started_at"):
        events.append({"type": "crash", "label": "Crash detected", "timestamp": int(state["incident_started_at"])})
    return sorted(events, key=lambda event: event["timestamp"], reverse=True)[:limit]
