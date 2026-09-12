"""Synchronize ER and ERR starting classes from their active regulation data."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.views_pages import (
    _err_builder_regulation,
    _vanilla_builder_regulation,
)


_STAT_KEYS = (
    'vigor', 'mind', 'endurance', 'strength',
    'dexterity', 'intelligence', 'faith', 'arcane',
)


class Command(BaseCommand):
    help = 'Sync sl_classes from active vanilla and ERR regulation exports.'

    def handle(self, *args, **options):
        changed = 0
        inserted = 0
        engine = get_engine()
        with engine.begin() as db:
            for game, regulation in (
                ('err', _err_builder_regulation()),
                ('elden_ring', _vanilla_builder_regulation()),
            ):
                for source in regulation.get('classes', []):
                    params = {
                        'game': game,
                        'name': source['name'],
                        'level': int(source['level']),
                        **{key: int(source[key]) for key in _STAT_KEYS},
                    }
                    existing = db.execute(text(
                        'SELECT id, starting_level, vigor, mind, endurance, '
                        'strength, dexterity, intelligence, faith, arcane '
                        'FROM sl_classes WHERE game=:game AND name=:name '
                        'ORDER BY id LIMIT 1'
                    ), params).mappings().first()
                    if existing:
                        expected = (
                            params['level'],
                            *(params[key] for key in _STAT_KEYS),
                        )
                        actual = (
                            int(existing['starting_level']),
                            *(int(existing[key]) for key in _STAT_KEYS),
                        )
                        if actual != expected:
                            params['id'] = existing['id']
                            db.execute(text("""
                                UPDATE sl_classes SET
                                    starting_level=:level,
                                    vigor=:vigor, mind=:mind,
                                    endurance=:endurance, strength=:strength,
                                    dexterity=:dexterity,
                                    intelligence=:intelligence,
                                    faith=:faith, arcane=:arcane
                                WHERE id=:id
                            """), params)
                            changed += 1
                    else:
                        db.execute(text("""
                            INSERT INTO sl_classes (
                                game, name, starting_level,
                                vigor, mind, endurance, strength, dexterity,
                                intelligence, faith, arcane
                            ) VALUES (
                                :game, :name, :level,
                                :vigor, :mind, :endurance, :strength,
                                :dexterity, :intelligence, :faith, :arcane
                            )
                        """), params)
                        inserted += 1

        self.stdout.write(self.style.SUCCESS(
            f'Class regulation sync complete: {changed} corrected, '
            f'{inserted} inserted.'
        ))
