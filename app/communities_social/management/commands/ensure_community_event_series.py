from django.core.management.base import BaseCommand

from app.communities_social.event_series import EventSeries
from app.db import get_engine


class Command(BaseCommand):
    help = 'Create the additive Community recurring event settings table.'

    def handle(self, *args, **options):
        EventSeries.__table__.create(get_engine(), checkfirst=True)
        self.stdout.write(self.style.SUCCESS('Community event series schema is ready.'))
