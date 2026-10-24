"""Synchronize Elden Ring 1.17 starting classes without replacing saved IDs."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.views_pages import _vanilla_builder_regulation


class Command(BaseCommand):
    help = 'Insert/update Elden Ring 1.17 classes from the active regulation bundle.'

    def handle(self, *args, **options):
        classes = _vanilla_builder_regulation()['classes']
        inserted = 0
        updated = 0
        engine = get_engine()
        with engine.begin() as db:
            for value in classes:
                params = {
                    'game': 'elden_ring',
                    'name': value['name'],
                    'level': value['level'],
                    **{
                        key: value[key]
                        for key in (
                            'vigor', 'mind', 'endurance', 'strength',
                            'dexterity', 'intelligence', 'faith', 'arcane',
                        )
                    },
                }
                existing = db.execute(text(
                    'SELECT id FROM sl_classes '
                    'WHERE game=:game AND name=:name LIMIT 1'
                ), params).scalar()
                if existing:
                    db.execute(text(
                        'UPDATE sl_classes SET starting_level=:level, '
                        'vigor=:vigor, mind=:mind, endurance=:endurance, '
                        'strength=:strength, dexterity=:dexterity, '
                        'intelligence=:intelligence, faith=:faith, arcane=:arcane '
                        'WHERE id=:id'
                    ), {**params, 'id': existing})
                    updated += 1
                else:
                    db.execute(text(
                        'INSERT INTO sl_classes '
                        '(game, name, starting_level, vigor, mind, endurance, '
                        'strength, dexterity, intelligence, faith, arcane) VALUES '
                        '(:game, :name, :level, :vigor, :mind, :endurance, '
                        ':strength, :dexterity, :intelligence, :faith, :arcane)'
                    ), params)
                    inserted += 1
        self.stdout.write(self.style.SUCCESS(
            f'Elden Ring 1.17 classes synchronized: {inserted} inserted, '
            f'{updated} updated.'
        ))
