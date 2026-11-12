"""Offline fixture guards only. These tests are NOT InnoDB acceptance."""
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from types import SimpleNamespace

from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

from . import mysql_research_verification as verifier
from . import research_sessions_schema as schema, schema as auth


class ResearchVerifierGuards(TestCase):
    def test_non_mysql_rejected_without_connection(self):
        engine = Mock()
        engine.dialect.name = 'sqlite'
        with self.assertRaisesRegex(RuntimeError, 'Real MySQL/InnoDB'):
            verifier.verify(engine)
        engine.connect.assert_not_called()
        engine.begin.assert_not_called()

    def test_exact_negative_owner_and_game_only(self):
        verifier._require_fixture(-7, -7)
        for owner, value, game in ((1, 1, 'err'), (0, 0, 'err'), (-7, -8, 'err'),
                                   (-7, 7, 'err'), (-7, -7, 'elden_ring'),
                                   (-7, '-7', 'err'), (False, False, 'err')):
            with self.subTest(owner=owner, value=value, game=game), self.assertRaises(RuntimeError):
                verifier._require_fixture(owner, value, game)

    def test_prefix_rejects_unowned_or_injected_names(self):
        for prefix in ('', 'web_ai_research_sessions', 'ql_airv_'+'a'*15,
                       'ql_airv_'+'a'*17, 'ql_airv_'+'g'*16, 'ql_airv_'+'a'*15+';'):
            with self.subTest(prefix=prefix), self.assertRaises(RuntimeError):
                verifier._tables(prefix)

    def test_all_tables_are_fresh_clones_and_explicit_innodb(self):
        first = verifier._tables('ql_airv_'+'a'*16)
        second = verifier._tables('ql_airv_'+'b'*16)
        originals = set(schema.metadata.tables) | set(auth.metadata.tables)
        self.assertTrue(set(first.metadata.tables).isdisjoint(originals))
        self.assertTrue(set(first.metadata.tables).isdisjoint(second.metadata.tables))
        for table in first.metadata.tables.values():
            self.assertTrue(table.name.startswith('ql_airv_'+'a'*16+'_'))
            self.assertLessEqual(len(table.name), 64)
            self.assertIn('ENGINE=InnoDB', str(CreateTable(table).compile(dialect=mysql.dialect())))
        for name in ('sessions', 'slots', 'calls', 'workers', 'releases', 'security_events'):
            cloned, source = getattr(first, name), getattr(schema, name)
            self.assertIsNot(cloned, source)
            self.assertEqual(list(cloned.c.keys()), list(source.c.keys()))
            self.assertEqual(list(cloned.primary_key.columns.keys()), list(source.primary_key.columns.keys()))
        self.assertIsNot(first.grants, auth.grants)
        self.assertEqual(len(first.sessions.constraints), len(schema.sessions.constraints))

    def test_sqlite_never_used_as_innodb_acceptance(self):
        engine = create_engine('sqlite:///:memory:')
        self.addCleanup(engine.dispose)
        with self.assertRaisesRegex(RuntimeError, 'Real MySQL/InnoDB'):
            verifier.verify(engine)

    def test_wrong_isolation_fails_before_readiness_or_ddl(self):
        engine = SimpleNamespace(dialect=SimpleNamespace(name='mysql'))
        with patch.object(verifier, 'Session') as session, patch.object(verifier.core, 'ready') as ready:
            session.return_value.__enter__.return_value.connection.return_value.get_isolation_level.return_value = 'REPEATABLE READ'
            with self.assertRaisesRegex(RuntimeError, 'READ COMMITTED'):
                verifier.verify(engine)
            ready.assert_not_called()

    def test_missing_schema_fails_before_fixture_creation(self):
        engine = SimpleNamespace(dialect=SimpleNamespace(name='mysql'))
        with patch.object(verifier, 'Session') as session, patch.object(verifier.core, 'ready', return_value=False), \
                patch.object(verifier, '_tables') as tables:
            session.return_value.__enter__.return_value.connection.return_value.get_isolation_level.return_value = 'READ COMMITTED'
            with self.assertRaisesRegex(RuntimeError, 'disabled candidate schema'):
                verifier.verify(engine)
            tables.assert_not_called()

    def test_cleanup_removes_all_disposable_tables_on_sqlite_only(self):
        engine = create_engine('sqlite:///:memory:')
        self.addCleanup(engine.dispose)
        tables = verifier._tables('ql_airv_'+'c'*16)
        tables.metadata.create_all(engine)
        created = list(tables.metadata.sorted_tables)
        verifier._cleanup(engine, created)
        self.assertEqual(inspect(engine).get_table_names(), [])

    def test_cleanup_attempts_every_drop_and_reports_failure(self):
        engine = MagicMock()
        first, second = Mock(), Mock()
        first.name, second.name = 'fixture_first', 'fixture_second'
        second.drop.side_effect = RuntimeError('synthetic DDL failure')
        with patch.object(verifier, 'inspect') as inspector:
            inspector.return_value.has_table.return_value = False
            with self.assertRaisesRegex(RuntimeError, 'Fixture cleanup incomplete: fixture_second'):
                verifier._cleanup(engine, [first, second])
        first.drop.assert_called_once()
        second.drop.assert_called_once()
