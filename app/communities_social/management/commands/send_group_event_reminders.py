from time import time

from django.core.management.base import BaseCommand, CommandError

from app.communities_social.group_access import schema_ready
from app.communities_social.group_alerts import queue_due_reminders
from app.db import get_db_session


class Command(BaseCommand):
    help = 'Queue in-site reminders for upcoming Community and Gamer Hub events.'

    def handle(self, *args, **options):
        with get_db_session() as db:
            if not schema_ready(db):
                raise CommandError('Group access schema has not been installed.')
            count = queue_due_reminders(db, int(time()))
        self.stdout.write(f'{count} event reminders queued.')
