import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy.exc import IntegrityError

from app.db import get_db_session
from app.fluxer_guild.models import WebFluxerGuildChannel, WebFluxerWebhookConfig


class Command(BaseCommand):
    help = "Create the disabled FFXIV Maintenance option in Admin Broadcasts."

    def add_arguments(self, parser):
        parser.add_argument("--guild")
        parser.add_argument("--channel")

    def handle(self, *args, **options):
        guild, channel = options["guild"], options["channel"]
        if bool(guild) != bool(channel):
            raise CommandError("Provide both a guild and a channel, or omit both.")
        try:
            with get_db_session() as db:
                if db.query(WebFluxerWebhookConfig).filter_by(event_type="ffxiv_maintenance").first():
                    self.stdout.write("FFXIV Maintenance is already configured in Admin Broadcasts.")
                    return
                channel_name = None
                if guild and channel:
                    destination = db.query(WebFluxerGuildChannel).filter_by(
                        guild_id=guild, channel_id=channel,
                    ).first()
                    if destination is None:
                        raise CommandError("Fluxer channel is not cached for that guild.")
                    channel_name = destination.channel_name
                now = int(time.time())
                db.add(WebFluxerWebhookConfig(
                    event_type="ffxiv_maintenance", label="FFXIV Maintenance",
                    is_enabled=False, guild_id=guild, channel_id=channel,
                    channel_name=channel_name, created_at=now, updated_at=now,
                ))
        except IntegrityError:
            with get_db_session() as db:
                if not db.query(WebFluxerWebhookConfig).filter_by(event_type="ffxiv_maintenance").first():
                    raise
        self.stdout.write("FFXIV Maintenance is available in Admin Broadcasts.")
