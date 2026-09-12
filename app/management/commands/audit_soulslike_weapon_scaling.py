"""Audit every ER/ERR weapon variant against the generated regulation exports."""

import json
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.views_pages import (
    _builder_name_key,
    _err_builder_regulation,
    _scaling_tiers_payload,
    _vanilla_builder_regulation,
    _variant_scaling_at_level,
)


_NON_WEAPON_CATALOG_ROWS = {'unarmed'}


class Command(BaseCommand):
    help = (
        'Validate every vanilla/ERR weapon affinity and upgrade scaling value, '
        'and report catalog names that are not backed by the regulation export.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true', dest='as_json')
        parser.add_argument(
            '--strict', action='store_true',
            help='Exit non-zero when catalog coverage or regulation data is invalid.',
        )

    def handle(self, *args, **options):
        result = {}
        engine = get_engine()
        with engine.connect() as db:
            for game, regulation in (
                ('elden_ring', _vanilla_builder_regulation()),
                ('err', _err_builder_regulation()),
            ):
                weapons = regulation.get('weapons', {})
                grade_counts = Counter()
                invalid = []
                variants_checked = 0
                upgrade_rows_checked = 0

                for weapon_name, variants in weapons.items():
                    for affinity, variant in variants.items():
                        variants_checked += 1
                        reinforce_id = str(variant.get('reinforce_type_id'))
                        if reinforce_id not in regulation.get('reinforce', {}):
                            invalid.append({
                                'weapon': weapon_name,
                                'affinity': affinity,
                                'error': f'missing reinforce profile {reinforce_id}',
                            })
                            continue
                        max_level = int(variant.get('max_upgrade', 0) or 0)
                        for level in range(max_level + 1):
                            row = _variant_scaling_at_level(
                                regulation, variant, game, level
                            )
                            upgrade_rows_checked += 1
                            grade_counts.update(row['grades'].values())
                            for stat, value in row['values'].items():
                                if value < 0:
                                    invalid.append({
                                        'weapon': weapon_name,
                                        'affinity': affinity,
                                        'level': level,
                                        'stat': stat,
                                        'value': value,
                                        'error': 'negative scaling coefficient',
                                    })

                catalog_names = db.execute(text(
                    'SELECT name FROM sl_weapons WHERE game=:game ORDER BY name'
                ), {'game': game}).scalars().all()
                regulation_keys = {
                    _builder_name_key(name): name for name in weapons
                }
                catalog_keys = {
                    _builder_name_key(name): name for name in catalog_names
                }
                missing_regulation = sorted(
                    catalog_keys[key]
                    for key in catalog_keys.keys() - regulation_keys.keys()
                    if key not in _NON_WEAPON_CATALOG_ROWS
                )
                missing_catalog = sorted(
                    regulation_keys[key]
                    for key in regulation_keys.keys() - catalog_keys.keys()
                    if key not in _NON_WEAPON_CATALOG_ROWS
                )

                result[game] = {
                    'weapons_checked': len(weapons),
                    'variants_checked': variants_checked,
                    'upgrade_rows_checked': upgrade_rows_checked,
                    'scaling_tiers': _scaling_tiers_payload(game),
                    'grade_counts': dict(sorted(grade_counts.items())),
                    'invalid_scaling': invalid,
                    'catalog_without_regulation': missing_regulation,
                    'regulation_without_catalog': missing_catalog,
                }

        meteoric = _err_builder_regulation()['weapons'][
            'Meteoric Ore Blade'
        ]['Standard']
        meteoric_scaling = _variant_scaling_at_level(
            _err_builder_regulation(), meteoric, 'err', 0
        )
        result['known_check'] = {
            'weapon': 'Meteoric Ore Blade',
            'values': meteoric_scaling['values'],
            'grades': meteoric_scaling['grades'],
        }

        if options['as_json']:
            self.stdout.write(json.dumps(result, indent=2, sort_keys=True))
        else:
            for game in ('elden_ring', 'err'):
                audit = result[game]
                self.stdout.write(
                    f"{game}: {audit['weapons_checked']} weapons, "
                    f"{audit['variants_checked']} variants, "
                    f"{audit['upgrade_rows_checked']} upgrade rows"
                )
                self.stdout.write(
                    f"  invalid={len(audit['invalid_scaling'])}, "
                    f"catalog_without_regulation={len(audit['catalog_without_regulation'])}, "
                    f"regulation_without_catalog={len(audit['regulation_without_catalog'])}"
                )
            self.stdout.write(
                'Meteoric Ore Blade: '
                f"{meteoric_scaling['values']} -> {meteoric_scaling['grades']}"
            )

        blocking = any(
            result[game]['invalid_scaling'] or
            result[game]['catalog_without_regulation']
            for game in ('elden_ring', 'err')
        )
        if options['strict'] and blocking:
            raise CommandError('Weapon scaling audit found blocking coverage issues.')
