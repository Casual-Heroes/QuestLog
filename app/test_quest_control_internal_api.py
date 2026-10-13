import json
from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase


class QuestControlInternalApiTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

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

    @mock.patch('app.questlog_web.views_internal._check_bot_auth', return_value=False)
    def test_rejects_missing_bot_authentication(self, _auth):
        from app.questlog_web.views_internal import api_internal_quest_control_server

        request = self.factory.get(
            '/api/internal/quest-control/server/',
            {'guild_id': '1478978400033030757', 'instance': 'CH-HeroesofPalpagos02'},
        )

        response = api_internal_quest_control_server(request)

        self.assertEqual(response.status_code, 401)

    @mock.patch('app.questlog_web.views_internal._fluxer_quest_control_instance', return_value=None)
    @mock.patch('app.questlog_web.views_internal._check_bot_auth', return_value=True)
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
    @mock.patch('app.questlog_web.views_internal._check_bot_auth', return_value=True)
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
    @mock.patch('app.questlog_web.views_internal._check_bot_auth', return_value=True)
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
    @mock.patch('app.questlog_web.views_internal._check_bot_auth', return_value=True)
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
    @mock.patch('app.questlog_web.views_internal._check_bot_auth', return_value=True)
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
