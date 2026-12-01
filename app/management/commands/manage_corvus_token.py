"""Create and revoke owner-bound Corvus tokens without broad API scopes."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import secrets
import time

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from sqlalchemy import text

from app.corvus_gateway.auth import CORVUS_CALCULATE_SCOPE, CORVUS_READ_SCOPE
from app.db import get_engine
from app.lfg.lfg_portability_schema import ensure_lfg_portability_schema


class Command(BaseCommand):
    help = "Create, capability-upgrade, or revoke an owner-bound Corvus API token."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        create = sub.add_parser("create")
        create.add_argument("--owner-user-id", type=int, required=True)
        create.add_argument("--expires-days", type=int, default=90)
        create.add_argument("--output-env", required=True)
        create.add_argument(
            "--include-calculations",
            action="store_true",
            help="Permit bounded, non-persistent build analysis POST requests.",
        )
        revoke = sub.add_parser("revoke")
        revoke.add_argument("client_key")
        enable = sub.add_parser("enable-calculations")
        enable.add_argument("client_key")

    def handle(self, *args, **options):
        engine = get_engine()
        if options["action"] == "revoke":
            with engine.begin() as connection:
                ensure_lfg_portability_schema(connection)
                result = connection.execute(text(
                    "UPDATE web_api_clients SET is_active=0 "
                    "WHERE client_key=:key AND scopes IN (:read_scope, :calculate_scope)"
                ), {
                    "key": options["client_key"],
                    "read_scope": CORVUS_READ_SCOPE,
                    "calculate_scope": (
                        f"{CORVUS_READ_SCOPE} {CORVUS_CALCULATE_SCOPE}"
                    ),
                })
                if not result.rowcount:
                    raise CommandError("Corvus token not found")
            self.stdout.write(self.style.SUCCESS("Corvus token revoked"))
            return
        if options["action"] == "enable-calculations":
            with engine.begin() as connection:
                ensure_lfg_portability_schema(connection)
                result = connection.execute(text(
                    "UPDATE web_api_clients SET scopes=:calculate_scope "
                    "WHERE client_key=:key AND scopes=:read_scope "
                    "AND is_active=1"
                ), {
                    "key": options["client_key"],
                    "read_scope": CORVUS_READ_SCOPE,
                    "calculate_scope": (
                        f"{CORVUS_READ_SCOPE} {CORVUS_CALCULATE_SCOPE}"
                    ),
                })
                if not result.rowcount:
                    raise CommandError(
                        "Active read-only Corvus token not found or already upgraded"
                    )
            self.stdout.write(self.style.SUCCESS(
                "Corvus non-persistent calculation capability enabled"
            ))
            return

        expires_days = options["expires_days"]
        if expires_days < 1 or expires_days > 365:
            raise CommandError("--expires-days must be between 1 and 365")
        output = Path(options["output_env"]).resolve()
        repository_root = Path(settings.BASE_DIR).resolve()
        if output == repository_root or repository_root in output.parents:
            raise CommandError("Credential output must be outside the repository")
        if output.exists():
            raise CommandError("Refusing to overwrite an existing output file")
        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

        token = "qlp_" + secrets.token_urlsafe(36)
        client_key = "qlc_" + secrets.token_urlsafe(12)
        scopes = CORVUS_READ_SCOPE
        if options["include_calculations"]:
            scopes += f" {CORVUS_CALCULATE_SCOPE}"
        now = int(time.time())
        descriptor = None
        created_output = False
        try:
            with engine.begin() as connection:
                ensure_lfg_portability_schema(connection)
                owner_id = options["owner_user_id"]
                owner = connection.execute(text(
                    "SELECT id FROM web_users WHERE id=:id AND is_banned=0 "
                    "AND is_disabled=0 LIMIT 1"
                ), {"id": owner_id}).fetchone()
                if not owner:
                    raise CommandError("Active owner account not found")
                connection.execute(text(
                    "INSERT INTO web_api_clients "
                    "(client_key,name,token_hash,token_prefix,owner_user_id,scopes,is_active,"
                    "created_at,expires_at) VALUES "
                    "(:key,:name,:hash,:prefix,:owner,:scope,1,:now,:expires)"
                ), {
                    "key": client_key,
                    "name": "Corvus read and calculation gateway",
                    "hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
                    "prefix": token[:12],
                    "owner": owner_id,
                    "scope": scopes,
                    "now": now,
                    "expires": now + expires_days * 86400,
                })
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                descriptor = os.open(output, flags, 0o600)
                created_output = True
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    descriptor = None
                    handle.write("QUESTLOG_BASE_URL=https://questlog.casual-heroes.com\n")
                    handle.write(f"QUESTLOG_API_TOKEN={token}\n")
        except Exception:
            if descriptor is not None:
                os.close(descriptor)
            if created_output:
                try:
                    output.unlink()
                except FileNotFoundError:
                    pass
            raise

        self.stdout.write(self.style.SUCCESS(f"Corvus client created: {client_key}"))
        self.stdout.write(f"Credential written with mode 0600: {output}")
