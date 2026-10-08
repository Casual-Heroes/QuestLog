"""Scan unresolved ERR player-style boss source joins without DB writes."""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from app.questlog_web.err_player_style_audit import build_player_style_audit
from app.questlog_web.soulslike_database_release import _soulslike_boss_combat


class Command(BaseCommand):
    help = 'Scan ERR player-style bosses against map and CharaInitParam data.'

    def add_arguments(self, parser):
        parser.add_argument('--param-dir', required=True)
        parser.add_argument(
            '--map-export',
            default=str(
                Path(__file__).resolve().parents[2]
                / 'questlog_web/data/err_map_entities_v2_3_2_2.json'
            ),
        )
        parser.add_argument('--json', action='store_true', dest='as_json')

    def handle(self, *args, **options):
        chara_init = Path(options['param_dir']) / 'CharaInitParam.param.xml'
        map_export = Path(options['map_export'])
        for source in (chara_init, map_export):
            if not source.is_file():
                raise CommandError(f'Missing {source}')
        bosses = _soulslike_boss_combat()['games']['err']['bosses']
        result = build_player_style_audit(bosses, map_export, chara_init)
        if options['as_json']:
            self.stdout.write(json.dumps(result, indent=2, sort_keys=True))
            return
        self.stdout.write(
            f"ERR player-style scan: {result['encounter_count']} profiles; "
            f"{result['chara_init_resolved']} CharaInit joins resolved "
            f"({result['review_required']} require review); "
            f"{result['chara_init_unresolved']} require deeper tracing."
        )
        for row in result['encounters']:
            names = ', '.join(
                candidate.get('chara_init_name') or
                f"row {candidate['chara_init_id']} (unnamed)"
                for candidate in row['candidates'] if candidate['row_found']
            ) or 'no CharaInit row'
            self.stdout.write(
                f"- {row['status']}: {row['boss_key']} -> {names}"
            )
