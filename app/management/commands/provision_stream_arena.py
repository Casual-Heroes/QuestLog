import json
import secrets
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_db_session
from app.questlog_web.stream_arena_schema import ensure_schema


STARTER_ITEMS = (
    ("weathered_blade", "starter"),
    ("glintstone_pebble", "starter"),
    ("cloth_tunic", "starter"),
)


def _linked_account(db, username):
    return db.execute(text(
        "SELECT u.id AS user_id, u.username, p.twitch_user_id, "
        "p.twitch_display_name, p.youtube_channel_id "
        "FROM web_users u LEFT JOIN web_creator_profiles p ON p.user_id=u.id "
        "WHERE LOWER(u.username)=LOWER(:username) LIMIT 1"
    ), {"username": username}).mappings().first()


def _seed_player(db, account, now):
    if not account["twitch_user_id"]:
        raise CommandError(
            f"QuestLog account {account['username']} has no verified Twitch OAuth link"
        )
    db.execute(text(
        "INSERT INTO web_stream_viewer_identities "
        "(platform, platform_user_id, web_user_id, platform_username, "
        "display_name, verified_at, last_seen_at, created_at, updated_at) "
        "VALUES ('twitch', :twitch_user_id, :user_id, :display_name, "
        ":display_name, :now, :now, :now, :now) "
        "ON DUPLICATE KEY UPDATE web_user_id=VALUES(web_user_id), "
        "platform_username=VALUES(platform_username), "
        "display_name=VALUES(display_name), verified_at=VALUES(verified_at), "
        "updated_at=VALUES(updated_at)"
    ), {
        "twitch_user_id": account["twitch_user_id"],
        "user_id": account["user_id"],
        "display_name": account["twitch_display_name"] or account["username"],
        "now": now,
    })
    db.execute(text(
        "INSERT IGNORE INTO web_stream_player_state "
        "(web_user_id, created_at, updated_at) VALUES (:user_id, :now, :now)"
    ), {"user_id": account["user_id"], "now": now})
    for item_key, acquisition_type in STARTER_ITEMS:
        db.execute(text(
            "INSERT IGNORE INTO web_stream_player_items "
            "(web_user_id, item_key, acquired_at, acquisition_type, acquisition_ref) "
            "VALUES (:user_id, :item_key, :now, :acquisition_type, 'starter-v1')"
        ), {
            "user_id": account["user_id"],
            "item_key": item_key,
            "now": now,
            "acquisition_type": acquisition_type,
        })


class Command(BaseCommand):
    help = "Provision a rewards-disabled QuestLog stream arena testing session."

    def add_arguments(self, parser):
        parser.add_argument("--owner", required=True, help="QuestLog username")
        parser.add_argument(
            "--viewer", action="append", default=[],
            help="Linked QuestLog test viewer; may be repeated",
        )

    def handle(self, *args, **options):
        now = int(time.time())
        with get_db_session() as db:
            ensure_schema(db)
            owner = _linked_account(db, options["owner"])
            if not owner:
                raise CommandError(f"QuestLog account {options['owner']} was not found")
            if not owner["twitch_user_id"]:
                raise CommandError(
                    f"QuestLog account {owner['username']} has no verified Twitch OAuth link"
                )
            viewers = []
            for username in options["viewer"]:
                account = _linked_account(db, username)
                if not account:
                    raise CommandError(f"QuestLog account {username} was not found")
                viewers.append(account)

            session = db.execute(text(
                "SELECT id, public_id FROM web_stream_sessions "
                "WHERE owner_user_id=:owner_id AND status IN ('draft','testing') "
                "ORDER BY updated_at DESC LIMIT 1 FOR UPDATE"
            ), {"owner_id": owner["user_id"]}).mappings().first()
            if session:
                session_id = int(session["id"])
                public_id = session["public_id"]
                db.execute(text(
                    "UPDATE web_stream_sessions SET status='testing', "
                    "rewards_enabled=0, twitch_broadcaster_id=:twitch_id, "
                    "twitch_channel_login=:twitch_name, "
                    "youtube_channel_id=:youtube_id, updated_at=:now "
                    "WHERE id=:session_id"
                ), {
                    "twitch_id": owner["twitch_user_id"],
                    "twitch_name": owner["twitch_display_name"] or owner["username"],
                    "youtube_id": owner["youtube_channel_id"],
                    "now": now,
                    "session_id": session_id,
                })
            else:
                public_id = secrets.token_hex(16)
                result = db.execute(text(
                    "INSERT INTO web_stream_sessions "
                    "(public_id, owner_user_id, title, status, rewards_enabled, "
                    "twitch_broadcaster_id, twitch_channel_login, youtube_channel_id, "
                    "created_at, updated_at) VALUES "
                    "(:public_id, :owner_id, 'QuestLog Stream Arena', 'testing', 0, "
                    ":twitch_id, :twitch_name, :youtube_id, :now, :now)"
                ), {
                    "public_id": public_id,
                    "owner_id": owner["user_id"],
                    "twitch_id": owner["twitch_user_id"],
                    "twitch_name": owner["twitch_display_name"] or owner["username"],
                    "youtube_id": owner["youtube_channel_id"],
                    "now": now,
                })
                session_id = int(result.lastrowid)

            for account in (owner, *viewers):
                _seed_player(db, account, now)
            db.commit()

        self.stdout.write(json.dumps({
            "session_id": session_id,
            "public_id": public_id,
            "status": "testing",
            "rewards_enabled": False,
            "owner": owner["username"],
            "twitch_channel": owner["twitch_display_name"] or owner["username"],
            "viewers": [account["username"] for account in viewers],
            "snapshot_path": f"/api/stream/v1/sessions/{public_id}/",
            "events_path": f"/api/stream/v1/sessions/{public_id}/events/",
            "commands_path": f"/api/stream/v1/sessions/{public_id}/commands/",
        }, indent=2))
