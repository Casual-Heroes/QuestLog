"""Provisioning boundary tests: mocked database and mocked secret generation only."""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from app.lfg.management.commands import manage_lfg_api_client as cli


class RecordingClientExpiryTests(SimpleTestCase):
    def setUp(self):
        engine_patch = patch.object(cli, 'get_engine')
        self.engine = engine_patch.start()
        self.addCleanup(engine_patch.stop)
        self.connection = self.engine.return_value.begin.return_value.__enter__.return_value
        self.connection.execute.return_value.scalar.return_value = 7
        self.connection.execute.return_value.fetchone.return_value = (7,)
        schema_patch = patch.object(cli, 'ensure_lfg_portability_schema')
        schema_patch.start()
        self.addCleanup(schema_patch.stop)
        # Never generate a real credential; command output stays in memory.
        secret_patch = patch.object(cli.secrets, 'token_urlsafe', return_value='fixture-not-a-credential')
        self.secret = secret_patch.start()
        self.addCleanup(secret_patch.stop)
        time_patch = patch.object(cli.time, 'time', return_value=1800000000)
        time_patch.start()
        self.addCleanup(time_patch.stop)

    def invoke(self, days=None, scopes='creator:recording:read creator:recording:write'):
        args = ['create', 'recording-expiry-fixture', '--owner-user-id', '7', '--scopes', scopes]
        if days is not None:
            args.extend(['--expires-days', str(days)])
        call_command(cli.Command(), *args, stdout=StringIO(), stderr=StringIO())

    def inserted_parameters(self):
        inserts = [call for call in self.connection.execute.call_args_list
                   if 'INSERT INTO web_api_clients' in str(call.args[0])]
        self.assertEqual(len(inserts), 1)
        return inserts[0].args[1]

    def assert_rejected(self, days):
        with self.assertRaisesRegex(CommandError, 'Recording clients require --expires-days between 1 and 365'):
            self.invoke(days)
        self.secret.assert_not_called()
        self.assertFalse(any('INSERT INTO web_api_clients' in str(call.args[0])
                             for call in self.connection.execute.call_args_list))

    def test_365_days_accepted_with_explicit_finite_expiration(self):
        self.invoke(365)
        values = self.inserted_parameters()
        self.assertEqual(values['expires'], 1800000000 + 365 * 86400)
        self.assertEqual(values['owner'], 7)
        self.assertEqual(set(values['scopes'].split()), {'creator:recording:read', 'creator:recording:write'})
        admin_queries = [str(call.args[0]) for call in self.connection.execute.call_args_list
                         if 'is_admin=1' in str(call.args[0])]
        self.assertEqual(len(admin_queries), 1)
        self.assertIn('is_banned', admin_queries[0])
        self.assertIn('is_disabled', admin_queries[0])

    def test_zero_rejected(self):
        self.assert_rejected(0)

    def test_missing_expiry_rejected(self):
        self.assert_rejected(None)

    def test_366_days_rejected(self):
        self.assert_rejected(366)

    def test_one_day_still_accepted(self):
        self.invoke(1)
        self.assertEqual(self.inserted_parameters()['expires'], 1800000000 + 86400)

    def test_inactive_or_non_admin_owner_still_rejected(self):
        self.connection.execute.return_value.scalar.return_value = None
        with self.assertRaisesRegex(CommandError, 'active admin owner'):
            self.invoke(365)
        self.secret.assert_not_called()

    def test_mixed_recording_scopes_still_rejected(self):
        with self.assertRaisesRegex(CommandError, 'dedicated recording-only client'):
            self.invoke(365, scopes='creator:recording:read lfg:read')
        self.secret.assert_not_called()

    def test_unrelated_token_policy_unchanged(self):
        self.invoke(None, scopes='lfg:read')
        self.assertIsNone(self.inserted_parameters()['expires'])

    def test_legacy_command_aliases_share_validation(self):
        from app.management.commands.manage_api_client import Command as generic
        from app.management.commands.manage_lfg_api_client import Command as legacy
        self.assertIs(generic, cli.Command)
        self.assertIs(legacy, cli.Command)
