from django.core.management.base import BaseCommand
from app.db import get_engine
from app.creator_os.recording import prune_history


class Command(BaseCommand):
    help = 'Prune a bounded batch of 180-day recording audit/finished-session receipts; preserve recordings and outbox.'

    def handle(self, *args, **options):
        with get_engine().begin() as db:
            result = prune_history(db)
        self.stdout.write(str(result))
