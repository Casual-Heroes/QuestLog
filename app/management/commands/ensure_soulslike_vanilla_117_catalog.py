"""Install player-facing vanilla 1.17 catalog rows missing from older seeds."""

import time

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


_SMOLDERING_SHIELD = {
    'game': 'elden_ring',
    'name': 'Smoldering Shield',
    'weapon_type': 'Small Shield',
    'physical_damage': 58,
    'magic_damage': 0,
    'fire_damage': 37,
    'lightning_damage': 0,
    'holy_damage': 0,
    'critical': 100,
    'weight': 3.0,
    'str_scaling': 'E',
    'dex_scaling': '-',
    'int_scaling': '-',
    'fai_scaling': 'D',
    'arc_scaling': '-',
    'str_requirement': 10,
    'dex_requirement': 9,
    'int_requirement': 0,
    'fai_requirement': 12,
    'arc_requirement': 0,
    'special_ability': 'Shield Bash',
    'special_ability_fp_cost': 10,
    'is_somber': 0,
    'is_locked_skill': 1,
}


class Command(BaseCommand):
    help = 'Ensure new player-facing Elden Ring 1.17 weapons are in sl_weapons.'

    def handle(self, *args, **options):
        row = dict(_SMOLDERING_SHIELD)
        row['created_at'] = int(time.time())
        engine = get_engine()
        with engine.begin() as db:
            existing_id = db.execute(text(
                'SELECT id FROM sl_weapons '
                'WHERE game=:game AND name=:name ORDER BY id LIMIT 1'
            ), row).scalar()
            if existing_id:
                row['id'] = existing_id
                db.execute(text("""
                    UPDATE sl_weapons SET
                        weapon_type=:weapon_type,
                        physical_damage=:physical_damage,
                        magic_damage=:magic_damage,
                        fire_damage=:fire_damage,
                        lightning_damage=:lightning_damage,
                        holy_damage=:holy_damage,
                        critical=:critical,
                        weight=:weight,
                        str_scaling=:str_scaling,
                        dex_scaling=:dex_scaling,
                        int_scaling=:int_scaling,
                        fai_scaling=:fai_scaling,
                        arc_scaling=:arc_scaling,
                        str_requirement=:str_requirement,
                        dex_requirement=:dex_requirement,
                        int_requirement=:int_requirement,
                        fai_requirement=:fai_requirement,
                        arc_requirement=:arc_requirement,
                        special_ability=:special_ability,
                        special_ability_fp_cost=:special_ability_fp_cost,
                        is_somber=:is_somber,
                        is_locked_skill=:is_locked_skill
                    WHERE id=:id
                """), row)
                action = 'updated'
            else:
                db.execute(text("""
                    INSERT INTO sl_weapons (
                        game, name, weapon_type,
                        physical_damage, magic_damage, fire_damage,
                        lightning_damage, holy_damage, critical, weight,
                        str_scaling, dex_scaling, int_scaling,
                        fai_scaling, arc_scaling,
                        str_requirement, dex_requirement, int_requirement,
                        fai_requirement, arc_requirement,
                        special_ability, special_ability_fp_cost,
                        is_somber, is_locked_skill, created_at
                    ) VALUES (
                        :game, :name, :weapon_type,
                        :physical_damage, :magic_damage, :fire_damage,
                        :lightning_damage, :holy_damage, :critical, :weight,
                        :str_scaling, :dex_scaling, :int_scaling,
                        :fai_scaling, :arc_scaling,
                        :str_requirement, :dex_requirement, :int_requirement,
                        :fai_requirement, :arc_requirement,
                        :special_ability, :special_ability_fp_cost,
                        :is_somber, :is_locked_skill, :created_at
                    )
                """), row)
                action = 'inserted'

        self.stdout.write(self.style.SUCCESS(
            f"Smoldering Shield {action} from vanilla 1.17 regulation data."
        ))
