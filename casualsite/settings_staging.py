"""Private, production-like settings for QuestLog staging."""

import os
import stat
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .settings_dev import *  # noqa: F401,F403


if QUESTLOG_ENVIRONMENT != "staging":
    raise ImproperlyConfigured(
        "casualsite.settings_staging requires QUESTLOG_ENVIRONMENT=staging"
    )

_expected_code_root = Path(
    os.getenv("QUESTLOG_STAGING_CODE_ROOT", "/srv/ch-webserver-staging")
).resolve()
_production_code_root = Path("/srv/ch-webserver")
if (
    BASE_DIR.resolve() == _production_code_root
    or _production_code_root in BASE_DIR.resolve().parents
    or BASE_DIR.resolve() != _expected_code_root
):
    raise ImproperlyConfigured(
        "Staging code must run from the configured staging code root"
    )

_explicit_env_file = Path(os.getenv("QUESTLOG_ENV_FILE", ""))
if (
    not _explicit_env_file.is_absolute()
    or not _explicit_env_file.is_file()
    or _explicit_env_file.is_symlink()
):
    raise ImproperlyConfigured(
        "Staging requires an absolute regular non-symlink environment file"
    )
_env_details = _explicit_env_file.stat()
if _env_details.st_mode & (stat.S_IWGRP | stat.S_IRWXO):
    raise ImproperlyConfigured("Staging environment file permissions are unsafe")
if _env_details.st_uid not in {0, os.geteuid()}:
    raise ImproperlyConfigured("Staging environment file owner is unsafe")

STAGING_HOSTNAME = os.getenv("QUESTLOG_STAGING_HOSTNAME", "").strip().lower()
if not STAGING_HOSTNAME or STAGING_HOSTNAME in {
    "questlog.casual-heroes.com", "casual-heroes.com", "www.casual-heroes.com",
}:
    raise ImproperlyConfigured(
        "QUESTLOG_STAGING_HOSTNAME must be a dedicated non-production hostname"
    )

for _alias, _database in DATABASES.items():
    _name = str(_database.get("NAME") or "").lower()
    _user = str(_database.get("USER") or "").lower()
    if "staging" not in _name or "staging" not in _user:
        raise ImproperlyConfigured(
            f"Staging database {_alias!r} must use staging-only name and user"
        )

if DATABASES["default"]["NAME"] == DATABASES["warden"]["NAME"]:
    raise ImproperlyConfigured(
        "Django and Warden must use separate staging databases"
    )

if os.getenv("WARDEN_USER_AGENTS_AVAILABLE", "false").lower() == "true":
    raise ImproperlyConfigured("User-facing agents must remain disabled in staging")
if os.getenv("WARDEN_ROLE_EXECUTION_AVAILABLE", "false").lower() == "true":
    raise ImproperlyConfigured("Role execution must remain disabled in staging")
if os.getenv("WARDEN_ACCESS_GOVERNANCE_ENFORCED", "false").lower() == "true":
    raise ImproperlyConfigured(
        "Access-governance enforcement must remain disabled in staging"
    )
if os.getenv("WARDEN_OPENAI_API_KEY", "").strip():
    raise ImproperlyConfigured("AI provider credentials are not allowed in this phase")

_monitoring_approved = os.getenv(
    "WARDEN_STAGING_PLATFORM_MONITORING_APPROVED", "false"
).lower() == "true"
_capture_enabled = os.getenv(
    "WARDEN_OBSERVABILITY_CAPTURE_ENABLED", "false"
).lower() == "true"
_observers_enabled = os.getenv(
    "WARDEN_PLATFORM_OBSERVERS_AVAILABLE", "false"
).lower() == "true"
if _capture_enabled != _observers_enabled:
    raise ImproperlyConfigured(
        "Staging capture and platform observers must change state together"
    )
if (_capture_enabled or _observers_enabled) and not _monitoring_approved:
    raise ImproperlyConfigured(
        "Staging platform monitoring requires explicit staging approval"
    )
if _monitoring_approved and not (_capture_enabled and _observers_enabled):
    raise ImproperlyConfigured(
        "Staging monitoring approval cannot be set while monitoring is disabled"
    )
try:
    _traffic_capture_percent = int(os.getenv("WARDEN_TRAFFIC_CAPTURE_PERCENT", "0"))
except (TypeError, ValueError) as error:
    raise ImproperlyConfigured(
        "Staging traffic capture percent must be an integer"
    ) from error
if _traffic_capture_percent != 0:
    raise ImproperlyConfigured(
        "Staging routine traffic sampling must remain 0 percent"
    )

_state_root = Path(
    os.getenv("QUESTLOG_STAGING_STATE_ROOT", "/var/lib/casualheroes-staging")
).resolve()
if _state_root == _production_code_root or _production_code_root in _state_root.parents:
    raise ImproperlyConfigured("Staging state cannot use a production path")

DEBUG = False
ALLOWED_HOSTS = [STAGING_HOSTNAME, "127.0.0.1", "localhost"]
CSRF_TRUSTED_ORIGINS = [f"https://{STAGING_HOSTNAME}"]

SESSION_COOKIE_NAME = "questlog_staging_session"
SESSION_COOKIE_DOMAIN = None
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_NAME = "questlog_staging_csrf"
CSRF_COOKIE_DOMAIN = None
CSRF_COOKIE_SECURE = True

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_HSTS_SECONDS = 86400
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
X_FRAME_OPTIONS = "DENY"
CSP_FRAME_ANCESTORS = ("'none'",)

STATIC_ROOT = str(_state_root / "staticfiles")
MEDIA_ROOT = str(_state_root / "media")
_staging_static_dirs = []
for _static_directory in STATICFILES_DIRS:
    _static_path = Path(_static_directory).resolve()
    if not _static_path.exists():
        continue
    if _static_path == _production_code_root or _production_code_root in _static_path.parents:
        raise ImproperlyConfigured(
            "Staging static sources cannot reference the production checkout"
        )
    _staging_static_dirs.append(str(_static_path))
STATICFILES_DIRS = _staging_static_dirs
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": str(_state_root / "cache"),
    }
}

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = "QuestLog Staging <staging-no-reply@localhost>"
OUTBOUND_MUTATIONS_ENABLED = False
