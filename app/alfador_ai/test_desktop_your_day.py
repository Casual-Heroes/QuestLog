"""Device consent, privacy projection, and Your Day transport regressions."""
from datetime import datetime, timezone
import json
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.http import Http404
from django.test import Client, SimpleTestCase
from django.urls import resolve, reverse
from sqlalchemy import insert, select, text, update

from app.questlog_web.models import WebUser
from . import dashboard_day, dashboard_personal, desktop_your_day as native, schema
from . import tests as ai_tests
from .protocol import digest


class DesktopYourDayTests(SimpleTestCase):
    db = ai_tests.AIContractTests.db
    request_data = ai_tests.AIContractTests.request_data
    pending = ai_tests.AIContractTests.pending
    approved = ai_tests.AIContractTests.approved
    issued = ai_tests.AIContractTests.issued

    def setUp(self):
        ai_tests.AIContractTests.setUp(self)
        self.now = int(datetime(2026, 3, 8, 3, tzinfo=timezone.utc).timestamp())
        dashboard_personal.preferences.create(self.engine)
        with self.db() as db:
            db.execute(text('ALTER TABLE web_users ADD COLUMN is_admin BOOLEAN DEFAULT FALSE'))
            db.execute(text('UPDATE web_users SET is_admin=1 WHERE id=1'))
        self.enterContext(patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '1'}))
        self.enterContext(patch.object(native, 'session', self.db))
        self.enterContext(patch.object(native.time, 'time', return_value=self.now))
        self.bearer = self.issued(observation=False)[0]['access_token']
        self.link = self.grant_id(self.bearer)
        self.owner = WebUser(id=1, username='fixture-owner', is_admin=True)
        self.snapshot = reverse('alfador_desktop_your_day')
        self.manifest = reverse('alfador_desktop_your_day_manifest')
        fixtures_path = Path(__file__).resolve().parents[2] / 'deploy/alfador-ai/desktop-your-day-v1.fixtures.json'
        self.fixtures = json.loads(fixtures_path.read_text(encoding='utf-8'))

    def grant_id(self, bearer):
        with self.db() as db:
            return db.scalar(select(schema.credentials.c.grant_id).where(
                schema.credentials.c.digest == digest('access:' + bearer)))

    def read(self, url=None, bearer=None, secure=True, **headers):
        url = url or self.snapshot
        request = self.factory.get(url, secure=secure, **{
            'HTTP_AUTHORIZATION': 'Bearer ' + (bearer or self.bearer),
            'HTTP_X_ALFADOR_DEVICE': 'synthetic-device-1', **headers,
        })
        match = resolve(request.path)
        response = match.func(request, **match.kwargs)
        self.assertIn('no-store', response['Cache-Control'])
        return response.status_code, json.loads(response.content)

    def change(self, decision='allow', identity=None, owner=None):
        request = self.factory.post(reverse('alfador_desktop_your_day_access'),
            {'decision': decision, 'grant_id': identity or self.link}, secure=True)
        request._dont_enforce_csrf_checks = True  # Real middleware denial is covered separately.
        with patch('app.alfador_ai.web_body.owner_admin', return_value=owner or self.owner):
            return native.manage(request)

    def test_connection_specific_consent_and_revocation(self):
        self.assertEqual(self.read(self.manifest)[0], 403)
        self.assertEqual(self.change().status_code, 303)
        self.assertEqual(self.change().status_code, 303)
        self.assertEqual(self.read(self.manifest), (200, self.fixtures['discovery']))
        replacement = self.issued(observation=False)[0]['access_token']
        self.assertEqual(self.read(bearer=replacement)[0], 403)
        self.assertEqual(self.read(HTTP_X_ALFADOR_DEVICE='different-installation')[0], 401)
        another_owner = self.issued(observation=False, owner=2)[0]['access_token']
        self.assertEqual(self.read(bearer=another_owner)[0], 401)
        with self.assertRaises(Http404):
            self.change(identity=self.grant_id(another_owner))
        self.assertEqual(self.change('revoke').status_code, 303)
        self.assertEqual(self.read()[0], 403)
        with self.db() as db:
            audit = db.execute(select(schema.audits.c.owner_id, schema.audits.c.grant_id,
                schema.audits.c.decision).where(schema.audits.c.event == 'desktop_your_day_access')).all()
        self.assertCountEqual(audit, [(1, self.link, 'allow'), (1, self.link, 'allow'), (1, self.link, 'revoke')])

    def test_transport_does_not_trust_browser_or_client_overrides(self):
        self.change()
        self.assertEqual(self.read(HTTP_AUTHORIZATION='')[0], 401)
        self.assertEqual(self.read(secure=False)[0], 400)
        self.assertEqual(self.read(HTTP_COOKIE='session=fixture')[0], 400)
        self.assertEqual(self.read(HTTP_ORIGIN='https://fixture.example')[0], 400)
        self.assertEqual(self.read(self.snapshot + '?date=2026-01-01')[0], 400)
        client = Client(enforce_csrf_checks=True)
        with (patch('app.alfador_ai.web_body.owner_admin', return_value=self.owner),
              patch('app.alfador_ai.views.get_web_user', return_value=self.owner),
              patch('app.alfador_ai.views.session', self.db)):
            response = client.post(reverse('alfador_desktop_your_day_access'),
                                   {'decision': 'revoke', 'grant_id': self.link}, secure=True)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(self.read()[0], 200)
            path = reverse('alfador_ai_connections')
            page = resolve(path).func(self.factory.get(path, secure=True))
            self.assertContains(page, 'Revoke Your Day access')
            self.assertEqual(page['Referrer-Policy'], 'same-origin')
            client.cookies.update(page.cookies)
            response = client.post(reverse('alfador_desktop_your_day_access'), {
                'decision': 'revoke', 'grant_id': self.link,
                'csrfmiddlewaretoken': client.cookies['csrftoken'].value,
            }, secure=True, HTTP_REFERER='https://testserver/alfador-ai/connections/')
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.read()[0], 403)

    def test_rate_budget_persists_and_blocks_provider_reads(self):
        self.change()
        self.save_prefs()
        with patch.object(native, 'saved_weather', return_value={'status': 'unavailable'}) as load:
            for _ in range(30):
                self.assertEqual(self.read()[0], 200)
            for _ in range(2):
                self.assertEqual(self.read()[0], 429)
            self.assertEqual(load.call_count, 30)

    def test_expiry_and_connection_revocation(self):
        self.change()
        with patch.object(native.time, 'time', return_value=self.now + 601):
            self.assertEqual(self.read()[0], 401)
        with self.db() as db:
            db.execute(update(schema.grants).where(schema.grants.c.id == self.link).values(revoked_at=self.now))
        self.assertEqual(self.read()[0], 401)

    def save_prefs(self):
        with self.db() as db:
            db.execute(insert(dashboard_personal.preferences).values(owner_id=1, personal={
                'day': {'zone': 'America/New_York', 'units': 'celsius',
                        'place': {'label': 'Fixture city', 'latitude': 40.2, 'longitude': -72.3}},
                'workouts': {'Saturday': {'title': 'Walk', 'plan': '20 minutes'},
                             'Sunday': {'title': 'Rest', 'plan': ''}},
                'tickers': ['TEST'],
            }))

    def test_missing_data_and_minimal_saved_weather_projection(self):
        self.change()
        self.assertEqual(self.read(), (200, self.fixtures['no_saved_data']))
        self.save_prefs()
        with patch.object(dashboard_day, 'weather_enabled', return_value=False):
            self.assertEqual(self.read()[1]['weather'], {'status': 'unavailable', 'city': 'Fixture city'})
        with (patch.object(dashboard_day, 'weather_enabled', return_value=True),
              patch.object(dashboard_day, 'current_weather', return_value={
                  'temperature': 14, 'observed_at': '2026-03-08T01:00:00+00:00',
                  'longitude': -72.3, 'ignored_provider_field': True,
              }) as provider):
            self.assertEqual(self.read(), (200, self.fixtures['ready']))
            provider.assert_called_once_with(40.2, -72.3, 'celsius')
            provider.side_effect = dashboard_day.WeatherUnavailable
            next_date = self.now + 2 * 3600
            with (patch.object(native.time, 'time', return_value=next_date),
                  patch.object(self, 'now', next_date)):
                fresh = self.issued(observation=False)[0]['access_token']
                self.change(identity=self.grant_id(fresh))
                self.assertEqual(self.read(bearer=fresh), (200, self.fixtures['unavailable_weather']))

    def test_local_midnight_and_dst(self):
        self.save_prefs()
        with self.db() as db:
            saved = dashboard_personal.read(db, 1)
        for hour, local_date, title in [(3, '2026-03-07', 'Walk'), (5, '2026-03-08', 'Rest'),
                                        (7, '2026-03-08', 'Rest')]:
            now = int(datetime(2026, 3, 8, hour, tzinfo=timezone.utc).timestamp())
            self.assertEqual(native.day_fields(saved, now), {
                'time_zone': 'America/New_York', 'local_date': local_date,
                'workout': {'status': 'ready', 'title': title, 'plan': '20 minutes' if title == 'Walk' else ''},
            })

    def test_revocation_during_provider_request_denies_original_read(self):
        self.save_prefs()
        self.change()

        def revoke_and_reapprove(*args):
            self.assertEqual(self.change('revoke').status_code, 303)
            self.assertEqual(self.change().status_code, 303)
            return {'temperature': 15, 'observed_at': '2026-03-08T01:00:00+00:00'}

        with (patch.object(dashboard_day, 'weather_enabled', return_value=True),
              patch.object(dashboard_day, 'current_weather', side_effect=revoke_and_reapprove)):
            status, response = self.read()
        self.assertEqual(status, 403)
        self.assertNotIn('weather', response)

    def test_additive_schema_is_idempotent_and_default_off(self):
        native.approvals.drop(self.engine)
        with patch('app.management.commands.prepare_alfador_desktop_your_day.engine', return_value=self.engine):
            call_command('prepare_alfador_desktop_your_day', apply=True)
            call_command('prepare_alfador_desktop_your_day', apply=True)
            call_command('prepare_alfador_desktop_your_day')
        self.assertEqual(self.read()[0], 403)
