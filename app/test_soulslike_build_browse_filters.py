import inspect
import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, event
from sqlalchemy.orm import Session

from app.questlog_web import views_pages
from app.questlog_web.views_pages import api_sl_builds_browse


class SoulsLikeBuildBrowseFilterTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.view_source = inspect.getsource(api_sl_builds_browse)
        cls.template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'soulslike_builds_browse.html'
        ).read_text(encoding='utf-8')
        cls.filter_template = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web/partials/'
            / 'sl_community_game_filters.html'
        ).read_text(encoding='utf-8')

    def test_all_games_is_the_api_default(self):
        self.assertIn("request.GET.get('game', 'all')", self.view_source)
        self.assertIn("supported_games = {", self.view_source)
        self.assertIn("if game not in {'all', *supported_games}", self.view_source)
        self.assertIn("('elden_ring', 'sl_er_builds')", self.view_source)

    def test_all_games_is_the_page_default(self):
        self.assertIn('data-game="all">All games</button>', self.filter_template)
        self.assertIn("currentGame='{{ selected_game|escapejs }}'", self.template)

    def test_build_links_use_the_builds_actual_game(self):
        self.assertIn('href="${esc(build.detail_url)}"', self.template)

    def test_game_filters_use_plain_text_labels(self):
        self.assertIn('data-game="{{ game.key }}"', self.filter_template)
        self.assertIn('{{ game.short_name }}', self.filter_template)

    def test_dragons_dogma_builds_are_public_game_scoped_and_link_to_the_right_builder(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        metadata = MetaData()
        owners = Table('web_users', metadata, Column('id', Integer, primary_key=True),
                       Column('username', String), Column('avatar_url', String),
                       Column('is_banned', Integer), Column('is_disabled', Integer))

        def columns(*names):
            numbers = {'id', 'user_id', 'created_at', 'updated_at', 'is_public',
                       'total_level', 'upvotes', 'class_id', 'build_id', 'ended_at', 'is_archived'}
            return [Column(name, Integer if name in numbers else String) for name in names]

        common = ('id', 'user_id', 'name', 'description', 'share_token', 'created_at',
                  'updated_at', 'is_public')
        wiki = Table('sl_wiki_builds', metadata, *columns(*common, 'game_id'))
        elden_ring = Table('sl_er_builds', metadata, *columns(
            *common, 'total_level', 'playstyle_tag', 'upvotes', 'class_id'))
        journeys = Table('sl_collection_sessions', metadata, *columns(
            'id', 'user_id', 'build_id', 'build_name', 'game', 'game_mode',
            'ended_at', 'is_public', 'is_archived',
        ))
        Table('sl_session_bosses', metadata, Column('id', Integer),
              Column('session_id', Integer), Column('is_defeated', Integer))
        metadata.create_all(engine)

        @event.listens_for(engine, 'before_cursor_execute', retval=True)
        def sqlite_table_inventory(connection, cursor, statement, parameters, context, many):
            if 'FROM information_schema.TABLES' in statement:
                return "SELECT name FROM sqlite_master WHERE type='table'", ()
            return statement, parameters

        @contextmanager
        def db():
            with Session(engine) as session:
                yield session

        with engine.begin() as connection:
            connection.execute(owners.insert(), [
                {'id': 1, 'username': 'fixture', 'is_banned': 0, 'is_disabled': 0},
                {'id': 2, 'username': 'disabled', 'is_banned': 0, 'is_disabled': 1},
            ])
            base = dict(user_id=1, description='', created_at=100, updated_at=100,
                        is_public=1, game_id='dragons_dogma_2')
            for identity, name, changes in (
                (1, 'Public DD2', {}),
                (2, 'Private DD2', {'is_public': 0}),
                (3, 'Different wiki game', {'game_id': 'enshrouded'}),
                (4, 'Disabled owner', {'user_id': 2}),
            ):
                connection.execute(wiki.insert().values(
                    id=identity, name=name, share_token=f'fixture-{identity}', **(base | changes),
                ))
            connection.execute(elden_ring.insert().values(
                id=1, user_id=1, name='Public ER', share_token='fixture-er',
                is_public=1, created_at=100, updated_at=100,
            ))
            connection.execute(journeys.insert().values(
                id=1, user_id=1, build_id=1, build_name='Public DD2',
                game='dragons_dogma_2', is_public=1, is_archived=0,
            ))

        def browse(game):
            request = RequestFactory().get('/api/soulslike/builds/browse/', {'game': game})
            request.session = {}
            with patch.object(views_pages, 'get_db_session', db):
                return json.loads(api_sl_builds_browse(request).content)['builds']

        dd2 = browse('dragons_dogma_2')
        self.assertEqual([row['name'] for row in dd2], ['Public DD2'])
        self.assertEqual(dd2[0]['game_label'], "Dragon's Dogma 2")
        self.assertEqual(dd2[0]['journey_count'], 1)
        url = urlsplit(dd2[0]['detail_url'])
        self.assertEqual(url.path, '/soulslike/builder/')
        self.assertEqual(parse_qs(url.query), {'game': ['dragons_dogma_2'], 'view': ['fixture-1']})
        er = browse('elden_ring')
        self.assertEqual([row['name'] for row in er], ['Public ER'])
        self.assertEqual(er[0]['journey_count'], 0)
        self.assertCountEqual([row['name'] for row in browse('all')], ['Public ER', 'Public DD2'])
        self.assertEqual(browse('unsupported'), [])
