import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, SimpleTestCase


def _request_with_session(method, path, payload=None):
    factory = RequestFactory()
    request = getattr(factory, method)(
        path,
        data=json.dumps(payload) if payload is not None else None,
        content_type='application/json',
        HTTP_ACCEPT='application/json',
    )
    SessionMiddleware(lambda _request: None).process_request(request)
    request.user = SimpleNamespace(is_authenticated=False, is_superuser=False)
    return request


class _CacheMiss:
    def get(self, _key):
        return None

    def set(self, _key, _value, ttl=None):
        return None


class _Query:
    def __init__(self, value):
        self.value = value

    def filter_by(self, **_kwargs):
        return self

    def first(self):
        return self.value


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class GamePresenceDashboardSecurityTests(SimpleTestCase):
    def test_discord_rejects_cross_guild_admin_session(self):
        from app.views import api_settings_update

        request = _request_with_session(
            'post', '/api/guild/200/settings/update/',
            {'game_presence_enabled': True, 'game_presence_channel_id': '222'},
        )
        request.session['discord_user'] = {'id': '42'}
        request.session['discord_admin_guilds'] = [{'id': '100'}]

        with patch('app.discord_cache.get_cache', return_value=_CacheMiss()), \
             patch('app.views.check_custom_admin_roles', return_value=False):
            response = api_settings_update(request, guild_id='200')

        self.assertEqual(response.status_code, 403)

    def test_discord_rejects_channel_from_another_guild(self):
        from app.models import Guild
        from app.views import api_settings_update

        guild = Guild(guild_id=200, guild_name='Guild 200')
        guild.cached_channels = json.dumps([{'id': '222', 'name': 'allowed', 'type': 0}])

        class FakeDb:
            def query(self, _model):
                return _Query(guild)

        @contextmanager
        def fake_session():
            yield FakeDb()

        request = _request_with_session(
            'post', '/api/guild/200/settings/update/',
            {'game_presence_enabled': True, 'game_presence_channel_id': '999'},
        )
        request.session['discord_user'] = {'id': '42'}
        request.session['discord_admin_guilds'] = [{'id': '200'}]

        with patch('app.discord_cache.get_cache', return_value=_CacheMiss()), \
             patch('app.db.get_db_session', fake_session):
            response = api_settings_update(request, guild_id='200')

        self.assertEqual(response.status_code, 400)
        self.assertIn('this Discord server', json.loads(response.content)['error'])

    def test_discord_saves_only_the_route_guild_and_cached_channel(self):
        from app.models import Guild
        from app.questlog_web.models import WebCommunityBotConfig
        from app.views import api_settings_update

        guild = Guild(guild_id=200, guild_name='Guild 200')
        guild.cached_channels = json.dumps([{'id': '222', 'name': 'game-time', 'type': 0}])
        added = []

        class FakeDb:
            def query(self, model):
                return _Query(guild if model is Guild else None)

            def add(self, value):
                added.append(value)

            def commit(self):
                return None

        @contextmanager
        def fake_session():
            yield FakeDb()

        request = _request_with_session(
            'post', '/api/guild/200/settings/update/',
            {'game_presence_enabled': True, 'game_presence_channel_id': '222'},
        )
        request.session['discord_user'] = {'id': '42'}
        request.session['discord_admin_guilds'] = [{'id': '200'}]

        with patch('app.discord_cache.get_cache', return_value=_CacheMiss()), \
             patch('app.db.get_db_session', fake_session):
            response = api_settings_update(request, guild_id='200')

        config = next(value for value in added if isinstance(value, WebCommunityBotConfig))
        self.assertEqual(response.status_code, 200)
        self.assertEqual((config.platform, config.guild_id, config.channel_id), ('discord', '200', '222'))
        self.assertTrue(config.is_enabled)

    def test_fluxer_rejects_cross_guild_owner(self):
        from app.questlog_web.views_bot_dashboard import api_fluxer_guild_settings

        settings = SimpleNamespace(owner_id='84', admin_roles=None, cached_members=None, updated_at=0)

        class FakeDb:
            def query(self, _model):
                return _Query(settings)

        @contextmanager
        def fake_session():
            yield FakeDb()

        request = _request_with_session(
            'post', '/api/dashboard/fluxer/guild-b/settings/',
            {'game_presence_enabled': True, 'game_presence_channel_id': '222'},
        )
        request.session['fluxer_session_id'] = '42'
        request.session['fluxer_session_ts'] = 4102444800

        with patch('app.questlog_web.helpers.get_web_user', return_value=None), \
             patch('app.questlog_web.helpers.get_db_session', fake_session):
            response = api_fluxer_guild_settings(request, guild_id='guild-b')

        self.assertEqual(response.status_code, 403)

    def test_fluxer_rejects_channel_from_another_guild(self):
        from app.questlog_web.views_bot_dashboard import api_fluxer_guild_settings

        class FakeDb:
            def execute(self, statement, _params=None):
                sql = str(statement)
                if 'channel_id, channel_name' in sql:
                    return _Rows([('222', 'allowed')])
                if 'SELECT channel_id' in sql:
                    return _Rows([('222',)])
                return _Rows([])

        @contextmanager
        def fake_session():
            yield FakeDb()

        request = _request_with_session(
            'post', '/api/dashboard/fluxer/guild-b/settings/',
            {'game_presence_enabled': True, 'game_presence_channel_id': '999'},
        )
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=True)

        with patch('app.questlog_web.helpers.get_web_user', return_value=None), \
             patch('app.questlog_web.views_bot_dashboard.get_db_session', fake_session):
            response = api_fluxer_guild_settings(request, guild_id='guild-b')

        self.assertEqual(response.status_code, 400)
        self.assertIn('this Fluxer server', json.loads(response.content)['error'])

    def test_fluxer_saves_only_the_route_guild_and_cached_channel(self):
        from app.questlog_web.models import WebCommunityBotConfig, WebFluxerGuildSettings
        from app.questlog_web.views_bot_dashboard import api_fluxer_guild_settings

        settings = WebFluxerGuildSettings(guild_id='guild-b', guild_name='Guild B')
        added = []

        class FakeDb:
            def query(self, model):
                return _Query(settings if model is WebFluxerGuildSettings else None)

            def execute(self, statement, _params=None):
                sql = str(statement)
                if 'channel_id, channel_name' in sql:
                    return _Rows([('222', 'game-time')])
                if 'SELECT channel_id' in sql:
                    return _Rows([('222',)])
                return _Rows([])

            def add(self, value):
                added.append(value)

            def commit(self):
                return None

            def refresh(self, _value):
                return None

        @contextmanager
        def fake_session():
            yield FakeDb()

        request = _request_with_session(
            'post', '/api/dashboard/fluxer/guild-b/settings/',
            {'game_presence_enabled': True, 'game_presence_channel_id': '222'},
        )
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=True)

        with patch('app.questlog_web.helpers.get_web_user', return_value=None), \
             patch('app.questlog_web.views_bot_dashboard.get_db_session', fake_session):
            response = api_fluxer_guild_settings(request, guild_id='guild-b')

        config = next(value for value in added if isinstance(value, WebCommunityBotConfig))
        self.assertEqual(response.status_code, 200)
        self.assertEqual((config.platform, config.guild_id, config.channel_id), ('fluxer', 'guild-b', '222'))
        self.assertTrue(config.is_enabled)
