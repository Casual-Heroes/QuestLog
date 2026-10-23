import time

from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.fluxer_guild.models import WebFluxerWebhookConfig


class Command(BaseCommand):
    help = "Ensure the disabled Security Moderation broadcast config exists."

    def handle(self, *args, **options):
        with get_db_session() as db:
            config = db.query(WebFluxerWebhookConfig).filter_by(
                event_type="content_security",
            ).first()
            if config:
                self.stdout.write("Security Moderation broadcast config already exists.")
                return

            now = int(time.time())
            db.add(WebFluxerWebhookConfig(
                event_type="content_security",
                label="Security Moderation",
                is_enabled=False,
                embed_color="#EF4444",
                created_at=now,
                updated_at=now,
            ))
            db.commit()
        self.stdout.write(self.style.SUCCESS(
            "Created disabled Security Moderation broadcast config."
        ))
