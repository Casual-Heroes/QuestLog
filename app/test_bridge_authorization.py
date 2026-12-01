import json
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import views
from app.questlog_web.bridge_authorization import (
    authenticated_fluxer_id,
    authorized_discord_guilds,
    authorized_fluxer_guilds,
    bridge_visible_to,
    validate_bridge_candidate,
)
from app.questlog_web import views_admin, views_bot_dashboard


class BridgeAuthorizationTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine(
            'sqlite://',
            connect_args={'check_same_thread': False},
            poolclass=StaticPool,
        )
        with self.engine.begin() as connection:
            connection.execute(text("""
                CREATE TABLE guilds (
                    guild_id INTEGER PRIMARY KEY,
                    owner_id INTEGER,
                    admin_roles TEXT,
                    cached_members TEXT,
                    updated_at INTEGER,
                    bot_present INTEGER,
                    left_at INTEGER,
                    guild_name TEXT,
                    cached_channels TEXT,
                    subscription_tier TEXT,
                    member_count INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE web_fluxer_guild_settings (
                    guild_id TEXT PRIMARY KEY,
                    owner_id TEXT,
                    admin_roles TEXT,
                    cached_members TEXT,
                    updated_at INTEGER,
                    bot_present INTEGER,
                    left_at INTEGER,
                    guild_name TEXT
                )
            """))
            connection.execute(text("""
                CREATE TABLE web_fluxer_guild_channels (
                    guild_id TEXT,
                    guild_name TEXT,
                    channel_id TEXT,
                    channel_name TEXT,
                    channel_type INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE web_community_bot_configs (
                    id INTEGER PRIMARY KEY,
                    community_id INTEGER,
                    platform TEXT,
                    guild_id TEXT,
                    guild_name TEXT,
                    channel_id TEXT,
                    channel_name TEXT,
                    webhook_url TEXT,
                    event_type TEXT,
                    is_enabled INTEGER,
                    created_at INTEGER,
                    updated_at INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE web_users (
                    discord_id TEXT,
                    fluxer_id TEXT,
                    is_banned INTEGER,
                    is_disabled INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE web_bridge_configs (
                    id INTEGER PRIMARY KEY,
                    name TEXT,
                    discord_guild_id TEXT,
                    discord_channel_id TEXT,
                    fluxer_guild_id TEXT,
                    fluxer_channel_id TEXT,
                    relay_discord_to_fluxer INTEGER,
                    relay_fluxer_to_discord INTEGER,
                    max_msg_len INTEGER,
                    enabled INTEGER,
                    created_at INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE web_fluxer_webhook_configs (
                    id INTEGER PRIMARY KEY,
                    event_type TEXT UNIQUE,
                    label TEXT,
                    webhook_url TEXT,
                    discord_webhook_url TEXT,
                    is_enabled INTEGER,
                    guild_id TEXT,
                    channel_id TEXT,
                    channel_name TEXT,
                    embed_color TEXT,
                    message_template TEXT,
                    embed_title TEXT,
                    embed_footer TEXT,
                    mention_role_id TEXT,
                    created_at INTEGER,
                    updated_at INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE fluxer_pending_broadcasts (
                    guild_id INTEGER,
                    channel_id INTEGER,
                    payload TEXT,
                    created_at INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE gamebot_configs (
                    instance_name TEXT PRIMARY KEY,
                    configured INTEGER,
                    game_type TEXT,
                    server_display_name TEXT,
                    discord_guild_id TEXT,
                    fluxer_guild_id TEXT,
                    guild_id TEXT,
                    platform TEXT
                )
            """))
            connection.execute(text("""
                CREATE TABLE discord_pending_broadcasts (
                    guild_id INTEGER,
                    channel_id INTEGER,
                    payload TEXT,
                    created_at INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE web_site_config (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT UNIQUE NOT NULL,
                    value TEXT,
                    updated_at INTEGER NOT NULL
                )
            """))
        self.db = Session(self.engine)
        self.now = 2_000_000

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def add_discord_guild(
        self, guild_id, owner_id, channel_id, *, member_ids=(), admin_roles=(),
    ):
        members = [{
            'id': str(member_id),
            'roles': ['900'] if str(member_id) in {str(x) for x in member_ids} else [],
        } for member_id in member_ids]
        self.db.execute(text("""
            INSERT INTO guilds (
                guild_id, owner_id, admin_roles, cached_members, updated_at,
                bot_present, left_at, guild_name, cached_channels
            ) VALUES (
                :guild_id, :owner_id, :admin_roles, :cached_members, :updated_at,
                1, NULL, :guild_name, :cached_channels
            )
        """), {
            'guild_id': int(guild_id),
            'owner_id': int(owner_id),
            'admin_roles': json.dumps(list(admin_roles)),
            'cached_members': json.dumps(members),
            'updated_at': self.now,
            'guild_name': f'Discord {guild_id}',
            'cached_channels': json.dumps([{
                'id': str(channel_id), 'name': 'general', 'type': 0,
            }]),
        })
        self.db.commit()

    def add_fluxer_guild(
        self, guild_id, owner_id, channel_id, *, member_ids=(), admin_roles=(),
    ):
        members = [{
            'id': str(member_id),
            'roles': ['800'] if str(member_id) in {str(x) for x in member_ids} else [],
        } for member_id in member_ids]
        self.db.execute(text("""
            INSERT INTO web_fluxer_guild_settings (
                guild_id, owner_id, admin_roles, cached_members, updated_at,
                bot_present, left_at, guild_name
            ) VALUES (
                :guild_id, :owner_id, :admin_roles, :cached_members, :updated_at,
                1, NULL, :guild_name
            )
        """), {
            'guild_id': str(guild_id),
            'owner_id': str(owner_id),
            'admin_roles': json.dumps(list(admin_roles)),
            'cached_members': json.dumps(members),
            'updated_at': self.now,
            'guild_name': f'Fluxer {guild_id}',
        })
        self.db.execute(text("""
            INSERT INTO web_fluxer_guild_channels (
                guild_id, channel_id, channel_name, channel_type
            ) VALUES (:guild_id, :channel_id, 'general', 0)
        """), {
            'guild_id': str(guild_id),
            'channel_id': str(channel_id),
        })
        self.db.commit()

    def link_user(self, discord_id, fluxer_id):
        self.db.execute(text("""
            INSERT INTO web_users (
                discord_id, fluxer_id, is_banned, is_disabled
            ) VALUES (:discord_id, :fluxer_id, 0, 0)
        """), {
            'discord_id': str(discord_id),
            'fluxer_id': str(fluxer_id),
        })
        self.db.commit()

    def insert_bridge(
        self, bridge_id=1, *, enabled=1,
        relay_discord_to_fluxer=1, relay_fluxer_to_discord=1,
    ):
        self.db.execute(text("""
            INSERT INTO web_bridge_configs (
                id, name, discord_guild_id, discord_channel_id,
                fluxer_guild_id, fluxer_channel_id,
                relay_discord_to_fluxer, relay_fluxer_to_discord,
                max_msg_len, enabled, created_at
            ) VALUES (
                :id, 'bridge', '100', '101', '200', '201',
                :relay_discord_to_fluxer, :relay_fluxer_to_discord,
                1000, :enabled, 1
            )
        """), {
            'id': bridge_id,
            'enabled': enabled,
            'relay_discord_to_fluxer': relay_discord_to_fluxer,
            'relay_fluxer_to_discord': relay_fluxer_to_discord,
        })
        self.db.commit()

    @contextmanager
    def db_context(self):
        yield self.db

    def test_picker_excludes_discord_guild_where_user_is_only_member(self):
        self.add_discord_guild(100, 999, 101, member_ids=(7,))
        self.add_discord_guild(110, 7, 111)

        guilds = authorized_discord_guilds(self.db, '7', now=self.now)

        self.assertEqual([guild['id'] for guild in guilds], ['110'])
        self.assertEqual(guilds[0]['channels'][0]['value'], '111')

    def test_discord_picker_filters_owner_before_limit(self):
        for guild_id in range(1000, 1501):
            self.add_discord_guild(guild_id, 999, guild_id + 10000)
        self.add_discord_guild(9999, 7, 19999)

        guilds = authorized_discord_guilds(self.db, '7', now=self.now)

        self.assertEqual([guild['id'] for guild in guilds], ['9999'])

    def test_fluxer_picker_filters_owner_before_limit(self):
        for guild_id in range(2000, 2501):
            self.add_fluxer_guild(guild_id, 999, guild_id + 10000)
        self.add_fluxer_guild(9999, 8, 19999)

        guilds = authorized_fluxer_guilds(self.db, '8', now=self.now)

        self.assertEqual([guild['id'] for guild in guilds], ['9999'])

    def test_candidate_requires_same_identity_to_own_both_servers(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 999, 201)

        valid, error = validate_bridge_candidate(
            self.db,
            discord_id='7',
            fluxer_id='8',
            discord_guild_id='100',
            discord_channel_id='101',
            fluxer_guild_id='200',
            fluxer_channel_id='201',
            now=self.now,
        )

        self.assertFalse(valid)
        self.assertIn('own the selected Fluxer server', error)

    def test_candidate_rejects_channel_from_another_server(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.link_user(7, 8)

        valid, error = validate_bridge_candidate(
            self.db,
            discord_id='7',
            fluxer_id='8',
            discord_guild_id='100',
            discord_channel_id='999',
            fluxer_guild_id='200',
            fluxer_channel_id='201',
            now=self.now,
        )

        self.assertFalse(valid)
        self.assertIn('does not belong', error)

    def test_authorized_owner_bridge_remains_valid(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.link_user(7, 8)

        valid, error = validate_bridge_candidate(
            self.db,
            discord_id='7',
            fluxer_id='8',
            discord_guild_id='100',
            discord_channel_id='101',
            fluxer_guild_id='200',
            fluxer_channel_id='201',
            now=self.now,
        )

        self.assertTrue(valid, error)

    def test_two_authenticated_endpoint_owners_can_validate_without_account_link(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)

        valid, error = validate_bridge_candidate(
            self.db,
            discord_id='7',
            fluxer_id='8',
            discord_guild_id='100',
            discord_channel_id='101',
            fluxer_guild_id='200',
            fluxer_channel_id='201',
        )

        self.assertTrue(valid, error)

    def test_cached_admin_role_alone_cannot_authorize_opposite_server(self):
        self.add_discord_guild(
            100, 999, 101, member_ids=(7,), admin_roles=('900',),
        )
        self.add_fluxer_guild(
            200, 999, 201, member_ids=(8,), admin_roles=('800',),
        )

        valid, error = validate_bridge_candidate(
            self.db,
            discord_id='7',
            fluxer_id='8',
            discord_guild_id='100',
            discord_channel_id='101',
            fluxer_guild_id='200',
            fluxer_channel_id='201',
            now=self.now,
        )

        self.assertFalse(valid)
        self.assertIn('Discord server', error)

    def test_platform_admin_flags_cannot_substitute_for_ownership(self):
        self.add_discord_guild(
            100, 999, 101, member_ids=(7,), admin_roles=('900',),
        )
        self.add_fluxer_guild(
            200, 999, 201, member_ids=(8,), admin_roles=('800',),
        )

        valid, error = validate_bridge_candidate(
            self.db,
            discord_id='7',
            fluxer_id='8',
            discord_guild_id='100',
            discord_channel_id='101',
            fluxer_guild_id='200',
            fluxer_channel_id='201',
            discord_access_granted=True,
            fluxer_access_granted=True,
            now=self.now,
        )

        self.assertFalse(valid)
        self.assertIn('own the selected Discord server', error)

    def test_fluxer_picker_only_contains_owned_servers(self):
        self.add_fluxer_guild(200, 999, 201, member_ids=(8,), admin_roles=('800',))
        self.add_fluxer_guild(210, 8, 211)

        guilds = authorized_fluxer_guilds(self.db, '8', now=self.now)

        self.assertEqual([guild['id'] for guild in guilds], ['210'])
        self.assertEqual(guilds[0]['channels'][0]['value'], '211')

    def test_duplicate_active_source_channel_is_rejected(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.link_user(7, 8)
        self.insert_bridge()

        valid, error = validate_bridge_candidate(
            self.db,
            discord_id='7',
            fluxer_id='8',
            discord_guild_id='100',
            discord_channel_id='101',
            fluxer_guild_id='200',
            fluxer_channel_id='201',
            now=self.now,
        )

        self.assertFalse(valid)
        self.assertIn('already belongs', error)

    def test_fluxer_create_api_rejects_tampered_discord_server(self):
        self.add_discord_guild(100, 999, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.link_user(7, 8)
        request = RequestFactory().post(
            '/api/dashboard/fluxer/200/bridges/',
            data=json.dumps({
                'discord_guild_id': '100',
                'discord_channel_id': '101',
                'fluxer_channel_id': '201',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(discord_id='7')
        request.fluxer_id = '8'
        request.session = {}

        with patch(
            'app.questlog_web.views_bot_dashboard.get_db_session',
            self.db_context,
        ):
            response = (
                views_bot_dashboard.api_fluxer_guild_bridges
                .__wrapped__.__wrapped__(request, '200')
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn('Discord server', response.content.decode())

    def test_discord_create_api_rejects_tampered_fluxer_server(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 999, 201)
        self.link_user(7, 8)
        request = RequestFactory().post(
            '/api/discord/100/bridges/',
            data=json.dumps({
                'discord_channel_id': '101',
                'fluxer_guild_id': '200',
                'fluxer_channel_id': '201',
            }),
            content_type='application/json',
        )
        request.session = {'discord_user': {'id': '7'}}

        with patch('app.db.get_db_session', self.db_context):
            response = (
                views.api_discord_guild_bridges
                .__wrapped__.__wrapped__(request, '100')
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn('Fluxer server', response.content.decode())

    def test_native_discord_admin_cannot_create_without_server_ownership(self):
        self.add_discord_guild(100, 999, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.link_user(7, 8)
        request = RequestFactory().post(
            '/api/discord/100/bridges/',
            data=json.dumps({
                'discord_channel_id': '101',
                'fluxer_guild_id': '200',
                'fluxer_channel_id': '201',
            }),
            content_type='application/json',
        )
        request.session = {'discord_user': {'id': '7'}}

        with patch('app.db.get_db_session', self.db_context):
            response = (
                views.api_discord_guild_bridges
                .__wrapped__.__wrapped__(request, '100')
            )

        self.assertEqual(response.status_code, 403)

    def test_site_admin_cannot_list_foreign_discord_channels(self):
        self.add_discord_guild(100, 999, 101, member_ids=(7,))
        request = RequestFactory().get('/api/admin/discord-guild/100/channels/')
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_discord_guild_channels
                .__wrapped__.__wrapped__(request, '100')
            )

        self.assertEqual(response.status_code, 404)

    def test_site_admin_discord_picker_matches_bridge_channel_types(self):
        self.add_discord_guild(100, 7, 101)
        self.db.execute(text(
            "UPDATE guilds SET cached_channels=:channels WHERE guild_id=100"
        ), {'channels': json.dumps([
            {'id': '101', 'name': 'text', 'type': 0},
            {'id': '102', 'name': 'announcement', 'type': 5},
            {'id': '103', 'name': 'voice', 'type': 2},
            {'id': '104', 'name': 'forum', 'type': 15},
            {'id': '105', 'name': 'unknown', 'type': 'invalid'},
        ])})
        self.db.commit()
        request = RequestFactory().get('/api/admin/discord-guild/100/channels/')
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_discord_guild_channels
                .__wrapped__.__wrapped__(request, '100')
            )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(
            {channel['id'] for channel in payload['channels']},
            {'101', '102'},
        )

    def test_site_admin_cannot_list_foreign_fluxer_channels(self):
        self.add_fluxer_guild(200, 999, 201, member_ids=(8,))
        request = RequestFactory().get('/api/admin/fluxer-guild/200/channels/')
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_fluxer_guild_channels
                .__wrapped__.__wrapped__(request, '200')
            )

        self.assertEqual(response.status_code, 404)

    def test_broadcast_fluxer_picker_only_lists_owned_servers(self):
        self.add_fluxer_guild(200, 8, 201)
        self.add_fluxer_guild(210, 999, 211, member_ids=(8,))
        request = RequestFactory().get('/api/admin/fluxer-guilds/')
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_fluxer_guilds
                .__wrapped__.__wrapped__(request)
            )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(
            [guild['id'] for guild in payload['guilds']],
            ['200'],
        )

    def test_quest_control_pickers_only_list_owned_servers(self):
        self.add_discord_guild(100, 7, 101)
        self.add_discord_guild(110, 999, 111, member_ids=(7,))
        self.add_fluxer_guild(200, 8, 201)
        self.add_fluxer_guild(210, 999, 211, member_ids=(8,))
        request = RequestFactory().get('/admin/quest-control/')
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )
        request.session = {}

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            discord_guilds, fluxer_guilds = (
                views_admin._qc_load_authorized_guilds(request)
            )

        self.assertEqual([guild['id'] for guild in discord_guilds], ['100'])
        self.assertEqual([guild['id'] for guild in fluxer_guilds], ['200'])

    def test_quest_control_page_redacts_preexisting_foreign_guild_link(self):
        self.add_discord_guild(110, 999, 111, member_ids=(7,))
        self.db.execute(text("""
            INSERT INTO gamebot_configs (
                instance_name, configured, game_type, server_display_name,
                discord_guild_id, fluxer_guild_id, guild_id, platform
            ) VALUES ('server-one', 1, 'Valheim', 'Server One',
                      '110', NULL, '110', 'discord')
        """))
        self.db.commit()
        request = RequestFactory().get('/admin/quest-control/')
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True, is_banned=False,
        )
        request.session = {}

        with (
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
            patch('app.db.get_engine', return_value=self.engine),
            patch('app.questlog_web.views_admin.render') as render,
        ):
            views_admin.admin_quest_control.__wrapped__.__wrapped__(request)

        context = render.call_args.args[2]
        self.assertEqual(context['discord_guilds'], [])
        self.assertEqual(context['bots'][0]['discord_guild_id'], '')
        self.assertIsNone(
            context['bots'][0]['config'].get('discord_guild_id')
        )
        self.assertIsNone(context['bots'][0]['config'].get('guild_id'))
        self.assertIsNone(context['bots'][0]['config'].get('platform'))
        self.assertEqual(context['bots'][0]['discord_channels'], [])

    def test_quest_control_link_rejects_foreign_direct_guild_id(self):
        self.add_discord_guild(100, 7, 101)
        self.add_discord_guild(110, 999, 111, member_ids=(7,))
        self.db.execute(text("""
            INSERT INTO gamebot_configs (
                instance_name, configured, game_type, server_display_name,
                discord_guild_id, fluxer_guild_id, guild_id, platform
            ) VALUES ('server-one', 1, 'Valheim', 'Server One',
                      '100', NULL, '100', 'discord')
        """))
        self.db.commit()
        request = RequestFactory().post(
            '/api/admin/quest-control/link-guild/',
            data=json.dumps({
                'instance_name': 'server-one',
                'discord_guild_id': '110',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )
        request.session = {}

        with (
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
            patch('app.db.get_engine', return_value=self.engine),
        ):
            response = (
                views_admin.api_quest_control_link_guild
                .__wrapped__.__wrapped__(request)
            )

        self.assertEqual(response.status_code, 403)
        linked = self.db.execute(text(
            "SELECT discord_guild_id FROM gamebot_configs "
            "WHERE instance_name='server-one'"
        )).scalar()
        self.assertEqual(linked, '100')

    def test_quest_control_link_allows_owned_direct_guild_id(self):
        self.add_discord_guild(100, 7, 101)
        self.db.execute(text("""
            INSERT INTO gamebot_configs (
                instance_name, configured, game_type, server_display_name,
                discord_guild_id, fluxer_guild_id, guild_id, platform
            ) VALUES ('server-one', 1, 'Valheim', 'Server One',
                      NULL, '200', '200', 'fluxer')
        """))
        self.db.commit()
        request = RequestFactory().post(
            '/api/admin/quest-control/link-guild/',
            data=json.dumps({
                'instance_name': 'server-one',
                'discord_guild_id': '100',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )
        request.session = {}

        with (
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
            patch('app.db.get_engine', return_value=self.engine),
        ):
            response = (
                views_admin.api_quest_control_link_guild
                .__wrapped__.__wrapped__(request)
            )

        self.assertEqual(response.status_code, 200)
        linked = self.db.execute(text(
            "SELECT discord_guild_id FROM gamebot_configs "
            "WHERE instance_name='server-one'"
        )).scalar()
        self.assertEqual(linked, '100')

    def test_quest_control_cannot_unlink_foreign_guild(self):
        self.add_discord_guild(110, 999, 111, member_ids=(7,))
        self.add_fluxer_guild(200, 8, 201)
        self.db.execute(text("""
            INSERT INTO gamebot_configs (
                instance_name, configured, game_type, server_display_name,
                discord_guild_id, fluxer_guild_id, guild_id, platform
            ) VALUES ('server-one', 1, 'Valheim', 'Server One',
                      '110', '200', '110', 'discord')
        """))
        self.db.commit()
        request = RequestFactory().post(
            '/api/admin/quest-control/link-guild/',
            data=json.dumps({
                'instance_name': 'server-one', 'discord_guild_id': '',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )
        request.session = {}
        with (
            patch('app.db.get_engine', return_value=self.engine),
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
        ):
            response = (
                views_admin.api_quest_control_link_guild
                .__wrapped__.__wrapped__(request)
            )
        self.assertEqual(response.status_code, 403)
        linked = self.db.execute(text(
            "SELECT discord_guild_id FROM gamebot_configs "
            "WHERE instance_name='server-one'"
        )).scalar()
        self.assertEqual(linked, '110')

    def test_subscriber_crud_is_scoped_to_owned_guilds(self):
        self.add_fluxer_guild(100, 8, 101)
        self.add_fluxer_guild(200, 999, 201, member_ids=(8,))
        self.db.execute(text("""
            INSERT INTO web_community_bot_configs (
                id, platform, guild_id, guild_name, channel_id, channel_name,
                event_type, is_enabled, created_at, updated_at
            ) VALUES
                (1, 'fluxer', '100', 'Owned', '101', 'general',
                 'lfg_announce', 1, 1, 1),
                (2, 'fluxer', '200', 'Foreign', '201', 'general',
                 'lfg_announce', 1, 1, 1)
        """))
        self.db.commit()
        user = SimpleNamespace(discord_id='7', fluxer_id='8', is_admin=True)
        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            list_request = RequestFactory().get('/api/admin/subscribers/')
            list_request.web_user = user
            listed = (
                views_admin.api_admin_fluxer_subscribers
                .__wrapped__.__wrapped__(list_request)
            )
            delete_request = RequestFactory().delete('/api/admin/subscribers/2/')
            delete_request.web_user = user
            deleted = (
                views_admin.api_admin_fluxer_subscriber_detail
                .__wrapped__.__wrapped__(delete_request, 2)
            )
            create_request = RequestFactory().post(
                '/api/admin/subscribers/',
                data=json.dumps({'platform': 'fluxer', 'guild_id': '200'}),
                content_type='application/json',
            )
            create_request.web_user = user
            created = (
                views_admin.api_admin_fluxer_subscribers
                .__wrapped__.__wrapped__(create_request)
            )
        self.assertEqual(
            [item['guild_id'] for item in json.loads(listed.content)['configs']],
            ['100'],
        )
        self.assertEqual(deleted.status_code, 404)
        self.assertEqual(created.status_code, 404)
        self.assertEqual(
            self.db.execute(text(
                'SELECT COUNT(*) FROM web_community_bot_configs WHERE id=2'
            )).scalar(),
            1,
        )

    def test_foreign_notification_config_cannot_be_cleared(self):
        self.add_fluxer_guild(200, 999, 201, member_ids=(8,))
        self.db.execute(text("""
            INSERT INTO web_fluxer_webhook_configs (
                id, event_type, label, is_enabled, guild_id, channel_id,
                message_template, created_at, updated_at
            ) VALUES (1, 'new_post', 'New post', 1, '200', '201',
                      'original', 1, 1)
        """))
        self.db.commit()
        request = RequestFactory().put(
            '/api/admin/fluxer-webhooks/1/',
            data=json.dumps({
                'guild_id': '', 'channel_id': '',
                'message_template': 'changed', 'is_enabled': False,
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )
        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_fluxer_webhook_detail
                .__wrapped__.__wrapped__(request, 1)
            )
        self.assertEqual(response.status_code, 404)
        row = self.db.execute(text(
            'SELECT guild_id, channel_id, message_template, is_enabled '
            'FROM web_fluxer_webhook_configs WHERE id=1'
        )).fetchone()
        self.assertEqual(tuple(row), ('200', '201', 'original', 1))

    def test_signup_log_save_preserves_redacted_foreign_destination(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 999, 201, member_ids=(8,))
        stored = {
            'signup_log_enabled': '1',
            'signup_log_discord_guild_id': '100',
            'signup_log_discord_channel_id': '101',
            'signup_log_fluxer_guild_id': '200',
            'signup_log_fluxer_channel_id': '201',
        }
        for key, value in stored.items():
            self.db.execute(text(
                'INSERT INTO web_site_config (key, value, updated_at) '
                'VALUES (:key, :value, 1)'
            ), {'key': key, 'value': value})
        self.db.commit()
        request = RequestFactory().put(
            '/api/admin/signup-log/',
            data=json.dumps({
                'is_enabled': False,
                'discord_guild_id': '100', 'discord_channel_id': '101',
                'fluxer_guild_id': '', 'fluxer_channel_id': '',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )
        with (
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
            patch('app.questlog_web.views_admin.log_admin_action'),
        ):
            response = (
                views_admin.api_admin_signup_log_config
                .__wrapped__.__wrapped__(request)
            )
        self.assertEqual(response.status_code, 200)
        values = dict(self.db.execute(text(
            'SELECT key, value FROM web_site_config'
        )).fetchall())
        self.assertEqual(values['signup_log_fluxer_guild_id'], '200')
        self.assertEqual(values['signup_log_fluxer_channel_id'], '201')
        self.assertEqual(values['signup_log_enabled'], '1')

    def test_staff_board_save_preserves_foreign_platform_and_shared_copy(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 999, 201, member_ids=(8,))
        stored = {
            'title': 'Original title', 'description': 'Original description',
            'footer': 'Original footer', 'color': '#5865F2',
            'discord': {
                'enabled': True, 'guild_id': '100', 'channel_id': '101',
                'roles': [], 'members': [],
            },
            'fluxer': {
                'enabled': True, 'guild_id': '200', 'channel_id': '201',
                'roles': [], 'members': [],
            },
        }
        self.db.execute(text(
            'INSERT INTO web_site_config (key, value, updated_at) '
            'VALUES (:key, :value, 1)'
        ), {
            'key': views_admin._STAFF_BOARD_CONFIG_KEY,
            'value': json.dumps(stored),
        })
        self.db.commit()
        submitted = json.loads(json.dumps(stored))
        submitted['title'] = 'Attacker replacement'
        submitted['fluxer'] = {
            'enabled': False, 'guild_id': '', 'channel_id': '',
            'roles': [], 'members': [],
        }
        request = RequestFactory().put(
            '/api/admin/staff-board/', data=json.dumps(submitted),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )
        assets = {
            'channels': [{'id': '101', 'name': 'general', 'type': 0}],
            'roles': [], 'members': [], 'emojis': [],
            'unicode_emojis': [],
        }
        with (
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
            patch(
                'app.questlog_web.views_admin._staff_board_platform_cache',
                return_value=assets,
            ),
            patch('app.questlog_web.views_admin.log_admin_action'),
        ):
            response = (
                views_admin.api_admin_staff_board
                .__wrapped__.__wrapped__(request)
            )
        self.assertEqual(response.status_code, 200)
        saved = json.loads(self.db.execute(text(
            'SELECT value FROM web_site_config WHERE key=:key'
        ), {'key': views_admin._STAFF_BOARD_CONFIG_KEY}).scalar())
        self.assertEqual(saved['title'], 'Original title')
        self.assertEqual(saved['fluxer'], stored['fluxer'])

    def test_staff_board_assets_hide_foreign_server(self):
        self.add_discord_guild(100, 999, 101, member_ids=(7,))
        request = RequestFactory().get(
            '/api/admin/staff-board/assets/discord/100/'
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_staff_board_assets
                .__wrapped__.__wrapped__(request, 'discord', '100')
            )

        self.assertEqual(response.status_code, 404)

    def test_staff_board_publish_rechecks_server_ownership(self):
        self.add_discord_guild(100, 999, 101, member_ids=(7,))
        config = {
            'title': 'Meet the Team',
            'description': '',
            'footer': '',
            'color': '#5865F2',
            'discord': {
                'enabled': True,
                'guild_id': '100',
                'channel_id': '101',
                'roles': [],
                'members': [],
            },
            'fluxer': {
                'enabled': False,
                'guild_id': '',
                'channel_id': '',
                'roles': [],
                'members': [],
            },
        }
        request = RequestFactory().post(
            '/api/admin/staff-board/publish/',
            data=json.dumps({'platform': 'discord'}),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with (
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
            patch(
                'app.questlog_web.views_admin._staff_board_load',
                return_value=config,
            ),
        ):
            response = (
                views_admin.api_admin_staff_board_publish
                .__wrapped__.__wrapped__(request)
            )

        self.assertEqual(response.status_code, 403)

    def test_selected_staff_publish_ignores_unrelated_stale_platform(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 999, 201)
        config = {
            'title': 'Meet the Team',
            'description': '',
            'footer': '',
            'color': '#5865F2',
            'discord': {
                'enabled': True,
                'guild_id': '100',
                'channel_id': '101',
                'roles': [{'id': '401', 'emoji': '🛡️'}],
                'members': [],
            },
            'fluxer': {
                'enabled': True,
                'guild_id': '200',
                'channel_id': '201',
                'roles': [],
                'members': [],
            },
        }
        assets = {
            'channels': [{'id': '101', 'name': 'staff', 'type': 0}],
            'roles': [{'id': '401', 'name': 'Founder', 'position': 10}],
            'members': [],
            'emojis': [],
            'unicode_emojis': ['🛡️'],
        }
        request = RequestFactory().post(
            '/api/admin/staff-board/publish/',
            data=json.dumps({'platform': 'discord'}),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with (
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
            patch(
                'app.questlog_web.views_admin._staff_board_load',
                return_value=config,
            ),
            patch(
                'app.questlog_web.views_admin._staff_board_platform_cache',
                return_value=assets,
            ),
            patch('app.questlog_web.views_admin.log_admin_action'),
        ):
            response = (
                views_admin.api_admin_staff_board_publish
                .__wrapped__.__wrapped__(request)
            )

        self.assertEqual(response.status_code, 200)
        queued = self.db.execute(text(
            'SELECT COUNT(*) FROM discord_pending_broadcasts'
        )).scalar()
        self.assertEqual(queued, 1)

    def test_broadcast_test_send_rejects_foreign_fluxer_destination(self):
        self.add_fluxer_guild(200, 999, 201, member_ids=(8,))
        self.db.execute(text("""
            INSERT INTO web_fluxer_webhook_configs (
                id, event_type, label, is_enabled, guild_id, channel_id,
                created_at, updated_at
            ) VALUES (1, 'new_post', 'New post', 1, '200', '201', 1, 1)
        """))
        self.db.commit()
        request = RequestFactory().post('/api/admin/fluxer-webhooks/1/test/')
        request.web_user = SimpleNamespace(
            username='admin', discord_id='7', fluxer_id='8', is_admin=True,
        )

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_fluxer_webhook_test
                .__wrapped__.__wrapped__(request, 1)
            )

        self.assertEqual(response.status_code, 403)
        queued = self.db.execute(text(
            'SELECT COUNT(*) FROM fluxer_pending_broadcasts'
        )).scalar()
        self.assertEqual(queued, 0)

    def test_broadcast_test_send_still_queues_for_owned_destination(self):
        self.add_fluxer_guild(200, 8, 201)
        self.db.execute(text("""
            INSERT INTO web_fluxer_webhook_configs (
                id, event_type, label, is_enabled, guild_id, channel_id,
                created_at, updated_at
            ) VALUES (1, 'new_post', 'New post', 1, '200', '201', 1, 1)
        """))
        self.db.commit()
        request = RequestFactory().post('/api/admin/fluxer-webhooks/1/test/')
        request.web_user = SimpleNamespace(
            username='admin', discord_id='7', fluxer_id='8', is_admin=True,
        )

        with (
            patch(
                'app.questlog_web.views_admin.get_db_session', self.db_context,
            ),
            patch('app.questlog_web.views_admin.log_admin_action'),
        ):
            response = (
                views_admin.api_admin_fluxer_webhook_test
                .__wrapped__.__wrapped__(request, 1)
            )

        self.assertEqual(response.status_code, 200)
        queued = self.db.execute(text(
            'SELECT COUNT(*) FROM fluxer_pending_broadcasts'
        )).scalar()
        self.assertEqual(queued, 1)

    def test_site_admin_cannot_create_bridge_for_foreign_server(self):
        self.add_discord_guild(100, 999, 101, member_ids=(7,))
        self.add_fluxer_guild(200, 8, 201)
        request = RequestFactory().post(
            '/api/admin/bridge-configs/',
            data=json.dumps({
                'discord_guild_id': '100',
                'discord_channel_id': '101',
                'fluxer_guild_id': '200',
                'fluxer_channel_id': '201',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_bridge_configs
                .__wrapped__.__wrapped__(request)
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn('own the selected Discord server', response.content.decode())

    def test_site_admin_bridge_picker_and_list_are_owner_scoped(self):
        self.add_discord_guild(100, 7, 101)
        self.add_discord_guild(110, 999, 111, member_ids=(7,))
        self.add_fluxer_guild(200, 8, 201)
        self.add_fluxer_guild(210, 999, 211, member_ids=(8,))
        self.link_user(7, 8)
        self.insert_bridge(bridge_id=1)
        self.db.execute(text("""
            INSERT INTO web_bridge_configs (
                id, name, discord_guild_id, discord_channel_id,
                fluxer_guild_id, fluxer_channel_id,
                relay_discord_to_fluxer, relay_fluxer_to_discord,
                max_msg_len, enabled, created_at
            ) VALUES (2, 'foreign', '110', '111', '210', '211', 1, 1, 1000, 1, 1)
        """))
        self.db.execute(text("""
            INSERT INTO web_community_bot_configs (
                id, platform, guild_id, guild_name, channel_id, channel_name,
                event_type, is_enabled, created_at, updated_at
            ) VALUES
                (1, 'discord', '100', 'owned', '101', 'general', 'post', 1, 1, 1),
                (2, 'discord', '110', 'foreign', '111', 'general', 'post', 1, 1, 1),
                (3, 'fluxer', '200', 'owned', '201', 'general', 'post', 1, 1, 1),
                (4, 'fluxer', '210', 'foreign', '211', 'general', 'post', 1, 1, 1)
        """))
        self.db.commit()
        request = RequestFactory().get('/api/admin/bot-network/')
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id='8', is_admin=True,
        )

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_bot_network
                .__wrapped__.__wrapped__(request)
            )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(
            [guild['guild_id'] for guild in payload['bridge_discord_guilds']],
            ['100'],
        )
        self.assertEqual(
            [guild['guild_id'] for guild in payload['bridge_fluxer_guilds']],
            ['200'],
        )
        self.assertEqual(
            [guild['guild_id'] for guild in payload['discord_guilds']],
            ['100'],
        )
        self.assertEqual(
            [guild['guild_id'] for guild in payload['fluxer_guilds']],
            ['200'],
        )
        self.assertEqual(
            [config['id'] for config in payload['network_configs']],
            [1, 3],
        )
        self.assertEqual([bridge['id'] for bridge in payload['bridges']], [1])
        bridge = payload['bridges'][0]
        self.assertEqual(
            (bridge['discord_guild_name'], bridge['discord_channel_name'],
             bridge['fluxer_guild_name'], bridge['fluxer_channel_name']),
            ('Discord 100', 'general', 'Fluxer 200', 'general'),
        )

    def test_existing_bridge_remains_visible_to_discord_owner_without_fluxer_link(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.insert_bridge(bridge_id=1)
        request = RequestFactory().get('/api/admin/bot-network/')
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id=None, is_admin=True,
        )
        request.session = {}

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ):
            response = (
                views_admin.api_admin_bot_network
                .__wrapped__.__wrapped__(request)
            )

        payload = json.loads(response.content)
        self.assertEqual([bridge['id'] for bridge in payload['bridges']], [1])
        self.assertEqual(payload['bridge_fluxer_guilds'], [])
        self.assertEqual(payload['bridges'][0]['discord_channel_name'], 'general')
        self.assertNotIn('fluxer_channel_name', payload['bridges'][0])

    def test_fresh_fluxer_dashboard_session_is_valid_owner_proof(self):
        request = RequestFactory().get('/dashboard/fluxer/')
        request.web_user = SimpleNamespace(discord_id='7', fluxer_id=None)
        request.session = {
            'fluxer_session_id': '8',
            'fluxer_session_ts': int(time.time()),
        }

        self.assertEqual(authenticated_fluxer_id(request), '8')

    def test_expired_fluxer_dashboard_session_is_not_owner_proof(self):
        request = RequestFactory().get('/dashboard/fluxer/')
        request.web_user = SimpleNamespace(discord_id='7', fluxer_id=None)
        request.session = {
            'fluxer_session_id': '8',
            'fluxer_session_ts': int(time.time()) - 604801,
        }

        self.assertEqual(authenticated_fluxer_id(request), '')

    def test_historical_bridge_stays_visible_to_owner_after_bot_leaves(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.insert_bridge()
        self.db.execute(text(
            "UPDATE guilds SET bot_present=0, left_at=1 WHERE guild_id=100"
        ))
        self.db.commit()
        bridge = SimpleNamespace(
            discord_guild_id='100', fluxer_guild_id='200',
        )

        self.assertTrue(bridge_visible_to(
            self.db, bridge, discord_id='7', fluxer_id='',
        ))

    def test_fluxer_owner_can_list_bridge_after_bot_leaves(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.insert_bridge()
        self.db.execute(text("""
            UPDATE web_fluxer_guild_settings
            SET bot_present=0, left_at=1 WHERE guild_id='200'
        """))
        self.db.commit()
        request = RequestFactory().get('/api/dashboard/fluxer/200/bridges/')
        request.web_user = None
        request.fluxer_id = '8'
        request.session = {}

        with patch(
            'app.questlog_web.views_bot_dashboard.get_db_session',
            self.db_context,
        ):
            response = (
                views_bot_dashboard.api_fluxer_guild_bridges
                .__wrapped__.__wrapped__(request, '200')
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['bridges'][0]['id'], 1)

    def test_discord_lite_owner_can_list_existing_bridge(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.insert_bridge()
        request = RequestFactory().get('/api/discord/100/bridges/')
        request.web_user = None
        request.session = {
            'discord_session_id': '7',
            'discord_session_ts': int(time.time()),
        }

        with patch('app.db.get_db_session', self.db_context):
            response = (
                views.api_discord_guild_bridges
                .__wrapped__.__wrapped__(request, '100')
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['bridges'][0]['id'], 1)

    def test_one_endpoint_owner_can_disable_existing_bridge(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.insert_bridge()
        request = RequestFactory().patch(
            '/api/admin/bridge-configs/1/',
            data=json.dumps({'enabled': False}),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            discord_id='7', fluxer_id=None, is_admin=True,
        )
        request.session = {}

        with patch(
            'app.questlog_web.views_admin.get_db_session', self.db_context,
        ), patch('app.questlog_web.views_admin.log_admin_action'):
            response = (
                views_admin.api_admin_bridge_config_detail
                .__wrapped__.__wrapped__(request, 1)
            )

        self.assertEqual(response.status_code, 200)
        enabled = self.db.execute(text(
            'SELECT enabled FROM web_bridge_configs WHERE id=1'
        )).scalar()
        self.assertEqual(enabled, 0)

    def test_fluxer_update_api_rejects_tampered_discord_server(self):
        self.add_discord_guild(100, 7, 101)
        self.add_discord_guild(110, 999, 111)
        self.add_fluxer_guild(200, 8, 201)
        self.link_user(7, 8)
        self.insert_bridge()
        request = RequestFactory().patch(
            '/api/dashboard/fluxer/200/bridges/1/',
            data=json.dumps({
                'discord_guild_id': '110',
                'discord_channel_id': '111',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(discord_id='7')
        request.fluxer_id = '8'
        request.session = {}

        with patch(
            'app.questlog_web.views_bot_dashboard.get_db_session',
            self.db_context,
        ):
            response = (
                views_bot_dashboard.api_fluxer_guild_bridge_detail
                .__wrapped__.__wrapped__(request, '200', 1)
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn('Discord server', response.content.decode())

    def test_discord_update_api_rejects_tampered_fluxer_server(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.add_fluxer_guild(210, 999, 211)
        self.link_user(7, 8)
        self.insert_bridge()
        request = RequestFactory().patch(
            '/api/discord/100/bridges/1/',
            data=json.dumps({
                'fluxer_guild_id': '210',
                'fluxer_channel_id': '211',
            }),
            content_type='application/json',
        )
        request.session = {'discord_user': {'id': '7'}}

        with patch('app.db.get_db_session', self.db_context):
            response = (
                views.api_discord_guild_bridge_detail
                .__wrapped__.__wrapped__(request, '100', 1)
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn('Fluxer server', response.content.decode())

    def test_owned_bridge_non_endpoint_update_stays_available(self):
        self.add_discord_guild(100, 7, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.link_user(7, 8)
        self.insert_bridge()
        request = RequestFactory().patch(
            '/api/dashboard/fluxer/200/bridges/1/',
            data=json.dumps({'name': 'Reviewed bridge'}),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(discord_id='7')
        request.fluxer_id = '8'
        request.session = {}

        with patch(
            'app.questlog_web.views_bot_dashboard.get_db_session',
            self.db_context,
        ):
            response = (
                views_bot_dashboard.api_fluxer_guild_bridge_detail
                .__wrapped__.__wrapped__(request, '200', 1)
            )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['bridge']['name'], 'Reviewed bridge')

    def test_one_endpoint_owner_cannot_activate_opposite_direction(self):
        self.add_discord_guild(100, 999, 101)
        self.add_fluxer_guild(200, 8, 201)
        self.link_user(7, 8)
        self.insert_bridge(relay_discord_to_fluxer=0)
        request = RequestFactory().patch(
            '/api/dashboard/fluxer/200/bridges/1/',
            data=json.dumps({'relay_discord_to_fluxer': True}),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(discord_id='7')
        request.fluxer_id = '8'
        request.session = {}

        with patch(
            'app.questlog_web.views_bot_dashboard.get_db_session',
            self.db_context,
        ):
            response = (
                views_bot_dashboard.api_fluxer_guild_bridge_detail
                .__wrapped__.__wrapped__(request, '200', 1)
            )

        self.assertEqual(response.status_code, 403)
        stored = self.db.execute(text("""
            SELECT relay_discord_to_fluxer
            FROM web_bridge_configs WHERE id = 1
        """)).scalar()
        self.assertEqual(stored, 0)
