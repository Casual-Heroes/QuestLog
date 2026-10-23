"""Publish the verified ERR Black Cradle equipment into the live catalog."""

import time

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.views_pages import (
    _err_builder_regulation,
    _variant_scaling_at_level,
)


WEAPONS = {
    'Nox Ritual Dagger': 'Dagger',
    "Asimi's Brand": 'Greatsword',
    'Black Moon Greatsword': 'Colossal Sword',
}

TALISMANS = {
    'Tribal Keepsake': 'Successive attacks restore stamina.',
    "Thread-Puller's Relic": (
        'Massively raises arcane, but decreases status buildup.'
    ),
}


def _catalog_scaling_grade(value):
    grade = str(value or '-').strip().upper()
    return grade[:1] if grade[:1] in {'S', 'A', 'B', 'C', 'D', 'E'} else '-'


class Command(BaseCommand):
    help = 'Sync verified ERR 2.3.4.1 Black Cradle weapons and talismans.'

    def handle(self, *args, **options):
        regulation = _err_builder_regulation()
        now = int(time.time())
        inserted = 0
        updated = 0
        with get_engine().begin() as db:
            for name, weapon_type in WEAPONS.items():
                standard = regulation['weapons'][name]['Standard']
                attack = standard.get('attack', {})
                requirements = standard.get('requirements', {})
                scaling = _variant_scaling_at_level(
                    regulation, standard, 'err', 0,
                )['grades']
                params = {
                    'game': 'err', 'name': name,
                    'weapon_type': weapon_type,
                    'physical_damage': int(attack.get('0', 0)),
                    'magic_damage': int(attack.get('1', 0)),
                    'fire_damage': int(attack.get('2', 0)),
                    'lightning_damage': int(attack.get('3', 0)),
                    'holy_damage': int(attack.get('4', 0)),
                    'weight': float(standard.get('weight', 0)),
                    **{
                        f'{stat}_scaling': _catalog_scaling_grade(
                            scaling.get(stat)
                        )
                        for stat in ('str', 'dex', 'int', 'fai', 'arc')
                    },
                    **{
                        f'{stat}_requirement': int(
                            requirements.get(stat, 0)
                        )
                        for stat in ('str', 'dex', 'int', 'fai', 'arc')
                    },
                    'created_at': now,
                }
                existing = db.execute(text(
                    'SELECT id FROM sl_weapons WHERE game=:game AND name=:name '
                    'ORDER BY id LIMIT 1'
                ), params).scalar()
                if existing:
                    params['id'] = int(existing)
                    db.execute(text("""
                        UPDATE sl_weapons SET
                            weapon_type=:weapon_type,
                            physical_damage=:physical_damage,
                            magic_damage=:magic_damage,
                            fire_damage=:fire_damage,
                            lightning_damage=:lightning_damage,
                            holy_damage=:holy_damage,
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
                            is_somber=1,
                            is_locked_skill=1,
                            location_region='The Black Cradle'
                        WHERE id=:id
                    """), params)
                    updated += 1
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
                            special_ability, is_somber, is_locked_skill,
                            location_region, created_at
                        ) VALUES (
                            :game, :name, :weapon_type,
                            :physical_damage, :magic_damage, :fire_damage,
                            :lightning_damage, :holy_damage, 100, :weight,
                            :str_scaling, :dex_scaling, :int_scaling,
                            :fai_scaling, :arc_scaling,
                            :str_requirement, :dex_requirement,
                            :int_requirement, :fai_requirement,
                            :arc_requirement, '', 1, 1,
                            'The Black Cradle', :created_at
                        )
                    """), params)
                    inserted += 1

            for name, effect in TALISMANS.items():
                current = regulation['talismans'][name]
                params = {
                    'game': 'err', 'name': name, 'effect': effect,
                    'weight': float(current.get('weight', 0)),
                    'created_at': now,
                }
                existing = db.execute(text(
                    'SELECT id FROM sl_talismans '
                    'WHERE game=:game AND name=:name ORDER BY id LIMIT 1'
                ), params).scalar()
                if existing:
                    params['id'] = int(existing)
                    db.execute(text("""
                        UPDATE sl_talismans SET effect=:effect, weight=:weight,
                            location_region='The Black Cradle'
                        WHERE id=:id
                    """), params)
                    updated += 1
                else:
                    db.execute(text("""
                        INSERT INTO sl_talismans (
                            game, name, effect, weight, location_region,
                            created_at
                        ) VALUES (
                            :game, :name, :effect, :weight,
                            'The Black Cradle', :created_at
                        )
                    """), params)
                    inserted += 1

        self.stdout.write(self.style.SUCCESS(
            f'ERR Black Cradle catalog sync complete: {inserted} inserted, '
            f'{updated} updated.'
        ))
