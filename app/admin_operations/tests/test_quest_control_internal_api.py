import json
from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase, override_settings


class QuestControlInternalApiTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @override_settings(
        QUEST_CONTROL_DISCORD_SECRET='discord-secret',
        QUEST_CONTROL_FLUXER_SECRET='fluxer-secret',
        BOT_INTERNAL_SECRET='legacy-shared-secret',
    )
    def test_quest_control_credentials_are_bound_to_one_platform(self):
        from app.questlog_web.views_internal import _quest_control_bot_platform

        discord = self.factory.get(
            '/api/internal/quest-control/server/',
            HTTP_X_BOT_SECRET='discord-secret',
        )
        fluxer = self.factory.get(
            '/api/internal/quest-control/server/',
            HTTP_X_BOT_SECRET='fluxer-secret',
        )
        legacy = self.factory.get(
            '/api/internal/quest-control/server/',
            HTTP_X_BOT_SECRET='legacy-shared-secret',
        )

        self.assertEqual(_quest_control_bot_platform(discord), 'discord')
        self.assertEqual(_quest_control_bot_platform(fluxer), 'fluxer')
        self.assertIsNone(_quest_control_bot_platform(legacy))

    @override_settings(
        QUEST_CONTROL_DISCORD_SECRET='same-secret',
        QUEST_CONTROL_FLUXER_SECRET='same-secret',
    )
    def test_identical_platform_credentials_fail_closed(self):
        from app.questlog_web.views_internal import _quest_control_bot_platform

        request = self.factory.get(
            '/api/internal/quest-control/server/',
            HTTP_X_BOT_SECRET='same-secret',
        )

        self.assertIsNone(_quest_control_bot_platform(request))

    @override_settings(
        QUEST_CONTROL_DISCORD_SECRET='legacy-shared-secret',
        QUEST_CONTROL_FLUXER_SECRET='fluxer-secret',
        BOT_INTERNAL_SECRET='legacy-shared-secret',
    )
    def test_platform_credential_matching_generic_secret_fails_closed(self):
        from app.questlog_web.views_internal import _quest_control_bot_platform

        request = self.factory.get(
            '/api/internal/quest-control/server/',
            HTTP_X_BOT_SECRET='legacy-shared-secret',
        )

        self.assertIsNone(_quest_control_bot_platform(request))

    @mock.patch(
        'app.questlog_web.views_internal._quest_control_instance_for_guild'
    )
    @mock.patch(
        'app.questlog_web.views_internal._quest_control_bot_platform',
        return_value='discord',
    )
    def test_status_rejects_platform_not_bound_to_credential(
        self, _platform, instance_lookup,
    ):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        request = self.factory.get(
            '/api/internal/quest-control/server/',
            {
                'guild_id': '1478978400033030757',
                'instance': 'CH-HeroesofPalpagos02',
                'platform': 'fluxer',
            },
        )

        response = api_internal_quest_control_server(request)

        self.assertEqual(response.status_code, 403)
        instance_lookup.assert_not_called()

    @mock.patch('app.questlog_web.quest_control_mods.perform_server_action')
    @mock.patch(
        'app.questlog_web.views_internal._quest_control_bot_platform',
        return_value='discord',
    )
    def test_action_rejects_platform_not_bound_to_credential(
        self, _platform, perform_server_action,
    ):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        request = self.factory.post(
            '/api/internal/quest-control/server/',
            data=json.dumps({
                'guild_id': '1478978400033030757',
                'instance': 'CH-HeroesofPalpagos02',
                'platform': 'fluxer',
                'action': 'restart',
            }),
            content_type='application/json',
        )

        response = api_internal_quest_control_server(request)

        self.assertEqual(response.status_code, 403)
        perform_server_action.assert_not_called()

    @mock.patch('app.questlog_web.views_internal.get_db_session')
    def test_instance_lookup_requires_exact_fluxer_guild_binding(self, get_db_session):
        from app.questlog_web.views_internal import _fluxer_quest_control_instance

        row = SimpleNamespace(_mapping={
            'instance_name': 'CH-HeroesofPalpagos02',
            'public_ip': None,
            'show_password': 0,
            'server_password': None,
            'backups_enabled': 1,
        })
        session = mock.MagicMock()
        session.execute.return_value.fetchone.return_value = row
        get_db_session.return_value.__enter__.return_value = session

        result = _fluxer_quest_control_instance(
            'CH-HeroesofPalpagos02',
            '1478978400033030757',
        )

        self.assertEqual(result['instance_name'], 'CH-HeroesofPalpagos02')
        statement, params = session.execute.call_args.args
        self.assertIn('FROM gamebot_configs', str(statement))
        self.assertIn('fluxer_guild_id=:guild', str(statement))
        self.assertEqual(params['guild'], '1478978400033030757')

    @mock.patch('app.questlog_web.views_internal.get_db_session')
    def test_instance_lookup_supports_exact_discord_guild_binding(self, get_db_session):
        from app.questlog_web.views_internal import _quest_control_instance_for_guild

        row = SimpleNamespace(_mapping={
            'instance_name': 'ShroudQuest01',
            'public_ip': None,
            'show_password': 0,
            'server_password': None,
            'backups_enabled': 1,
        })
        session = mock.MagicMock()
        session.execute.return_value.fetchone.return_value = row
        get_db_session.return_value.__enter__.return_value = session

        result = _quest_control_instance_for_guild(
            'ShroudQuest01',
            '248806476150210571',
            'discord',
        )

        self.assertEqual(result['instance_name'], 'ShroudQuest01')
        statement, params = session.execute.call_args.args
        self.assertIn('discord_guild_id=:guild', str(statement))
        self.assertEqual(params['guild'], '248806476150210571')

    def test_instance_lookup_rejects_unknown_platform(self):
        from app.questlog_web.views_internal import _quest_control_instance_for_guild

        self.assertIsNone(_quest_control_instance_for_guild('ShroudQuest01', '123', 'matrix'))

    @mock.patch('app.questlog_web.views_internal._quest_control_bot_platform', return_value=None)
    def test_rejects_missing_bot_authentication(self, _auth):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        request = self.factory.get(
            '/api/internal/quest-control/server/',
            {'guild_id': '1478978400033030757', 'instance': 'CH-HeroesofPalpagos02'},
        )

        response = api_internal_quest_control_server(request)

        self.assertEqual(response.status_code, 401)

    @mock.patch('app.questlog_web.views_internal._fluxer_quest_control_instance', return_value=None)
    @mock.patch('app.questlog_web.views_internal._quest_control_bot_platform', return_value='fluxer')
    def test_status_denies_instance_not_linked_to_requesting_guild(self, _auth, _instance):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        request = self.factory.get(
            '/api/internal/quest-control/server/',
            {'guild_id': '999', 'instance': 'CH-HeroesofPalpagos02'},
        )

        response = api_internal_quest_control_server(request)

        self.assertEqual(response.status_code, 404)

    @mock.patch('app.questlog_web.views_internal._fetch_quest_control_status')
    @mock.patch(
        'app.questlog_web.views_internal._fluxer_quest_control_instance',
        return_value={'instance_name': 'CH-HeroesofPalpagos02', 'public_ip': '203.0.113.10'},
    )
    @mock.patch('app.questlog_web.views_internal._quest_control_bot_platform', return_value='fluxer')
    def test_status_uses_quest_control_after_tenant_check(self, _auth, _instance, fetch_status):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        fetch_status.return_value = {'state': 'Running', 'is_running': True}
        request = self.factory.get(
            '/api/internal/quest-control/server/',
            {'guild_id': '1478978400033030757', 'instance': 'CH-HeroesofPalpagos02'},
        )

        response = api_internal_quest_control_server(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['status']['state'], 'Running')
        fetch_status.assert_awaited_once_with('CH-HeroesofPalpagos02', '203.0.113.10')

    @mock.patch('app.questlog_web.quest_control_mods.perform_server_action')
    @mock.patch(
        'app.questlog_web.views_internal._fluxer_quest_control_instance',
        return_value={'instance_name': 'CH-HeroesofPalpagos02', 'public_ip': None},
    )
    @mock.patch('app.questlog_web.views_internal._quest_control_bot_platform', return_value='fluxer')
    def test_lifecycle_action_is_tenant_bound_and_runs_in_quest_control(
        self,
        _auth,
        _instance,
        perform_server_action,
    ):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        perform_server_action.return_value = {
            'action': 'restart',
            'instance': 'CH-HeroesofPalpagos02',
        }
        request = self.factory.post(
            '/api/internal/quest-control/server/',
            data=json.dumps({
                'guild_id': '1478978400033030757',
                'instance': 'CH-HeroesofPalpagos02',
                'action': 'restart',
            }),
            content_type='application/json',
        )

        response = api_internal_quest_control_server(request)

        self.assertEqual(response.status_code, 200)
        perform_server_action.assert_called_once_with('CH-HeroesofPalpagos02', 'restart')

    @mock.patch('app.questlog_web.views_internal._fluxer_quest_control_instance', return_value=None)
    @mock.patch('app.questlog_web.views_internal._quest_control_bot_platform', return_value='fluxer')
    def test_action_denies_cross_guild_instance(self, _auth, _instance):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        request = self.factory.post(
            '/api/internal/quest-control/server/',
            data=json.dumps({
                'guild_id': '999',
                'instance': 'CH-HeroesofPalpagos02',
                'action': 'stop',
            }),
            content_type='application/json',
        )

        response = api_internal_quest_control_server(request)

        self.assertEqual(response.status_code, 404)

    @mock.patch(
        'app.questlog_web.views_internal._fluxer_quest_control_instance',
        return_value={
            'instance_name': 'CH-HeroesofPalpagos02',
            'public_ip': None,
            'backups_enabled': 0,
        },
    )
    @mock.patch('app.questlog_web.views_internal._quest_control_bot_platform', return_value='fluxer')
    def test_backup_respects_quest_control_enabled_toggle(self, _auth, _instance):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        request = self.factory.post(
            '/api/internal/quest-control/server/',
            data=json.dumps({
                'guild_id': '1478978400033030757',
                'instance': 'CH-HeroesofPalpagos02',
                'action': 'backup',
            }),
            content_type='application/json',
        )

        response = api_internal_quest_control_server(request)

        self.assertEqual(response.status_code, 409)
