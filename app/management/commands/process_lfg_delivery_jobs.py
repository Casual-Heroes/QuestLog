import json

from django.core.management.base import BaseCommand

from app.questlog_web.lfg_delivery import process_lfg_delivery_jobs


class Command(BaseCommand):
    help = "Process queued QuestLog LFG delivery jobs with retry and dead-letter handling."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50)
        parser.add_argument("--group-id", type=int)

    def handle(self, *args, **options):
        result = process_lfg_delivery_jobs(
            limit=options["limit"],
            group_id=options.get("group_id"),
        )
        self.stdout.write(json.dumps(result, sort_keys=True))
