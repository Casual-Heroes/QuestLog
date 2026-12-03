from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from django.conf import settings
from django.http import Http404
from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from . import dashboard_personal as personal, web_body


class DashboardPersonalTests(SimpleTestCase):
    def setUp(self):
        self.database = create_engine('sqlite://')
        self.addCleanup(self.database.dispose)
        personal.preferences.create(self.database)
        with self.database.begin() as connection:
            connection.execute(text('CREATE TABLE web_users (id INTEGER PRIMARY KEY)'))
            connection.execute(text('INSERT INTO web_users (id) VALUES (7), (8)'))

        @contextmanager
        def session():
            with Session(self.database) as db, db.begin():
                yield db

        self.enterContext(patch.object(personal, 'session', session))
        self.enterContext(patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '7'}))
        self.enterContext(patch.object(web_body, 'get_web_user', return_value=SimpleNamespace(id=7, is_admin=True)))

    def post(self, owner=7, csrf=True, **fields):
        token = 'a' * 32
        if csrf:
            fields['csrfmiddlewaretoken'] = token
        request = RequestFactory().post('/alfador/personal/', urlencode(fields),
                                        content_type='application/x-www-form-urlencoded')
        request.session = {'web_user_id': owner}
        if csrf:
            request.COOKIES[settings.CSRF_COOKIE_NAME] = token
        return personal.save(request)

    def test_owner_round_trip_and_removal(self):
        playlist = '0123456789abcdefghijkl'
        self.assertIn('personal=saved', self.post(action='add_ticker', ticker='brk.b')['Location'])
        self.post(action='add_ticker', ticker='BRK.B')
        self.post(action='save_trip', name='Trip', target='1200', saved='650')
        self.post(action='save_playlist', name='Focus', link=f'https://open.spotify.com/playlist/{playlist}?si=fixture')
        self.assertEqual(personal.panel(7), {
            'tickers': ['BRK.B'], 'trip': {'name': 'Trip', 'target': 1200, 'saved': 650},
            'day': {}, 'workouts': [],
            'playlists': [{'id': playlist, 'name': 'Focus', 'url': f'https://open.spotify.com/playlist/{playlist}'}],
        })
        self.assertFalse(personal.panel(8)['tickers'])
        self.post(action='remove_playlist', playlist_id=playlist)
        self.post(action='remove_ticker', ticker='BRK.B')
        self.assertFalse(personal.panel(7)['playlists'])
        self.assertFalse(personal.panel(7)['tickers'])
        self.assertEqual(personal.panel(7)['trip']['saved'], 650)

    def test_invalid_input_csrf_and_non_owner_cannot_write(self):
        with self.assertRaises(Http404):
            self.post(owner=8, action='add_ticker', ticker='MSFT')
        self.assertEqual(self.post(csrf=False, action='add_ticker', ticker='MSFT').status_code, 403)
        self.assertIn('personal=invalid', self.post(action='save_trip', name='Trip', target='0', saved='1')['Location'])
        self.assertIn('personal=invalid', self.post(action='save_playlist', name='Bad',
            link='https://open.spotify.com@foreign.invalid/playlist/0123456789abcdefghijkl')['Location'])
        self.assertFalse(personal.panel(7)['tickers'])
        self.assertIsNone(personal.panel(7)['trip'])
        self.assertFalse(personal.panel(7)['playlists'])
