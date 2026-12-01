"""Refresh the QuestLog relic-series index from the FFXIV Collect catalog."""

import json
from collections import defaultdict
from pathlib import Path

import requests
from django.core.management.base import BaseCommand, CommandError

from app.ffxiv import item_catalog


SOURCE = 'https://ffxivcollect.com/api/relics'
SERIES_KEYS = {
    'A Relic Reborn': 'zodiac', 'Anima Weapons': 'anima',
    'Eureka Weapons': 'eureka', 'Resistance Weapons': 'resistance',
    'Manderville Weapons': 'manderville', 'Phantom Weapons': 'phantom',
}
# Offhands are often omitted by the collection catalog because they share the
# same acquisition as the weapon. Keys are the matching main-hand series.
OFFHANDS = {
    'A Relic Reborn': [2306, 6266, 7833, 7843, 7872, 8658, 9500, 10063],
    'Anima Weapons': [13624, 13610, 13236, 14883, 15236, 15250, 15264, 16063],
    'Eureka Weapons': [21957, 21973, 21989, 22005, 22940, 22956, 22972, 24054,
                       24070, 24086, 24658, 24674, 24690, 24706, 24722],
    'Resistance Weapons': [30245, 30784, 30802, 32668, 32686, 33479],
    'Manderville Weapons': [38419, 39163, 39939, 40951],
    'Phantom Weapons': [47890, 47027, 50053, 50999, 51021],
}
ARMOR_SERIES = {
    (4, 1): 'Eureka Job Armor',
    (4, 2): 'Eureka Job Armor +1',
    (4, 3): 'Eureka Job Armor +2',
    (4, 4): 'Eureka Anemos Armor',
    (4, 5): 'Elemental Armor',
    (4, 6): 'Elemental Armor +1',
    (4, 7): 'Elemental Armor +2',
}


def _is_relic_series(name, category, expansion, order):
    if category == 'weapons':
        return name in SERIES_KEYS
    return category == 'armor' and ARMOR_SERIES.get((expansion, order)) == name


class Command(BaseCommand):
    help = 'Generate a relic-series JSON candidate from the public catalog and local item database.'

    def add_arguments(self, parser):
        parser.add_argument('output', type=Path)

    def handle(self, *args, **options):
        response = requests.get(SOURCE, timeout=20, headers={'User-Agent': 'QuestLog-CH/1.0'})
        response.raise_for_status()
        feed = response.json()
        rows = feed['results']
        if len(rows) < 2251 or len(rows) != feed['count'] or len({row['id'] for row in rows}) != len(rows):
            raise CommandError('The provider returned an incomplete or duplicated relic catalog.')

        groups = {}
        for row in sorted(rows, key=lambda row: row['order']):
            info = row['type']
            name, category = info['name'], info['category']
            expansion = info['expansion']
            if not _is_relic_series(name, category, expansion, info['order']):
                continue
            key = SERIES_KEYS.get(name, f"{category}-{info['expansion'] or 0}-{info['order']}")
            group = groups.setdefault(key, {
                'name': 'Zodiac Weapons' if key == 'zodiac' else name,
                'category': category,
                'expansion': expansion,
                'items': [],
            })
            group['items'].append(row['id'])

        with item_catalog.open_catalog() as db:
            patch = item_catalog.catalog_source(db)['patch']
            for key, group in groups.items():
                if group['category'] == 'weapons':
                    by_job = defaultdict(list)
                    for item_id in group['items']:
                        item = item_catalog.get_item(db, item_id)
                        if not item or len(item['jobs'].split()) != 1:
                            raise CommandError(f'No exact single-job item match for {item_id}.')
                        by_job[item['jobs']].append([item_id])
                    if key == 'eureka':
                        for item_id in range(17817, 17832):
                            by_job[item_catalog.get_item(db, item_id)['jobs']].insert(0, [item_id])
                    original_name = 'A Relic Reborn' if key == 'zodiac' else group['name']
                    shields = OFFHANDS.get(original_name, ())
                    if key == 'eureka':
                        shields = [17832, *shields]
                    if shields and len(shields) != len(by_job['PLD']):
                        raise CommandError(f'The offhand stage count changed for {group["name"]}.')
                    for stage, shield in zip(by_job.get('PLD', ()), shields):
                        offhand = item_catalog.get_item(db, shield)
                        main_hand = item_catalog.get_item(db, stage[0])
                        if not offhand or offhand['item_level'] != main_hand['item_level'] or offhand['category'] != 'Shield':
                            raise CommandError(f'Offhand {shield} does not match reward {stage[0]}.')
                        stage.append(shield)
                    group['jobs'] = dict(by_job)
                    del group['items']
                else:
                    group['items'] = list(dict.fromkeys([*group['items'], *OFFHANDS.get(group['name'], [])]))

            all_ids = {
                item_id for group in groups.values()
                for item_id in (
                    group['items'] if 'items' in group
                    else [item for stages in group['jobs'].values() for stage in stages for item in stage]
                )
            }
            missing = [item_id for item_id in sorted(all_ids) if not item_catalog.get_item(db, item_id)]
            if missing:
                raise CommandError(f'Missing item catalog records: {missing}')
            if item_catalog.catalog_source(db).get('shop_price_provider'):
                for item_id in sorted(all_ids):
                    for offer in item_catalog.shop_offers(db, item_id):
                        if not offer.get('historical') and all(
                            cost['name'].startswith('Allagan Tomestone of ') for cost in offer['costs']
                        ):
                            raise CommandError(f'Item {item_id} is sold outright for tomestones.')

        baseline = Path(__file__).resolve().parents[2] / 'relic_series.json'
        if baseline.is_file():
            for key, previous in json.loads(baseline.read_text(encoding='utf-8'))['series'].items():
                current = groups.get(key, {})
                if not current and (
                    previous['category'] in {'related', 'tools'}
                    or key.startswith(('armor-5-', 'armor-7-'))
                    or key == 'armor-4-antiquated'
                    or previous['name'] in {'Exquisite Weapons', 'Figmental Weapons', 'Idealized Armor',
                                            "Blade's Armor"}
                ):
                    continue  # Excluded collections retain their saved database rows.
                if not set(previous.get('items', ())).issubset(current.get('items', ())):
                    raise CommandError(f'Saved collection entries would disappear from {key}.')
                for job, stages in previous.get('jobs', {}).items():
                    if current.get('jobs', {}).get(job, [])[:len(stages)] != stages:
                        raise CommandError(f'Saved stage positions would change for {key}/{job}.')
        metadata = {'source': SOURCE, 'patch': patch, 'provider_count': len(rows)}
        group_lines = [f'    {json.dumps(key)}: {json.dumps(group)}' for key, group in sorted(groups.items())]
        options['output'].write_text(
            json.dumps(metadata, indent=2).removesuffix('\n}') + ',\n  "series": {\n'
            + ',\n'.join(group_lines) + '\n  }\n}\n', encoding='utf-8',
        )
        self.stdout.write(f'Indexed {len(groups)} series and {len(all_ids)} item records for patch {patch}.')
