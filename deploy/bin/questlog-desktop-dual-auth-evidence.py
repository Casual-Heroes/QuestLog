"""Operator-run, read-only correlation of the two reported Desktop failures."""

from datetime import datetime
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo


IDS = {
    "AI": "jdMSPBHpnyr6mVNlZpxywTgDGSp04bhQPSsJzM6qr0s",
    "Tracker": "uVhRIjG3y0JGAqyPNlWyTjmAYCbcSfiJ",
}
ROUTES = {"AI": "/alfador-ai/authorize/", "Tracker": "/alfador-tracker/authorize/"}
REPO = Path("/srv/ch-webserver")
SAFE_LABEL = re.compile(r"[a-z0-9_]{1,64}\Z")


def label(value):
    return value if isinstance(value, str) and SAFE_LABEL.fullmatch(value) else "unavailable"


def csrf_category(line):
    if "Origin checking failed - null" in line:
        return "null-origin"
    if "Origin checking failed" in line:
        return "other-origin"
    if "Referer checking failed" in line:
        return "referer"
    if "CSRF cookie" in line:
        return "cookie"
    return "form-token-or-other"


def summarize_journal(lines):
    lines = list(lines)
    print(f"Web journal entries in the incident window: {len(lines)}")
    for lane, path in ROUTES.items():
        count = sum(IDS[lane] in line for line in lines)
        print(f"{lane} request ID journal matches: {count}")
        for line in lines:
            if "CSRF validation failed for " + path + ":" in line:
                print(f"{lane} consent rejection, window only: {csrf_category(line)}")


def audit_rows(db, table, request_id):
    from sqlalchemy import select

    fields = [table.c.event, table.c.decision, table.c.created_at]
    if "reason" in table.c:
        fields.append(table.c.reason)
    return db.execute(
        select(*fields).where(table.c.request_id == request_id).limit(10)
    ).mappings().all()


def main():
    if os.geteuid() != 0:
        raise RuntimeError("operator_required")
    journal = subprocess.run([
        "journalctl", "-u", "casualheroes.service", "--no-pager", "-o", "cat",
        "--since=2026-11-25 05:22:00 UTC", "--until=2026-11-25 05:27:00 UTC",
    ], capture_output=True, text=True, check=True, timeout=15)
    summarize_journal(journal.stdout.splitlines())

    os.chdir(REPO)
    sys.path.insert(0, str(REPO))
    os.environ["DJANGO_SETTINGS_MODULE"] = "casualsite.settings"
    from django.conf import settings
    from sqlalchemy.orm import Session
    from app.alfador_ai.schema import audits as ai_audits
    from app.alfador_tracker.schema import audits as tracker_audits
    from app.alfador_tracker.database import engine

    if not settings.SECRET_KEY:
        raise RuntimeError("protected_settings_unavailable")
    with Session(engine()) as db:
        for lane, table in (("AI", ai_audits), ("Tracker", tracker_audits)):
            rows = audit_rows(db, table, IDS[lane])
            print(f"{lane} request ID audit matches: {len(rows)}")
            for row in rows:
                timestamp = datetime.fromtimestamp(row["created_at"], ZoneInfo("America/New_York"))
                print(f"{lane} audit {timestamp.isoformat()} event={label(row['event'])} "
                      f"decision={label(row['decision'])} reason={label(row.get('reason'))}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("Protected evidence check stopped (" + type(exc).__name__ + ").", file=sys.stderr)
        raise SystemExit(1) from None
