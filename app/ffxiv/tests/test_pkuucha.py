import json
from unittest.mock import patch

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve, reverse
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session

from app.ffxiv import views_ffxiv_hunts as hunts
from app.ffxiv.models import WebFfxivHuntReport as Report


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class PkuuchaTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        Report.__table__.create(self.engine)
        self.enterContext(patch.object(hunts, 'get_db_session', side_effect=lambda: Session(self.engine)))
        self.enterContext(patch.object(hunts, 'time')).time.return_value = 2000.25
        cache.clear()
        self.rf = RequestFactory()
        self.path = reverse('api_ffxiv_pkuucha')
        self.assertEqual(self.path, '/api/ffxiv/hunt/halicarnassus/pkuucha/')

    def add(self, kind='sight', stamp=2000, world='Halicarnassus', key='a_pkuucha'):
        with Session(self.engine) as db, db.begin():
            db.add(Report(hunt_key=key, world=world, dc='Dynamis', event_type=kind,
                          reported_at=stamp, reported_by=99, notes='private fixture'))

    def read(self):
        response = resolve(self.path).func(self.rf.get(self.path))
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        data = json.loads(response.content)
        self.assertEqual(set(data), {'world','mark','zone','source','server_time','status',
                                     'kind','reported_at','expires_at'})
        self.assertEqual((data['world'], data['mark'], data['zone'], data['source']),
                         ('Halicarnassus', 'Pkuucha', "Kozama'uka", 'community'))
        return data

    def unknown(self):
        data = self.read()
        self.assertEqual(data['status'], 'unknown')
        for field in ('kind','reported_at','expires_at'):
            self.assertIsNone(data[field])

    def clear(self):
        with Session(self.engine) as db, db.begin():
            db.execute(delete(Report))

    def test_only_the_selected_world_and_mark(self):
        self.unknown()
        self.add(world='Cactuar')
        self.add(key='a_sugarra')
        self.unknown()
        self.add()
        self.assertEqual(self.read()['kind'], 'sight')

    def test_expiry_and_invalid_reports(self):
        for kind, stamp in [('pull',1880), ('kill',2001), ('unknown',2000)]:
            with self.subTest(kind=kind):
                self.add(kind, stamp)
                self.unknown()
                self.clear()

    def test_three_kinds_do_not_extend_on_refresh_or_survive_clear(self):
        for kind in ('sight','pull','kill'):
            with self.subTest(kind=kind):
                self.add(kind, 1881)
                for _ in range(2):
                    row = self.read()
                    self.assertEqual((row['status'],row['kind'],row['reported_at'],row['expires_at']),
                                     ('recent_report',kind,1881,2001))
                self.clear()
                self.unknown()

    def test_reject_overrides_and_writes(self):
        for method in ('post','delete','put','head'):
            self.assertEqual(hunts.api_ffxiv_pkuucha(getattr(self.rf, method)(self.path)).status_code,405)
        self.assertEqual(hunts.api_ffxiv_pkuucha(self.rf.get(self.path, {'world':'Cactuar'})).status_code,400)
        hunts.get_db_session.assert_not_called()

    def test_limited_before_query(self):
        for _ in range(30):
            self.unknown()
        response = hunts.api_ffxiv_pkuucha(self.rf.get(self.path))
        self.assertEqual(response.status_code,429)
        self.assertEqual(response['Retry-After'],'60')
        self.assertIn('no-store',response['Cache-Control'])
        self.assertEqual(hunts.get_db_session.call_count,30)
