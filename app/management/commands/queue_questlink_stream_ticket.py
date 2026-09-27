import json

from django.core.management.base import BaseCommand, CommandError

from app.db import get_db_session
from app.questlog_web.questlink_service import (
    QuestLinkServiceError,
    queue_stream_hero_point_ticket,
)


class Command(BaseCommand):
    help = "Queue one stream-bound QuestLink ticket with an atomic HP reservation."

    def add_arguments(self, parser):
        parser.add_argument("--device-id", required=True)
        parser.add_argument("--viewer-user-id", required=True, type=int)
        parser.add_argument("--stream-session-id", required=True, type=int)
        parser.add_argument("--request-id", required=True)
        parser.add_argument(
            "--capability",
            required=True,
            choices=("ms2.second_wind", "ms2.cruel_fate"),
        )
        parser.add_argument("--value", required=True, type=int)
        parser.add_argument("--cost", required=True, type=int)
        parser.add_argument("--viewer", required=True)
        parser.add_argument("--viewer-identity-id")
        parser.add_argument(
            "--confirm-charge",
            action="store_true",
            help="Required when --cost is greater than zero.",
        )

    def handle(self, *args, **options):
        if options["cost"] > 0 and not options["confirm_charge"]:
            raise CommandError(
                "A non-zero Hero Point reservation requires --confirm-charge."
            )
        capability = options["capability"]
        parameters = (
            {"health_percent": options["value"]}
            if capability == "ms2.second_wind"
            else {"duration_seconds": options["value"]}
        )
        try:
            with get_db_session() as db:
                ticket = queue_stream_hero_point_ticket(
                    db,
                    device_id=options["device_id"],
                    web_user_id=options["viewer_user_id"],
                    stream_session_id=options["stream_session_id"],
                    request_id=options["request_id"],
                    capability_id=capability,
                    parameters=parameters,
                    hero_points_cost=options["cost"],
                    viewer_display_name=options["viewer"],
                    viewer_identity_id=options["viewer_identity_id"],
                )
        except (QuestLinkServiceError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(json.dumps({
            "queued": True,
            "ticket_id": ticket["ticket_id"],
            "request_id": ticket["idempotency_key"],
            "capability_id": ticket["capability_id"],
            "hero_points_reserved": ticket["hero_points_reserved"],
            "expires_at": ticket["expires_at"],
        }, sort_keys=True)))
