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

    def add_arguments(self, parser):
        parser.add_argument(
            '--game',
            choices=('elden_ring', 'err'),
            help='Limit synchronization to one game.',
        )

    def handle(self, *args, **options):
        changed = 0
        inserted = 0
        renamed = 0
        engine = get_engine()
        with engine.begin() as db:
            releases = (
                ('err', _err_builder_regulation()),
                ('elden_ring', _vanilla_builder_regulation()),
            )
            for game, regulation in releases:
                if options.get('game') and options['game'] != game:
                    continue
                existing_rows = db.execute(text(
                    'SELECT id, name, starting_level, vigor, mind, endurance, '
                    'strength, dexterity, intelligence, faith, arcane '
                    'FROM sl_classes WHERE game=:game ORDER BY id'
                ), {'game': game}).mappings().all()
                unmatched = {int(row['id']): row for row in existing_rows}
                for source in regulation.get('classes', []):
                    params = {
                        'game': game,
                        'name': source['name'],
                        'level': int(source['level']),
                        **{key: int(source[key]) for key in _STAT_KEYS},
                    }
                    expected = (
                        params['level'],
                        *(params[key] for key in _STAT_KEYS),
                    )
                    existing = None
                    if game == 'err':
                        existing = next((
                            row for row in unmatched.values()
                            if (
                                int(row['starting_level']),
                                *(int(row[key]) for key in _STAT_KEYS),
                            ) == expected
                        ), None)
                    if existing is None:
                        existing = next((
                            row for row in unmatched.values()
                            if str(row['name']).casefold()
                            == params['name'].casefold()
                        ), None)
                    if existing:
                        actual = (
                            int(existing['starting_level']),
                            *(int(existing[key]) for key in _STAT_KEYS),
                        )
                        name_changed = existing['name'] != params['name']
                        if actual != expected or name_changed:
                            params['id'] = existing['id']
                            db.execute(text("""
                                UPDATE sl_classes SET
                                    name=:name,
                                    starting_level=:level,
                                    vigor=:vigor, mind=:mind,
                                    endurance=:endurance, strength=:strength,
                                    dexterity=:dexterity,
                                    intelligence=:intelligence,
                                    faith=:faith, arcane=:arcane
                                WHERE id=:id
                            """), params)
                            changed += 1
                            renamed += int(name_changed)
                        unmatched.pop(int(existing['id']), None)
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
            f'{renamed} renamed, {inserted} inserted.'
        ))
