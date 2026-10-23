import json
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase

from app.helldivers_2.service import (
    HelldiversDataError,
    _CACHE_KEY,
    _PLANETS_CACHE_KEY,
    _PLANETS_STALE_CACHE_KEY,
    _SNAPSHOT_LOCK_KEY,
    _STALE_CACHE_KEY,
    _get_json,
    _normalize,
    _normalize_planets,
    command_center_status,
    planetary_database_status,
)


class HelldiversCommandServiceTests(SimpleTestCase):
    def tearDown(self):
        cache.delete(_CACHE_KEY)
        cache.delete(_STALE_CACHE_KEY)
        cache.delete(_PLANETS_CACHE_KEY)
        cache.delete(_PLANETS_STALE_CACHE_KEY)
        cache.delete(_SNAPSHOT_LOCK_KEY)

    def test_normalization_bounds_values_and_strips_game_markup(self):
        result = _normalize(
            [{
                'id': 1,
                'title': 'Defend',
                'briefing': '<i=1>Hold the line</i>',
                'progress': [1, 0],
                'tasks': [{}, {}],
                'reward': {'amount': '45'},
            }],
            [{
                'id': 2,
                'planet': {
                    'name': '<script>alert(1)</script>',
                    'sector': 'Orion',
                    'currentOwner': 'Automaton',
                    'health': -50,
                    'maxHealth': 100,
                    'statistics': {'playerCount': '1234'},
                },
            }],
            [{'id': 3, 'message': '<i=2>Transmission</i>'}],
        )
        self.assertEqual(result['orders'][0]['briefing'], 'Hold the line')
        self.assertEqual(result['orders'][0]['objectives_done'], 1)
        self.assertEqual(result['fronts'][0]['players'], 1234)
        self.assertEqual(result['fronts'][0]['liberation'], 100.0)
        self.assertEqual(result['news'][0]['message'], 'Transmission')
        # Sanitization relies on Django autoescaping, not mark_safe.
        self.assertIn('<script>', result['fronts'][0]['planet'])

    @patch('app.helldivers_2.service.requests.get')
    def test_upstream_redirect_is_not_followed(self, get):
        response = MagicMock(status_code=302, headers={})
        get.return_value = response
        with self.assertRaises(HelldiversDataError):
            _get_json('campaigns')
        self.assertFalse(get.call_args.kwargs['allow_redirects'])
        response.close.assert_called_once()

    @patch('app.helldivers_2.service.requests.get')
    def test_response_size_limit_is_enforced(self, get):
        response = MagicMock(
            status_code=200,
            headers={'Content-Length': str(3 * 1024 * 1024)},
        )
        get.return_value = response
        with self.assertRaises(HelldiversDataError):
            _get_json('dispatches')

    @patch(
        'app.helldivers_2.service._get_json',
        side_effect=HelldiversDataError('offline'),
    )
    def test_stale_data_is_used_when_refresh_fails(self, _get):
        command = {'orders': [], 'fronts': [], 'news': [{'message': 'cached'}]}
        stale = {'command': command, 'planets': []}
        cache.set(_STALE_CACHE_KEY, stale, 60)
        result, is_stale = command_center_status()
        self.assertEqual(result, command)
        self.assertTrue(is_stale)

    @patch('app.helldivers_2.service.requests.get')
    def test_json_payload_must_be_an_array(self, get):
        response = MagicMock(status_code=200, headers={})
        response.iter_content.return_value = [json.dumps({'bad': True}).encode()]
        get.return_value = response
        with self.assertRaises(HelldiversDataError):
            _get_json('assignments')

    @patch('app.helldivers_2.service.time.sleep')
    @patch('app.helldivers_2.service.requests.get')
    def test_transient_upstream_failure_is_retried_once(self, get, sleep):
        unavailable = MagicMock(status_code=503, headers={})
        recovered = MagicMock(status_code=200, headers={})
        recovered.iter_content.return_value = [b'[]']
        get.side_effect = [unavailable, recovered]
        self.assertEqual(_get_json('planets'), [])
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once()
        unavailable.close.assert_called_once()
        recovered.close.assert_called_once()

    @patch('app.helldivers_2.service.time.sleep')
    @patch('app.helldivers_2.service.requests.get')
    def test_rate_limit_is_not_retried(self, get, sleep):
        limited = MagicMock(status_code=429, headers={})
        get.return_value = limited
        with self.assertRaises(HelldiversDataError):
            _get_json('planets')
        get.assert_called_once()
        sleep.assert_not_called()
        limited.close.assert_called_once()

    @patch('app.helldivers_2.service._get_json', return_value=[])
    def test_command_and_planets_share_one_four_endpoint_snapshot(self, get):
        command, command_stale = command_center_status()
        planets, planets_stale = planetary_database_status()
        self.assertEqual(command, {'orders': [], 'fronts': [], 'news': []})
        self.assertEqual(planets, [])
        self.assertFalse(command_stale)
        self.assertFalse(planets_stale)
        self.assertEqual(get.call_count, 4)
        self.assertCountEqual(
            (call.args[0] for call in get.call_args_list),
            ('assignments', 'campaigns', 'dispatches', 'planets'),
        )

    @patch('app.helldivers_2.service.cache.get', side_effect=RuntimeError)
    @patch('app.helldivers_2.service._get_json', return_value=[])
    def test_cache_failure_does_not_break_command_center(self, _get, _cache_get):
        result, is_stale = command_center_status()
        self.assertEqual(result, {'orders': [], 'fronts': [], 'news': []})
        self.assertFalse(is_stale)

    def test_planet_normalization_preserves_supplied_survey_fields(self):
        planets = _normalize_planets(
            [{
                'index': 42,
                'name': 'Test World',
                'sector': 'Orion',
                'currentOwner': 'Automaton',
                'health': 50,
                'maxHealth': 100,
                'regenPerSecond': 0,
                'statistics': {'playerCount': 1000},
                'biome': {'name': 'Moon', 'description': 'Rocky.'},
                'hazards': [{'name': 'Fire', 'description': 'Hot.'}],
                'regions': [{'name': 'Outpost', 'size': 'Medium'}],
            }],
            [{'planet': {'index': 42}}],
            [{
                'title': 'Hold Test World',
                'tasks': [{
                    'valueTypes': ['PlanetIndex'],
                    'values': [42],
                }],
            }],
        )
        self.assertEqual(len(planets), 1)
        planet = planets[0]
        self.assertEqual(planet['name'], 'Test World')
        self.assertTrue(planet['in_campaign'])
        self.assertTrue(planet['in_major_order'])
        self.assertEqual(planet['major_order_title'], 'Hold Test World')
        self.assertEqual(planet['liberation'], 50.0)
        self.assertEqual(planet['hazards'][0]['name'], 'Fire')
        self.assertEqual(planet['regions'][0]['name'], 'Outpost')

    @patch(
        'app.helldivers_2.service._get_json',
        side_effect=HelldiversDataError('offline'),
    )
    def test_planetary_database_uses_stale_data_when_refresh_fails(self, _get):
        planets = [{'index': 1, 'name': 'Cached World'}]
        stale = {
            'command': {'orders': [], 'fronts': [], 'news': []},
            'planets': planets,
        }
        cache.set(_PLANETS_STALE_CACHE_KEY, stale, 60)
        result, is_stale = planetary_database_status()
        self.assertEqual(result, planets)
        self.assertTrue(is_stale)
