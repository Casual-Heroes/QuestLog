import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse

from app.questlog_web.views_admin import (
    api_admin_staff_board_publish,
    _staff_board_clean_config,
    _staff_board_embed_payload,
)


class _PublishDb:
    def __init__(self):
        self.executions = []
        self.commits = 0

    def execute(self, statement, parameters):
        self.executions.append((str(statement), parameters))

    def commit(self):
        self.commits += 1


class CommunityStaffBoardTests(SimpleTestCase):
    def setUp(self):
        self.assets = {
            'channels': [
                {'id': '101', 'name': 'leadership', 'type': 0},
            ],
            'members': [
                {
                    'id': '201',
                    'name': 'Ryven',
                    'username': 'ryven',
                    'role_ids': ['401'],
                    'is_bot': False,
                },
                {
                    'id': '202',
                    'name': 'Drecq',
                    'username': 'drecq',
                    'role_ids': ['402'],
                    'is_bot': False,
                },
            ],
            'roles': [
                {'id': '401', 'name': 'Founder', 'position': 10},
                {'id': '402', 'name': 'Community Lead', 'position': 9},
            ],
            'emojis': [
                {
                    'id': '301',
                    'name': 'questlog',
                    'animated': False,
                    'value': '<:questlog:301>',
                },
            ],
            'unicode_emojis': ['👑', '🛡️'],
        }

    def _payload(self):
        return {
            'title': 'Meet the Team',
            'description': 'The people who help lead this community.',
            'footer': 'Casual Heroes',
            'color': '#5865F2',
            'discord': {
                'enabled': True,
                'guild_id': '100',
                'channel_id': '101',
                'roles': [
                    {
                        'id': '401',
                        'emoji': '<:questlog:301>',
                    },
                ],
            },
            'fluxer': {
                'enabled': True,
                'guild_id': '200',
                'channel_id': '101',
                'roles': [
                    {
                        'id': '402',
                        'emoji': '👑',
                    },
                ],
            },
        }

    @patch('app.questlog_web.views_admin._staff_board_platform_cache')
    def test_config_validates_and_preserves_independent_platform_members(
        self,
        platform_cache,
    ):
        platform_cache.return_value = self.assets

        config = _staff_board_clean_config(
            object(), self._payload(),
            authorized_guild=lambda platform, guild_id: True,
        )

        self.assertTrue(config['discord']['enabled'])
        self.assertEqual(config['discord']['roles'][0], {
            'id': '401',
            'name': 'Founder',
            'emoji': '<:questlog:301>',
            'members': [{'id': '201', 'name': 'Ryven'}],
        })
        self.assertTrue(config['fluxer']['enabled'])
        self.assertEqual(config['fluxer']['roles'][0], {
            'id': '402',
            'name': 'Community Lead',
            'emoji': '👑',
            'members': [{'id': '202', 'name': 'Drecq'}],
        })

    @patch('app.questlog_web.views_admin._staff_board_platform_cache')
    def test_config_rejects_role_not_cached_in_selected_server(
        self,
        platform_cache,
    ):
        platform_cache.return_value = self.assets
        payload = self._payload()
        payload['discord']['roles'][0]['id'] = '999'

        with self.assertRaisesRegex(
            ValueError,
            'selected Discord role is no longer available',
        ):
            _staff_board_clean_config(
                object(), payload,
                authorized_guild=lambda platform, guild_id: True,
            )

    @patch('app.questlog_web.views_admin._staff_board_platform_cache')
    def test_config_rejects_custom_emoji_from_another_server(
        self,
        platform_cache,
    ):
        platform_cache.return_value = self.assets
        payload = self._payload()
        payload['discord']['roles'][0]['emoji'] = '<:other:999>'

        with self.assertRaisesRegex(
            ValueError,
            'selected Discord emoji is not available',
        ):
            _staff_board_clean_config(
                object(), payload,
                authorized_guild=lambda platform, guild_id: True,
            )

    @patch('app.questlog_web.views_admin._staff_board_platform_cache')
    def test_legacy_person_rows_migrate_to_matching_roles(
        self,
        platform_cache,
    ):
        platform_cache.return_value = self.assets
        payload = self._payload()
        payload['discord'].pop('roles')
        payload['discord']['members'] = [{
            'id': '201',
            'role': 'Founder',
            'emoji': '<:questlog:301>',
        }]

        config = _staff_board_clean_config(
            object(), payload,
            authorized_guild=lambda platform, guild_id: True,
        )

        self.assertEqual(config['discord']['roles'][0]['id'], '401')
        self.assertEqual(
            config['discord']['roles'][0]['members'],
            [{'id': '201', 'name': 'Ryven'}],
        )

    @patch('app.questlog_web.views_admin._staff_board_platform_cache')
    def test_config_rejects_server_not_owned_by_linked_identity(
        self,
        platform_cache,
    ):
        platform_cache.return_value = self.assets

        with self.assertRaisesRegex(
            PermissionError,
            'Discord server is not available',
        ):
            _staff_board_clean_config(
                object(), self._payload(),
                authorized_guild=lambda platform, guild_id: platform != 'discord',
            )

    def test_shared_embed_payload_contains_selected_leadership(self):
        config = self._payload()
        config['discord']['roles'][0].update({
            'name': 'Founder',
            'members': [{'id': '201', 'name': 'Ryven'}],
        })

        embed = _staff_board_embed_payload(config, config['discord'])

        self.assertEqual(embed['title'], 'Meet the Team')
        self.assertEqual(embed['color'], 0x5865F2)
        self.assertEqual(embed['fields'], [{
            'name': '<:questlog:301> Founder',
            'value': '• <@201>',
            'inline': False,
        }])
        self.assertEqual(embed['action'], 'upsert_direct')
        self.assertEqual(embed['message_key'], 'community_staff_board')

    def test_publish_queues_the_board_for_discord_and_fluxer(self):
        config = self._payload()
        config['discord']['roles'][0].update({
            'name': 'Founder',
            'members': [{'id': '201', 'name': 'Ryven'}],
        })
        config['fluxer']['roles'][0].update({
            'name': 'Community Lead',
            'members': [{'id': '202', 'name': 'Drecq'}],
        })
        db = _PublishDb()

        @contextmanager
        def session():
            yield db

        request = SimpleNamespace(body=b'{"platform":"both"}')
        undecorated_view = (
            api_admin_staff_board_publish.__wrapped__.__wrapped__
        )
        with (
            patch(
                'app.questlog_web.views_admin.get_db_session',
                session,
            ),
            patch(
                'app.questlog_web.views_admin._staff_board_load',
                return_value=config,
            ),
            patch(
                'app.questlog_web.views_admin._staff_board_clean_config',
                return_value=config,
            ),
            patch('app.questlog_web.views_admin.log_admin_action'),
        ):
            response = undecorated_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(db.executions), 2)
        self.assertIn('discord_pending_broadcasts', db.executions[0][0])
        self.assertIn('fluxer_pending_broadcasts', db.executions[1][0])
        self.assertEqual(db.commits, 1)
        discord_embed = json.loads(db.executions[0][1]['payload'])
        fluxer_embed = json.loads(db.executions[1][1]['payload'])
        self.assertEqual(discord_embed['action'], 'upsert_direct')
        self.assertEqual(fluxer_embed['action'], 'upsert_direct')
        self.assertEqual(
            discord_embed['message_key'],
            'community_staff_board',
        )
        self.assertEqual(discord_embed['fields'][0]['name'], '<:questlog:301> Founder')
        self.assertEqual(fluxer_embed['fields'][0]['name'], '👑 Community Lead')

    def test_admin_routes_and_controls_are_present(self):
        self.assertEqual(
            reverse('questlog_web_api_admin_staff_board'),
            '/api/admin/staff-board/',
        )
        self.assertEqual(
            reverse('questlog_web_api_admin_staff_board_publish'),
            '/api/admin/staff-board/publish/',
        )
        self.assertEqual(
            reverse(
                'questlog_web_api_admin_staff_board_assets',
                args=['discord', '100'],
            ),
            '/api/admin/staff-board/discord/100/assets/',
        )

        template = (
            Path(__file__).resolve().parent
            / 'admin_operations'
            / 'templates'
            / 'questlog_web'
            / 'admin.html'
        ).read_text(encoding='utf-8')
        for expected in (
            'Community Leadership Boards',
            'staff-discord-guild-container',
            'staff-discord-channel-container',
            'staff-fluxer-guild-container',
            'staff-fluxer-channel-container',
            'staff-discord-roles',
            'staff-fluxer-roles',
            'data-staff-role',
            'data-staff-emoji',
            'Publish Enabled Boards',
        ):
            self.assertIn(expected, template)


class SidebarProgressTests(SimpleTestCase):
    def test_sidebar_exposes_each_progress_value_without_abbreviation(self):
        template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'partials'
            / 'web_sidebar.html'
        ).read_text(encoding='utf-8')

        for expected in (
            'Level {{ web_user.web_level',
            'Hero Points',
            'XP earned',
            'Legacy Rank',
            '{{ web_user.legacy_score|default:0 }} points',
            'Wanderer',
        ):
            self.assertIn(expected, template)

        active_progress = template.split(
            '<!-- Keep both progression systems readable',
            1,
        )[1].split('{% if False %}', 1)[0]
        self.assertNotIn('grid-cols-2', active_progress)
        self.assertNotIn('Lv.', active_progress)
