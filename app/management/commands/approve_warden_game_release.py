"""Register the exact deployed boss-matchup release for one game lane."""

import hashlib
import json
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.soulslike_database_release import (
    _SOULSLIKE_BOSS_REGULATION_VERSIONS,
    boss_matchup_release_digest,
)


class Command(BaseCommand):
    help = "Register and approve one exact deployed game-data release."

    def add_arguments(self, parser):
        parser.add_argument("game", choices=("elden_ring", "err"))
        parser.add_argument("--human", required=True)
        parser.add_argument("--approval-id", required=True)
        parser.add_argument("--reason", required=True)

    def handle(self, *args, **options):
        if not str(options["human"]).startswith("human:"):
            raise CommandError("--human must begin with human:")
        game = options["game"]
        canonical_game = "elden_ring_reforged" if game == "err" else "elden_ring"
        payload_digest = boss_matchup_release_digest(game)
        release = _SOULSLIKE_BOSS_REGULATION_VERSIONS[game]
        manifest = {
            "game_key": canonical_game,
            "release_version": release,
            "payload_digest": payload_digest,
            "schema_version": "soulslike-boss-matchup-v1",
        }
        manifest_digest = hashlib.sha256(json.dumps(
            manifest, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        snapshot_id = canonical_game + ":" + release + ":" + payload_digest[:16]
        now = int(time.time())
        with get_engine().begin() as connection:
            existing = connection.execute(text("""
                SELECT payload_digest FROM warden_game_data_snapshots
                WHERE snapshot_id=:snapshot LIMIT 1
            """), {"snapshot": snapshot_id}).scalar()
            if existing and str(existing) != payload_digest:
                raise CommandError("Existing snapshot ID has a different digest")
            connection.execute(text("""
                INSERT IGNORE INTO warden_game_data_snapshots
                  (snapshot_id,game_key,release_version,schema_version,
                   manifest_digest,payload_digest,artifact_reference,
                   imported_by,imported_at)
                VALUES (:snapshot,:game,:release,:schema,:manifest,:payload,
                        :artifact,:human,:created)
            """), {
                "snapshot": snapshot_id, "game": canonical_game,
                "release": release, "schema": "soulslike-boss-matchup-v1",
                "manifest": manifest_digest, "payload": payload_digest,
                "artifact": "game-data:" + snapshot_id,
                "human": options["human"], "created": now,
            })
            current = connection.execute(text("""
                SELECT state FROM warden_game_data_state_events
                WHERE snapshot_id=:snapshot ORDER BY id DESC LIMIT 1
            """), {"snapshot": snapshot_id}).scalar()
            if current != "approved":
                for state, reason in (
                    ("staged", "Exact deployed release registered"),
                    ("validated", "Release digest and game lane validated"),
                    ("approved", str(options["reason"])[:900] + " Approval " + str(options["approval_id"])[:80]),
                ):
                    connection.execute(text("""
                        INSERT INTO warden_game_data_state_events
                          (snapshot_id,state,actor_id,validation_digest,reason,created_at)
                        VALUES (:snapshot,:state,:human,:digest,:reason,:created)
                    """), {
                        "snapshot": snapshot_id, "state": state,
                        "human": options["human"], "digest": manifest_digest,
                        "reason": reason, "created": now,
                    })
        self.stdout.write(self.style.SUCCESS(
            canonical_game + " release " + release + " approved as " + snapshot_id
        ))
