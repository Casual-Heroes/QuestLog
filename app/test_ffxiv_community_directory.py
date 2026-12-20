from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
from sqlalchemy.orm import Session

from app.questlog_web import views_soulslike
from questlog_ffxiv_journeys.sharing import public_directory_rows


class FfxivCommunityDirectoryTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        metadata = MetaData()
        owners = Table('web_users', metadata, Column('id', Integer, primary_key=True),
                       Column('username', String), Column('avatar_url', String),
                       Column('is_banned', Integer), Column('is_disabled', Integer))
        self.journeys = Table(
            'sl_collection_sessions', metadata, Column('id', Integer, primary_key=True),
            Column('user_id', Integer), Column('session_token', String),
            Column('build_name', String), Column('game', String), Column('is_public', Integer),
            Column('is_archived', Integer), Column('started_at', Integer), Column('ended_at', Integer),
            Column('death_count', Integer), Column('lifetime_playtime_sec', Integer),
        )
        metadata.create_all(self.engine)
        with self.db() as db:
            db.execute(owners.insert(), [
                {'id': 1, 'username': 'fixture', 'is_banned': 0, 'is_disabled': 0},
                {'id': 2, 'username': 'disabled', 'is_banned': 0, 'is_disabled': 1},
                {'id': 3, 'username': 'banned', 'is_banned': 1, 'is_disabled': 0},
            ])
            for index, (name, changes) in enumerate((
                ('Published Eorzea Journey', {}),
                ('Invite-only Eorzea Journey', {'is_public': 0}),
                ('Archived Eorzea Journey', {'is_archived': 1}),
                ('Disabled Eorzea Journey', {'user_id': 2}),
                ('Banned Eorzea Journey', {'user_id': 3}),
                ('Recent completed Journey', {'ended_at': 100}),
                ('Old completed Journey', {'ended_at': 99}),
                ('Soulslike outside FFXIV filter', {'game': 'elden_ring'}),
            )):
                values = dict(
                    user_id=1, session_token=f'synthetic-journey-{index}', build_name=name,
                    game='ffxiv', is_public=1, is_archived=0, started_at=10,
                    death_count=4, lifetime_playtime_sec=3665,
                )
                db.execute(self.journeys.insert().values(**(values | changes)))

    @contextmanager
    def db(self):
        with Session(self.engine) as db, db.begin():
            yield db

    def test_community_directory_lists_only_published_ffxiv_journeys(self):
        with self.db() as db:
            records = public_directory_rows(db, completed_after=99)
            self.assertEqual([row['build_name'] for row in records], [
                'Published Eorzea Journey', 'Recent completed Journey',
            ])
        directory = reverse('questlog_web_sl_community_runs')

        def response(game, user):
            request = RequestFactory().get(directory, {'game': game}, secure=True)
            request.session = {'hp_visit_last': datetime.now(timezone.utc).strftime('%Y-%m-%d')}
            with patch('app.questlog_web.helpers.get_web_user', return_value=user):
                return resolve(directory).func(request)

        viewer = SimpleNamespace(id=1, username='fixture', is_admin=False)
        with patch('app.questlog_web.helpers._apply_cached_web_user_navigation', return_value=True):
            for game, user in (('ffxiv', None), ('ffxiv', viewer), ('all', None)):
                with self.subTest(game=game, signed_in=user is not None):
                    legacy = Mock()
                    legacy.execute.return_value.fetchall.return_value = []

                    @contextmanager
                    def legacy_db():
                        yield legacy

                    databases = [self.db()] if game == 'ffxiv' else [self.db(), legacy_db()]
                    with patch.object(views_soulslike, 'get_db_session', side_effect=databases):
                        page = response(game, user)
                    self.assertContains(page, 'Published Eorzea Journey')
                    self.assertContains(page, 'href="/ffxiv/tools/journeys/synthetic-journey-0/"')
                    self.assertContains(page, 'Recorded playtime')
                    self.assertContains(page, '1h 1m')
                    self.assertNotContains(page, 'Invite-only Eorzea Journey')
                    self.assertNotContains(page, 'Playing Now')
                    self.assertNotContains(page, '>Bosses<')
                    self.assertIn('no-store', page['Cache-Control'])
        with self.db() as db:
            db.execute(self.journeys.update().where(self.journeys.c.session_token == 'synthetic-journey-0')
                       .values(is_public=0))
            self.assertEqual(public_directory_rows(db, completed_after=100), [])
