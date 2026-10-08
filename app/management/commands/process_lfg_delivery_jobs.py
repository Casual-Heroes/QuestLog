import json
import time
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand

from app.questlog_web.lfg_delivery import process_lfg_delivery_jobs


ARCHIVE_INTERVAL_SECONDS = 3600


def _run_archive_maintenance_if_due(*, now=None):
    """Use the deployed delivery timer to guarantee hourly LFG maintenance."""
    now = int(now or time.time())
    stamp = Path(settings.BASE_DIR) / "cache" / "lfg_archive_last_run"
    try:
        if stamp.exists() and now - int(stamp.stat().st_mtime) < ARCHIVE_INTERVAL_SECONDS:
            return False
    except OSError:
        # A missing/unreadable stamp must not prevent lifecycle maintenance.
        pass
    call_command("archive_stale_lfg", verbosity=0)
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    return True


class Command(BaseCommand):
    help = "Process queued QuestLog LFG delivery jobs with retry and dead-letter handling."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50)
        parser.add_argument("--group-id", type=int)

    def handle(self, *args, **options):
        result = process_lfg_delivery_jobs(
            limit=options["limit"],
            group_id=options.get("group_id"),
        )
        if options.get("group_id") is None:
            result["archive_maintenance_ran"] = _run_archive_maintenance_if_due()
        self.stdout.write(json.dumps(result, sort_keys=True))
