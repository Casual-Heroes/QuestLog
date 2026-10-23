from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from app.questlog_web.views_admin import (
    _qc_client_config,
    _qc_enshrouded_default_role_password,
    _qc_extract_amp_server_password,
    _qc_legacy_guild_link,
)


class QuestControlAmpPasswordSyncTests(SimpleTestCase):
    @mock.patch('pathlib.Path.is_file', side_effect=PermissionError)
    def test_enshrouded_skips_inaccessible_config_candidates(self, _is_file):
        value = _qc_enshrouded_default_role_password({
            'instance_name': 'ShroudQuest01',
            'game_type': 'Enshrouded',
            'amp_log_dir': '/mnt/gamestoreage1/ShroudQuest01/AMP_Logs',
        })

        self.assertIsNone(value)

    def test_enshrouded_uses_only_the_default_user_group(self):
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            instance_root = Path(directory) / 'ShroudQuest01'
            game_root = instance_root / 'enshrouded' / '2278520'
            game_root.mkdir(parents=True)
            (game_root / 'enshrouded_server.json').write_text(json.dumps({
                'userGroups': [
                    {'name': 'Admin', 'password': 'never-select-admin'},
                    {'name': 'Default', 'password': 'player-password'},
                ],
            }), encoding='utf-8')
            value = _qc_enshrouded_default_role_password({
                'instance_name': 'ShroudQuest01',
                'game_type': 'Enshrouded',
                'amp_log_dir': str(instance_root / 'AMP_Logs'),
            })

        self.assertEqual(value, 'player-password')

    def test_enshrouded_does_not_fall_back_to_an_admin_role(self):
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            instance_root = Path(directory) / 'ShroudQuest01'
            game_root = instance_root / 'enshrouded' / '2278520'
            game_root.mkdir(parents=True)
            (game_root / 'enshrouded_server.json').write_text(json.dumps({
                'userGroups': [{'name': 'Admin', 'password': 'admin-only'}],
            }), encoding='utf-8')
            value = _qc_enshrouded_default_role_password({
                'instance_name': 'ShroudQuest01',
                'game_type': 'Enshrouded',
                'amp_log_dir': str(instance_root / 'AMP_Logs'),
            })

        self.assertIsNone(value)

    def test_extracts_the_generic_module_server_password(self):
        setting = {
            'node': 'Meta.GenericModule.ServerPassword',
            'name': 'Server Password',
            'input_type': 'password',
            'current_value': 'correct-horse-battery-staple',
        }

        self.assertEqual(
            _qc_extract_amp_server_password(setting),
            'correct-horse-battery-staple',
        )

    def test_empty_amp_password_is_authoritative(self):
        setting = {
            'node': 'Meta.GenericModule.ServerPassword',
            'input_type': 'password',
            'current_value': '',
        }

        self.assertEqual(_qc_extract_amp_server_password(setting), '')
        self.assertEqual(_qc_extract_amp_server_password(SimpleNamespace(
            node='Meta.GenericModule.ServerPassword',
            input_type='password',
            current_value=None,
        )), '')

    def test_ignores_unrecognized_amp_responses(self):
        self.assertIsNone(_qc_extract_amp_server_password('NotFound'))
        self.assertIsNone(_qc_extract_amp_server_password({
            'node': 'GenericModule.App.RemoteAdminPassword',
            'input_type': 'password',
            'current_value': 'not-the-player-password',
        }))

    def test_browser_config_redacts_plaintext_but_keeps_toggle(self):
        config = {
            'instance_name': 'CH-HeroesofPalpagos02',
            'server_password': 'do-not-render-this',
            'show_password': 1,
        }

        public_config = _qc_client_config(config)

        self.assertNotIn('server_password', public_config)
        self.assertEqual(public_config['show_password'], 1)
        self.assertIn('server_password', config)

    def test_legacy_guild_link_prefers_discord_when_both_are_linked(self):
        self.assertEqual(
            _qc_legacy_guild_link('discord-1', 'fluxer-1'),
            ('discord-1', 'discord'),
        )
        self.assertEqual(
            _qc_legacy_guild_link(None, 'fluxer-1'),
            ('fluxer-1', 'fluxer'),
        )
        self.assertEqual(_qc_legacy_guild_link(None, None), (None, None))
