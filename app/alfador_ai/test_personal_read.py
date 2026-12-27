"""Synthetic integration cases for the new private read boundary."""
from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.http import Http404
from django.test import SimpleTestCase
from sqlalchemy import insert, update

from . import dashboard_personal, gmail_oauth, gmail_views, personal_agenda, personal_read, schema
from .tests import AIContractTests


class PersonalReadsTests(SimpleTestCase):
    db = AIContractTests.db
    request_data = AIContractTests.request_data
    pending = AIContractTests.pending
    approved = AIContractTests.approved
    issued = AIContractTests.issued

    def setUp(self):
        AIContractTests.setUp(self)
        dashboard_personal.preferences.create(self.engine)
        personal_read.consents.create(self.engine)
        personal_read.alerts.create(self.engine)
        gmail_views.grants.create(self.engine)
        self.machine = 'j' * 64
        self.enterContext(patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '1',
                          'ALFADOR_PERSONAL_CORE_TOKEN': self.machine}))
        self.enterContext(patch.object(personal_read, 'session', self.db))
        self.enterContext(patch.object(personal_read.time, 'time', return_value=self.now))
        self.owner_grant, _ = self.issued(observation=False)
        self.other, _ = self.issued(observation=False, owner=2)
        with self.db() as db:
            db.execute(insert(dashboard_personal.preferences).values(owner_id=1, personal={
                'tickers': ['MSFT'], 'trip': {'name': 'Trip', 'target': 5, 'saved': 2},
                'workouts': {'Monday': {'title': 'Mon', 'plan': 'Three sets'}},
                'playlists': {'0123456789abcdefghijkl': 'Focus'},
                'day': {'zone': 'America/New_York', 'units': 'celsius', 'place': {
                    'label': 'Fixture city', 'latitude': 40.2, 'longitude': -72.3,
                }},
            }))

    def post(self, operation, args=None, grant=None, device='synthetic-device-1', **headers):
        request = self.factory.post('/api/v1/alfador-ai/personal/read/',
            data=json.dumps({'operation': operation, 'args': args if args is not None else {},
                'token': (grant or self.owner_grant)['access_token'], 'device_id': device}),
            content_type='application/json', secure=True,
            **{'HTTP_AUTHORIZATION': 'Bearer ' + self.machine, **headers})
        reply = personal_read.core_api(request)
        self.assertIn('no-store', reply['Cache-Control'])
        return reply.status_code, json.loads(reply.content)

    def enable(self, **fields):
        with self.db() as db:
            personal_read.save_selection(db, 1, **fields)

    def test_personal_off_by_default_with_owner_and_device_checks(self):
        self.assertEqual(self.post('read_watchlist')[1]['error'], 'permission_denied')
        self.enable(personal_enabled=True)
        self.assertEqual(self.post('read_watchlist', grant=self.other)[0], 403)
        self.assertEqual(self.post('read_watchlist', device='another-device')[0], 401)
        with self.assertRaises(Http404):
            self.post('read_watchlist', HTTP_AUTHORIZATION='Bearer insufficient')
        with self.assertRaises(Http404):
            self.post('read_watchlist', HTTP_COOKIE='session=fixture')
        self.assertEqual(self.post('read_watchlist', {'owner': 2})[0], 400)
        self.assertEqual(self.post('write_watchlist')[0], 400)
        self.enable(personal_enabled=False)
        self.assertEqual(self.post('read_watchlist')[0], 403)

    def test_revoked_and_expired_tokens_cannot_read(self):
        self.enable(personal_enabled=True)
        with patch.object(personal_read.time, 'time', return_value=self.now + 601):
            self.assertEqual(self.post('read_watchlist')[0], 401)
        with self.db() as db:
            db.execute(update(schema.grants).where(schema.grants.c.owner_id == 1).values(revoked_at=self.now))
        self.assertEqual(self.post('read_watchlist')[0], 401)

    def test_all_five_read_projections(self):
        self.enable(personal_enabled=True)
        self.assertEqual(self.post('read_watchlist')[1]['tickers'], ['MSFT'])
        self.assertEqual(self.post('read_trip_goal')[1]['trip']['target'], 5)
        self.assertEqual(self.post('read_playlists')[0], 400)
        result = self.post('read_day_settings')[1]
        self.assertEqual(result['time_zone'], 'America/New_York')
        self.assertEqual(result['city'], 'Fixture city')
        self.assertNotIn('latitude', json.dumps(result))
        local_day = datetime.fromtimestamp(self.now, ZoneInfo('America/New_York')).date()
        monday = local_day - timedelta(days=local_day.weekday())
        self.assertEqual(self.post('read_workout', {'date': monday.isoformat()})[1]['workout']['title'], 'Mon')
        self.assertIsNone(self.post('read_workout', {'date': (monday + timedelta(days=1)).isoformat()})[1]['workout'])

    def test_calendar_access_independent_and_checked_again_before_return(self):
        args = {'time_zone': 'America/New_York'}
        self.assertEqual(self.post('read_agenda', args)[1]['error'], 'disconnected')
        with (patch.object(personal_agenda, 'source', return_value=('test', 'fixture', 'calendar')),
              patch.object(personal_agenda, 'events', return_value={'events': []}) as read,
              patch.object(personal_agenda, 'current', side_effect=[True, False])):
            self.assertEqual(self.post('read_agenda', args)[1]['events'], [])
            self.assertEqual(self.post('read_agenda', args)[1]['error'], 'disconnected')
            self.assertEqual(read.call_count, 2)
        self.assertEqual(self.post('read_workout')[0], 403)

    def test_dashboard_requires_owner_and_discards_events_after_revocation(self):
        request = self.factory.get('/alfador/dashboard/agenda/', secure=True)
        request.session = {'web_user_id': 2}
        with self.assertRaises(Http404):
            personal_agenda.dashboard_agenda(request)
        request.session['web_user_id'] = 1
        owner = SimpleNamespace(id=1, is_admin=True)
        with (patch('app.alfador_ai.web_body.get_web_user', return_value=owner),
              patch.object(personal_agenda, 'session', self.db)):
            disconnected = personal_agenda.dashboard_agenda(request)
            self.assertEqual(disconnected.status_code, 409)
            with (patch.object(personal_agenda, 'source', return_value=('fixture', 'grant', 'calendar')),
                  patch.object(personal_agenda, 'events',
                               return_value={'events': [{'title': 'Fixture event'}]}) as events,
                  patch.object(personal_agenda, 'current', side_effect=[True, False])):
                ready = personal_agenda.dashboard_agenda(request)
                self.assertEqual(ready.status_code, 200)
                self.assertIn('no-store', ready['Cache-Control'])
                self.assertEqual(events.call_args.args[3], 7)
                revoked = personal_agenda.dashboard_agenda(request)
                self.assertEqual(revoked.status_code, 409)
                self.assertNotIn('events', json.loads(revoked.content))

    def test_agenda_uses_only_the_selected_calendar_under_its_current_grant(self):
        from .protocol import Denied

        with self.db() as db:
            db.execute(insert(gmail_views.grants).values(owner_id=1, capability='agenda',
                subject='fixture', mailbox='fixture@example.invalid', credential='fixture-ciphertext',
                connected_at=self.now))
        self.enable(calendar_id='selected', calendar_name='Fixture calendar',
                    calendar_grant=gmail_views.hashed('fixture-ciphertext'))
        with self.db() as db, patch.object(gmail_views, 'config', return_value='read-only-fixture'):
            selected = personal_agenda.source(db, 1, personal_read.selection(db, 1))
            self.assertEqual(selected[2], 'selected')
            db.execute(update(gmail_views.grants).where(gmail_views.grants.c.owner_id == 1)
                       .values(credential='different-ciphertext'))
            self.assertFalse(personal_agenda.current(db, 1, selected))
            with self.assertRaises(Denied):
                personal_agenda.source(db, 1, personal_read.selection(db, 1))

    def test_agenda_private_fields_dst_and_partial_pagination(self):
        private = {'visibility': 'private', 'summary': 'Fixture secret',
            'start': {'dateTime': '2026-11-01T01:55:00-04:00'},
            'end': {'dateTime': '2026-11-01T01:15:00-05:00'}, 'attendees': ['fixture']}
        all_day = {'summary': 'All day', 'start': {'date': '2026-11-01'},
                   'end': {'date': '2026-11-02'}}
        with (patch.object(personal_agenda, 'refresh_headers', return_value={}),
              patch.object(personal_agenda, 'google_json', side_effect=[
                  {'items': [private], 'nextPageToken': 'page2'},
                  {'items': [all_day], 'nextPageToken': 'page3'},
              ]) as provider):
            reply = personal_agenda.events((None, 'fixture', 'one/only'), ZoneInfo('America/New_York'),
                                           date(2026, 11, 1), 1)
        self.assertTrue(reply['partial'])
        self.assertEqual(reply['events'][0]['title'], 'Busy')
        self.assertTrue(reply['events'][1]['all_day'])
        self.assertNotIn('Fixture secret', json.dumps(reply))
        self.assertNotIn('attendees', json.dumps(reply))
        self.assertIn('/one%2Fonly/events', provider.call_args.args[2])
        self.assertEqual(provider.call_args.kwargs['params']['timeMin'], '2026-11-01T00:00:00-04:00')
        self.assertEqual(provider.call_args.kwargs['params']['timeMax'], '2026-11-02T00:00:00-05:00')

    def test_agenda_rejects_write_scopes(self):
        gmail_oauth.verify_scope(gmail_oauth.SCOPES['agenda'], 'agenda')
        with self.assertRaises(gmail_oauth.Unavailable):
            gmail_oauth.verify_scope(gmail_oauth.SCOPES['calendar'], 'agenda')

    def test_today_resolves_in_requested_zone(self):
        now = datetime(2026, 12, 3, 4, 55, tzinfo=timezone.utc).timestamp()
        result = personal_read.project({}, 'read_workout', {'time_zone': 'America/New_York'}, now)
        self.assertEqual(result['date'], '2026-12-02')


class AlertPermissionTests(SimpleTestCase):
    db = PersonalReadsTests.db
    pending = PersonalReadsTests.pending
    approved = PersonalReadsTests.approved
    issued = PersonalReadsTests.issued
    request_data = PersonalReadsTests.request_data
    post = PersonalReadsTests.post
    enable = PersonalReadsTests.enable
    operation = 'read_alert_permission'

    def setUp(self):
        PersonalReadsTests.setUp(self)
        self.saved = self.enterContext(patch.object(dashboard_personal, 'read',
                                                   side_effect=AssertionError('Unexpected private data read')))

    def toggle(self, enabled: bool) -> None:
        with self.db() as db:
            personal_read.set_alerts(db, 1, enabled)

    def check_permission(self, expected: bool) -> None:
        code, body = self.post(self.operation)
        self.assertEqual(code, 200)
        self.assertEqual(body, dict(schema=personal_read.SCHEMA, operation=self.operation,
                                    status='ready', weather_alerts=expected))
        self.assertIs(body['weather_alerts'], expected)

    def test_live_consent_and_default(self):
        self.check_permission(False)
        self.enable(personal_enabled=True)
        self.check_permission(False)
        self.toggle(True)
        self.check_permission(True)
        self.toggle(False)
        self.check_permission(False)
        self.toggle(True)
        self.enable(personal_enabled=False)
        self.check_permission(False)
        self.enable(personal_enabled=True)
        self.check_permission(False)
        self.assertFalse(personal_read.panel(1)['weather_alerts'])
        self.saved.assert_not_called()

    def test_scopes_and_rate(self):
        self.enable(personal_enabled=True)
        self.toggle(True)
        self.assertEqual(self.post(self.operation, grant=self.other)[0], 403)
        self.assertEqual(self.post(self.operation, device='other-device')[0], 401)
        for args in ([], {'city': 'Other'}, {'owner': 1}):
            self.assertEqual(self.post(self.operation, args)[0], 400)
        for _ in range(12):
            self.check_permission(True)
        self.assertEqual(self.post(self.operation), (429, dict(schema=personal_read.SCHEMA, error='rate_limited')))
        self.assertEqual(self.post('read_agenda')[0], 409)
        with self.db() as db:
            db.execute(update(schema.grants).where(schema.grants.c.owner_id == 1).values(revoked_at=self.now))
        self.assertEqual(self.post(self.operation)[0], 401)

    def test_no_provider_operations(self):
        self.enterContext(patch.dict("os.environ", ALFADOR_WEATHER_ALERTS_ENABLED="false"))
        self.enable(personal_enabled=True)
        self.toggle(True)
        for op in ('read_weather', 'read_weather_alerts', 'read_stock_quotes'):
            self.assertEqual(self.post(op), (400, dict(schema=personal_read.SCHEMA, error='invalid_request')))
    def test_owner_form(self):
        from django.test import RequestFactory
        from django.conf import settings
        from django.http import Http404
        from types import SimpleNamespace
        def save(owner=1, csrf=True, **data):
            request = RequestFactory(enforce_csrf_checks=True).post(
                '/alfador/settings/personal-access/', data, secure=True, HTTP_ORIGIN='https://testserver')
            request.session = {'web_user_id': owner}
            if csrf:
                request.COOKIES[settings.CSRF_COOKIE_NAME] = 's'*32
                request.META['HTTP_X_CSRFTOKEN'] = 's'*32
            with patch('app.alfador_ai.web_body.get_web_user',return_value=SimpleNamespace(id=owner,is_admin=True)):
                return personal_read.manage(request).status_code
        self.enable(personal_enabled=True)
        self.toggle(True)
        self.assertEqual(save(weather_alerts='no',csrf=False),403)
        with self.assertRaises(Http404):
            save(owner=2,weather_alerts='no')
        self.assertEqual(save(weather_alerts=['yes','no']),400)
        self.assertEqual(save(weather_alerts='yes', enabled='yes'),400)
        self.assertTrue(personal_read.panel(1)['weather_alerts'])
        self.assertEqual(save(weather_alerts='no'),302)
        self.assertFalse(personal_read.panel(1)['weather_alerts'])
        self.assertEqual(save(enabled='no'),302)
        self.assertEqual(save(weather_alerts='yes'),302)
        self.assertEqual(save(enabled='yes'),302)
        self.assertFalse(personal_read.panel(1)['weather_alerts'])
        self.assertEqual(save(weather_alerts='yes'),302)
        self.assertTrue(personal_read.panel(1)['weather_alerts'])
        self.check_permission(True)
