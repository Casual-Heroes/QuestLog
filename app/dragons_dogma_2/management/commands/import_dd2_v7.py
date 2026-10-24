import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from app.dragons_dogma_2.importer import import_authority


class Command(BaseCommand):
    help = "Validate and transactionally import the DD2 V7 R7 map authority."

    def add_arguments(self, parser):
        parser.add_argument("--archive", required=True)
        parser.add_argument("--asset-root")
        parser.add_argument("--activate", action="store_true")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        archive = Path(options["archive"]).resolve()
        if not archive.is_file():
            raise CommandError("The supplied DD2 authority archive does not exist.")
        default_root = (
            Path(settings.BASE_DIR) / "app" / "runtime_data" / "game_wiki"
        )
        asset_root = Path(options.get("asset_root") or default_root).resolve()
        if options["activate"] and options["dry_run"]:
            raise CommandError("--activate and --dry-run cannot be combined.")
        try:
            receipt = import_authority(
                archive, asset_root,
                activate=bool(options["activate"]),
                dry_run=bool(options["dry_run"]),
            )
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(receipt, indent=2, sort_keys=True))
        if receipt.get("dry_run"):
            self.stdout.write(self.style.SUCCESS("DD2 authority dry-run passed."))
        elif receipt.get("activated"):
            self.stdout.write(self.style.SUCCESS("DD2 V7 R7 is active."))
        else:
            self.stdout.write(self.style.WARNING(
                "DD2 V7 R7 was staged but not activated."
            ))
