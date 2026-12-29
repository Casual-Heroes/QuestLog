import time
import json
from unittest.mock import patch
from urllib.parse import urlencode

from django.core import signing
from django.core.cache import cache
from django.test import RequestFactory, override_settings
from django.urls import resolve

from . import dashboard_day as day, dashboard_personal as personal, weather_alerts as nws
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
        if action == 'week':
            action, data = 'forecast', dict(data, view='week')
        path = f'/alfador/weather/{action}/'
        request = RequestFactory().post(path, urlencode({'csrfmiddlewaretoken': 'a' * 32, **data}), content_type='application/x-www-form-urlencoded')
        request.session = {'web_user_id': 7}
        request._dont_enforce_csrf_checks = csrf
        match = resolve(path)
        return match.func(request, **match.kwargs)

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict('os.environ', ELRIC_NWS_DASHBOARD_ENABLED='true'))
        cache.clear()
        self.observed = int(time.time())
        self.calls = []
        self.enterContext(patch.object(nws, 'fetch', side_effect=self.source))

    async def source(self, url, params):
        self.calls.append(url)
        if url.startswith(nws.NWS + '/points/'):
            return dict(properties=dict(timeZone='America/Chicago', gridId='XXX', gridX=2, gridY=4))
        if url == nws.NWS + '/gridpoints/XXX/2,4/stations':
            return dict(features=[dict(properties=dict(stationIdentifier='KXXX'))])
        self.assertEqual(url, nws.NWS + '/stations/KXXX/observations')
        self.assertEqual(params, {'limit': 12})
        return dict(features=[self.report(self.observed, 13)])

    def report(self, at, value):
        return dict(properties=dict(timestamp=nws.stamp(at), textDescription='Partly cloudy',
                                    temperature=dict(value=value, unitCode='wmoUnit:degC'),
                                    windChill=dict(value=12, unitCode='wmoUnit:degC')))

    def test_device_forecast_rounds_location_and_never_mutates_settings(self):
        self.assertEqual(self.browser_weather('forecast', {'latitude': '41.246', 'longitude': '-73.828'}).status_code, 200)
        self.assertEqual(self.calls[0], nws.NWS + '/points/41.2,-73.8')
        self.assertFalse(personal.panel(7)['day'])

    def test_weather_without_location_uses_saved_city_only_when_available(self):
        self.assertEqual(self.browser_weather('forecast', {}).status_code, 400)
        self.assertEqual(self.browser_weather('cities', {'city': 'Fixture'}, csrf=False).status_code, 403)
        self.assertEqual(self.browser_weather('week', {}, csrf=False).status_code, 403)
        self.assertEqual(self.browser_weather('week', {}).status_code, 400)
        self.assertFalse(self.calls)

    def test_provider_off_means_no_call(self):
        with patch.dict('os.environ', ELRIC_NWS_DASHBOARD_ENABLED='false'):
            for action in ('cities', 'forecast', 'week'):
                self.assertEqual(self.browser_weather(action, {'city': 'Fixture'}).status_code, 503)
        self.assertFalse(self.calls)

    def test_city_selection_and_units(self):
        self.assertEqual(day.cities('62701', 7)[0]['label'], 'ZIP 62701')
        self.assertGreaterEqual(len(day.cities('Springfield', 7)), 2)
        response = self.browser_weather('cities', {'city': 'Springfield, IL'})
        results = json.loads(response.content)['results']
        self.assertFalse(self.calls)
        self.post(action='save_day', units='celsius', place=results[0]['place'])
        weather = json.loads(self.browser_weather('forecast', {}).content)
        self.assertEqual((weather['label'], weather['temperature'], weather['condition']),
                         ('Springfield, IL', 13, 'Cloudy'))
        self.assertEqual(day.current_weather(39.8, -89.6, 'fahrenheit')['feels_like'], 54)
        self.assertEqual(self.calls[0], nws.NWS + '/points/39.8,-89.6')

    def test_blocks_ip_queries_and_rejects_stale_weather(self):
        self.assertEqual(self.browser_weather('cities', {'city': '192.0.2.1'}).status_code, 400)
        self.assertFalse(self.calls)
        self.observed = 1
        self.assertEqual(self.browser_weather('forecast', {'latitude': '41.246', 'longitude': '-73.828'}).status_code, 503)
        self.assertFalse(personal.panel(7)['day'])

    def test_week_saved_only(self):
        place = day.cities('Springfield, IL', 7)[0]['place']
        self.post(action='save_day', units='celsius', place=place)
        self.assertEqual(self.browser_weather('week', {'latitude': 1}).status_code, 400)
        cache.clear()
        with patch.object(nws, 'load', return_value=dict(status='ready', time_zone='UTC', days=[{}]*7)) as load:
            r = self.browser_weather('week', {})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(load.call_args.args[1]['requested_days'], 7)
            self.assertIn('no-store', r['Cache-Control'])
            self.assertEqual(self.browser_weather('week', {}).status_code, 429)
            load.assert_called_once()

    def test_complete_place_catalog(self):
        from .weather_week import label_ok
        self.assertEqual(len(day.places()), 66138)
        self.assertTrue(all(label_ok(label) for _, label, _, _ in day.places()))
        self.assertEqual(day.cities('New York, NY', 7)[0]['label'], 'New York, NY')
        self.assertFalse(label_ok('ZIP 00000'))

    def test_newest_valid_temperature_in_one_request(self):
        now = self.observed
        sample = self.report(now - 60, 17)
        sample['properties']['textDescription'] = 'Rain'
        rows = [self.report(now, None), self.report(now - 90, 9), self.report(now + 60, 88),
                self.report(now - 10801, 99), sample, self.report(now - 180, 12)]
        source = self.source

        async def history(url, params):
            if url.endswith('/observations'):
                self.assertEqual(params, {'limit': 12})
                return dict(features=rows)
            return await source(url, params)

        with patch.object(nws, 'fetch', side_effect=history) as get:
            reading = day.current_weather(39.8, -89.6, 'celsius')
            self.assertEqual(reading['temperature'], 17)
            self.assertEqual(reading['observed_at'], nws.stamp(now - 60))
            self.assertEqual(reading['condition'], 'Rain')
            self.assertEqual(get.await_count, 3)
            cache.clear()
            rows[:] = [self.report(now, None), self.report(now + 600, 8), self.report(now - 10801, 3)]
            with self.assertRaises(day.WeatherUnavailable):
                day.current_weather(39.8, -89.6, 'celsius')
            self.assertEqual(get.await_count, 6)
