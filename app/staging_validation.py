"""Fail-closed validation for the private QuestLog staging environment."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured


DANGEROUS_EXTERNAL_KEYS = (
    "AMP_URL",
    "AMP_USER",
    "AMP_PASSWORD",
    "DISCORD_BOT_API_TOKEN",
    "DISCORD_CLIENT_ID",
    "DISCORD_CLIENT_SECRET",
    "DISCORD_BOT_TOKEN",
    "EMAIL_HOST_USER",
    "FLUXER_BOT_TOKEN",
    "FLUXER_CLIENT_ID",
    "FLUXER_CLIENT_SECRET",
    "GAME_SUGGESTION_WEBHOOK",
    "IGDB_CLIENT_ID",
    "IGDB_CLIENT_SECRET",
    "KICK_CLIENT_ID",
    "KICK_CLIENT_SECRET",
    "MATRIX_ACCESS_TOKEN",
    "MATRIX_OIDC_CLIENT_ID",
    "MATRIX_OIDC_CLIENT_SECRET",
    "PALWORLD_REST_PASSWORD",
    "PALWORLD_REST_URL",
    "PALWORLD_REST_USERNAME",
    "STRIPE_SECRET_KEY",
    "STRIPE_WEBHOOK_SECRET",
    "TWITCH_CLIENT_ID",
    "TWITCH_CLIENT_SECRET",
    "YOUTUBE_CLIENT_ID",
    "YOUTUBE_CLIENT_SECRET",
    "EMAIL_HOST_PASSWORD",
    "TURNSTILE_SITE_KEY",
    "TURNSTILE_SECRET_KEY",
    "WARDEN_BOT_API_TOKEN",
    "WARDEN_OPENAI_API_KEY",
)

DISABLED_CONTROL_FLAGS = (
    "WARDEN_USER_AGENTS_AVAILABLE",
    "WARDEN_ACCESS_GOVERNANCE_ENFORCED",
    "WARDEN_ROLE_EXECUTION_AVAILABLE",
)


def validate_staging_environment(settings_object, environment=None) -> dict:
    values = os.environ if environment is None else environment
    errors = []
    if getattr(settings_object, "QUESTLOG_ENVIRONMENT", "") != "staging":
        errors.append("QUESTLOG_ENVIRONMENT is not staging")
    settings_module = str(values.get("DJANGO_SETTINGS_MODULE", ""))
    if settings_module != "casualsite.settings_staging":
        errors.append("DJANGO_SETTINGS_MODULE is not casualsite.settings_staging")

    hostname = str(getattr(settings_object, "STAGING_HOSTNAME", "")).lower()
    if not hostname or hostname in {
        "questlog.casual-heroes.com", "casual-heroes.com", "www.casual-heroes.com",
    }:
        errors.append("staging hostname is missing or points to production")

    databases = getattr(settings_object, "DATABASES", {})
    for alias in ("default", "warden"):
        config = databases.get(alias, {})
        if "staging" not in str(config.get("NAME") or "").lower():
            errors.append(f"{alias} database name is not staging-only")
        if "staging" not in str(config.get("USER") or "").lower():
            errors.append(f"{alias} database user is not staging-only")
    if databases.get("default", {}).get("NAME") == databases.get("warden", {}).get("NAME"):
        errors.append("Django and Warden database names are identical")

    code_root = Path(getattr(settings_object, "BASE_DIR", "/")).resolve()
    production_root = Path("/srv/ch-webserver")
    if code_root == production_root or production_root in code_root.parents:
        errors.append("staging is running from the production code directory")
    state_root = Path(
        values.get("QUESTLOG_STAGING_STATE_ROOT", "/var/lib/casualheroes-staging")
    ).resolve()
    if state_root == code_root or str(state_root).startswith("/srv/ch-webserver/"):
        errors.append("staging state overlaps production or the code checkout")

    for key in DISABLED_CONTROL_FLAGS:
        if str(values.get(key, "false")).lower() == "true":
            errors.append(f"{key} must remain false")

    monitoring_approved = str(values.get(
        "WARDEN_STAGING_PLATFORM_MONITORING_APPROVED", "false"
    )).lower() == "true"
    capture_enabled = str(values.get(
        "WARDEN_OBSERVABILITY_CAPTURE_ENABLED", "false"
    )).lower() == "true"
    observers_enabled = str(values.get(
        "WARDEN_PLATFORM_OBSERVERS_AVAILABLE", "false"
    )).lower() == "true"
    if capture_enabled != observers_enabled:
        errors.append(
            "staging capture and platform observers must be enabled or disabled together"
        )
    if (capture_enabled or observers_enabled) and not monitoring_approved:
        errors.append(
            "staging platform monitoring requires explicit staging approval"
        )
    if monitoring_approved and not (capture_enabled and observers_enabled):
        errors.append(
            "staging monitoring approval cannot be set while monitoring is disabled"
        )
    try:
        traffic_capture_percent = int(str(values.get(
            "WARDEN_TRAFFIC_CAPTURE_PERCENT", "0"
        )))
    except (TypeError, ValueError):
        traffic_capture_percent = -1
    if traffic_capture_percent != 0:
        errors.append("staging routine traffic sampling must remain 0 percent")
    for key in DANGEROUS_EXTERNAL_KEYS:
        if str(values.get(key, "")).strip():
            errors.append(f"{key} must be blank in staging")

    env_file = Path(str(values.get("QUESTLOG_ENV_FILE", "")))
    if not env_file.is_absolute() or not env_file.is_file() or env_file.is_symlink():
        errors.append("QUESTLOG_ENV_FILE must be an absolute regular non-symlink file")
    else:
        details = env_file.stat()
        if details.st_mode & (stat.S_IWGRP | stat.S_IRWXO):
            errors.append("staging environment file permissions are unsafe")
        if details.st_uid not in {0, os.geteuid()}:
            errors.append("staging environment file owner is unsafe")

    if errors:
        raise ImproperlyConfigured("; ".join(errors))
    return {
        "environment": "staging",
        "hostname": hostname,
        "code_root": str(code_root),
        "state_root": str(state_root),
        "django_database": str(databases["default"]["NAME"]),
        "warden_database": str(databases["warden"]["NAME"]),
        "agents_enabled": False,
        "platform_observers_enabled": observers_enabled,
        "observability_capture_enabled": capture_enabled,
        "routine_traffic_sample_percent": traffic_capture_percent,
        "ai_provider_configured": False,
        "role_execution_enabled": False,
    }
