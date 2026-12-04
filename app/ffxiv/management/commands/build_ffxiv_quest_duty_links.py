"""Build quest-to-duty links from the pinned English FFXIV sheets."""
import csv
import hashlib
import io
import re
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from django.core.management.base import BaseCommand, CommandError

from questlog_ffxiv_journeys.duty_catalog import DUTY_CATEGORIES
from .build_ffxiv_quest_catalog import ARCHIVE_SHA256

DUTY_SHEET_SHA256 = '55fd8f64a9eef3d6443c5e5d6000ed0545bcd26aa686a9d403a784d74ce67dfa'
DUTY_KINDS = {'Alliance raids': 'alliance-raid', 'Dungeons': 'dungeon',
              'Raids': 'raid', 'Trials': 'trial'}
SCRIPT_DUTY = re.compile(r'QuestParams\[\d+\]\.ScriptInstruction\Z')
SCRIPT_REFERENCE = re.compile(r'INSTANCEDUNGEON\d+\Z')


def build_links(quests, duties):
    kinds = {str(key): DUTY_KINDS[label]
             for label, keys in DUTY_CATEGORIES.items() for key in keys}
    by_instance = defaultdict(list)
    for duty in duties:
        if duty['ContentLinkType'] == '1' and duty['Content'] != '0':
            by_instance[duty['Content']].append(duty)
    for quest in quests:
        if not quest['Name'].strip() or not quest['Id'].strip():
            continue
        unlock = quest['InstanceContentUnlock']
        related = {quest[f'InstanceContent[{slot}]'] for slot in range(3)}
        related.update(quest[key.replace('ScriptInstruction', 'ScriptArg')]
                       for key, value in quest.items()
                       if SCRIPT_DUTY.fullmatch(key) and SCRIPT_REFERENCE.fullmatch(value))
        for instance in sorted((related | {unlock}) - {'0', ''}, key=int):
            matches = by_instance.get(instance, [])
            if len(matches) != 1:
                continue
            duty = matches[0]
            kind = kinds.get(duty['#'])
            if kind and duty['Name'].strip():
                yield (int(quest['#']), int(duty['#']), kind,
                       'unlock' if instance == unlock else 'related', duty['Name'].strip())


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('quest_archive', type=Path)
        parser.add_argument('duty_sheet', type=Path)
        parser.add_argument('output', type=Path)

    def handle(self, *args, quest_archive, duty_sheet, output, **options):
        for path, expected in ((quest_archive, ARCHIVE_SHA256), (duty_sheet, DUTY_SHEET_SHA256)):
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                    raise CommandError(f'Unexpected source digest for {path.name}.')
        with (ZipFile(quest_archive) as archive, archive.open('Quest.csv') as quest_file,
              duty_sheet.open(encoding='utf-8-sig', newline='') as duty_file):
            rows = sorted(build_links(csv.DictReader(io.TextIOWrapper(quest_file, encoding='utf-8-sig')),
                                      csv.DictReader(duty_file)))
        with output.open('x', encoding='utf-8', newline='') as target:
            target.write(ARCHIVE_SHA256 + '\n')
            writer = csv.writer(target, delimiter='\t', lineterminator='\n')
            writer.writerow(('quest_id', 'duty_id', 'kind', 'relationship', 'name'))
            writer.writerows(rows)
        self.stdout.write(f'Wrote {len(rows)} quest-to-duty links.')
