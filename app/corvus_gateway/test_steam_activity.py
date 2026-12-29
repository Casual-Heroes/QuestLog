"""Owner isolation and bounded Steam evidence; no live credentials or network."""

from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve
import requests

from app.lfg.lfg_api_auth import APIAuthError, APIPrincipal
from .auth import CORVUS_READ_SCOPE
from . import steam_activity as service
from app.questlog_web import steam_activity_shared as shared


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class SteamActivityTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.actor = SimpleNamespace(id=71, steam_id='00000000000000001', show_playing_status=True)
        self.actors = {71: self.actor}
        self.budgets = {}
        def charge(key, limit, now, minimum_spacing=0):
            hits = [stamp for stamp in self.budgets.get(key, []) if 0 <= now - stamp < 60]
            if len(hits) >= limit or (hits and now - hits[-1] < minimum_spacing):
                return 60
            self.budgets[key] = hits + [now]
            return 0
        handle = patch.object(shared, 'charge', side_effect=charge)
        handle.start()
        self.addCleanup(handle.stop)
        self.failures = {}
        def failure(owner, now, reason=None):
            if reason is not None:
                self.failures[owner] = (now + 60, reason)
            return self.failures[owner][1] if owner in self.failures and self.failures[owner][0] > now else None
        handle = patch.object(shared, 'upstream_failure', side_effect=failure)
        handle.start()
        self.addCleanup(handle.stop)
        for target, replacement in ((shared, 'budget_lock'),):
            handle = patch.object(target, replacement, side_effect=lambda owner: nullcontext())
            handle.start()
            self.addCleanup(handle.stop)
        handle = patch.object(shared, 'owner_snapshot', side_effect=lambda owner: SimpleNamespace(
            **vars(self.actors[owner]), generation=str(self.actors[owner].steam_id)))
        handle.start()
        self.addCleanup(handle.stop)
        self.factory = RequestFactory()
        self.lock = patch.object(service, '_owner_lock', side_effect=lambda owner: nullcontext())
        self.lock_mock = self.lock.start()
        self.addCleanup(self.lock.stop)
        self.clock = patch.object(service.time, 'time', return_value=1000)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.fetch = patch.object(service, '_fetch_player', return_value={
            'steamid': self.actor.steam_id, 'communityvisibilitystate': 3,
            'gameid': '1282100', 'gameextrainfo': 'Remnant II',
        })
        self.fetch_mock = self.fetch.start()
        self.addCleanup(self.fetch.stop)

    def run_activity(self, actor=None):
        if actor:
            self.actors[actor.id] = actor
        return service.activity_for_owner(actor or self.actor, 'fixture-key')

    def principal(self, actor=None, scopes=None):
        return APIPrincipal(key='fixture-client', actor=actor or self.actor,
                            scopes=frozenset(scopes if scopes is not None else {CORVUS_READ_SCOPE}),
                            client_key='fixture', is_token=True)

    def test_fixed_route_and_manifest_discovery(self):
        self.assertIs(resolve(service.ROUTE).func, service.steam_activity)
        from .views import manifest
        with patch('app.corvus_gateway.auth.resolve_api_principal', return_value=self.principal()):
            response = manifest(self.factory.get('/api/v1/corvus/manifest/'))
        record = json.loads(response.content)['resources']['steam_activity']
        self.assertEqual(record['url'], service.ROUTE)
        self.assertEqual(record['required_scope'], CORVUS_READ_SCOPE)
        self.assertFalse(record['accepts_account_selectors'])

    def test_visible_supported_game_and_minimal_output(self):
        payload, status = self.run_activity()
        self.assertEqual(status, 200)
        self.assertEqual(payload['activity'], 'playing')
        self.assertEqual(payload['game']['questlog_game_id'], 'remnant_2')
        self.assertEqual(payload['game']['steam_app_id'], 1282100)
        self.assertEqual(payload['observed_at'], '1970-01-01T00:16:40Z')
        encoded = json.dumps(payload)
        for forbidden in [self.actor.steam_id, 'fixture-key', 'personaname', 'profileurl', 'avatar', 'owner_user_id']:
            self.assertNotIn(forbidden, encoded)

    def test_unlinked_does_not_fetch(self):
        self.actor.steam_id = None
        payload, status = self.run_activity()
        self.assertEqual((status, payload['account_link'], payload['activity']), (200, 'unlinked', 'unknown'))
        self.fetch_mock.assert_not_called()

    def test_preference_denied_blocks_cached_evidence(self):
        self.run_activity()
        self.actor.show_playing_status = False
        payload, status = self.run_activity()
        self.assertEqual((status, payload['permission'], payload['game']), (200, 'denied', None))
        self.assertEqual(self.fetch_mock.call_count, 1)

    def test_private_profile_not_presented_as_not_playing(self):
        self.fetch_mock.return_value = {'communityvisibilitystate': 1}
        payload, status = self.run_activity()
        self.assertEqual(status, 200)
        self.assertEqual(payload['permission'], 'privacy_limited')
        self.assertEqual(payload['activity'], 'unknown')

    def test_public_profile_without_game_is_unknown(self):
        self.fetch_mock.return_value = {'communityvisibilitystate': 3, 'personastate': 0}
        payload, _ = self.run_activity()
        self.assertEqual(payload['activity'], 'unknown')
        self.assertEqual(payload['reason'], 'no_visible_active_game')

    def test_unsupported_and_shared_appid_never_guess_namespace(self):
        for appid, expected in [('999999999', 'unsupported'), ('1245620', 'ambiguous')]:
            with self.subTest(appid=appid):
                payload = service._parse_player({'gameid': appid, 'gameextrainfo': 'Untrusted game name'}, 1000)
                self.assertEqual(payload['game']['mapping'], expected)
                self.assertIsNone(payload['game']['questlog_game_id'])
                if expected == 'ambiguous':
                    self.assertEqual(payload['game']['questlog_game_candidates'], ['elden_ring', 'err'])

    def test_other_registered_hubs_map_by_appid_not_display_name(self):
        for appid, expected in [(1203620, 'enshrouded'), (39210, 'ffxiv'), (553850, 'helldivers_2')]:
            self.assertEqual(service._game(appid, 'Spoofed name')['questlog_game_id'], expected)
        self.assertIsNone(service._game(999999999, 'Elden Ring')['questlog_game_id'])

    def test_crimson_desert_maps_through_endpoint_and_cached_observation(self):
        self.fetch_mock.return_value = {'gameid': '3321460', 'gameextrainfo': 'Crimson Desert Enhanced'}
        without_cd = tuple(g for g in service.SOULSLIKE_GAMES if g.key != 'crimson_desert')
        with patch.object(service, 'SOULSLIKE_GAMES', without_cd):
            payload, status = self.run_activity()
            self.assertEqual(payload['game']['mapping'], 'unsupported')
        with patch('app.corvus_gateway.auth.resolve_api_principal', return_value=self.principal()):
            response = service.steam_activity(self.factory.get(service.ROUTE))
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['game']['steam_app_id'], 3321460)
        self.assertEqual(payload['game']['mapping'], 'supported')
        self.assertEqual(payload['game']['questlog_game_id'], 'crimson_desert')
        self.assertEqual(payload['game']['questlog_game_candidates'], ['crimson_desert'])
        self.assertEqual(payload['activity'], 'playing')
        self.fetch_mock.assert_called_once()

    def test_fresh_cache_avoids_repeated_upstream(self):
        self.run_activity()
        self.now.return_value = 1030
        payload, _ = self.run_activity()
        self.assertEqual(payload['age_seconds'], 30)
        self.assertEqual(payload['freshness'], 'fresh')
        self.fetch_mock.assert_called_once_with(self.actor.steam_id, 'fixture-key')

    def test_owner_and_relinked_identity_are_isolated(self):
        self.run_activity()
        other = SimpleNamespace(id=72, steam_id='00000000000000002', show_playing_status=True)
        self.fetch_mock.return_value = {'gameid': '999999999', 'gameextrainfo': 'Other game'}
        payload, _ = self.run_activity(other)
        self.assertEqual(payload['game']['display_name'], 'Other game')
        self.fetch_mock.assert_called_with(other.steam_id, 'fixture-key')
        self.actor.steam_id = '00000000000000003'
        self.assertEqual(self.run_activity()[1], 503, 'Relinking must not reset the upstream owner cooldown')
        self.now.return_value = 1031
        self.run_activity()
        self.fetch_mock.assert_called_with(self.actor.steam_id, 'fixture-key')
        self.assertEqual(self.fetch_mock.call_count, 3)

    def test_timeout_stale_evidence_cannot_be_spoken_as_current(self):
        self.run_activity()
        self.now.return_value = 1061
        self.fetch_mock.side_effect = requests.Timeout('do not expose upstream URL or identity')
        payload, status = self.run_activity()
        self.assertEqual((status, payload['freshness'], payload['activity']), (503, 'stale', 'unknown'))
        self.assertEqual(payload['observed_at'], '1970-01-01T00:16:40Z')
        self.assertIsNone(payload['game'])
        self.assertEqual(payload['reason'], 'steam_timeout')
        self.run_activity()
        self.assertEqual(self.fetch_mock.call_count, 2, 'Failure cooldown must suppress repeat upstream')

    def test_expired_cache_and_upstream_failure_are_unknown(self):
        self.run_activity()
        self.now.return_value = 1401
        self.fetch_mock.side_effect = requests.ConnectionError('sensitive diagnostic')
        payload, status = self.run_activity()
        self.assertEqual(status, 503)
        self.assertEqual(payload['freshness'], 'unknown')
        self.assertIsNone(payload['observed_at'])
        self.assertNotIn('sensitive diagnostic', json.dumps(payload))

    def test_missing_player_or_key_cannot_mean_offline(self):
        self.fetch_mock.return_value = None
        payload, status = self.run_activity()
        self.assertEqual((status, payload['activity']), (503, 'unknown'))
        self.assertEqual(payload['permission'], 'unknown')
        payload, status = service.activity_for_owner(self.actor, '')
        self.assertEqual(status, 503)
        self.assertEqual(payload['reason'], 'steam_service_unconfigured')

    def test_owner_rate_limit_and_busy_lock_fail_closed(self):
        for _ in range(6):
            self.assertEqual(self.run_activity()[1], 200)
        payload, status = self.run_activity()
        self.assertEqual(status, 429)
        self.assertGreater(payload['retry_after_seconds'], 0)
        self.assertEqual(self.fetch_mock.call_count, 1)
        self.lock_mock.side_effect = service.ActivityUnavailable('activity_busy')
        self.now.return_value = 1061
        with patch.object(shared.time, 'monotonic', side_effect=[0, 7]):
            self.assertEqual(self.run_activity()[1], 503)

    def test_selectors_overrides_and_bad_scope_are_rejected(self):
        with patch('app.corvus_gateway.auth.resolve_api_principal', return_value=self.principal()):
            for query in ['?steamid=00000000000000002', '?user_id=72', '?owner=72', '?q=x']:
                response = service.steam_activity(self.factory.get(service.ROUTE + query))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response['Cache-Control'], 'private, no-store')
            response = service.steam_activity(self.factory.get(service.ROUTE, HTTP_X_QUESTLOG_ACTOR_USER='72'))
            self.assertEqual(response.status_code, 403)
        self.fetch_mock.assert_not_called()
        with patch('app.corvus_gateway.auth.resolve_api_principal', return_value=self.principal(scopes={'lfg:*'})):
            self.assertEqual(service.steam_activity(self.factory.get(service.ROUTE)).status_code, 403)

    def test_authenticated_owner_is_the_only_service_argument(self):
        with patch('app.corvus_gateway.auth.resolve_api_principal', return_value=self.principal()), \
             patch.object(service, 'activity_for_owner', return_value=(service._base(1000), 200)) as activity:
            response = service.steam_activity(self.factory.get(service.ROUTE))
        self.assertIs(activity.call_args.args[0], self.actor)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(response['Vary'], 'Authorization')

    def test_no_auth_and_mutating_methods_never_fetch(self):
        with patch('app.corvus_gateway.auth.resolve_api_principal', side_effect=APIAuthError('invalid_token', 'Unauthorized', 401)):
            self.assertEqual(service.steam_activity(self.factory.get(service.ROUTE)).status_code, 401)
        response = service.steam_activity(self.factory.post(service.ROUTE))
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.fetch_mock.assert_not_called()


class SteamTransportTests(SimpleTestCase):
    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    @patch('app.corvus_gateway.steam_activity.requests.Session')
    def test_fixed_destination_header_secret_bound_response(self, session_cls):
        session = session_cls.return_value.__enter__.return_value
        response = session.get.return_value.__enter__.return_value
        response.status_code = 200
        response.headers = {}
        response.iter_content.return_value = [b'{"response":{"players":[{"steamid":"00000000000000001"}]}}']
        player = service._fetch_player('00000000000000001', 'fixture-key')
        self.assertEqual(player['steamid'], '00000000000000001')
        args, kwargs = session.get.call_args
        self.assertEqual(args[0], service.STEAM_URL)
        self.assertFalse(session.trust_env)
        self.assertFalse(kwargs['allow_redirects'])
        self.assertTrue(kwargs['stream'])
        self.assertEqual(kwargs['params'], {'steamids': '00000000000000001'})
        self.assertNotIn('fixture-key', args[0])
        for chunks in ([b'x' * (service.MAX_BYTES + 1)], [b'{"response":{"players":[{"steamid":"00000000000000002"}]}}']):
            response.iter_content.return_value = chunks
            with self.assertRaises(service.ActivityUnavailable):
                service._fetch_player('00000000000000001', 'fixture-key')

    @patch('app.corvus_gateway.steam_activity.get_engine')
    def test_lock_is_nonblocking_and_released_on_error(self, engine):
        db = engine.return_value.connect.return_value.__enter__.return_value
        db.execute.return_value.scalar.return_value = 1
        with self.assertRaises(ValueError):
            with service._owner_lock(71):
                raise ValueError('fixture')
        calls = db.execute.call_args_list
        self.assertEqual(str(calls[0].args[0]), 'SELECT GET_LOCK(:name, 0)')
        self.assertEqual(str(calls[-1].args[0]), 'SELECT RELEASE_LOCK(:name)')
