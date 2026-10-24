from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse

from app.questlog_web.soulslike_play_sessions import (
    DEBRIEF_SCHEMA_VERSION,
    DDL,
    SCHEMA_VERSION,
    _boss_evidence_from_rows,
    _metric_delta,
    _session_death_total,
    _session_debrief,
    compare_owned_play_sessions,
    delete_owned_play_session,
    latest_owned_play_session_debrief,
)
from app.questlog_web.views_soulslike import (
    LISTENER_SESSION_GRACE_SEC,
    _credible_life_duration,
    _listener_reconnect_starts_new_session,
    _listener_session_boundary_expired,
)


class _DeleteResult:
    def __init__(self, *, row=None, values=(), rowcount=0):
        self.row = row
        self.values = values
        self.rowcount = rowcount

    def mappings(self):
        return self

    def first(self):
        return self.row

    def scalars(self):
        return self

    def all(self):
        return self.values


class _DeleteDb:
    def __init__(self, row):
        self.row = row
        self.statements = []

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params or {}))
        if 'FROM sl_run_play_sessions ps' in sql:
            return _DeleteResult(row=self.row)
        if 'information_schema.tables' in sql:
            return _DeleteResult(values=[])
        if 'DELETE FROM sl_run_play_sessions' in sql:
            return _DeleteResult(rowcount=1)
        raise AssertionError(sql)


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
    def test_listener_life_uses_site_counter_not_stale_timestamp(self):
        self.assertEqual(_credible_life_duration(
            now=100000,
            life_start=1,
            source='listener',
            timing_mode='listener',
            session_start=None,
            listener_game_running=True,
            listener_session_sec=49,
            app_session_sec=49,
            app_streak_sec=4,
        ), 4)

    def test_heartbeat_ignores_desktop_timer_payloads(self):
        source = (
            Path(__file__).parent
            / 'questlog_web/views_soulslike.py'
        ).read_text(encoding='utf-8')
        heartbeat = source[
            source.index('def api_sl_heartbeat'):
            source.index('def api_sl_rename_run')
        ]
        self.assertNotIn("body.get('session_sec'", heartbeat)
        self.assertNotIn("body.get('streak_sec'", heartbeat)
        self.assertNotIn("body.get('longest_sec'", heartbeat)
        self.assertIn("'timer_rebase': {", heartbeat)
        self.assertIn("'run_duration_sec': canonical_lifetime_sec", heartbeat)
        self.assertIn(
            "'lifetime_playtime_sec': canonical_lifetime_sec", heartbeat,
        )
        self.assertIn('canonical_lifetime_sec += delta', heartbeat)
        self.assertIn("'focused_boss': focused_boss or ''", heartbeat)
        self.assertIn("'focused_boss_key': focused_boss_key or ''", heartbeat)
        self.assertIn("'session_timer_epoch': session_timer_epoch or 0", heartbeat)
        self.assertIn("'life_timer_epoch': life_timer_epoch or 0", heartbeat)
        self.assertIn(
            'QuestLog is the single clock authority', heartbeat,
        )

    def test_run_page_uses_elapsed_time_and_exact_server_reconciliation(self):
        source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/sl_run_detail.html'
        ).read_text(encoding='utf-8')
        self.assertIn('Math.floor((nowMs-_localLastTick)/1000)', source)
        self.assertIn('renderRunDuration(_localRunDurationSec);', source)
        self.assertIn("String(totalHours).padStart(2, '0')", source)
        self.assertNotIn("totalHours + 'h '", source)
        self.assertNotIn('Math.abs(_localSessionSec-serverSessionSec)>2', source)
        self.assertIn('aria-label="Unfocus current boss"', source)
        self.assertIn('Math.max(_localSessionSec, serverSessionSec)', source)
        self.assertIn('_localLifeEpoch !== serverLifeEpoch', source)

    def test_journey_overlays_use_native_responsive_viewports(self):
        template_root = (
            Path(__file__).parent / 'questlog_web/templates/questlog_web'
        )
        names = (
            'sl_overlay_combined.html',
            'sl_overlay_mortality.html',
            'sl_overlay_collection.html',
            'sl_overlay_hollow.html',
        )
        for name in names:
            source = (template_root / name).read_text(encoding='utf-8')
            self.assertIn('name="viewport"', source, name)
            self.assertNotIn('width: 1920px', source, name)
            self.assertNotIn('height: 1080px', source, name)
        combined = (template_root / names[0]).read_text(encoding='utf-8')
        self.assertIn('.panel * { text-shadow:none !important; }', combined)
        self.assertIn('width:min(410px, calc(100vw - 24px))', combined)
        self.assertIn(
            '@media (min-width:640px) and (max-height:600px)', combined,
        )
        deaths = (
            template_root / 'sl_overlay_deaths.html'
        ).read_text(encoding='utf-8')
        self.assertNotIn('backdrop-filter: blur', deaths)

    def test_inactive_listener_cannot_persist_wall_clock_as_life(self):
        self.assertEqual(_credible_life_duration(
            now=100000,
            life_start=1,
            source='listener',
            timing_mode='listener',
            session_start=None,
            listener_game_running=False,
            listener_session_sec=43200,
            app_session_sec=43200,
            app_streak_sec=43200,
        ), 0)

    def test_listener_uses_five_minute_session_grace(self):
        self.assertEqual(LISTENER_SESSION_GRACE_SEC, 300)

    def test_crash_reconnect_after_grace_starts_new_session(self):
        self.assertTrue(_listener_reconnect_starts_new_session(
            now=1001,
            game_running=True,
            was_game_running=True,
            last_ping=700,
            game_stopped_at=None,
        ))

    def test_crash_reconnect_within_grace_resumes_session(self):
        self.assertFalse(_listener_reconnect_starts_new_session(
            now=1000,
            game_running=True,
            was_game_running=True,
            last_ping=700,
            game_stopped_at=None,
        ))

    def test_clean_game_stop_after_grace_starts_new_session(self):
        self.assertTrue(_listener_reconnect_starts_new_session(
            now=1001,
            game_running=True,
            was_game_running=False,
            last_ping=995,
            game_stopped_at=700,
        ))

    def test_idle_reconnect_after_crash_immediately_expires_old_session(self):
        self.assertTrue(_listener_session_boundary_expired(
            now=1001,
            was_game_running=True,
            last_ping=700,
            game_stopped_at=None,
        ))

    def test_batched_boss_evidence_respects_sitting_boundaries(self):
        play = {'started_at': 100, 'ended_at': 200}
        evidence = _boss_evidence_from_rows(play, [
            {'boss_key': 'margit', 'boss_name': 'Margit',
             'life_duration_sec': 30, 'died_at': 99},
            {'boss_key': 'margit', 'boss_name': 'Margit',
             'life_duration_sec': 45, 'died_at': 120},
            {'boss_key': 'margit', 'boss_name': 'Margit',
             'life_duration_sec': 60, 'died_at': 201},
        ], [
            {'boss_key': 'margit', 'boss_name': 'Margit',
             'defeated_at': 180},
        ])

        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]['deaths'], 1)
        self.assertTrue(evidence[0]['cleared'])
        self.assertEqual(evidence[0]['observed_attempts'], 2)
        self.assertEqual(evidence[0]['average_survival_seconds'], 45)

    def test_owner_can_delete_one_stale_session_without_deleting_journey(self):
        db = _DeleteDb({
            'id': 32,
            'public_id': 'session-one',
            'session_token': 'run-one',
            'ended_at': None,
            'game_running': 1,
            'last_ping': 100,
            'observed_at': 200,
        })

        deleted, error = delete_owned_play_session(db, 7, 'session-one')

        self.assertIsNone(error)
        self.assertEqual(deleted, {
            'session_id': 'session-one', 'run_token': 'run-one',
            'was_live': False,
        })
        sql = '\n'.join(statement for statement, unused in db.statements)
        self.assertIn('DELETE FROM sl_run_play_sessions', sql)
        self.assertNotIn('DELETE FROM sl_collection_sessions', sql)
        self.assertNotIn('DELETE FROM sl_death_events', sql)

    def test_live_bad_session_can_be_deleted_and_restart_cleanly(self):
        db = _DeleteDb({
            'id': 32,
            'public_id': 'session-one',
            'session_token': 'run-one',
            'ended_at': None,
            'game_running': 1,
            'last_ping': 190,
            'observed_at': 200,
        })

        deleted, error = delete_owned_play_session(db, 7, 'session-one')

        self.assertIsNone(error)
        self.assertTrue(deleted['was_live'])
        self.assertTrue(any(
            'DELETE FROM sl_run_play_sessions' in statement
            for statement, unused in db.statements
        ))

    def test_session_delete_route_and_single_confirmation_are_present(self):
        self.assertEqual(
            reverse(
                'api_sl_play_session_delete',
                kwargs={'session_id': 'session-one'},
            ),
            '/api/v1/intelligence/soulslike/play-sessions/session-one/delete/',
        )
        template = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/sl_play_session_comparison.html'
        ).read_text(encoding='utf-8')
        self.assertIn('data-delete-play-session', template)
        self.assertEqual(template.count('window.confirm('), 1)
        self.assertIn('response.json().catch', template)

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

    def test_timestamped_deaths_floor_a_stale_session_counter(self):
        self.assertEqual(_session_death_total(19, 21), 21)
        self.assertEqual(_session_death_total(21, 19), 21)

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

    def test_debrief_keeps_previous_boss_deaths_visible_when_latest_has_no_attempts(self):
        debrief = _session_debrief({
            'left': {
                'bosses': [{
                    'identity': 'dragonkin',
                    'name': 'Dragonkin Soldier of Nokstella',
                    'deaths': 17,
                }],
            },
            'right': {
                'bosses': [],
                'metrics': {
                    'deaths': 0,
                    'tracked_play_label': '11m 31s',
                },
            },
            'deltas': [{
                'metric': 'deaths_per_tracked_hour',
                'available': True,
                'direction': 'better',
                'left': 8.38,
                'right': 0,
            }],
            'boss_matches': [],
            'new_boss_clears': [],
            'build_comparison': {'changed': False, 'mixed_session': False},
        })
        self.assertEqual(debrief['status'], 'steady')
        self.assertEqual(debrief['evidence'], 'different_boss_context')
        self.assertIn('17 deaths', debrief['title'])
        self.assertIn('Dragonkin Soldier of Nokstella', debrief['title'])
        self.assertIn('11m 31s', debrief['body'])
        self.assertIn('will not call this boss improvement', debrief['body'])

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
        self.assertIn('Latest comparison ·', run_page)
