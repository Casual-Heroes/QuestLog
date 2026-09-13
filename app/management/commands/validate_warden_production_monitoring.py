"""Validate the zero-token production monitoring boundary without changing it."""

import base64
import os

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.warden.schema import SCHEMA_VERSION


REQUIRED_TABLES = {
    "warden_events",
    "warden_event_ledger",
    "warden_observability_lane_heads",
    "warden_review_cases",
    "warden_review_case_events",
    "warden_review_case_open_keys",
    "warden_review_case_state_events",
}
REQUIRED_VIEWS = {
    "warden_observer_traffic_events",
    "warden_observer_security_events",
    "warden_observer_reliability_events",
}


def _enabled(name):
    return os.environ.get(name, "false").strip().lower() == "true"


class Command(BaseCommand):
    help = "Validate enabled, deterministic production monitoring and its schema."

    def handle(self, *args, **options):
        errors = []
        environment = os.environ.get("QUESTLOG_ENVIRONMENT", "production").strip().lower()
        observation_environment = os.environ.get(
            "WARDEN_OBSERVABILITY_ENVIRONMENT", ""
        ).strip().lower()
        if environment != "production":
            errors.append("QuestLog environment is not production")
        if observation_environment != "production":
            errors.append("observability environment is not production")
        if not _enabled("WARDEN_OBSERVABILITY_CAPTURE_ENABLED"):
            errors.append("event capture is disabled")
        if not _enabled("WARDEN_PLATFORM_OBSERVERS_AVAILABLE"):
            errors.append("platform observers are disabled")
        if os.environ.get("WARDEN_TRAFFIC_CAPTURE_PERCENT", "0").strip() != "0":
            errors.append("routine traffic sampling must be 0 percent")
        for name in (
            "WARDEN_USER_AGENTS_AVAILABLE",
            "WARDEN_ROLE_EXECUTION_AVAILABLE",
            "WARDEN_AUTOMATED_ACTIONS_ENABLED",
        ):
            if _enabled(name):
                errors.append(f"{name} must remain disabled")
        if os.environ.get("WARDEN_OPENAI_API_KEY", "").strip():
            errors.append("AI provider key must remain blank")

        encoded_key = os.environ.get("WARDEN_OBSERVABILITY_HMAC_KEY_B64", "").strip()
        try:
            privacy_key = base64.b64decode(encoded_key, validate=True)
        except (TypeError, ValueError):
            privacy_key = b""
        if len(privacy_key) < 32:
            errors.append("observability privacy key is invalid")

        database_name = "unknown"
        table_names = set()
        view_names = set()
        installed_versions = set()
        event_count = 0
        review_case_count = 0
        try:
            with get_engine().connect() as connection:
                database_name = str(connection.execute(text("SELECT DATABASE() ")).scalar())
                table_names = {
                    str(row[0])
                    for row in connection.execute(text("""
                        SELECT table_name FROM information_schema.tables
                        WHERE table_schema=DATABASE() AND table_type='BASE TABLE'
                    """))
                }
                view_names = {
                    str(row[0])
                    for row in connection.execute(text("""
                        SELECT table_name FROM information_schema.views
                        WHERE table_schema=DATABASE()
                    """))
                }
                if "warden_schema_versions" in table_names:
                    installed_versions = {
                        str(row[0])
                        for row in connection.execute(text(
                            "SELECT version FROM warden_schema_versions"
                        ))
                    }
                if "warden_events" in table_names:
                    event_count = int(connection.execute(text(
                        "SELECT COUNT(*) FROM warden_events"
                    )).scalar() or 0)
                if "warden_review_cases" in table_names:
                    review_case_count = int(connection.execute(text(
                        "SELECT COUNT(*) FROM warden_review_cases"
                    )).scalar() or 0)
        except Exception as error:
            errors.append(f"database validation failed: {error.__class__.__name__}")

        if database_name != "warden":
            errors.append("database target is not exactly warden")
        if SCHEMA_VERSION not in installed_versions:
            errors.append(f"schema version {SCHEMA_VERSION} is not installed")
        missing_tables = sorted(REQUIRED_TABLES - table_names)
        missing_views = sorted(REQUIRED_VIEWS - view_names)
        if missing_tables:
            errors.append("missing monitoring tables: " + ", ".join(missing_tables))
        if missing_views:
            errors.append("missing lane views: " + ", ".join(missing_views))
        if errors:
            raise CommandError("; ".join(errors))

        self.stdout.write(self.style.SUCCESS("Production platform monitoring is valid."))
        self.stdout.write("environment: production")
        self.stdout.write("database: warden")
        self.stdout.write(f"schema: {SCHEMA_VERSION}")
        self.stdout.write("event capture: enabled")
        self.stdout.write("platform observers: enabled")
        self.stdout.write("routine traffic sample: 0 percent")
        self.stdout.write("AI provider: disabled")
        self.stdout.write("automated actions: prohibited")
        self.stdout.write(f"stored events: {event_count}")
        self.stdout.write(f"review cases: {review_case_count}")
