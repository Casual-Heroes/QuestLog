"""Operator-only owner resolution and a live Core history smoke check."""

import asyncio
from pathlib import Path
import os
import re
import stat
import sys
import time


REPO = Path("/srv/ch-webserver")
ENV = Path("/etc/casual-heroes/alfador-web.env")
ORIGIN = "https://alfador.casual-heroes.com"


def resolve_owner():
    # Read only the configured owner value from the existing protected file.
    info = ENV.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o077:
        raise RuntimeError("unsafe_owner_configuration")
    owners = re.findall(rb"^ALFADOR_WEB_OWNER_ID=([1-9][0-9]{0,18})$", ENV.read_bytes(), re.M)
    if len(owners) != 1:
        raise RuntimeError("missing_unique_owner_configuration")
    return int(owners[0])


def approved_grant(db, owner):
    from sqlalchemy import select, text
    from app.alfador_ai import protocol, schema, service, web_grant

    admin = db.execute(text(
        "SELECT id FROM web_users WHERE id=:id AND is_admin=1 AND is_banned=0 AND is_disabled=0"
    ), {"id": owner}).scalar_one_or_none()
    if admin is None:
        raise RuntimeError("configured_owner_is_not_an_active_admin")
    service.policy(db, owner)
    subject = db.execute(select(schema.subjects.c.id).where(
        schema.subjects.c.owner_id == owner,
    )).scalar_one_or_none()
    if not isinstance(subject, str) or not re.fullmatch(r"[A-Za-z0-9_-]{22,64}", subject):
        raise RuntimeError("existing_owner_subject_missing")
    now = int(time.time())
    prefix = f"questlog-web-{owner}-"
    grants = db.execute(select(schema.grants.c.id, schema.grants.c.device_id).where(
        schema.grants.c.owner_id == owner, schema.grants.c.scopes == web_grant.SCOPE,
        schema.grants.c.consent_version == protocol.CONSENT,
        schema.grants.c.device_id.startswith(prefix),
        schema.grants.c.revoked_at.is_(None), schema.grants.c.absolute_expires_at > now,
        schema.grants.c.idle_expires_at > now,
    ).order_by(schema.grants.c.created_at.desc())).all()
    for grant in grants:
        if re.fullmatch(re.escape(prefix) + r"[a-f0-9]{32}", grant.device_id):
            return subject, grant
    raise RuntimeError("existing_owner_web_consent_missing")


async def smoke(auth, retire):
    from aiohttp import ClientSession, ClientTimeout, WSServerHandshakeError

    token, device = auth["access_token"], auth["device_id"]
    headers = {"Authorization": "Bearer " + token, "X-Alfador-Device": device}
    async with ClientSession(trust_env=False, timeout=ClientTimeout(total=10)) as client:
        try:
            ws = await client.ws_connect(ORIGIN.replace("https:", "wss:", 1) + "/v1/ai/ws",
                                         headers=headers, max_msg_size=65536)
        except WSServerHandshakeError as exc:
            raise RuntimeError(f"core_connection_http_{exc.status}") from None
        async with ws:
            hello = await ws.receive_json(timeout=5)
            payload = hello.get("payload", {})
            connection = payload.get("ai_connection", {})
            connection_id = connection.get("connection_id")
            capability = payload.get("conversation_history") or {}
            if (hello.get("type") != "core.hello" or connection.get("authorization") != "server_a_verified"
                    or not isinstance(connection_id, str) or not re.fullmatch(r"[a-f0-9]{32}", connection_id)
                    or capability.get("schema") != "alfador.ai-conversation-history.v1"):
                raise RuntimeError("verified_owner_history_capability_missing")
            headers["X-Alfador-AI-Connection"] = connection_id
            url = ORIGIN + "/v1/ai/history"
            async with client.get(url, headers=headers, allow_redirects=False) as response:
                if response.status != 200 or "no-store" not in response.headers.get("Cache-Control", ""):
                    raise RuntimeError(f"owner_history_http_{response.status}")
                page = await response.json()
                if (page.get("schema") != "alfador.ai-conversation-history.v1"
                        or not isinstance(page.get("messages"), list) or len(page["messages"]) > 20):
                    raise RuntimeError("invalid_history_page")
            async with client.get(url, headers={**headers, "X-Alfador-Device": "history-check-other-device"},
                                  allow_redirects=False) as response:
                if response.status != 401:
                    raise RuntimeError(f"mismatched_device_http_{response.status}")
            retire()
            async with client.get(url, headers=headers, allow_redirects=False) as response:
                if response.status != 401:
                    raise RuntimeError(f"retired_access_http_{response.status}")


def main():
    if os.geteuid() != 0 or sys.argv[1:] not in (["binding"], ["verify-core"]):
        raise RuntimeError("requires_operator_and_binding_or_verify_core")
    if sys.argv[1] == "binding" and not stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode):
        raise RuntimeError("binding_requires_the_protected_ssh_pipe")
    os.chdir(REPO)
    sys.path.insert(0, str(REPO))
    os.environ["DJANGO_SETTINGS_MODULE"] = "casualsite.settings"
    from django.conf import settings
    # Load database settings through Django's production configuration boundary.
    if not settings.SECRET_KEY:
        raise RuntimeError("questlog_production_settings_unavailable")

    from sqlalchemy import update
    from app.alfador_ai import protocol, schema, web_grant
    from app.alfador_tracker.database import session

    owner = resolve_owner()
    with session() as db:
        subject, grant = approved_grant(db, owner)
        if sys.argv[1] == "binding":
            # The calling procedure pipes stdout to the private Core staging path.
            print("ALFADOR_AI_HISTORY_SUBJECT=" + subject)
            return
        auth = web_grant.access(db, owner, grant.device_id, grant.id)
    credential_digest = protocol.digest("access:" + auth["access_token"])

    def retire():
        with session() as db:
            db.execute(update(schema.credentials).where(
                schema.credentials.c.digest == credential_digest,
                schema.credentials.c.kind == "access",
                schema.credentials.c.grant_id == grant.id,
                schema.credentials.c.consumed_at.is_(None),
            ).values(consumed_at=int(time.time())))

    try:
        asyncio.run(smoke(auth, retire))
    finally:
        retire()
    print("PASS Core owner history, mismatched device and retired test access. No transcript printed.")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        code = str(exc)
        print("FAILED " + (code if re.fullmatch(r"[a-z0-9_]+", code) else type(exc).__name__),
              file=sys.stderr)
        raise SystemExit(1) from None
    except Exception as exc:
        print("FAILED protected history check (" + type(exc).__name__ + ")", file=sys.stderr)
        raise SystemExit(1) from None
