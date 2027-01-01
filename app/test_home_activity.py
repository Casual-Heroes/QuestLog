from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
from sqlalchemy.orm import Session

from app.questlog_web import home_activity
from app.questlog_web.game_identity import game_cover, game_hub_key

USER_COLUMNS = (
    'is_banned', 'is_disabled', 'is_hidden', 'email_verified', 'allow_discovery',
)
VISIBLE = {
    'is_banned': 0, 'is_disabled': 0, 'is_hidden': 0,
    'email_verified': 1, 'allow_discovery': 1,
}


class HomeActivityTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        metadata = MetaData()
        self.users = Table(
            'web_users', metadata, Column('id', Integer, primary_key=True),
            Column('username', String), *(Column(name, Integer) for name in USER_COLUMNS),
        )
        self.runs = Table(
            'sl_collection_sessions', metadata, Column('id', Integer, primary_key=True),
            *(Column(name, Integer) for name in (
                'user_id', 'death_count', 'started_at', 'session_start_ts',
                'ended_at', 'is_public',
                'is_archived',
            )),
            *(Column(name, String) for name in (
                'session_token', 'build_name', 'game', 'game_mode',
            )),
        )
        self.bosses = Table(
            'sl_session_bosses', metadata, Column('id', Integer, primary_key=True),
            Column('session_id', Integer), Column('boss_name', String),
            Column('is_defeated', Integer), Column('defeated_at', Integer),
        )
        Table(
            'sl_collection_item_status', metadata,
            Column('session_id', Integer), Column('is_collected', Integer),
        )
        self.preferences = Table(
            'sl_user_preferences', metadata,
            Column('user_id', Integer), Column('featured_run_token', String),
        )
        metadata.create_all(self.engine)

        @contextmanager
        def session():
            with Session(self.engine) as db:
                yield db

        for target, value in (
            ('get_db_session', session),
            ('load_journey_state', lambda *args, **kwargs: {'current_goal': 'Goal'}),
        ):
            patcher = patch.object(home_activity, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add(self, table, **values):
        with self.engine.begin() as connection:
            connection.execute(table.insert().values(**values))

    def add_user(self, user_id, **overrides):
        self.add(self.users, id=user_id, username=f'player{user_id}', **{**VISIBLE, **overrides})

    def add_run(self, run_id, user_id, **overrides):
        self.add(self.runs, **{
            'id': run_id, 'user_id': user_id, 'death_count': 3, 'started_at': run_id,
            'is_public': 1, 'is_archived': 0, 'session_token': f'token{run_id}',
            'build_name': f'Run {run_id}', 'game': 'elden_ring', 'game_mode': 'err',
            **overrides,
        })

    def test_public_journeys_leave_out_private_runs_and_hidden_players(self):
        self.add_user(1)
        self.add_run(1, 1)
        self.add_run(2, 1, is_public=0)
        self.add_run(3, 1, ended_at=5)
        self.add_run(4, 1, is_archived=1)
        for number, flag in enumerate(USER_COLUMNS, start=10):
            self.add_user(number, **{flag: 1 - VISIBLE[flag]})
            self.add_run(number, number)

        journeys = home_activity.load_public_journeys(limit=50)

        self.assertEqual([journey['name'] for journey in journeys], ['Run 1'])
        self.assertEqual(journeys[0]['game_label'], 'Elden Ring Reforged')
        self.assertNotIn('token1', str(journeys))

    def test_member_journey_prefers_the_featured_run_and_counts_bosses(self):
        self.add_user(1)
        self.add_user(2)
        self.add_run(1, 1)
        self.add_run(2, 1)
        self.add_run(3, 2)
        self.add(self.preferences, user_id=1, featured_run_token='token1')
        self.add(self.bosses, session_id=1, boss_name='Margit', is_defeated=1, defeated_at=9)
        self.add(self.bosses, session_id=1, boss_name='Godrick', is_defeated=0)

        journey = home_activity.load_member_journey(1)

        self.assertEqual(journey['url'], '/soulslike/runs/token1/')
        self.assertEqual((journey['bosses_killed'], journey['bosses_total']), (1, 2))
        self.assertEqual(journey['bosses_percent'], 50)
        self.assertEqual(journey['last_boss'], 'Margit')
        self.assertIsNone(home_activity.load_member_journey(99))

    def test_each_game_gets_its_own_most_recently_played_journey(self):
        self.add_user(1)
        self.add_run(1, 1, session_start_ts=900)
        self.add_run(2, 1)
        self.add_run(3, 1, game_mode='vanilla')
        self.add_run(4, 1, game='ffxiv', game_mode='online')
        self.add_run(5, 1, game='crimson_desert', ended_at=9)
        self.add(self.bosses, session_id=3, boss_name='Margit', is_defeated=1)

        journeys = {
            journey['game_key']: journey
            for journey in home_activity.load_member_journeys(1)
        }

        self.assertEqual(
            {key: journey['name'] for key, journey in journeys.items()},
            {'elden_ring_reforged': 'Run 1', 'elden_ring': 'Run 3', 'ffxiv': 'Run 4'},
        )
        self.assertEqual(journeys['elden_ring']['bosses_killed'], 1)
        self.assertEqual(journeys['ffxiv']['bosses_total'], 0)
        only = home_activity.load_member_journeys(1, 'elden_ring')
        self.assertEqual([journey['name'] for journey in only], ['Run 3'])

    def test_legacy_progress_reports_the_next_rank(self):
        progress = home_activity.build_legacy_progress(
            SimpleNamespace(legacy_score=424, legacy_tier=1),
        )
        self.assertEqual(progress['points_left'], progress['goal'] - 424)
        self.assertEqual([rank['reached'] for rank in progress['ranks']][:2], [True, False])

    def test_game_titles_resolve_to_one_game_and_its_own_cover(self):
        self.assertEqual(game_hub_key('Remnant II'), game_hub_key('remnant_2'))
        self.assertEqual(game_hub_key('Final Fantasy XIV Online'), 'ffxiv')
        self.assertEqual(game_hub_key('Some Other Game'), '')
        self.assertEqual(game_cover('Some Other Game'), '')
        self.assertNotEqual(game_cover('Elden Ring'), game_cover('Elden Ring Reforged'))

    def test_feed_strip_changes_on_each_visit_and_skips_removed_journeys(self):
        self.add_user(1)
        for run_id in (1, 2, 102):
            self.add_run(run_id, 1)
        session = {}
        shown = []
        with patch.multiple(
            home_activity,
            load_open_groups=lambda limit: [{'url': '/lfg/only/'}],
            load_public_builds=lambda limit: [{'url': '/a'}, {'url': '/b'}, {'url': '/c'}],
            load_live_player=lambda: None,
        ):
            for _ in range(20):
                shown.append(home_activity.build_feed_strip(session))

        journeys = [strip['journey']['name'] for strip in shown]
        builds = [strip['build']['url'] for strip in shown]
        self.assertEqual(set(journeys), {'Run 1', 'Run 2'})
        for picks in (journeys, builds):
            self.assertTrue(all(a != b for a, b in zip(picks, picks[1:])))
        # A single open group stays visible instead of disappearing.
        self.assertEqual(shown[-1]['group']['url'], '/lfg/only/')

    def test_every_legacy_rank_has_its_own_named_emblem(self):
        from pathlib import Path

        from django.template.loader import render_to_string

        folder = Path(__file__).parent / 'questlog_web/static/questlog_web/legacy'
        ranks = ('wanderer', 'ranger', 'warden', 'champion', 'ascendant')
        for tier, name in enumerate(ranks, start=1):
            html = render_to_string(
                'questlog_web/partials/legacy_mark.html', {'tier': tier},
            )
            self.assertIn(f'questlog_web/legacy/{name}', html)
            self.assertIn('game-icons.net', (folder / f'{name}.svg').read_text())
