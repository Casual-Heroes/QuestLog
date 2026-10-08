import logging
import signal
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.stream_arena_youtube import (
    YouTubeArenaWorker,
    YouTubeWorkerOwnershipLost,
)


logger = logging.getLogger(__name__)
WORKER_LOCK_NAME = "questlog:stream-arena-youtube"


class YouTubeWorkerLease:
    """One MySQL connection-owned lock prevents duplicate API readers."""

    def __init__(self):
        self.connection = None
        self.connection_id = None

    def acquire(self):
        self.release()
        connection = get_engine().connect()
        row = connection.execute(text(
            "SELECT GET_LOCK(:lock_name, 0) AS acquired, "
            "CONNECTION_ID() AS connection_id"
        ), {"lock_name": WORKER_LOCK_NAME}).mappings().one()
        if int(row["acquired"] or 0) != 1:
            connection.close()
            return False
        self.connection = connection
        self.connection_id = int(row["connection_id"])
        return True

    def is_held(self):
        if self.connection is None or self.connection_id is None:
            return False
        row = self.connection.execute(text(
            "SELECT IS_USED_LOCK(:lock_name) AS owner_id, "
            "CONNECTION_ID() AS connection_id"
        ), {"lock_name": WORKER_LOCK_NAME}).mappings().one()
        return (
            row["owner_id"] is not None
            and int(row["owner_id"]) == self.connection_id
            and int(row["connection_id"]) == self.connection_id
        )

    def release(self):
        if self.connection is None:
            return
        try:
            if self.connection_id is not None:
                self.connection.execute(
                    text("SELECT RELEASE_LOCK(:lock_name)"),
                    {"lock_name": WORKER_LOCK_NAME},
                )
        except Exception:
            logger.exception("Failed to release the YouTube worker lease cleanly")
        finally:
            self.connection.close()
            self.connection = None
            self.connection_id = None


class Command(BaseCommand):
    help = "Run the trusted YouTube live-chat reader for QuestLog stream arenas."

    def handle(self, *args, **options):
        stopping = False
        lease = YouTubeWorkerLease()

        def stop(*_args):
            nonlocal stopping
            stopping = True
            worker.stop()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        secret = getattr(settings, "STREAM_ARENA_COMBAT_SECRET", "") or settings.SECRET_KEY
        worker = YouTubeArenaWorker(secret, ownership_check=lease.is_held)
        self.stdout.write("QuestLog YouTube arena worker waiting for its lease")
        try:
            while not stopping and not lease.acquire():
                deadline = time.monotonic() + 30
                while not stopping and time.monotonic() < deadline:
                    time.sleep(min(1, max(0, deadline - time.monotonic())))
            if stopping:
                return
            self.stdout.write(
                "QuestLog YouTube arena worker started with exclusive lease"
            )
            while not stopping:
                if not lease.is_held():
                    raise YouTubeWorkerOwnershipLost(
                        "QuestLog YouTube worker database lease was lost"
                    )
                try:
                    wait_seconds = worker.stream_once()
                except YouTubeWorkerOwnershipLost:
                    raise
                except Exception:
                    logger.exception(
                        "Unexpected YouTube worker error; backing off before retry"
                    )
                    wait_seconds = 30
                deadline = time.monotonic() + wait_seconds
                while not stopping and time.monotonic() < deadline:
                    time.sleep(min(1, max(0, deadline - time.monotonic())))
        finally:
            worker.stop()
            lease.release()
            self.stdout.write("QuestLog YouTube arena worker stopped")
