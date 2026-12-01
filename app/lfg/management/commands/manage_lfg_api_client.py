import hashlib
import secrets
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.lfg.lfg_portability_schema import ensure_lfg_portability_schema


ALLOWED_SCOPES = {
    "lfg:read", "lfg:write", "lfg:act-as", "lfg:*",
    "progression:write", "progression:*",
    "highlight:write", "highlight:*",
    "creator:recording:read", "creator:recording:write",
}


class Command(BaseCommand):
    help = "Create, list, or revoke scoped first-party QuestLog API clients."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        create = sub.add_parser("create")
        create.add_argument("name")
        create.add_argument("--owner-user-id", type=int, required=True)
        create.add_argument("--scopes", default="lfg:read lfg:write")
        create.add_argument("--expires-days", type=int)
        sub.add_parser("list")
        revoke = sub.add_parser("revoke")
        revoke.add_argument("client_key")

    def handle(self, *args, **options):
        engine = get_engine()
        with engine.begin() as connection:
            ensure_lfg_portability_schema(connection)
            if options["action"] == "list":
                rows = connection.execute(text(
                    "SELECT client_key,name,owner_user_id,scopes,is_active,last_used_at,expires_at "
                    "FROM web_api_clients ORDER BY created_at DESC"
                )).fetchall()
                for row in rows:
                    self.stdout.write(" | ".join(str(value or "-") for value in row))
                return
            if options["action"] == "revoke":
                result = connection.execute(text(
                    "UPDATE web_api_clients SET is_active=0 WHERE client_key=:key"
                ), {"key": options["client_key"]})
                if not result.rowcount:
                    raise CommandError("Client not found")
                self.stdout.write(self.style.SUCCESS("Client revoked"))
                return

            scopes = set(options["scopes"].split())
            invalid = scopes - ALLOWED_SCOPES
            if invalid:
                raise CommandError("Invalid scopes: " + ", ".join(sorted(invalid)))
            if scopes & {"creator:recording:read", "creator:recording:write"}:
                if scopes - {"creator:recording:read", "creator:recording:write"}:
                    raise CommandError("Recording capture requires a dedicated recording-only client")
                if not options.get('expires_days') or not 1 <= options['expires_days'] <= 365:
                    raise CommandError("Recording clients require --expires-days between 1 and 365")
                owner = connection.execute(text(
                    'SELECT id FROM web_users WHERE id=:id AND is_admin=1 '
                    'AND COALESCE(is_banned,0)=0 AND COALESCE(is_disabled,0)=0 LIMIT 1'
                ), {'id': options['owner_user_id']}).scalar()
                if not owner:
                    raise CommandError('Recording clients require an active admin owner')
            owner = connection.execute(text(
                "SELECT id FROM web_users WHERE id=:id LIMIT 1"
            ), {"id": options["owner_user_id"]}).fetchone()
            if not owner:
                raise CommandError("Owner user not found")
            token = "qlp_" + secrets.token_urlsafe(36)
            client_key = "qlc_" + secrets.token_urlsafe(12)
            now = int(time.time())
            expires = (
                now + options["expires_days"] * 86400
                if options.get("expires_days") else None
            )
            connection.execute(text(
                "INSERT INTO web_api_clients "
                "(client_key,name,token_hash,token_prefix,owner_user_id,scopes,is_active,"
                "created_at,expires_at) VALUES "
                "(:key,:name,:hash,:prefix,:owner,:scopes,1,:now,:expires)"
            ), {
                "key": client_key,
                "name": options["name"][:120],
                "hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
                "prefix": token[:12],
                "owner": options["owner_user_id"],
                "scopes": " ".join(sorted(scopes)),
                "now": now,
                "expires": expires,
            })
        self.stdout.write(self.style.SUCCESS(f"Client: {client_key}"))
        self.stdout.write(self.style.WARNING(
            "Token (shown once - store it securely): " + token
        ))
