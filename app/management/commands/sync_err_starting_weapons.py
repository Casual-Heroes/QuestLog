"""Publish named weapons used by active ERR starting classes."""

import time

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.views_pages import (
    _err_builder_regulation,
    _variant_scaling_at_level,
)


WEAPON_PRESENTATION = {
    'Idus Sword': {
        'weapon_type': 'Light Greatsword',
        'special_ability': 'Impaling Thrust',
    },
    'Silver Grooved Shield': {
        'weapon_type': 'Medium Shield',
        'special_ability': 'No Skill',
    },
    'Hefty Scimitar': {
        'weapon_type': 'Curved Greatsword',
        'special_ability': 'Spinning Slash',
    },
}


def _catalog_scaling_grade(value):
    """Fit detailed calculator grades into the catalog's CHAR(1) columns."""
    grade = str(value or '-').strip().upper()
    return grade[:1] if grade[:1] in {'S', 'A', 'B', 'C', 'D', 'E'} else '-'


class Command(BaseCommand):
    help = 'Sync the named active ERR class starting weapons.'

    def handle(self, *args, **options):
        regulation = _err_builder_regulation()
        inserted = 0
        updated = 0
        with get_engine().begin() as db:
            for name, presentation in WEAPON_PRESENTATION.items():
                standard = regulation['weapons'][name]['Standard']
                attack = standard.get('attack', {})
                requirements = standard.get('requirements', {})
                scaling = _variant_scaling_at_level(
                    regulation, standard, 'err', 0,
                )['grades']
                params = {
                    'game': 'err',
                    'name': name,
                    'weapon_type': presentation['weapon_type'],
                    'physical_damage': int(attack.get('0', 0)),
                    'magic_damage': int(attack.get('1', 0)),
                    'fire_damage': int(attack.get('2', 0)),
                    'lightning_damage': int(attack.get('3', 0)),
                    'holy_damage': int(attack.get('4', 0)),
                    'weight': float(standard.get('weight', 0)),
                    'str_scaling': _catalog_scaling_grade(scaling.get('str')),
                    'dex_scaling': _catalog_scaling_grade(scaling.get('dex')),
                    'int_scaling': _catalog_scaling_grade(scaling.get('int')),
                    'fai_scaling': _catalog_scaling_grade(scaling.get('fai')),
                    'arc_scaling': _catalog_scaling_grade(scaling.get('arc')),
                    'str_requirement': int(requirements.get('str', 0)),
                    'dex_requirement': int(requirements.get('dex', 0)),
                    'int_requirement': int(requirements.get('int', 0)),
                    'fai_requirement': int(requirements.get('fai', 0)),
                    'arc_requirement': int(requirements.get('arc', 0)),
                    'special_ability': presentation['special_ability'],
                    'created_at': int(time.time()),
                }
                existing = db.execute(text(
                    'SELECT id FROM sl_weapons '
                    'WHERE game=:game AND name=:name ORDER BY id LIMIT 1'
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
                            special_ability=:special_ability,
                            is_somber=0,
                            is_locked_skill=0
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
                            created_at
                        ) VALUES (
                            :game, :name, :weapon_type,
                            :physical_damage, :magic_damage, :fire_damage,
                            :lightning_damage, :holy_damage, 100, :weight,
                            :str_scaling, :dex_scaling, :int_scaling,
                            :fai_scaling, :arc_scaling,
                            :str_requirement, :dex_requirement,
                            :int_requirement, :fai_requirement,
                            :arc_requirement, :special_ability, 0, 0,
                            :created_at
                        )
                    """), params)
                    inserted += 1

        self.stdout.write(self.style.SUCCESS(
            f'ERR starting weapon sync complete: {inserted} inserted, '
            f'{updated} updated.'
        ))
