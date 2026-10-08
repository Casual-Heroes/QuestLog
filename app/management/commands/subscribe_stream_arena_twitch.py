import json
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_db_session
from app.services.twitch_service import TwitchService
from app.utils.encryption import decrypt_token, encrypt_token
from app.questlog_web.stream_arena_eventsub import (
    StreamArenaSubscriptionError,
    create_chat_message_subscription,
)


class Command(BaseCommand):
    help = "Subscribe a linked QuestLog creator channel to signed arena chat events."

    def add_arguments(self, parser):
        parser.add_argument("--owner", required=True, help="QuestLog username")
        parser.add_argument(
            "--callback",
            default="https://questlog.casual-heroes.com/api/stream/v1/twitch/eventsub/",
            help="Public HTTPS EventSub webhook callback",
        )

    def handle(self, *args, **options):
        secret = getattr(settings, "TWITCH_EVENTSUB_SECRET", "")
        if len(secret) < 10:
            raise CommandError("TWITCH_EVENTSUB_SECRET must be configured first")
        with get_db_session() as db:
            profile = db.execute(text(
                "SELECT p.id, p.twitch_user_id, p.twitch_access_token, "
                "p.twitch_refresh_token, p.twitch_token_expires "
                "FROM web_users u JOIN web_creator_profiles p ON p.user_id=u.id "
                "WHERE LOWER(u.username)=LOWER(:username) LIMIT 1"
            ), {"username": options["owner"]}).mappings().first()
            if not profile or not profile["twitch_user_id"]:
                raise CommandError("The QuestLog owner has no linked Twitch account")
            if not profile["twitch_access_token"]:
                raise CommandError("The linked Twitch account has no OAuth token")
            try:
                access_token = decrypt_token(profile["twitch_access_token"])
            except Exception as exc:
                raise CommandError("The stored Twitch OAuth token could not be decrypted") from exc

            expires_at = int(profile["twitch_token_expires"] or 0)
            if expires_at <= int(time.time()) + 60:
                if not profile["twitch_refresh_token"]:
                    raise CommandError("Twitch authorization expired; reconnect Twitch in QuestLog")
                try:
                    refresh_token = decrypt_token(profile["twitch_refresh_token"])
                    refreshed = TwitchService().refresh_access_token(refresh_token)
                except Exception as exc:
                    raise CommandError(
                        "Twitch authorization could not be refreshed; reconnect Twitch in QuestLog"
                    ) from exc
                access_token = refreshed.get("access_token")
                if not access_token:
                    raise CommandError("Twitch refresh did not return an access token")
                replacement_refresh = refreshed.get("refresh_token") or refresh_token
                new_expires_at = int(time.time()) + int(refreshed.get("expires_in") or 3600)
                db.execute(text(
                    "UPDATE web_creator_profiles SET twitch_access_token=:access, "
                    "twitch_refresh_token=:refresh, twitch_token_expires=:expires, "
                    "updated_at=:now WHERE id=:profile_id"
                ), {
                    "access": encrypt_token(access_token),
                    "refresh": encrypt_token(replacement_refresh),
                    "expires": new_expires_at,
                    "now": int(time.time()),
                    "profile_id": profile["id"],
                })
                db.commit()

        try:
            # Twitch requires an app access token for webhook transport. The
            # broadcaster's refreshed user grant supplies the chat scopes that
            # Twitch associates with this client/broadcaster condition.
            app_access_token = TwitchService().get_app_access_token()
            result = create_chat_message_subscription(
                client_id=settings.TWITCH_CLIENT_ID,
                access_token=app_access_token,
                broadcaster_id=profile["twitch_user_id"],
                callback_url=options["callback"],
                secret=secret,
            )
        except StreamArenaSubscriptionError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({
            "owner": options["owner"],
            "twitch_user_id": profile["twitch_user_id"],
            "callback": options["callback"],
            **result,
        }, indent=2))
