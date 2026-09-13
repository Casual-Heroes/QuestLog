import inspect
from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_pages import network_leaderboard
from app.questlog_web.views_soulslike import (
    _get_score_for_category,
    _sl_leaderboard_game_filter,
    _sl_rank_session_rows,
)


def run_row(
    user_id,
    username,
    longest_life,
    *,
    deaths=5,
    bosses=1,
    live=False,
    created_at=1,
    hardest_boss_deaths=0,
    hardest_boss_name='',
    cleanest_boss_deaths=0,
    cleanest_boss_name='',
):
    return {
        'user_id': user_id,
        'username': username,
        'longest_life_sec': longest_life,
        'true_death_rate': round(deaths / bosses, 1) if bosses else None,
        'session_deaths': deaths,
        'time_in_hollow_sec': 0,
        'hollow_streak': 0,
        'bosses_defeated': bosses,
        'hollow_boss_kills': 0,
        'hc_score': 0,
        'is_hardcore': False,
        'is_live': live,
        'created_at': created_at,
        'hardest_boss_deaths': hardest_boss_deaths,
        'hardest_boss_name': hardest_boss_name,
        'cleanest_boss_deaths': cleanest_boss_deaths,
        'cleanest_boss_name': cleanest_boss_name,
    }


class SoulsLikeLiveLeaderboardTests(SimpleTestCase):
    def test_all_game_filter_includes_every_supported_mode(self):
        self.assertEqual(_sl_leaderboard_game_filter('all'), '1=1')

    def test_game_specific_filters_keep_err_separate(self):
        self.assertIn('game_mode', _sl_leaderboard_game_filter('err'))
        self.assertIn("game_mode!='err'", _sl_leaderboard_game_filter('elden_ring'))

    def test_active_run_can_rank_ahead_of_completed_run(self):
        rows = [
            run_row(1, 'ActivePlayer', 900, live=True),
            run_row(2, 'CompletedPlayer', 600),
        ]

        ranked = _sl_rank_session_rows(rows, 'longest_life', 'community')

        self.assertEqual(ranked[0]['username'], 'ActivePlayer')
        self.assertTrue(ranked[0]['is_live'])

    def test_community_scope_keeps_one_best_run_per_player(self):
        rows = [
            run_row(1, 'PlayerOne', 900, live=True),
            run_row(1, 'PlayerOne', 600),
            run_row(2, 'PlayerTwo', 700),
        ]

        ranked = _sl_rank_session_rows(rows, 'longest_life', 'community')

        self.assertEqual(
            [row['username'] for row in ranked],
            ['PlayerOne', 'PlayerTwo'],
        )
        self.assertEqual(ranked[0]['longest_life_sec'], 900)

    def test_personal_scope_keeps_run_history(self):
        rows = [
            run_row(1, 'PlayerOne', 900, live=True),
            run_row(1, 'PlayerOne', 600),
        ]

        ranked = _sl_rank_session_rows(rows, 'longest_life', 'personal')

        self.assertEqual(len(ranked), 2)

    def test_true_grit_requires_a_boss_and_five_deaths(self):
        rows = [
            run_row(1, 'NoBoss', 900, deaths=10, bosses=0),
            run_row(2, 'TooFewDeaths', 800, deaths=4, bosses=2),
            run_row(3, 'Qualified', 700, deaths=5, bosses=2),
        ]

        ranked = _sl_rank_session_rows(rows, 'true_grit', 'community')

        self.assertEqual([row['username'] for row in ranked], ['Qualified'])

    def test_sisyphus_ranks_deaths_to_a_defeated_boss(self):
        rows = [
            run_row(
                1, 'HardEarnedVictory', 500,
                hardest_boss_deaths=44,
                hardest_boss_name='Malenia',
            ),
            run_row(
                2, 'QuickerVictory', 600,
                hardest_boss_deaths=12,
                hardest_boss_name='Godrick the Grafted',
            ),
            run_row(
                3, 'UndefeatedAttempt', 700,
                hardest_boss_deaths=99,
                hardest_boss_name='',
            ),
        ]

        ranked = _sl_rank_session_rows(rows, 'sisyphus', 'community')

        self.assertEqual(
            [row['username'] for row in ranked],
            ['HardEarnedVictory', 'QuickerVictory'],
        )

    def test_sisyphus_keeps_each_players_hardest_victory(self):
        rows = [
            run_row(
                1, 'PlayerOne', 500,
                hardest_boss_deaths=20,
                hardest_boss_name='Boss A',
            ),
            run_row(
                1, 'PlayerOne', 600,
                hardest_boss_deaths=35,
                hardest_boss_name='Boss B',
            ),
        ]

        ranked = _sl_rank_session_rows(rows, 'sisyphus', 'community')

        self.assertEqual(len(ranked), 1)
        self.assertEqual(ranked[0]['hardest_boss_name'], 'Boss B')

    def test_sisyphus_tournament_score_uses_the_defeated_boss_record(self):
        score, label = _get_score_for_category('sisyphus', {
            'hardest_boss_deaths': 44,
            'hardest_boss_name': 'Malenia',
        })

        self.assertEqual(score, 44)
        self.assertEqual(label, '44 vs Malenia')

    def test_clean_victory_ranks_fewest_recorded_boss_deaths(self):
        rows = [
            run_row(
                4, 'DeathlessWin', 400,
                cleanest_boss_deaths=0,
                cleanest_boss_name='Godrick the Grafted',
            ),
            run_row(
                1, 'CleanWin', 500,
                cleanest_boss_deaths=1,
                cleanest_boss_name='Margit',
            ),
            run_row(
                2, 'HarderWin', 600,
                cleanest_boss_deaths=4,
                cleanest_boss_name='Malenia',
            ),
            run_row(
                3, 'NoRecordedVictory', 700,
                cleanest_boss_deaths=0,
                cleanest_boss_name='',
            ),
        ]

        ranked = _sl_rank_session_rows(rows, 'clean_victory', 'community')

        self.assertEqual(
            [row['username'] for row in ranked],
            ['DeathlessWin', 'CleanWin', 'HarderWin'],
        )

    def test_leaderboard_template_links_profiles_and_builds(self):
        template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'sl_leaderboards.html'
        ).read_text(encoding='utf-8')

        self.assertIn("data-cat=\"clean_victory\"", template)
        self.assertIn('e.profile_url', template)
        self.assertIn('e.build_url', template)
        self.assertIn('e.build_name', template)


class NetworkLeaderboardSoulsLikeSpotlightTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.view_source = inspect.getsource(network_leaderboard)
        cls.template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'leaderboard.html'
        ).read_text(encoding='utf-8')

    def test_spotlight_uses_authoritative_live_run_tables(self):
        self.assertIn('sl_collection_sessions', self.view_source)
        self.assertIn('sl_session_bosses', self.view_source)
        self.assertNotIn('sl_leaderboard_entries', self.view_source)

    def test_network_leaderboard_is_public(self):
        self.assertNotIn('@web_login_required', self.view_source)
        self.assertIn('@add_web_user_context', self.view_source)

    def test_spotlight_excludes_deleted_runs_without_preserved_records(self):
        self.assertIn(
            "COALESCE(s.is_archived, 0) != 2",
            self.view_source,
        )
        self.assertIn('s.leaderboard_submitted_at IS NOT NULL', self.view_source)

    def test_spotlight_explains_live_and_completed_records(self):
        self.assertIn('Live and completed public runs', self.template)
        self.assertIn('leader.is_live', self.template)
