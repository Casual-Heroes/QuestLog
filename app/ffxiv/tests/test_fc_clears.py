import json
from contextlib import contextmanager
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ffxiv import fc_clear_catalog, views_ffxiv
from app.ffxiv.fc_duty_expansions import DUTY_EXPANSIONS, EXPANSION_DUTIES
from app.ffxiv.models import WebFfxivClear
from questlog_ffxiv_journeys.duty_catalog import DUTY_CATEGORIES


class FreeCompanyClearCatalogTests(SimpleTestCase):
    def test_pinned_expansions_cover_catalog_and_leave_events_unverified(self):
        pinned_ids = {duty_id for ids in DUTY_CATEGORIES.values() for duty_id in ids}
        self.assertEqual(set(DUTY_EXPANSIONS), pinned_ids)
        self.assertEqual(sum(map(len, EXPANSION_DUTIES.values())), len(pinned_ids))
        categories, _, _ = fc_clear_catalog.clear_catalog()
        duties = {item['key']: item for group in categories for item in group['items']}
        self.assertEqual(duties['duty_56']['expansion'], 'A Realm Reborn')
        self.assertEqual(duties['duty_69']['expansion'], 'Endwalker')
        self.assertEqual(duties['duty_120']['expansion'], 'Heavensward')
        self.assertEqual(duties['duty_1118']['expansion'], 'Dawntrail')
        for key in ('duty_70', 'duty_71'):
            self.assertEqual(duties[key]['expansion'], fc_clear_catalog.UNVERIFIED_EXPANSION)

    def test_includes_each_pinned_duty_once_and_retains_legacy_keys(self):
        categories, aliases, _ = fc_clear_catalog.clear_catalog()
        keys = [item['key'] for group in categories for item in group['items']]
        self.assertEqual(len(keys), len(set(keys)))
        pinned = {f'duty_{row_id}' for ids in DUTY_CATEGORIES.values() for row_id in ids}
        self.assertEqual({key for key in keys if key.startswith('duty_')}, pinned)
        for group in fc_clear_catalog.LEGACY_CLEAR_CATEGORIES:
            for item in group['items']:
                self.assertIn(aliases.get(item['key'], item['key']), keys)
        self.assertEqual(fc_clear_catalog.canonical_clear_key('m5s'), 'duty_1020')
        self.assertEqual(fc_clear_catalog.canonical_clear_key('t10'), 'duty_107')
        self.assertEqual(fc_clear_catalog.canonical_clear_key('ifrit_ex'), 'ifrit_ex')
        self.assertEqual(fc_clear_catalog.canonical_clear_key('titan_ex'), 'duty_64')


class FreeCompanyClearAPITests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        WebFfxivClear.__table__.create(self.engine)
        self.request = RequestFactory().post('/api/ffxiv/clears/duty_280/toggle/')
        self.request.session = {'web_user_id': 1}

    @contextmanager
    def db_session(self):
        with Session(self.engine) as db, db.begin():
            yield db

    def test_undo_removes_both_keys_and_new_clears_use_duty_id(self):
        with self.db_session() as db:
            db.add_all([
                WebFfxivClear(user_id=1, content_key='ucob', cleared_at=1),
                WebFfxivClear(user_id=1, content_key='duty_280', cleared_at=2),
                WebFfxivClear(user_id=2, content_key='ucob', cleared_at=3),
            ])
        with (
            patch.object(views_ffxiv, 'get_db_session', self.db_session),
            patch.object(views_ffxiv, '_is_fc_member', return_value=True),
        ):
            toggle = views_ffxiv.api_ffxiv_toggle_clear.__wrapped__
            self.assertEqual(json.loads(toggle(self.request, 'duty_280').content), {'cleared': False})
            with self.db_session() as db:
                self.assertEqual(db.query(WebFfxivClear).filter_by(user_id=1).count(), 0)
            self.assertEqual(json.loads(toggle(self.request, 'ucob').content), {'cleared': True})
        with self.db_session() as db:
            self.assertEqual(db.query(WebFfxivClear).filter_by(user_id=1).one().content_key, 'duty_280')
            self.assertEqual(db.query(WebFfxivClear).filter_by(user_id=2).one().content_key, 'ucob')

    def test_nonmember_cannot_record_a_clear(self):
        with (
            patch.object(views_ffxiv, 'get_db_session', self.db_session),
            patch.object(views_ffxiv, '_is_fc_member', return_value=False),
        ):
            response = views_ffxiv.api_ffxiv_toggle_clear.__wrapped__(self.request, 'duty_1')
        self.assertEqual(response.status_code, 403)
        with self.db_session() as db:
            self.assertEqual(db.query(WebFfxivClear).count(), 0)
