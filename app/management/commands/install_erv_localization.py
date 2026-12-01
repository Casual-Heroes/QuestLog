"""Stage or activate checksum-pinned Vins text without restarting services."""
import json
from django.core.management.base import BaseCommand, CommandError
from app.elden_ring_vins.localization import install


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument('archive')
        parser.add_argument('--bank-dir')
        parser.add_argument('--activate', action='store_true')

    def handle(self, *args, **options):
        try:
            result = install(options['archive'], bank_dir=options['bank_dir'], activate=options['activate'])
        except (ValueError, OSError, KeyError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
