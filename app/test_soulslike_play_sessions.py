from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web.soulslike_play_sessions import (
    DEBRIEF_SCHEMA_VERSION,
    DDL,
    SCHEMA_VERSION,
    _metric_delta,
    _session_debrief,
    compare_owned_play_sessions,
    latest_owned_play_session_debrief,
)


class _Mappings:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class _ComparisonDb:
    def execute(self, _statement, _params):
        return _Mappings([
            {'public_id': 'older', 'started_at': 100},
            {'public_id': 'newer', 'started_at': 200},
        ])


def _session(public_id, started_at, *, deaths, rate, bosses, build_version):
    return {
        'id': public_id,
        'run_token': 'run-one',
        'run_name': 'Radahn Fantasy',
        'started_at': started_at,
        'ended_at': started_at + 3600,
        'is_live': False,
        'metrics': {
            'tracked_play_seconds': 3600,
            'deaths': deaths,
            'deaths_per_tracked_hour': rate,
            'bosses_defeated': bosses,
            'average_recorded_survival_seconds': 100 + started_at,
            'longest_life_seconds': 300 + started_at,
        },
        'bosses': [{
            'identity': 'margit',
            'name': 'Margit',
            'deaths': deaths,
            'average_survival_seconds': 100 + started_at,
        }],
        'builds': [{
            'build_id': 9,
            'version': build_version,
            'name': f'Build v{build_version}',
        }],
        'mixed_build_session': False,
    }


class SoulslikePlaySessionTests(SimpleTestCase):
    def test_schema_preserves_sittings_inside_a_run(self):
        self.assertEqual(SCHEMA_VERSION, 'soulslike.play-session-comparison.v1')
        self.assertIn('run_id BIGINT NOT NULL', DDL)
        self.assertIn('death_count_start', DDL)
        self.assertIn('tracked_seconds_end', DDL)
        self.assertIn('bosses_defeated_end', DDL)

    def test_lower_normalized_death_rate_is_an_improvement(self):
        delta = _metric_delta(
            'deaths_per_tracked_hour', 'Deaths per tracked hour',
            8.0, 4.0, lower_is_better=True,
        )
        self.assertEqual(delta['direction'], 'better')
        self.assertEqual(delta['percent_change'], -50.0)

    def test_comparison_separates_session_and_build_evidence(self):
        presented = {
            'older': _session('older', 100, deaths=8, rate=8, bosses=0, build_version=1),
            'newer': _session('newer', 200, deaths=4, rate=4, bosses=1, build_version=2),
        }
        with patch(
            'app.questlog_web.soulslike_play_sessions._present_play_session',
            side_effect=lambda _db, row: presented[row['public_id']],
        ):
            result, error = compare_owned_play_sessions(
                _ComparisonDb(), 7, 'older', 'newer',
            )

        self.assertIsNone(error)
        self.assertEqual(result['schema_version'], SCHEMA_VERSION)
        self.assertEqual(result['deltas'][0]['direction'], 'better')
        self.assertTrue(result['build_comparison']['changed'])
        self.assertEqual(result['confidence']['level'], 'strong_comparison')
        self.assertIn('does not claim', result['insights'][-1]['body'])
        self.assertEqual(result['debrief']['status'], 'improved')
        self.assertEqual(result['debrief']['evidence'], 'same_boss_deaths')

    def test_debrief_prefers_same_boss_clear_over_overall_rate(self):
        debrief = _session_debrief({
            'deltas': [{
                'metric': 'deaths_per_tracked_hour',
                'available': True,
                'direction': 'worse',
                'left': 2,
                'right': 4,
            }],
            'boss_matches': [{
                'name': 'Margit',
                'death_change': 1,
                'left': {'cleared': False},
                'right': {'cleared': True},
            }],
            'build_comparison': {'changed': True, 'mixed_session': False},
        })
        self.assertEqual(debrief['status'], 'improved')
        self.assertEqual(debrief['evidence'], 'same_boss_clear')
        self.assertIn('Margit', debrief['title'])
        self.assertIn('build changed', debrief['build_note'])

    def test_anonymous_deaths_do_not_become_a_same_boss_comparison(self):
        older = _session(
            'older', 100, deaths=12, rate=12, bosses=0, build_version=1,
        )
        newer = _session(
            'newer', 200, deaths=5, rate=5, bosses=1, build_version=1,
        )
        older['bosses'] = [{
            'identity': 'unknown', 'name': 'Unknown boss', 'deaths': 12,
            'cleared': False, 'average_survival_seconds': 100,
        }]
        newer['bosses'] = [{
            'identity': 'unknown', 'name': 'Unknown boss', 'deaths': 5,
            'cleared': False, 'average_survival_seconds': 100,
        }, {
            'identity': 'morgott, the omen king (leyndell, royal capital)',
            'name': 'Morgott, the Omen King', 'deaths': 61,
            'cleared': True, 'average_survival_seconds': 180,
        }]
        presented = {'older': older, 'newer': newer}

        with patch(
            'app.questlog_web.soulslike_play_sessions._present_play_session',
            side_effect=lambda _db, row: presented[row['public_id']],
        ):
            result, error = compare_owned_play_sessions(
                _ComparisonDb(), 7, 'older', 'newer',
            )

        self.assertIsNone(error)
        self.assertEqual(result['boss_matches'], [])
        self.assertEqual(result['new_boss_clears'][0]['name'], 'Morgott, the Omen King')
        self.assertEqual(result['debrief']['evidence'], 'new_boss_clear')
        self.assertIn('Morgott', result['debrief']['title'])
        self.assertNotIn('Unknown boss', result['debrief']['title'])

    def test_latest_debrief_uses_the_two_newest_sessions(self):
        sessions = [
            {'id': 'newest'}, {'id': 'previous'}, {'id': 'older'},
        ]
        comparison = {
            'deltas': [], 'boss_matches': [],
            'build_comparison': {'changed': False, 'mixed_session': False},
        }
        db = object()
        with patch(
            'app.questlog_web.soulslike_play_sessions.load_owned_play_sessions',
            return_value=sessions,
        ), patch(
            'app.questlog_web.soulslike_play_sessions.compare_owned_play_sessions',
            return_value=(comparison, None),
        ) as compare:
            result = latest_owned_play_session_debrief(
                db, 7, 'run-one',
            )
        compare.assert_called_once_with(db, 7, 'previous', 'newest')
        self.assertEqual(result['schema_version'], DEBRIEF_SCHEMA_VERSION)
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(result['debrief']['status'], 'steady')

    def test_run_page_names_all_three_comparison_concepts_clearly(self):
        root = Path(__file__).parent / 'questlog_web/templates/questlog_web'
        run_page = (root / 'sl_run_detail.html').read_text(encoding='utf-8')
        session_page = (
            root / 'sl_play_session_comparison.html'
        ).read_text(encoding='utf-8')
        self.assertIn('</i>Sessions', run_page)
        self.assertIn('</i>Compare Runs', run_page)
        self.assertIn('How did tonight compare?', session_page)
        self.assertIn('A run is the whole journey.', session_page)
        self.assertIn('Last session ·', run_page)
