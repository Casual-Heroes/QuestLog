from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.template.loader import render_to_string
from django.urls import reverse

from app.questlog_web.creator_os import (
    DDL, MARKER_TYPES, PROJECT_FORMATS, creator_os_environment_enabled,
    creator_os_user_allowed, build_calendar_idea_packs,
    build_calendar_idea_sources,
    _recurrence_timestamp, _ics_escape, _journey_update_target,
    _stream_delete_target, delete_stream,
    CALENDAR_KIND_LABELS,
)
from app.questlog_web.views_creator_os import (
    _creator_youtube_videos, api_v1_creator_os_marker_create,
)
from app.creator_os.operating import create_capture
from app.services.youtube_service import YouTubeAPIError, YouTubeService


APP_ROOT = Path(__file__).resolve().parents[1]
SHARED_WEB_ROOT = APP_ROOT.parent / 'questlog_web'


class CreatorOSIsolationTests(SimpleTestCase):
    def setUp(self):
        self.admin = SimpleNamespace(
            id=1, username='owner', is_admin=True, is_mod=False, is_vip=False,
            is_banned=False, is_disabled=False,
        )
        self.tester = SimpleNamespace(
            id=7, username='tester', is_admin=False, is_mod=False, is_vip=False,
            is_banned=False, is_disabled=False,
        )

    @override_settings(IS_NON_PRODUCTION=False, CREATOR_OS_ENABLED=True, CREATOR_OS_ALLOWLIST=('tester',))
    def test_production_allows_admin_but_ignores_non_admin_allowlist(self):
        self.assertTrue(creator_os_environment_enabled())
        self.assertTrue(creator_os_user_allowed(self.admin))
        self.assertFalse(creator_os_user_allowed(self.tester))

    @override_settings(IS_NON_PRODUCTION=False, CREATOR_OS_ENABLED=False)
    def test_disabled_production_gate_denies_admin(self):
        self.assertFalse(creator_os_environment_enabled())
        self.assertFalse(creator_os_user_allowed(self.admin))

    @override_settings(IS_NON_PRODUCTION=True, CREATOR_OS_ENABLED=True, CREATOR_OS_ALLOWLIST=())
    def test_tst_admin_is_allowed(self):
        self.assertTrue(creator_os_user_allowed(self.admin))
        self.assertFalse(creator_os_user_allowed(self.tester))

    @override_settings(IS_NON_PRODUCTION=True, CREATOR_OS_ENABLED=True)
    def test_vip_tester_is_allowed(self):
        self.tester.is_vip = True
        self.assertTrue(creator_os_user_allowed(self.tester))

    @override_settings(IS_NON_PRODUCTION=True, CREATOR_OS_ENABLED=True)
    def test_external_marker_endpoint_does_not_accept_browser_session_auth(self):
        request = RequestFactory().post(
            '/api/v1/creatoros/markers/', data='{}', content_type='application/json'
        )
        request.web_user = self.admin
        response = api_v1_creator_os_marker_create(request)
        self.assertEqual(response.status_code, 401)

    def test_creatoros_uses_canonical_unhyphenated_url(self):
        self.assertEqual(reverse('questlog_web_creator_os'), '/creatoros/')
        self.assertEqual(
            reverse('questlog_web_api_creator_os_marker_create'),
            '/api/creatoros/markers/',
        )
        self.assertEqual(
            reverse('questlog_web_api_creator_os_project_audience_route', args=[12]),
            '/api/creatoros/projects/12/audience-route/',
        )
        self.assertEqual(
            reverse('questlog_web_api_creator_os_media_delete', args=[12]),
            '/api/creatoros/media/12/delete/',
        )
        self.assertEqual(
            reverse('questlog_web_api_creator_os_youtube_sync'),
            '/api/creatoros/media/youtube/sync/',
        )
        self.assertEqual(
            reverse('questlog_web_api_creator_os_workspace_delete'),
            '/api/creatoros/workspace/delete/',
        )
        self.assertEqual(
            reverse('questlog_web_api_creator_os_stream_segment_note', args=[12]),
            '/api/creatoros/streams/12/segments/notes/',
        )
        self.assertEqual(
            reverse('questlog_web_api_creator_os_stream_repeat', args=[12]),
            '/api/creatoros/streams/12/repeat/',
        )
        self.assertEqual(
            reverse('questlog_web_api_creator_os_calendar_feed_rotate'),
            '/api/creatoros/calendar-feed/rotate/',
        )
        self.assertEqual(
            reverse('questlog_web_api_creator_os_cycle_create'),
            '/api/creatoros/cycles/',
        )
        self.assertEqual(
            reverse('questlog_web_creator_os_calendar_feed', args=['private-token']),
            '/creatoros/calendar/private-token.ics',
        )

    def test_primary_navigation_exposes_one_labs_destination(self):
        request = RequestFactory().get('/')
        request.session = {}
        admin_html = render_to_string(
            'questlog_web/partials/web_primary_navigation.html',
            {'web_user': self.admin, 'active_page': '', 'request': request},
        )
        member_html = render_to_string(
            'questlog_web/partials/web_primary_navigation.html',
            {'web_user': self.tester, 'active_page': '', 'request': request},
        )
        self.assertIn('href="/labs/"', admin_html)
        self.assertNotIn('href="/creatoros/"', admin_html)
        self.assertNotIn('href="/labs/"', member_html)


class CreatorOSFoundationTests(SimpleTestCase):
    def test_journeys_prefer_current_linked_build_names_and_human_labels(self):
        source = (APP_ROOT / 'core.py').read_text()
        self.assertIn(
            'COALESCE(eb.name, vb.name, s.build_name) AS linked_build_name',
            source,
        )
        self.assertIn('item.get("linked_build_name") or item.get("build_name")', source)
        self.assertIn(
            'COALESCE(eb.name, vb.name, s.build_name) AS journey_name',
            source,
        )
        self.assertIn('.replace("_", " ").title()', source)

    def test_schema_keeps_creator_workflow_separate_from_game_evidence(self):
        schema = '\n'.join(DDL)
        for table in ('creator_streams', 'creator_markers', 'creator_inbox_items',
                      'creator_projects', 'creator_project_sources', 'creator_publications',
                      'creator_session_reviews', 'creator_workspaces',
                      'creator_routines', 'creator_capture_items',
                      'creator_media_assets', 'creator_project_tasks',
                      'creator_project_audience_routes',
                      'creator_weekly_reviews', 'creator_experiments',
                      'creator_focus_cycles', 'creator_focus_checkins',
                      'creator_focus_reviews',
                      'creator_calendar_feeds', 'creator_clip_reel_settings',
                      'creator_clip_reel_items'):
            self.assertIn(table, schema)
        self.assertIn('creator_stream_segment_notes', schema)
        self.assertIn('run_id BIGINT NULL', schema)
        self.assertIn('play_session_id BIGINT NULL', schema)
        self.assertIn('external_event_id', schema)
        self.assertIn('occurred_at_ms', schema)
        self.assertIn('received_at_ms', schema)
        self.assertIn('duration_minutes INT NULL', schema)
        self.assertIn('definition_of_done TEXT NULL', schema)
        self.assertIn('recurrence_group_id VARCHAR(32) NULL', schema)
        self.assertIn('recurrence_frequency VARCHAR(16) NULL', schema)

    def test_first_release_supports_creator_intent_and_multiple_outputs(self):
        self.assertIn('boss_clear', MARKER_TYPES)
        self.assertIn('build_explanation', MARKER_TYPES)
        self.assertIn('guide', PROJECT_FORMATS)
        self.assertIn('short', PROJECT_FORMATS)

    def test_dashboard_is_csp_safe_and_names_real_journey_workflow(self):
        template = (APP_ROOT / 'templates/questlog_web/creator_os_app.html').read_text()
        self.assertNotIn('onclick=', template)
        self.assertIn('Turn what you already do into finished content', template)
        self.assertIn('?view=today', template)
        self.assertIn('?view=calendar', template)
        self.assertIn('Your next useful action', template)
        self.assertIn('Habit check-in for today', template)
        self.assertIn('Done for today', template)
        self.assertIn('Completed output this week', template)
        self.assertIn('habit check-in', template)
        self.assertIn('Operating rhythm', template)
        self.assertIn('Audience path', template)
        self.assertIn('Creator calendar', template)
        self.assertIn('data-calendar-day=', template)
        self.assertIn('name="duration_hours"', template)
        self.assertIn('name="definition_of_done"', template)
        self.assertIn("scheduledInput.value = day.dataset.calendarDateSelect", template)
        self.assertIn('id="creator-scheduled-at" name="scheduled_at" type="datetime-local"', template)
        self.assertIn('color-scheme: dark', template)
        self.assertIn('::-webkit-calendar-picker-indicator', template)
        self.assertIn('input[type="datetime-local"]:focus-visible', template)
        self.assertIn('Set an operating rhythm when ready', template)
        self.assertIn('Community touchpoints', template)
        self.assertIn('Repeat this plan', template)
        self.assertIn('Weekly on this weekday', template)
        self.assertIn('Monthly on this date', template)
        self.assertIn('Additional occurrences', template)
        self.assertIn('Missing a goal is information, not failure.', template)
        self.assertIn('Ideas Studio', template)
        self.assertIn('Content Workbench', template)
        self.assertIn('Calendar plans', template)
        self.assertIn('Search calendar plans', template)
        self.assertIn('All work types', template)
        self.assertIn('All statuses', template)
        self.assertIn('All journey contexts', template)
        self.assertIn('Upcoming plans', template)
        self.assertIn('From date', template)
        self.assertIn('Through date', template)
        self.assertIn('Clear dates', template)
        self.assertIn('data-calendar-plan', template)
        self.assertIn('Show all matching', template)
        self.assertIn('filterCalendarPlans', template)
        self.assertIn("eventUrl.searchParams.set('focus_plan', planId)", template)
        self.assertIn('calendar-plan-{{ stream.public_id }}', template)
        self.assertIn('Saved ideas', template)
        self.assertIn('Active projects', template)
        self.assertIn('Turn scattered material into something worth publishing', template)
        self.assertIn('Outline, script, post copy, and edit plan', template)
        self.assertIn('Connect more material', template)
        self.assertIn('A project is a deliverable you have committed to finish', template)
        self.assertIn('Moments worth deciding on', template)
        self.assertIn('Production projects', template)
        self.assertIn('Searchable source index', template)
        self.assertIn('__creatorOsFormHandlerInstalled', template)
        self.assertIn('event.__creatorOsHandled', template)
        self.assertNotIn('window.confirm(form.dataset.confirm)', template)
        self.assertIn("removeAttribute('data-confirm')", template)
        self.assertNotIn('Click again to confirm', template)
        self.assertIn('Review chapter', template)
        self.assertIn('Sync YouTube', template)
        self.assertIn('Reset CreatorOS', template)
        self.assertIn('Weekly review', template)
        self.assertIn('Export all CreatorOS data', template)
        self.assertNotIn('Nothing useful in this session', template)
        self.assertNotIn('Boss_Attempt', template)
        self.assertNotIn('Build_Breakdown', template)
        self.assertNotIn('Creator compass', template)
        self.assertNotIn('Whole journey / session not selected', template)
        self.assertNotIn('\u2014', template)
        self.assertIn("creator_os_view == 'workbench'", template)
        self.assertIn("creator_os_view == 'reel'", template)
        self.assertIn('Clip Reel', template)

    def test_workbench_routes_all_creator_material_into_projects(self):
        source = (APP_ROOT / 'core.py').read_text()
        views = (APP_ROOT / 'views.py').read_text()
        for source_type in ('play_session', 'marker', 'media', 'capture', 'stream'):
            self.assertIn(f'"{source_type}"', source)
        self.assertIn('capture_public_id', views)
        self.assertIn('stream_public_id', views)
        self.assertIn('project_public_id', views)

    def test_soulslike_candidates_keep_exact_source_context(self):
        source = (APP_ROOT / 'core.py').read_text()
        self.assertIn('moment_candidates', source)
        self.assertIn('source_moment_at', source)
        self.assertIn("'questlog_candidate'", source)
        self.assertIn("'play_session'", source)
        self.assertIn('Review the suggested source window', source)

    def test_calendar_capacity_is_opt_in_and_has_one_week(self):
        source = (APP_ROOT / 'core.py').read_text()
        template = (APP_ROOT / 'templates/questlog_web/creator_os_app.html').read_text()
        calendar_template = (APP_ROOT / 'templates/questlog_web/partials/creator_os_calendar.html').read_text()
        self.assertIn('calendar_day_count = 42', source)
        self.assertIn('calendar_mode == "week"', source)
        self.assertIn('{"month", "week", "agenda"}', source)
        self.assertNotIn('for day_offset in range(7)', source)
        self.assertIn('capacity_summary = None', source)
        self.assertIn('CALENDAR_KIND_LABELS', source)
        self.assertIn('"ai_context"', source)
        self.assertIn('mode=month', calendar_template)
        self.assertIn('mode=week', calendar_template)
        self.assertIn('mode=agenda', calendar_template)
        self.assertIn('Copy subscription link', calendar_template)
        self.assertIn('Calendar connection', calendar_template)
        self.assertIn('data-calendar-filter="project_due"', calendar_template)
        self.assertIn('partials/creator_os_calendar.html', template)

    def test_calendar_supports_the_complete_creator_workflow(self):
        for kind in ('stream', 'recording', 'prep', 'long_form', 'short_form',
                     'social_post', 'community', 'review'):
            self.assertIn(kind, CALENDAR_KIND_LABELS)
        self.assertEqual(_ics_escape('One, two; three\nnext'), 'One\\, two\\; three\\nnext')

    def test_weekly_output_and_daily_habits_are_separate(self):
        source = (APP_ROOT / 'core.py').read_text()
        self.assertIn("replace(hour=0, minute=0, second=0, microsecond=0)", source)
        self.assertIn('routine_checkins_this_week', source)
        self.assertIn('planned_streams_this_week', source)
        self.assertIn('Move one project forward', source)

    def test_recurrence_preserves_weekday_and_supports_months(self):
        timezone = datetime.now().astimezone().tzinfo
        start = datetime(2027, 1, 31, 18, 30, tzinfo=timezone)
        weekly = datetime.fromtimestamp(
            _recurrence_timestamp(int(start.timestamp()), 'weekly', 1, 1),
            tz=timezone,
        )
        monthly = datetime.fromtimestamp(
            _recurrence_timestamp(int(start.timestamp()), 'monthly', 1, 1),
            tz=timezone,
        )
        self.assertEqual(weekly.weekday(), start.weekday())
        self.assertEqual((weekly.hour, weekly.minute), (18, 30))
        self.assertEqual((monthly.month, monthly.day), (2, 28))

    def test_journey_can_be_applied_to_one_future_or_all_series_events(self):
        recurring = {"recurrence_group_id": "series-1", "recurrence_position": 4}
        self.assertEqual(
            _journey_update_target(recurring, 9, "one"),
            ("id=:id", {"id": 9}),
        )
        future_where, future_params = _journey_update_target(recurring, 9, "future")
        self.assertIn("recurrence_position,1)>=:position", future_where)
        self.assertEqual(future_params, {"group": "series-1", "position": 4})
        self.assertEqual(
            _journey_update_target(recurring, 9, "all"),
            ("recurrence_group_id=:group", {"group": "series-1"}),
        )
        template = (APP_ROOT / 'templates/questlog_web/creator_os_app.html').read_text()
        self.assertIn('Update journey context', template)
        self.assertIn('This event only', template)
        self.assertIn('This and future events', template)
        self.assertIn('All events in this series', template)

    def test_recurring_calendar_series_can_be_deleted_by_scope(self):
        recurring = {"recurrence_group_id": "series-1", "recurrence_position": 4}
        self.assertEqual(
            _stream_delete_target(recurring, 9, "one"),
            ("id=:id", {"id": 9}),
        )
        future_where, future_params = _stream_delete_target(recurring, 9, "future")
        self.assertIn("recurrence_position,1)>=:position", future_where)
        self.assertEqual(future_params, {"group": "series-1", "position": 4})
        self.assertEqual(
            _stream_delete_target(recurring, 9, "all"),
            ("recurrence_group_id=:group", {"group": "series-1"}),
        )
        with self.assertRaisesMessage(ValueError, "entire series"):
            _stream_delete_target(recurring, 9, "invalid")
        template = (APP_ROOT / 'templates/questlog_web/creator_os_app.html').read_text()
        self.assertIn('Delete from this recurring series', template)
        self.assertIn('<option value="all">Entire series</option>', template)

    @patch('app.questlog_web.creator_os.delete_marker')
    def test_entire_series_delete_removes_every_owned_occurrence(self, delete_marker):
        db = MagicMock()

        def execute(statement, params):
            sql = str(statement)
            result = MagicMock()
            if 'SELECT id,recurrence_group_id,recurrence_position' in sql:
                result.mappings.return_value.first.return_value = {
                    'id': 9, 'recurrence_group_id': 'series-1',
                    'recurrence_position': 2,
                }
            elif 'SELECT id FROM creator_streams' in sql:
                result.all.return_value = [(8,), (9,), (10,)]
            elif 'SELECT id FROM creator_markers' in sql:
                result.all.return_value = []
            return result

        db.execute.side_effect = execute
        self.assertEqual(delete_stream(db, 7, 9, 'all'), '9')

        stream_deletes = [
            call.args[1]['id'] for call in db.execute.call_args_list
            if str(call.args[0]).strip().startswith('DELETE FROM creator_streams')
        ]
        self.assertEqual(stream_deletes, [8, 9, 10])
        source_deletes = [
            call.args[1]['id'] for call in db.execute.call_args_list
            if str(call.args[0]).strip().startswith('DELETE FROM creator_project_sources')
        ]
        self.assertEqual(source_deletes, [8, 9, 10])
        delete_marker.assert_not_called()

    @override_settings(
        YOUTUBE_CLIENT_ID='client', YOUTUBE_CLIENT_SECRET='secret',
        YOUTUBE_API_KEY='key', YOUTUBE_REDIRECT_URI='https://example.test/callback',
        YOUTUBE_OAUTH_SCOPES=['https://www.googleapis.com/auth/youtube.readonly'],
    )
    @patch('app.services.youtube_service.requests.get')
    def test_youtube_sync_uses_connected_channel_without_mine_lookup(self, get):
        channel = MagicMock()
        channel.raise_for_status.return_value = None
        channel.json.return_value = {
            'items': [{'contentDetails': {'relatedPlaylists': {'uploads': 'UU123'}}}],
        }
        playlist = MagicMock()
        playlist.raise_for_status.return_value = None
        playlist.json.return_value = {'items': []}
        get.side_effect = [channel, playlist]

        service = YouTubeService()
        service.get_channel_info = MagicMock(
            side_effect=AssertionError('mine=true must not be called for a connected profile')
        )
        videos = service.get_recent_videos(
            'oauth-token', max_results=50, include_live=True, channel_id='UC123',
        )

        self.assertEqual(videos, [])
        service.get_channel_info.assert_not_called()
        self.assertEqual(get.call_args_list[0].kwargs['params']['id'], 'UC123')
        self.assertNotIn('mine', get.call_args_list[0].kwargs['params'])
        views = (APP_ROOT / 'views.py').read_text()
        self.assertIn('service, access_token, profile.youtube_channel_id', views)

    def test_youtube_sync_falls_back_to_rss_when_daily_quota_is_exhausted(self):
        service = MagicMock()
        service.get_recent_videos.side_effect = YouTubeAPIError(
            'quota exhausted', reason='daily_quota_exhausted',
        )
        service.get_recent_videos_rss.return_value = [{'id': 'video-1'}]

        videos, source = _creator_youtube_videos(
            service, 'oauth-token', 'UC123', max_results=50,
        )

        self.assertEqual(videos, [{'id': 'video-1'}])
        self.assertEqual(source, 'rss')
        service.get_recent_videos_rss.assert_called_once_with('UC123', max_results=15)

    @override_settings(
        YOUTUBE_CLIENT_ID='client', YOUTUBE_CLIENT_SECRET='secret',
        YOUTUBE_API_KEY='key', YOUTUBE_REDIRECT_URI='https://example.test/callback',
        YOUTUBE_OAUTH_SCOPES=['https://www.googleapis.com/auth/youtube.readonly'],
    )
    @patch('app.services.youtube_service.requests.get')
    def test_youtube_rss_fallback_normalizes_public_uploads(self, get):
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.content = b'''<?xml version="1.0" encoding="UTF-8"?>
          <feed xmlns="http://www.w3.org/2005/Atom"
                xmlns:yt="http://www.youtube.com/xml/schemas/2015"
                xmlns:media="http://search.yahoo.com/mrss/">
            <entry><yt:videoId>abc123</yt:videoId><title>Boss clear</title>
              <published>2026-10-08T10:00:00+00:00</published>
              <media:group><media:description>Run notes</media:description>
                <media:thumbnail url="https://img.example/thumb.jpg" />
                <media:community><media:statistics views="42" /></media:community>
              </media:group>
            </entry>
          </feed>'''
        get.return_value = response

        videos = YouTubeService().get_recent_videos_rss('UC123', max_results=15)

        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0]['id'], 'abc123')
        self.assertEqual(videos[0]['view_count'], 42)
        self.assertEqual(videos[0]['classification'], 'youtube_rss_quota_fallback')

    def test_calendar_live_plan_generates_complete_collapsible_idea_pack(self):
        packs = build_calendar_idea_packs([{
            'id': 9,
            'kind': 'stream',
            'status': 'planned',
            'scheduled_at': 1_800_000_000,
            'title': 'Reach the Fire Giant',
            'definition_of_done': 'The Fire Giant is defeated.',
            'journey_name': 'Flame Lost',
        }], 1_799_999_000, 1_800_100_000)
        self.assertEqual(len(packs), 1)
        self.assertEqual(len(packs[0]['categories']), 5)
        self.assertTrue(all(len(category['ideas']) == 5 for category in packs[0]['categories']))
        self.assertIn('Fire Giant', packs[0]['categories'][0]['ideas'][0]['title'])
        template = (APP_ROOT / 'templates/questlog_web/creator_os_app.html').read_text()
        self.assertIn('Calendar events and idea board', template)
        self.assertIn('source_stream_id', template)
        self.assertIn('Questions to answer', template)
        self.assertIn('idea.notes_label', template)
        self.assertIn('Save my work', template)

    def test_every_calendar_kind_can_be_added_as_an_idea(self):
        kinds = (
            'stream', 'recording', 'prep', 'long_form', 'short_form',
            'social_post', 'community', 'review', 'content_work',
        )
        plans = [{
            'id': index,
            'public_id': f'plan-{index}',
            'kind': kind,
            'status': 'planned',
            'scheduled_at': 1_800_000_000 + index,
            'title': f'{kind} plan',
            'definition_of_done': 'The planned work is complete.',
            'notes': 'Bring the source notes.',
            'journey_name': 'Test journey',
            'has_direct_idea': kind == 'review',
        } for index, kind in enumerate(kinds, 1)]

        sources = build_calendar_idea_sources(plans, 1_799_000_000)

        self.assertEqual({source['kind'] for source in sources}, set(kinds))
        self.assertTrue(all(source['is_upcoming'] for source in sources))
        self.assertTrue(next(
            source for source in sources if source['kind'] == 'review'
        )['has_saved_idea'])
        self.assertIn('Definition of done:', sources[0]['body'])
        template = (APP_ROOT / 'templates/questlog_web/creator_os_app.html').read_text()
        self.assertIn('Add a calendar event as an idea', template)
        self.assertIn('name="source_plan_id"', template)
        self.assertIn('Add as idea', template)

    def test_cancelled_calendar_events_are_not_idea_sources(self):
        sources = build_calendar_idea_sources([{
            'id': 1, 'kind': 'recording', 'status': 'cancelled',
            'scheduled_at': 1_800_000_000, 'title': 'Cancelled recording',
        }], 1_799_000_000)

        self.assertEqual(sources, [])

    def test_calendar_event_button_creates_a_sourced_idea(self):
        source_result = MagicMock()
        source_result.mappings.return_value.first.return_value = {
            'id': 42, 'run_id': 9,
        }
        duplicate_result = MagicMock()
        duplicate_result.scalar.return_value = None
        db = MagicMock()
        db.execute.side_effect = [source_result, duplicate_result, MagicMock()]

        public_id = create_capture(db, 7, {
            'source_plan_id': '42',
            'item_type': 'idea',
            'title': 'Record the build guide',
            'body': 'Calendar event: Recording',
        })

        self.assertTrue(public_id)
        insert_params = db.execute.call_args_list[2].args[1]
        self.assertEqual(insert_params['source_type'], 'stream')
        self.assertEqual(insert_params['source_id'], 42)
        self.assertEqual(insert_params['run_id'], 9)

    def test_creator_textareas_use_shared_markdown_editor_and_safe_rendering(self):
        root = APP_ROOT
        template = (root / 'templates/questlog_web/creator_os_app.html').read_text()
        stylesheet = (SHARED_WEB_ROOT / 'static/questlog_web/os_markdown.css').read_text()
        self.assertIn('data-os-markdown-root', template)
        self.assertIn('questlog_web/os_markdown.js', template)
        self.assertIn('data-os-markdown', template)
        self.assertIn('.os-md-preview', stylesheet)

    def test_multi_day_idea_board_separates_arc_phase_from_stream_beats(self):
        plans = [{
            'id': index,
            'kind': 'stream',
            'status': 'planned',
            'scheduled_at': 1_800_000_000 + (index * 1_000),
            'title': 'Reach the Fire Giant',
            'definition_of_done': 'The Fire Giant is defeated.',
            'journey_name': 'Flame Lost',
        } for index in range(1, 4)]
        packs = build_calendar_idea_packs(plans, 1_800_000_000, 1_800_100_000)
        self.assertEqual([pack['phase'] for pack in packs], [
            'Setup stream 1 of 3',
            'Development stream 2 of 3',
            'Payoff stream 3 of 3',
        ])
        live_titles = [idea['title'] for idea in packs[0]['categories'][0]['ideas']]
        self.assertTrue(live_titles[0].startswith('Opening beat:'))
        self.assertTrue(any(title.startswith('Middle beat:') for title in live_titles))
        self.assertTrue(live_titles[-1].startswith('Closing beat:'))
        self.assertFalse(any(title.startswith('Setup stream') for title in live_titles))
        self.assertTrue(all(idea['script_starter'] for idea in packs[0]['categories'][0]['ideas']))
        self.assertTrue(all(len(idea['talking_prompts']) == 3 for idea in packs[0]['categories'][0]['ideas']))
        all_ideas = [idea for category in packs[0]['categories'] for idea in category['ideas']]
        self.assertEqual(len({idea['segment_key'] for idea in all_ideas}), 25)
        self.assertTrue(all(idea['starter_label'] for idea in all_ideas))
        self.assertTrue(all(idea['notes_label'] for idea in all_ideas))
        self.assertTrue(all(len(idea['talking_prompts']) == 3 for idea in all_ideas))

    def test_synchronized_media_does_not_become_fake_ideas(self):
        source = (APP_ROOT / 'operating.py').read_text()
        self.assertIn("NOT (item_type='clip' AND source_type='media')", source)
        self.assertNotIn(
            'Review this synchronized Twitch clip and decide what it should become.',
            source,
        )

    def test_deleted_journeys_are_excluded_from_creator_context(self):
        source = (APP_ROOT / 'core.py').read_text()
        self.assertGreaterEqual(source.count('is_archived,0) != 2'), 4)
        self.assertIn("cps.source_type='play_session'", source)

class ProviderErrorResponseTests(SimpleTestCase):
    def test_youtube_sync_does_not_return_provider_diagnostics(self):
        from inspect import unwrap
        from app.creator_os.views import api_creator_os_youtube_sync

        request = RequestFactory().post('/api/creatoros/media/youtube/sync/')
        request.web_user = SimpleNamespace(id=7)
        with (
            patch('app.creator_os.views.get_db_session') as session,
            patch('app.services.youtube_service.YouTubeService',
                  side_effect=YouTubeAPIError('Private upstream details')),
            patch('app.questlog_web.observability.capture_request_event'),
        ):
            session.return_value.__enter__.return_value.query.return_value.filter_by.return_value.first.return_value = (
                SimpleNamespace(youtube_channel_id='test-channel', youtube_access_token='fixture')
            )
            response = unwrap(api_creator_os_youtube_sync)(request)

        self.assertEqual(response.status_code, 400)
        self.assertJSONEqual(response.content, {
            'ok': False, 'error': 'YouTube sync is temporarily unavailable. Try again.',
        })

    def test_flair_remains_saved_when_discord_role_creation_fails(self):
        from django.contrib.auth.models import AnonymousUser
        from app.views import api_flair_create

        request = RequestFactory().post('/flairs/create/', {'flair_name': 'Keeper'}, content_type='application/json')
        request.user = AnonymousUser()
        request.session = {'discord_user': {'id': '7'}, 'discord_admin_guilds': [{'id': '42'}]}
        with (
            patch('app.discord_cache.get_cache') as permission_cache,
            patch('app.db.get_db_session') as session,
            patch('app.views.get_bot_session', side_effect=RuntimeError('Private upstream details')),
        ):
            permission_cache.return_value.get.return_value = None
            db = session.return_value.__enter__.return_value
            db.query.return_value.filter_by.return_value.first.return_value = None
            response = api_flair_create(request, '42')

        db.commit.assert_called_once()
        self.assertEqual(response.status_code, 200)
        import json
        payload = json.loads(response.content)
        self.assertTrue(payload['success'])
        self.assertFalse(payload['role_created'])
        self.assertEqual(payload['role_info'],
                         'Flair created but Discord role creation failed: Discord request failed. Try again.')
