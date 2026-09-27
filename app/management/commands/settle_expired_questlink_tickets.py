from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.questlog_web.questlink_economy import expire_and_refund_tickets


class Command(BaseCommand):
    help = "Expire stale QuestLink tickets and refund reserved Hero Points."

    def handle(self, *args, **options):
        with get_db_session() as db:
            result = expire_and_refund_tickets(db)
        self.stdout.write(self.style.SUCCESS(
            "QuestLink expiry settlement complete: "
            f"{result['expired']} expired, "
            f"{result['hero_points_refunded']} Hero Points refunded"
        ))
