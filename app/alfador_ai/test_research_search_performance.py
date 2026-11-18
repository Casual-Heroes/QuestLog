"""Real public catalog payloads and disposable SQLite; no live accounts/providers."""
from contextlib import contextmanager
import json
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from . import research_adapters as adapters
from app.corvus_gateway import game_services as native, public_builds, catalog_lookup


class ResearchSearchTests(unittest.TestCase):
    def test_explicit_static_searches_do_not_query_public_build_database(self):
        with patch.object(public_builds, 'public_build_rows', side_effect=AssertionError('unexpected public-build query')):
            for game in ('elden_ring', 'err'):
                result = native.records(game, query='Greatsword', category='weapon', limit=5)
                self.assertTrue(result['results'])

    def test_build_discovery_avoids_static_index_and_rechecks_live_visibility(self):
        source = {'id': 7, 'name': 'Unique Public Fixture', 'type': 'builds', 'visibility': 'public'}
        for game in ('elden_ring', 'err'):
            with patch.object(catalog_lookup, '_index', side_effect=AssertionError('unneeded static index')):
                with patch.object(public_builds, 'public_build_rows', side_effect=[[source], []]) as query:
                    first = native.records(game, query='Unique Public Fixture', category='build', limit=5)
                    second = native.records(game, query='Unique Public Fixture', category='builds', limit=5)
                self.assertEqual(first['results'][0]['name'], source['name'])
                self.assertEqual(second['results'], [])
                self.assertEqual(query.call_count, 2)

    def test_unfiltered_search_still_rechecks_public_visibility(self):
        source = {'id': 7, 'name': 'Unique Public Fixture', 'type': 'builds', 'visibility': 'public'}
        with patch.object(public_builds, 'public_build_rows', side_effect=[[source], []]) as query:
            first = native.records('err', query='Unique Public Fixture', limit=5)
            second = native.records('err', query='Unique Public Fixture', limit=5)
        self.assertEqual(len(first['results']), 1)
        self.assertEqual(second['results'], [])
        self.assertEqual(query.call_count, 2)

    def test_requester_authorization_precedes_even_static_search(self):
        from .protocol import Denied
        with patch.object(adapters, 'user', side_effect=Denied('invalid_token', 401)):
            with patch.object(native, 'records') as lookup:
                with self.assertRaises(Denied):
                    adapters.execute(None, 1, {'game': 'err'}, 'search', {'query': 'Greatsword', 'category': 'weapons'})
        lookup.assert_not_called()

    def test_real_er_err_searches_are_compact_and_keep_identity_order_and_paging(self):
        with patch.object(public_builds, 'public_build_rows', return_value=[]), patch.object(adapters, 'user'):
            for game in ('elden_ring', 'err'):
                for offset in (0, 5):
                    args = {'query': 'Greatsword', 'category': 'weapons', 'limit': 25, 'offset': offset}
                    full = native.records(game, query=args['query'], category=args['category'],
                                          limit=args['limit'], offset=offset)
                    result = adapters.execute(None, 1, {'game': game}, 'search', args)
                    with self.subTest(game=game, offset=offset):
                        self.assertTrue(full['results'])
                        self.assertTrue(all('data' in row for row in full['results']))
                        self.assertEqual([(r['record_id'], r['name'], r['category']) for r in result['results']],
                                         [(r['record_id'], r['name'], r['category']) for r in full['results']])
                        for field in ('schema', 'game', 'has_more', 'next_offset'):
                            self.assertEqual(result[field], full[field])
                        self.assertTrue(result['complete_evidence_requires_record_data'])
                        self.assertTrue(all('data' not in row and 'relationships' not in row for row in result['results']))
                        self.assertLess(len(json.dumps(result).encode()), len(json.dumps(full).encode()) * 0.1)
                        # A later detail read still exposes the complete authoritative record.
                        identity = full['results'][0]['record_id']
                        detail = adapters.execute(None, 1, {'game': game}, 'record', {'record_id': identity})
                        self.assertIn('data', detail['record'])
                        self.assertEqual(detail, native.records(game, record_id=identity))

    def test_projection_does_not_mutate_input_or_invent_content_identity(self):
        source = {'results': [{'record_id': 'fixture', 'game': 'err', 'category': 'builds',
                              'name': 'Public fixture', 'data': {'equipment': ['detail']},
                              'relationships': ['detail']}], 'has_more': False, 'next_offset': None}
        snapshot = json.dumps(source, sort_keys=True)
        result = adapters.search_summaries(source)
        self.assertEqual(json.dumps(source, sort_keys=True), snapshot)
        self.assertNotIn('record_digest', result['results'][0])
        source['results'][0]['record_digest'] = 'a' * 64
        self.assertEqual(adapters.search_summaries(source)['results'][0]['record_digest'], 'a' * 64)

    def test_other_game_searches_keep_existing_shape(self):
        original = {'schema': 'fixture', 'results': [{'data': {'fixture': True}}]}
        with patch.object(adapters, 'user'), patch.object(native, 'records', return_value=original):
            result = adapters.execute(None, 1, {'game': 'ffxiv'}, 'search', {'query': 'fixture'})
        self.assertIs(result, original)


class PublicBuildPointReadTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE web_users (id INTEGER PRIMARY KEY, is_banned INTEGER)'))
            db.execute(text('INSERT INTO web_users VALUES (1,0),(2,1)'))
            for table in ('sl_er_builds', 'sl_err_builds'):
                db.execute(text(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY, name TEXT, user_id INTEGER, is_public INTEGER, description TEXT)'))
                db.execute(text(f'INSERT INTO {table} VALUES (:id,:name,1,1,:description)'),
                           [{'id': n, 'name': f'Public fixture {n}', 'description': 'fixture' * 500} for n in range(1, 501)])
                db.execute(text(f"INSERT INTO {table} VALUES (501,'Hidden fixture',1,0,''),(502,'Banned fixture',2,1,'')"))
        @contextmanager
        def session():
            with Session(self.engine) as db:
                yield db
        p = patch.object(public_builds, 'get_db_session', session)
        p.start(); self.addCleanup(p.stop)

    def test_targeted_read_returns_same_row_and_queries_by_bound_primary_key(self):
        statements = []
        def capture(conn, cursor, statement, parameters, context, many):
            statements.append((statement, parameters))
        event.listen(self.engine, 'before_cursor_execute', capture)
        self.addCleanup(event.remove, self.engine, 'before_cursor_execute', capture)
        for game in ('elden_ring', 'err'):
            all_rows = public_builds.public_build_rows(game)
            one = public_builds.public_build_rows(game, record_key='250')
            self.assertEqual(len(all_rows), 500)
            self.assertEqual(one, [next(row for row in all_rows if row['id'] == 250)])
        queries = [(sql, params) for sql, params in statements if 'b.id=' in sql]
        self.assertEqual(len(queries), 2)
        self.assertTrue(all(params == (250,) for _, params in queries))

    def test_visibility_and_bans_apply_on_each_read_without_cache(self):
        self.assertEqual(len(public_builds.public_build_rows('err', record_key='1')), 1)
        self.assertEqual(public_builds.public_build_rows('err', record_key='501'), [])
        self.assertEqual(public_builds.public_build_rows('err', record_key='502'), [])
        with self.engine.begin() as db:
            db.execute(text('UPDATE sl_err_builds SET is_public=0 WHERE id=1'))
        self.assertEqual(public_builds.public_build_rows('err', record_key='1'), [])
        with self.engine.begin() as db:
            db.execute(text('UPDATE web_users SET is_banned=1 WHERE id=1'))
        self.assertEqual(public_builds.public_build_rows('err', record_key='2'), [])

    def test_invalid_or_missing_keys_never_fall_back_to_enumeration(self):
        for key in ('', '0', '-1', '0250', '250 OR 1=1', '9' * 30, '\u0661', '99999', None):
            if key is None:
                continue  # None is the explicit existing catalog-list API.
            with self.subTest(key=key):
                self.assertEqual(public_builds.public_build_rows('err', record_key=key), [])

    def test_record_detail_passes_exact_key_to_live_visibility_query(self):
        with patch.object(public_builds, 'public_build_rows', wraps=public_builds.public_build_rows) as query:
            row = catalog_lookup.raw_record('err', 'builds', '250')
        self.assertEqual(row['id'], 250)
        query.assert_called_once_with('err', record_key='250')
