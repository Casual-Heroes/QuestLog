from datetime import datetime, timezone
import json
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from django.core import signing
from django.core.cache import cache
from django.test import RequestFactory, override_settings
from django.urls import resolve

from . import dashboard_day as day, dashboard_personal as personal
from .test_dashboard_personal import DashboardPersonalTests


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class DashboardDayTests(DashboardPersonalTests):
    def test_time_zone_and_workout_persist_alongside_existing_settings(self):
        self.post(action='add_ticker', ticker='msft')
        self.post(action='save_day', zone='America/Chicago', units='celsius')
        self.post(action='save_workout', day='Monday', title='Strength', plan='Squats 3 × 5')
        snapshot = personal.panel(7)
        self.assertEqual(snapshot['tickers'], ['MSFT'])
        self.assertEqual(snapshot['day'], {'zone': 'America/Chicago', 'units': 'celsius'})
        self.assertEqual(snapshot['workouts'], [{'day': 'Monday', 'title': 'Strength', 'plan': 'Squats 3 × 5'}])
        self.assertIn('personal=invalid', self.post(action='save_day', zone='Bad/Zone', units='celsius')['Location'])
        self.post(action='remove_workout', day='Monday')
        self.assertFalse(personal.panel(7)['workouts'])

    def test_manual_city_cannot_be_saved_for_a_different_owner(self):
        place = {'owner': 8, 'label': 'Fixture city', 'latitude': 40.7128, 'longitude': -74.0060}
        value = signing.dumps(place, salt=day.PLACE_SALT)
        result = self.post(action='save_day', zone='', units='fahrenheit', place=value)
        self.assertIn('personal=invalid', result['Location'])
        self.assertFalse(personal.panel(7)['day'])
        value = signing.dumps({**place, 'owner': 7}, salt=day.PLACE_SALT)
        self.post(action='save_day', zone='', units='fahrenheit', place=value)
        self.assertEqual(personal.panel(7)['day']['place'],
                         {'label': 'Fixture city', 'latitude': 40.7, 'longitude': -74.0})
        self.post(action='save_day', zone='', units='fahrenheit', clear_city='on')
        self.assertNotIn('place', personal.panel(7)['day'])

    def browser_weather(self, action, data, csrf=True):
        path = f'/alfador/weather/{action}/'
        request = RequestFactory().post(path, urlencode({'csrfmiddlewaretoken': 'a' * 32, **data}), content_type='application/x-www-form-urlencoded')
        request.session = {'web_user_id': 7}
        request._dont_enforce_csrf_checks = csrf
        match = resolve(path)
        return match.func(request, **match.kwargs)

    def test_device_forecast_rounds_location_and_never_mutates_settings(self):
        now = int(datetime.now(timezone.utc).timestamp())
        value = {'current': {'time': now, 'temperature_2m': 63, 'apparent_temperature': 62, 'weather_code': 2}}
        cache.clear()
        with patch.object(day, 'weather_enabled', return_value=True), patch.object(day, 'provider', return_value=value) as provider:
            self.assertEqual(self.browser_weather('forecast', {'latitude': '41.246', 'longitude': '-73.828'}).status_code, 200)
        params = provider.call_args.args[2]
        self.assertEqual((params['latitude'], params['longitude']), (41.2, -73.8))
        self.assertFalse(personal.panel(7)['day'])

    def test_weather_without_location_uses_saved_city_only_when_available(self):
        cache.clear()
        with patch.object(day, 'weather_enabled', return_value=True), patch.object(day, 'provider') as provider:
            self.assertEqual(self.browser_weather('forecast', {}).status_code, 400)
            self.assertEqual(self.browser_weather('cities', {'city': 'Fixture'}, csrf=False).status_code, 403)
        provider.assert_not_called()

    def test_provider_off_means_no_call(self):
        with patch.object(day, 'weather_enabled', return_value=False), patch.object(day, 'provider', Mock()) as provider:
            self.assertEqual(self.browser_weather('cities', {'city': 'Fixture'}).status_code, 503)
        provider.assert_not_called()

    @patch.dict('os.environ', {'ALFADOR_WEATHER_PROVIDER': 'weatherapi', 'ALFADOR_WEATHERAPI_KEY': 'fixture'})
    def test_weatherapi_city_selection_and_units(self):
        cache.clear()
        now = int(datetime.now(timezone.utc).timestamp())
        sample = {'current': {'temp_c': 13, 'feelslike_c': 12, 'temp_f': 55, 'feelslike_f': 54,
                              'last_updated_epoch': now, 'condition': {'text': 'Partly cloudy'}}}
        cities = [{'name': 'Springfield', 'region': region, 'country': 'USA', 'lat': 39.801, 'lon': -89.647}
                  for region in ('Illinois', 'Missouri')]
        with patch.object(day, 'weather_json', side_effect=[cities, sample, sample]) as provider:
            response = self.browser_weather('cities', {'city': '62701'})
            self.assertEqual(response.status_code, 200)
            results = json.loads(response.content)['results']
            self.assertEqual(len(results), 2)
            self.post(action='save_day', units='celsius', place=results[0]['place'])
            response = self.browser_weather('forecast', {})
            self.assertEqual(response.status_code, 200)
            weather = json.loads(response.content)
            self.assertEqual((weather['label'], weather['temperature'], weather['condition']),
                             ('Springfield, Illinois, USA', 13, 'Partly cloudy'))
            self.assertEqual(day.current_weather(39.8, -89.6, 'fahrenheit')['feels_like'], 54)
        self.assertEqual(provider.call_args_list[0].args,
                         ('api.weatherapi.com', '/v1/search.json', {'q': '62701', 'key': 'fixture'}))
        self.assertEqual(provider.call_args_list[1].args,
                         ('api.weatherapi.com', '/v1/current.json', {'q': '39.8,-89.6', 'key': 'fixture'}))

    @patch.dict('os.environ', {'ALFADOR_WEATHER_PROVIDER': 'weatherapi', 'ALFADOR_WEATHERAPI_KEY': 'fixture'})
    def test_weatherapi_blocks_ip_queries_and_rejects_stale_weather(self):
        cache.clear()
        with patch.object(day, 'weather_json') as provider:
            self.assertEqual(self.browser_weather('cities', {'city': '192.0.2.1'}).status_code, 400)
            provider.assert_not_called()
            provider.return_value = {'current': {'temp_f': 55, 'feelslike_f': 54,
                                     'last_updated_epoch': 1, 'condition': {'text': 'Clear'}}}
            self.assertEqual(self.browser_weather('forecast', {'latitude': '41.246', 'longitude': '-73.828'}).status_code, 503)
            self.assertFalse(personal.panel(7)['day'])
