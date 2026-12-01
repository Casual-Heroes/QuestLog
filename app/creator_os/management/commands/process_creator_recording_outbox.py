from django.core.management.base import BaseCommand
from app.db import get_engine
from app.creator_os.recording import deliver_outbox
from app.creator_os.recording_views import _sync_creator_moments


class Command(BaseCommand):
    help = 'Retry up to 25 durable recording inbox projections without blocking capture.'

    def handle(self, *args, **options):
        with get_engine().begin() as db:
            count = deliver_outbox(db, _sync_creator_moments)
        self.stdout.write(f'Delivered {count} recording inbox projections.')
