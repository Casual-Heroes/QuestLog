"""Install player-facing vanilla 1.17 catalog rows missing from older seeds."""

import json
import time
from pathlib import Path

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


_WEAPONS = [
    {
        'name': 'Smoldering Shield', 'weapon_type': 'Small Shield',
        'physical_damage': 58, 'magic_damage': 0, 'fire_damage': 37,
        'lightning_damage': 0, 'holy_damage': 0, 'critical': 100,
        'weight': 3.0, 'str_scaling': 'E', 'dex_scaling': '-',
        'int_scaling': '-', 'fai_scaling': 'D', 'arc_scaling': '-',
        'str_requirement': 10, 'dex_requirement': 9, 'int_requirement': 0,
        'fai_requirement': 12, 'arc_requirement': 0,
        'special_ability': 'Shield Bash', 'special_ability_fp_cost': 10,
        'is_somber': 0, 'is_locked_skill': 1,
    },
    {
        'name': 'Idus Sword', 'weapon_type': 'Light Greatsword',
        'physical_damage': 124, 'magic_damage': 0, 'fire_damage': 0,
        'lightning_damage': 0, 'holy_damage': 0, 'critical': 100,
        'weight': 7.0, 'str_scaling': 'D', 'dex_scaling': 'D',
        'int_scaling': '-', 'fai_scaling': '-', 'arc_scaling': '-',
        'str_requirement': 10, 'dex_requirement': 15, 'int_requirement': 0,
        'fai_requirement': 0, 'arc_requirement': 0,
        'special_ability': 'Impaling Thrust', 'special_ability_fp_cost': 9,
        'is_somber': 0, 'is_locked_skill': 0,
    },
    {
        'name': 'Silver Grooved Shield', 'weapon_type': 'Small Shield',
        'physical_damage': 61, 'magic_damage': 0, 'fire_damage': 0,
        'lightning_damage': 0, 'holy_damage': 0, 'critical': 100,
        'weight': 3.0, 'str_scaling': 'D', 'dex_scaling': '-',
        'int_scaling': '-', 'fai_scaling': '-', 'arc_scaling': '-',
        'str_requirement': 9, 'dex_requirement': 12, 'int_requirement': 0,
        'fai_requirement': 0, 'arc_requirement': 0,
        'special_ability': 'No Skill', 'special_ability_fp_cost': 0,
        'is_somber': 0, 'is_locked_skill': 0,
    },
    {
        'name': 'Hefty Scimitar', 'weapon_type': 'Curved Greatsword',
        'physical_damage': 135, 'magic_damage': 0, 'fire_damage': 0,
        'lightning_damage': 0, 'holy_damage': 0, 'critical': 100,
        'weight': 9.5, 'str_scaling': 'D', 'dex_scaling': 'D',
        'int_scaling': '-', 'fai_scaling': '-', 'arc_scaling': '-',
        'str_requirement': 13, 'dex_requirement': 11, 'int_requirement': 0,
        'fai_requirement': 0, 'arc_requirement': 0,
        'special_ability': 'Spinning Slash', 'special_ability_fp_cost': 6,
        'is_somber': 0, 'is_locked_skill': 0,
    },
]


_ARMOR_NAMES = (
    'Silver Grooved Armor',
    'Silver Grooved Gauntlets',
    'Silver Grooved Greaves',
    'Silver Grooved Helm',
    'Steel Armor',
    'Steel Gauntlets',
    'Steel Greaves',
    'Steel Helm',
)


_COLUMNS = (
    'weapon_type', 'physical_damage', 'magic_damage', 'fire_damage',
    'lightning_damage', 'holy_damage', 'critical', 'weight', 'str_scaling',
    'dex_scaling', 'int_scaling', 'fai_scaling', 'arc_scaling',
    'str_requirement', 'dex_requirement', 'int_requirement',
    'fai_requirement', 'arc_requirement', 'special_ability',
    'special_ability_fp_cost', 'is_somber', 'is_locked_skill',
)


class Command(BaseCommand):
    help = 'Ensure new player-facing Elden Ring 1.17 equipment has stable catalog IDs.'

    def handle(self, *args, **options):
        engine = get_engine()
        actions = []
        regulation_path = (
            Path(__file__).resolve().parents[2]
            / 'questlog_web/data/vanilla_builder_regulation_v1_17.json'
        )
        regulation = json.loads(regulation_path.read_text(encoding='utf-8'))
        with engine.begin() as db:
            for source in _WEAPONS:
                row = {'game': 'elden_ring', 'created_at': int(time.time()), **source}
                existing_id = db.execute(text(
                    'SELECT id FROM sl_weapons '
                    'WHERE game=:game AND name=:name ORDER BY id LIMIT 1'
                ), row).scalar()
                assignments = ', '.join(f'{column}=:{column}' for column in _COLUMNS)
                if existing_id:
                    row['id'] = existing_id
                    db.execute(text(
                        f'UPDATE sl_weapons SET {assignments} WHERE id=:id'
                    ), row)
                    action = 'updated'
                else:
                    columns = ('game', 'name', *_COLUMNS, 'created_at')
                    db.execute(text(
                        f"INSERT INTO sl_weapons ({', '.join(columns)}) "
                        f"VALUES ({', '.join(':' + value for value in columns)})"
                    ), row)
                    action = 'inserted'
                actions.append(f"{row['name']} {action}")

            for name in _ARMOR_NAMES:
                source = regulation['armor'][name]
                defense = source.get('defense') or {}
                row = {
                    'game': 'elden_ring',
                    'name': name,
                    'armor_type': source.get('type') or 'set',
                    'weight': round(float(source.get('weight') or 0), 1),
                    'physical_defense': defense.get('phy') or 0,
                    'magic_defense': defense.get('mag') or 0,
                    'fire_defense': defense.get('fir') or 0,
                    'lightning_defense': defense.get('lit') or 0,
                    'holy_defense': defense.get('hol') or 0,
                    'poise': source.get('poise') or 0,
                    'created_at': int(time.time()),
                }
                existing_id = db.execute(text(
                    'SELECT id FROM sl_armor '
                    'WHERE game=:game AND name=:name ORDER BY id LIMIT 1'
                ), row).scalar()
                armor_columns = (
                    'armor_type', 'weight', 'physical_defense',
                    'magic_defense', 'fire_defense', 'lightning_defense',
                    'holy_defense', 'poise',
                )
                assignments = ', '.join(
                    f'{column}=:{column}' for column in armor_columns
                )
                if existing_id:
                    row['id'] = existing_id
                    db.execute(text(
                        f'UPDATE sl_armor SET {assignments} WHERE id=:id'
                    ), row)
                    action = 'updated'
                else:
                    columns = ('game', 'name', *armor_columns, 'created_at')
                    db.execute(text(
                        f"INSERT INTO sl_armor ({', '.join(columns)}) "
                        f"VALUES ({', '.join(':' + value for value in columns)})"
                    ), row)
                    action = 'inserted'
                actions.append(f'{name} {action}')

        self.stdout.write(self.style.SUCCESS(
            '; '.join(actions) + ' from vanilla 1.17.1 regulation data.'
        ))
