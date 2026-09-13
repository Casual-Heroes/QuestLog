import hashlib
import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.warden import load_master_key, webauthn_approvals_available
from app.warden.webauthn_approvals import load_webauthn_configuration

from .validate_warden_operations_owner import _configured_owner_ids


class Command(BaseCommand):
    help = "Validate fail-closed production owner approval configuration."

    def handle(self, *args, **options):
        if getattr(settings, "QUESTLOG_ENVIRONMENT", "") != "production":
            raise CommandError("approval validation requires the production environment")
        if not _configured_owner_ids():
            raise CommandError("an Operations Center owner must be enrolled first")
        for key in (
            "WARDEN_USER_AGENTS_AVAILABLE",
            "WARDEN_ROLE_EXECUTION_AVAILABLE",
            "WARDEN_AUTOMATED_ACTIONS_ENABLED",
        ):
            if os.environ.get(key, "false").strip().lower() == "true":
                raise CommandError(f"{key} must remain disabled")
        if not webauthn_approvals_available():
            raise CommandError("WebAuthn approval configuration is incomplete")

        config = load_webauthn_configuration()
        master_key = load_master_key()
        expected_key_id = hashlib.sha256(master_key).hexdigest()[:24]
        with get_engine().connect() as connection:
            installed = connection.execute(text("""
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema=DATABASE()
                  AND table_name IN (
                    'warden_webauthn_credentials',
                    'warden_webauthn_challenges',
                    'warden_approval_receipts',
                    'warden_access_requests'
                  )
            """)).scalar()
            if int(installed or 0) != 4:
                raise CommandError("required Warden approval tables are not installed")
            key_ids = connection.execute(text("""
                SELECT DISTINCT encryption_key_id FROM warden_access_requests
            """)).scalars().all()
            if any(str(key_id) != expected_key_id for key_id in key_ids):
                raise CommandError("an access request uses a different encryption key")

        self.stdout.write(self.style.SUCCESS("Production owner approvals are valid."))
        self.stdout.write(f"RP ID: {config.rp_id}")
        self.stdout.write(f"Origin: {config.origin}")
        self.stdout.write("AI, role execution, and automated actions remain disabled.")
