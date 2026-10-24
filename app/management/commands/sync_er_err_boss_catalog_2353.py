"""Promote the verified ER/ERR boss identity handoff without losing journeys.

The source archives are retained in the EldenTracker handoff directory.  This
command records their validated hashes here and applies only identity/addition
changes; existing site-enriched locations for unchanged keys are preserved.
"""

import json

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine


SOURCE_HASHES = {
    'err_2_3_5_3_boss_catalog_site_handoff.zip': (
        'de040f3fea35a7da8caaf849b697b8762ec9c5e2244b331ba9159caef2740c42'
    ),
    'er_err_cemetery_shade_boss_patch.zip': (
        '0d48a62f4c703ee6aa838f2596b9d2c7a18150f78b57574df5e74c26d5dc1fdc'
    ),
}


def _row(key, name, location, region, tier, sort_order):
    return {
        'key': key, 'name': name, 'location': location, 'region': region,
        'tier': tier, 'sort_order': sort_order,
    }


COMMON_ALIASES = (
    (
        'Cemetery Shade (Liurnia of the Lakes)',
        _row(
            'Cemetery Shade (Black Knife Catacombs)', 'Cemetery Shade',
            'Black Knife Catacombs', 'Liurnia of the Lakes', 'enemy', None,
        ),
    ),
    (
        'Alecto, Black Knife Ringleader (Black Knife Catacombs)',
        _row(
            "Alecto, Black Knife Ringleader (Ringleader's Evergaol)",
            'Alecto, Black Knife Ringleader', "Ringleader's Evergaol",
            'Liurnia of the Lakes', 'legend', None,
        ),
    ),
    (
        'Roundtable Knight Vyke (Mountaintops of the Giants)',
        _row(
            "Roundtable Knight Vyke (Lord Contender's Evergaol)",
            'Roundtable Knight Vyke', "Lord Contender's Evergaol",
            'Mountaintops of the Giants', 'great_enemy', None,
        ),
    ),
)

ERR_ALIASES = (
    (
        'Astel, Stars of Darkness (Yelough Anix Tunnel)',
        _row(
            'Gaping Jaw (Yelough Anix Tunnel)', 'Gaping Jaw',
            'Yelough Anix Tunnel', 'Consecrated Snowfield', 'legend', 159,
        ),
    ),
)

ERR_ADDITIONS = (
    _row(
        'Alabaster Lord (East of the Church of the Plague)',
        'Alabaster Lord', 'East of the Church of the Plague', 'Caelid',
        'great_enemy', 237,
    ),
    _row(
        'Leonine Misbegotten (War-Dead Catacombs)',
        'Leonine Misbegotten', 'War-Dead Catacombs', 'Caelid',
        'great_enemy', 238,
    ),
    _row(
        'Crazed Duelist (Serpentine Depths)', 'Crazed Duelist',
        'Serpentine Depths', 'Mt. Gelmir', 'great_enemy', 249,
    ),
    _row(
        'Frenzied Flame Troll (Serpentine Depths)', 'Frenzied Flame Troll',
        'Serpentine Depths', 'Mt. Gelmir', 'great_enemy', 250,
    ),
    _row(
        'Asimi, the Sovereign Eternal (Eternal City of the Black Cradle)',
        'Asimi, the Sovereign Eternal', 'Eternal City of the Black Cradle',
        'The Black Cradle', 'legend', 251,
    ),
)

SORT_ORDERS = {
    'err': {
        'Cemetery Shade (Black Knife Catacombs)': 57,
        "Alecto, Black Knife Ringleader (Ringleader's Evergaol)": 47,
        "Roundtable Knight Vyke (Lord Contender's Evergaol)": 151,
    },
    'vanilla': {
        'Cemetery Shade (Black Knife Catacombs)': 60,
        "Alecto, Black Knife Ringleader (Ringleader's Evergaol)": 50,
        "Roundtable Knight Vyke (Lord Contender's Evergaol)": 156,
    },
}

EXPECTED_COUNTS = {'err': 252, 'vanilla': 236}


def _mode_aliases(mode):
    return COMMON_ALIASES + (ERR_ALIASES if mode == 'err' else ())


def _canonical_rows(mode):
    rows = []
    for _, source in _mode_aliases(mode):
        row = dict(source)
        if row['sort_order'] is None:
            row['sort_order'] = SORT_ORDERS[mode][row['key']]
        rows.append(row)
    if mode == 'err':
        rows.extend(dict(row) for row in ERR_ADDITIONS)
    return rows


def _merge_session_identity(db, mode, old_key, row):
    params = {'mode': mode, 'old': old_key, 'new': row['key'], **row}
    # Merge the rare case where a supplemental row and the old registry row
    # coexist in one journey.  A clear on either identity remains a clear, and
    # the first known clear timestamp remains the historical timestamp.
    db.execute(text("""
        UPDATE sl_session_bosses target
        JOIN sl_session_bosses legacy
          ON legacy.session_id=target.session_id
         AND legacy.boss_key=:old
        SET target.is_defeated=GREATEST(
                COALESCE(target.is_defeated,0), COALESCE(legacy.is_defeated,0)
            ),
            target.defeated_at=CASE
                WHEN target.defeated_at IS NULL THEN legacy.defeated_at
                WHEN legacy.defeated_at IS NULL THEN target.defeated_at
                ELSE LEAST(target.defeated_at, legacy.defeated_at)
            END,
            target.boss_name=:name, target.location=:location,
            target.region=:region, target.tier=:tier,
            target.display_order=:display_order
        WHERE target.game='elden_ring' AND target.game_mode=:mode
          AND target.boss_key=:new
    """), {**params, 'display_order': row['sort_order'] + 1})
    db.execute(text("""
        DELETE legacy FROM sl_session_bosses legacy
        JOIN sl_session_bosses target
          ON target.session_id=legacy.session_id AND target.boss_key=:new
        WHERE legacy.game='elden_ring' AND legacy.game_mode=:mode
          AND legacy.boss_key=:old
    """), params)
    db.execute(text("""
        UPDATE sl_session_bosses
        SET boss_key=:new, boss_name=:name, location=:location,
            region=:region, tier=:tier, display_order=:display_order
        WHERE game='elden_ring' AND game_mode=:mode AND boss_key=:old
    """), {**params, 'display_order': row['sort_order'] + 1})

    db.execute(text("""
        UPDATE sl_death_events deaths
        JOIN sl_collection_sessions journey ON journey.id=deaths.session_id
        SET deaths.boss_key=:new, deaths.boss_name=:name
        WHERE journey.game='elden_ring' AND journey.game_mode=:mode
          AND deaths.boss_key=:old
    """), params)
    db.execute(text("""
        UPDATE sl_collection_sessions
        SET last_attempted_boss_key=:new, last_attempted_boss=:name
        WHERE game='elden_ring' AND game_mode=:mode
          AND last_attempted_boss_key=:old
    """), params)


def _upsert_registry(db, mode, row):
    params = {'mode': mode, **row}
    db.execute(text("""
        INSERT INTO sl_boss_registry
            (game, game_mode, boss_key, boss_name, location, region, tier,
             sort_order)
        VALUES
            ('elden_ring', :mode, :key, :name, :location, :region, :tier,
             :sort_order)
        ON DUPLICATE KEY UPDATE
            boss_name=VALUES(boss_name), location=VALUES(location),
            region=VALUES(region), tier=VALUES(tier),
            sort_order=VALUES(sort_order)
    """), params)


class Command(BaseCommand):
    help = (
        'Audit or apply the verified ERR 2.3.5.3 and ER/ERR Cemetery Shade '
        'boss catalog handoff while preserving journey state.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--json', action='store_true', dest='as_json')

    def handle(self, *args, **options):
        result = {
            'applied': False,
            'source_hashes': SOURCE_HASHES,
            'modes': {},
        }
        with get_engine().begin() as db:
            for mode in ('err', 'vanilla'):
                before = int(db.execute(text("""
                    SELECT COUNT(*) FROM sl_boss_registry
                    WHERE game='elden_ring' AND game_mode=:mode
                """), {'mode': mode}).scalar() or 0)
                affected = {}
                for old_key, row in _mode_aliases(mode):
                    params = {'mode': mode, 'old': old_key, 'new': row['key']}
                    affected[old_key] = {
                        'registry_old': int(db.execute(text("""
                            SELECT COUNT(*) FROM sl_boss_registry
                            WHERE game='elden_ring' AND game_mode=:mode
                              AND boss_key=:old
                        """), params).scalar() or 0),
                        'journey_rows': int(db.execute(text("""
                            SELECT COUNT(*) FROM sl_session_bosses
                            WHERE game='elden_ring' AND game_mode=:mode
                              AND boss_key=:old
                        """), params).scalar() or 0),
                        'death_events': int(db.execute(text("""
                            SELECT COUNT(*) FROM sl_death_events deaths
                            JOIN sl_collection_sessions journey
                              ON journey.id=deaths.session_id
                            WHERE journey.game='elden_ring'
                              AND journey.game_mode=:mode
                              AND deaths.boss_key=:old
                        """), params).scalar() or 0),
                    }
                result['modes'][mode] = {
                    'before': before,
                    'expected_after': EXPECTED_COUNTS[mode],
                    'aliases': affected,
                }

                if not options['apply']:
                    continue

                rows_by_key = {row['key']: row for row in _canonical_rows(mode)}
                for old_key, source in _mode_aliases(mode):
                    row = rows_by_key[source['key']]
                    _merge_session_identity(db, mode, old_key, row)
                    db.execute(text("""
                        DELETE FROM sl_boss_registry
                        WHERE game='elden_ring' AND game_mode=:mode
                          AND boss_key=:old
                    """), {'mode': mode, 'old': old_key})

                for row in rows_by_key.values():
                    _upsert_registry(db, mode, row)
                    db.execute(text("""
                        INSERT IGNORE INTO sl_session_bosses
                            (session_id, boss_key, boss_name, location, region,
                             tier, game, game_mode, is_defeated, display_order)
                        SELECT journey.id, :key, :name, :location, :region,
                               :tier, 'elden_ring', :mode, 0, :display_order
                        FROM sl_collection_sessions journey
                        WHERE journey.game='elden_ring'
                          AND journey.game_mode=:mode
                          AND COALESCE(journey.is_archived,0) != 2
                    """), {
                        'mode': mode, **row,
                        'display_order': row['sort_order'] + 1,
                    })

                after = int(db.execute(text("""
                    SELECT COUNT(*) FROM sl_boss_registry
                    WHERE game='elden_ring' AND game_mode=:mode
                """), {'mode': mode}).scalar() or 0)
                result['modes'][mode]['after'] = after
                if after != EXPECTED_COUNTS[mode]:
                    raise CommandError(
                        f'{mode} catalog has {after} rows after migration; '
                        f'expected {EXPECTED_COUNTS[mode]}. Transaction rolled back.'
                    )
            result['applied'] = bool(options['apply'])

        if options['as_json']:
            self.stdout.write(json.dumps(result, indent=2, sort_keys=True))
        else:
            action = 'Applied' if result['applied'] else 'Dry run'
            self.stdout.write(self.style.SUCCESS(
                f'{action}: ERR target 252; ER target 236; canonical boss state '
                'is preserved by exact boss key.'
            ))
