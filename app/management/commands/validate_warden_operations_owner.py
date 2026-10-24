import os

from django.core.management.base import BaseCommand, CommandError

from app.db import get_db_session
from app.questlog_web.models import WebUser


def _configured_owner_ids():
    values = []
    for value in os.environ.get("WARDEN_OPERATIONS_OWNER_IDS", "").split(","):
        value = value.strip()
        if not value:
            continue
        if not value.isdigit() or int(value) <= 0:
            raise CommandError("WARDEN_OPERATIONS_OWNER_IDS contains an invalid ID")
        values.append(int(value))
    return tuple(dict.fromkeys(values))


class Command(BaseCommand):
    help = "Validate candidate or configured QuestLog Operations Center owners."

    def add_arguments(self, parser):
        parser.add_argument("--candidate-id", type=int)

    def handle(self, *args, **options):
        candidate_id = options.get("candidate_id")
        owner_ids = (candidate_id,) if candidate_id else _configured_owner_ids()
        if not owner_ids or any(int(value or 0) <= 0 for value in owner_ids):
            raise CommandError("At least one positive Operations Center owner ID is required")

        with get_db_session() as database:
            users = database.query(WebUser).filter(WebUser.id.in_(owner_ids)).all()
        by_id = {int(user.id): user for user in users}
        for owner_id in owner_ids:
            user = by_id.get(int(owner_id))
            if not user:
                raise CommandError(f"WebUser ID {owner_id} does not exist")
            if not bool(user.is_admin) or bool(user.is_banned):
                raise CommandError(
                    f"WebUser ID {owner_id} must be an unbanned site administrator"
                )
            self.stdout.write(
                self.style.SUCCESS(
                    f"Validated Operations Center owner: id={owner_id} "
                    f"username={user.username}"
                )
            )
