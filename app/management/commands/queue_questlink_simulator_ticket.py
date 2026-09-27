import json

from django.core.management.base import BaseCommand, CommandError

from app.db import get_db_session
from app.questlog_web.questlink_service import (
    QuestLinkServiceError,
    queue_simulator_ticket,
)


class Command(BaseCommand):
    help = "Queue one zero-cost QuestLink simulator acceptance-test ticket."

    def add_arguments(self, parser):
        parser.add_argument("--device-id", required=True)
        parser.add_argument(
            "--capability",
            required=True,
            choices=("ms2.second_wind", "ms2.cruel_fate"),
        )
        parser.add_argument("--value", required=True, type=int)
        parser.add_argument("--viewer", default="QuestLog Test")

    def handle(self, *args, **options):
        capability = options["capability"]
        parameters = (
            {"health_percent": options["value"]}
            if capability == "ms2.second_wind"
            else {"duration_seconds": options["value"]}
        )
        try:
            with get_db_session() as db:
                ticket = queue_simulator_ticket(
                    db,
                    device_id=options["device_id"],
                    capability_id=capability,
                    parameters=parameters,
                    viewer_display_name=options["viewer"],
                )
        except (QuestLinkServiceError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(json.dumps({
            "queued": True,
            "ticket_id": ticket["ticket_id"],
            "capability_id": ticket["capability_id"],
            "expires_at": ticket["expires_at"],
        }, sort_keys=True)))
