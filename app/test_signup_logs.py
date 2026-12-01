import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web.fluxer_webhooks import (
    _signup_log_destinations,
    notify_member_signup_log,
)
from app.questlog_web.views_admin import _signup_log_config_dict


class _FakeQuery:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return self.rows


class _FakeDb:
    def __init__(self, rows):
        self.rows = rows
        self.executions = []
        self.commits = 0

    def query(self, *args, **kwargs):
        return _FakeQuery(self.rows)

    def execute(self, statement, parameters):
        self.executions.append((str(statement), parameters))

    def commit(self):
        self.commits += 1


class SignupLogDestinationTests(SimpleTestCase):
    def test_admin_configuration_routes_to_both_selected_platforms(self):
        rows = [
            SimpleNamespace(key='signup_log_enabled', value='1'),
            SimpleNamespace(key='signup_log_fluxer_guild_id', value='10'),
            SimpleNamespace(key='signup_log_fluxer_channel_id', value='11'),
            SimpleNamespace(key='signup_log_discord_guild_id', value='20'),
            SimpleNamespace(key='signup_log_discord_channel_id', value='21'),
        ]

        self.assertEqual(
            _signup_log_destinations(_FakeDb(rows)),
            {
                'fluxer': {'guild_id': 10, 'channel_id': 11},
                'discord': {'guild_id': 20, 'channel_id': 21},
            },
        )

    def test_disabled_admin_configuration_does_not_use_legacy_channels(self):
        rows = [
            SimpleNamespace(key='signup_log_enabled', value='0'),
        ]
        with patch.dict(os.environ, {
            'FLUXER_LOG_CHANNEL': '100',
            'DISCORD_LOG_CHANNEL': '200',
        }):
            self.assertEqual(
                _signup_log_destinations(_FakeDb(rows)),
                {},
            )

    def test_environment_channels_remain_a_preconfiguration_fallback(self):
        with patch.dict(os.environ, {
            'FLUXER_LOG_CHANNEL': '100',
            'DISCORD_LOG_CHANNEL': '200',
        }):
            self.assertEqual(
                _signup_log_destinations(_FakeDb([])),
                {
                    'fluxer': {'guild_id': 0, 'channel_id': 100},
                    'discord': {'guild_id': 0, 'channel_id': 200},
                },
            )

    def test_verification_event_queues_the_same_embed_to_both_bots(self):
        rows = [
            SimpleNamespace(key='signup_log_enabled', value='1'),
            SimpleNamespace(key='signup_log_fluxer_guild_id', value='10'),
            SimpleNamespace(key='signup_log_fluxer_channel_id', value='11'),
            SimpleNamespace(key='signup_log_discord_guild_id', value='20'),
            SimpleNamespace(key='signup_log_discord_channel_id', value='21'),
        ]
        db = _FakeDb(rows)

        @contextmanager
        def session():
            yield db

        with patch(
            'app.questlog_web.fluxer_webhooks.get_db_session',
            session,
        ):
            notify_member_signup_log(
                'tester',
                'https://questlog.casual-heroes.com/u/tester/',
            )

        self.assertEqual(len(db.executions), 2)
        self.assertIn('fluxer_pending_broadcasts', db.executions[0][0])
        self.assertEqual(db.executions[0][1]['g'], 10)
        self.assertEqual(db.executions[0][1]['c'], 11)
        self.assertIn('discord_pending_broadcasts', db.executions[1][0])
        self.assertEqual(db.executions[1][1]['g'], 20)
        self.assertEqual(db.executions[1][1]['c'], 21)
        self.assertIn('verified their QuestLog email', db.executions[0][1]['p'])
        self.assertEqual(db.commits, 1)

    def test_fluxer_signup_queues_a_staff_message_and_site_bell_notice(self):
        db = _FakeDb([
            SimpleNamespace(key='signup_log_enabled', value='1'),
            SimpleNamespace(key='signup_log_fluxer_guild_id', value='10'),
            SimpleNamespace(key='signup_log_fluxer_channel_id', value='11'),
        ])

        @contextmanager
        def session():
            yield db

        execute = db.execute

        def execute_with_rowcount(statement, parameters):
            execute(statement, parameters)
            return SimpleNamespace(rowcount=1)

        with (
            patch('app.questlog_web.fluxer_webhooks.get_db_session', session),
            patch.object(db, 'execute', side_effect=execute_with_rowcount),
        ):
            result = notify_member_signup_log(
                'fixture',
                'https://questlog.casual-heroes.com/u/fixture/',
                event='fluxer_joined',
                method='Fluxer SSO',
                user_id=42,
                email_verified=True,
            )

        self.assertEqual(result['queued'], ['fluxer'])
        self.assertTrue(result['site_notified'])
        self.assertEqual(db.commits, 1)
        broadcast, notification = db.executions
        self.assertIn('fluxer_pending_broadcasts', broadcast[0])
        self.assertIn('New QuestLog Fluxer Member', broadcast[1]['p'])
        self.assertIn('web_notifications', notification[0])
        self.assertIn('COALESCE(is_admin, 0)=1', notification[0])
        self.assertEqual(notification[1]['actor_id'], 42)
        self.assertIn('Fluxer SSO', notification[1]['message'])

    def test_admin_serializer_reports_unconfigured_legacy_state(self):
        self.assertEqual(
            _signup_log_config_dict([]),
            {
                'is_configured': False,
                'is_enabled': False,
                'fluxer_guild_id': '',
                'fluxer_channel_id': '',
                'discord_guild_id': '',
                'discord_channel_id': '',
            },
        )

    def test_admin_template_contains_both_channel_pickers(self):
        template = (
            Path(__file__).resolve().parent
            / 'admin_operations'
            / 'templates'
            / 'questlog_web'
            / 'admin.html'
        ).read_text(encoding='utf-8')
        self.assertIn('Account Registration &amp; Verification Logs', template)
        self.assertIn('signup-fluxer-channel-container', template)
        self.assertIn('signup-discord-channel-container', template)
        self.assertIn('function signupSaveChannels()', template)
        self.assertNotIn('networkData.discord_guilds', template)
        self.assertIn('networkData.bridge_discord_guilds', template)
