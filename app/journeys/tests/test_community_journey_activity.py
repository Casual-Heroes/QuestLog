from django.test import SimpleTestCase

from app.questlog_web.views_soulslike import _community_journey_activity_state


class CommunityJourneyActivityTests(SimpleTestCase):
    def test_completed_record_is_completed_even_with_stale_running_fields(self):
        state = _community_journey_activity_state(
            ended_at=900,
            timing_mode="listener",
            session_start_ts=800,
            listener_game_running=True,
            listener_last_ping=999,
            now=1000,
        )
        self.assertEqual(state, "completed")

    def test_running_manual_timer_is_playing(self):
        state = _community_journey_activity_state(
            ended_at=None,
            timing_mode="manual",
            session_start_ts=950,
            listener_game_running=False,
            listener_last_ping=None,
            now=1000,
        )
        self.assertEqual(state, "playing")

    def test_recent_running_listener_is_playing(self):
        state = _community_journey_activity_state(
            ended_at=None,
            timing_mode="listener",
            session_start_ts=None,
            listener_game_running=True,
            listener_last_ping=910,
            now=1000,
        )
        self.assertEqual(state, "playing")

    def test_stale_listener_is_paused(self):
        state = _community_journey_activity_state(
            ended_at=None,
            timing_mode="listener",
            session_start_ts=None,
            listener_game_running=True,
            listener_last_ping=909,
            now=1000,
        )
        self.assertEqual(state, "paused")

    def test_unstarted_open_journey_is_paused_not_playing(self):
        state = _community_journey_activity_state(
            ended_at=None,
            timing_mode="listener",
            session_start_ts=None,
            listener_game_running=False,
            listener_last_ping=None,
            now=1000,
        )
        self.assertEqual(state, "paused")
