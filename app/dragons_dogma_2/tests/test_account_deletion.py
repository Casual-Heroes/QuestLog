import inspect
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from app.questlog_web.views_profile import (
    _delete_owned_game_wiki_data,
    api_privacy_delete,
)


class DeleteOwnedGameWikiDataTests(SimpleTestCase):
    @staticmethod
    def _database_with_tables(*table_names):
        db = MagicMock()
        discovery = MagicMock()
        discovery.scalars.return_value = list(table_names)
        db.execute.side_effect = [discovery] + [MagicMock() for _ in table_names]
        return db

    @staticmethod
    def _normalized_sql(call):
        return " ".join(str(call.args[0]).split())

    def test_deletes_records_versions_and_builds_in_dependency_order(self):
        db = self._database_with_tables(
            'sl_wiki_player_records',
            'sl_wiki_build_versions',
            'sl_wiki_builds',
        )

        _delete_owned_game_wiki_data(db, 42)

        statements = [self._normalized_sql(call) for call in db.execute.call_args_list]
        self.assertIn("FROM information_schema.tables", statements[0])
        self.assertEqual(
            statements[1],
            "DELETE FROM sl_wiki_player_records WHERE user_id=:user_id",
        )
        self.assertIn("DELETE versions FROM sl_wiki_build_versions", statements[2])
        self.assertIn("WHERE builds.user_id=:user_id", statements[2])
        self.assertEqual(
            statements[3],
            "DELETE FROM sl_wiki_builds WHERE user_id=:user_id",
        )
        for call in db.execute.call_args_list[1:]:
            self.assertEqual(call.args[1], {'user_id': 42})

    def test_account_deletion_invokes_wiki_cleanup_before_user_delete(self):
        source = inspect.getsource(api_privacy_delete)

        cleanup_position = source.index("_delete_owned_game_wiki_data(db, user_id)")
        account_delete_position = source.index(
            "db.query(WebUser).filter_by(id=user_id).delete"
        )
        self.assertLess(cleanup_position, account_delete_position)

    def test_skips_wiki_deletes_when_additive_schema_is_absent(self):
        db = self._database_with_tables()

        _delete_owned_game_wiki_data(db, 7)

        self.assertEqual(db.execute.call_count, 1)

    def test_deletes_builds_without_assuming_versions_table_exists(self):
        db = self._database_with_tables('sl_wiki_builds')

        _delete_owned_game_wiki_data(db, 9)

        statements = [self._normalized_sql(call) for call in db.execute.call_args_list]
        self.assertEqual(len(statements), 2)
        self.assertEqual(
            statements[1],
            "DELETE FROM sl_wiki_builds WHERE user_id=:user_id",
        )
