"""Offline break-glass recovery for a Warden owner who lost every passkey."""

import getpass
import hashlib
import re
import secrets
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine


HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")


class Command(BaseCommand):
    help = (
        "Revoke an owner's active passkeys and authorize a separately configured "
        "one-time bootstrap hash. This command never edits environment settings."
    )

    def add_arguments(self, parser):
        parser.add_argument("--owner-id", type=int, required=True)
        parser.add_argument("--ticket", required=True)
        parser.add_argument("--new-bootstrap-code-hash", required=True)
        parser.add_argument("--confirm", required=True)

    def handle(self, *args, **options):
        actor_id = f"human:{options['owner_id']}"
        expected_confirmation = f"RECOVER {actor_id}"
        if options["confirm"] != expected_confirmation:
            raise CommandError(
                f"confirmation must exactly equal: {expected_confirmation}"
            )
        ticket = " ".join(str(options["ticket"] or "").split())
        if len(ticket) < 10:
            raise CommandError("recovery ticket must contain at least 10 characters")
        bootstrap_hash = str(options["new_bootstrap_code_hash"] or "").lower()
        if not HEX_DIGEST.fullmatch(bootstrap_hash):
            raise CommandError("new bootstrap code hash must be 64 lowercase hex characters")
        now = int(time.time())
        incident_id = "passkey-recovery:" + secrets.token_urlsafe(18)
        invoked_by = f"os-user:{getpass.getuser()}"
        with get_engine().begin() as connection:
            already_used = connection.execute(text("""
                SELECT 1 FROM warden_webauthn_bootstrap_consumptions
                WHERE bootstrap_token_hash=:token_hash LIMIT 1
            """), {"token_hash": bootstrap_hash}).scalar()
            if already_used:
                raise CommandError("the proposed bootstrap hash was already consumed")
            credentials = connection.execute(text("""
                SELECT credential_id_hash FROM warden_webauthn_credentials
                WHERE human_actor_id=:actor_id AND status='active' FOR UPDATE
            """), {"actor_id": actor_id}).all()
            if not credentials:
                raise CommandError("owner has no active passkeys to recover")
            connection.execute(text("""
                UPDATE warden_webauthn_credentials SET status='revoked'
                WHERE human_actor_id=:actor_id AND status='active'
            """), {"actor_id": actor_id})
            for credential in credentials:
                connection.execute(text("""
                    INSERT INTO warden_webauthn_credential_state_events
                      (credential_id_hash,state,human_actor_id,authorization_id,
                       reason_code,created_at)
                    VALUES (:credential_hash,'revoked',:actor_id,NULL,
                            'offline-break-glass-recovery',:created_at)
                """), {
                    "credential_hash": credential[0], "actor_id": actor_id,
                    "created_at": now,
                })
            connection.execute(text("""
                INSERT INTO warden_webauthn_recovery_incidents
                  (incident_id,human_actor_id,invoked_by,ticket_digest,
                   new_bootstrap_token_hash,revoked_credential_count,created_at)
                VALUES (:incident_id,:actor_id,:invoked_by,:ticket_digest,
                        :bootstrap_hash,:revoked_count,:created_at)
            """), {
                "incident_id": incident_id, "actor_id": actor_id,
                "invoked_by": invoked_by,
                "ticket_digest": hashlib.sha256(ticket.encode("utf-8")).hexdigest(),
                "bootstrap_hash": bootstrap_hash,
                "revoked_count": len(credentials), "created_at": now,
            })
        self.stdout.write(self.style.WARNING(
            f"Recovery recorded as {incident_id}. {len(credentials)} passkey(s) revoked."
        ))
        self.stdout.write(
            "A separate operator must now set WARDEN_WEBAUTHN_BOOTSTRAP_CODE_HASH "
            "to the supplied hash, restart only the private staging service, and "
            "register two owner passkeys."
        )
