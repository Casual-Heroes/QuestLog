from django.core.management.base import BaseCommand
from app.crimson_desert.player_entities import build_projection


class Command(BaseCommand):
    help = 'Build the pinned R11 player text/relationship projection offline (no database changes).'

    def handle(self, *args, **options):
        for domain, count in build_projection().items():
            self.stdout.write(f'{domain}: {count}')
