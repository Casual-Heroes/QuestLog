from pathlib import Path
from unittest import TestCase

from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.questlog_web.views_soulslike import (
    SOULSLIKE_SERVICE_WORKER_PATH,
    soulslike_service_worker,
)


ROOT = Path(__file__).parent
TEMPLATES = ROOT / 'questlog_web/templates/questlog_web'
VIEWS = ROOT / 'questlog_web/views_soulslike.py'
PAGES = ROOT / 'questlog_web/views_pages.py'
PREFERENCES_COMMAND = (
    ROOT / 'management/commands/ensure_soulslike_preferences.py'
)


class SoulslikeRunSectionTests(TestCase):
    def test_item_manifest_unhides_when_status_contains_items(self):
        source = (TEMPLATES / 'sl_run_detail.html').read_text(
            encoding='utf-8'
        )

        self.assertIn('id="items-section"', source)
        self.assertIn("sec.classList.remove('hidden')", source)
        self.assertNotIn(
            'id="items-section" data-csp-style-6aa34d7432e7',
            source,
        )

    def test_personal_runs_are_grouped_by_state(self):
        source = (TEMPLATES / 'sl_runs.html').read_text(encoding='utf-8')

        self.assertIn('Your Journeys', source)
        self.assertIn('Active Journeys', source)
        self.assertIn('Choose Your Next Journey', source)
        self.assertIn('Completed Journeys', source)
        self.assertIn(
            'partials/sl_personal_run_card.html',
            source,
        )
        self.assertIn('/api/soulslike/runs/featured/', source)
        self.assertIn('These builds are ready to play, but they do not become journeys until you start one.', source)

    def test_active_run_card_has_explicit_home_selection(self):
        source = (
            TEMPLATES / 'partials/sl_personal_run_card.html'
        ).read_text(encoding='utf-8')

        self.assertIn('Show on Home', source)
        self.assertIn('Remove from Home', source)
        self.assertIn('data-featured-run-token', source)

    def test_journey_card_prioritizes_resume_build_and_boss_evidence(self):
        card_source = (
            TEMPLATES / 'partials/sl_personal_run_card.html'
        ).read_text(encoding='utf-8')
        run_source = VIEWS.read_text(encoding='utf-8')

        self.assertIn('Resume Journey', card_source)
        self.assertIn('Open Build', card_source)
        self.assertIn('Current wall', card_source)
        self.assertIn('observed attempt', card_source)
        self.assertIn('attributed death', card_source)
        self.assertIn('Build-change evidence ready', card_source)
        self.assertIn('Latest victory', card_source)
        self.assertIn('Last session', card_source)
        self.assertIn("run['current_fight']", run_source)
        self.assertIn('load_owned_boss_wall_analysis(', run_source)
        self.assertIn('load_owned_play_sessions(', run_source)

    def test_journey_card_uses_shared_builder_routes(self):
        source = VIEWS.read_text(encoding='utf-8')
        helper_start = source.index('def _linked_run_build_action(')
        helper_end = source.index('@add_web_user_context', helper_start)
        helper = source[helper_start:helper_end]

        self.assertIn("builder_path = '/soulslike/builder/'", helper)
        self.assertNotIn("builder_path = '/soulslike/nrftw/builder/'", helper)
        self.assertIn("builder_game = 'mortal_shell_2'", helper)

    def test_personal_run_cards_offer_sync_safe_deletion(self):
        card_source = (
            TEMPLATES / 'partials/sl_personal_run_card.html'
        ).read_text(encoding='utf-8')
        modal_source = (
            TEMPLATES / 'partials/sl_run_delete_modal.html'
        ).read_text(encoding='utf-8')
        run_source = VIEWS.read_text(encoding='utf-8')

        self.assertIn('js-delete-run', card_source)
        self.assertIn('data-run-public', card_source)
        self.assertIn('Also remove it from the leaderboard', modal_source)
        self.assertIn('/api/soulslike/session/', modal_source)
        self.assertIn("'deleted_runs': [", run_source)
        self.assertIn('COALESCE(is_archived, 0) != 2', run_source)
        self.assertIn('DELETE FROM sl_leaderboard_entries', run_source)

    def test_featured_run_tokens_use_the_existing_session_collation(self):
        command_source = PREFERENCES_COMMAND.read_text(encoding='utf-8')
        run_source = VIEWS.read_text(encoding='utf-8')
        home_source = PAGES.read_text(encoding='utf-8')

        self.assertIn('COLLATE=utf8mb4_general_ci', command_source)
        self.assertIn(
            'COLLATE utf8mb4_general_ci',
            command_source,
        )
        self.assertIn(
            'featured_run_token COLLATE utf8mb4_general_ci',
            run_source,
        )
        self.assertIn(
            'featured_run_token\n'
            '                               COLLATE utf8mb4_general_ci',
            home_source,
        )

    def test_community_journeys_are_grouped_by_play_state(self):
        source = (
            TEMPLATES / 'sl_community_runs.html'
        ).read_text(encoding='utf-8')

        self.assertIn('Active Journeys', source)
        self.assertIn('Completed Journeys', source)
        self.assertNotIn('Ready to Run', source)
        self.assertIn(
            'partials/sl_community_run_card.html',
            source,
        )

    def test_community_journeys_require_public_play_records(self):
        source = VIEWS.read_text(encoding='utf-8')
        community_start = source.index('def sl_community_runs(request):')
        community_end = source.index(
            'def sl_leaderboards(request):',
            community_start,
        )
        community_source = source[community_start:community_end]

        self.assertIn('FROM sl_collection_sessions s', community_source)
        self.assertIn('s.is_public=1', community_source)
        self.assertIn("game in {'nrftw', 'mortal_shell_2'}", community_source)
        self.assertIn("game in {'all', 'remnant_2'}", community_source)
        self.assertNotIn('ready_build_rows', community_source)
        self.assertIn(
            "active_runs = [run for run in runs if run['is_active']]",
            community_source,
        )
        self.assertIn(
            "completed_runs = [run for run in runs if not run['is_active']]",
            community_source,
        )

    def test_community_stream_links_require_https_and_known_hosts(self):
        source = VIEWS.read_text(encoding='utf-8')
        community_start = source.index('def sl_community_runs(request):')
        community_end = source.index(
            'def sl_leaderboards(request):', community_start,
        )
        community_source = source[community_start:community_end]

        self.assertIn("parsed.scheme == 'https'", community_source)
        self.assertIn("'twitch.tv'", community_source)
        self.assertIn("'youtube.com'", community_source)
        self.assertIn("'kick.com'", community_source)
        self.assertIn("re.fullmatch(r'[A-Za-z0-9_]{1,25}'", community_source)

    def test_manual_session_controls_do_not_depend_on_status_polling(self):
        source = (TEMPLATES / 'sl_run_detail.html').read_text(
            encoding='utf-8'
        )
        start = source[source.index('function startManualSession()'):
                       source.index('// ── Status polling')]
        stop = source[source.index('function stopSession()'):
                      source.index('function endRun()')]
        reset = source[source.index('function resetDeaths()'):
                       source.index('var _manualStopInFlight')]

        self.assertIn("currentTimingMode = d.timing_mode || 'manual'", start)
        self.assertIn("cspSetStyle(stopBtn, 'display', 'flex')", start)
        self.assertIn("cspSetStyle(actionBtns, 'display', 'flex')", start)
        self.assertIn('}).then(trackerApiJson).then(function(d){', stop)
        self.assertIn("currentTimingMode = d.timing_mode || 'listener'", stop)
        self.assertIn('manualSessionRunning = false', stop)
        self.assertIn('setTrackerActionError(', stop)
        self.assertNotIn('.catch(function(){})', stop)
        self.assertIn('manualSessionRunning=true', reset)
        self.assertIn("cspSetStyle(stopBtn, 'display', 'flex')", reset)
        self.assertNotIn('manualSessionRunning=false', reset)
        self.assertNotIn("cspSetStyle(actionBtns, 'display', '')", source)

    def test_status_poll_owns_the_mutable_timing_mode(self):
        source = (TEMPLATES / 'sl_run_detail.html').read_text(
            encoding='utf-8'
        )

        self.assertIn("var currentTimingMode = TIMING_MODE || 'listener'", source)
        self.assertIn(
            'currentTimingMode = d.timing_mode || currentTimingMode',
            source,
        )
        self.assertNotIn("if (TIMING_MODE==='manual'", source)
        self.assertNotIn("if(TIMING_MODE==='manual'", source)
        self.assertNotIn("if (TIMING_MODE !== 'manual')", source)

    def test_run_duration_uses_cumulative_hours_instead_of_days(self):
        source = (TEMPLATES / 'sl_run_detail.html').read_text(
            encoding='utf-8'
        )
        formatter = source[source.index('function renderRunDuration(secs)'):
                           source.index('setInterval(function()', source.index(
                               'function renderRunDuration(secs)'
                           ))]

        self.assertIn('var totalHours = Math.floor(secs / 3600)', formatter)
        self.assertIn("totalHours + 'h '", formatter)
        self.assertNotIn("days + 'd '", formatter)

    def test_run_items_can_be_toggled_or_removed_with_visible_errors(self):
        template_source = (TEMPLATES / 'sl_run_detail.html').read_text(
            encoding='utf-8'
        )
        view_source = VIEWS.read_text(encoding='utf-8')
        url_source = (ROOT / 'questlog_web/urls.py').read_text(
            encoding='utf-8'
        )

        self.assertIn('data-csp-click="toggleItemEl(this)"', template_source)
        self.assertIn('title="Remove from this run"', template_source)
        self.assertIn('function removeItemEl(button,event)', template_source)
        self.assertIn("}).then(trackerApiJson).then(function(){loadStatus();})", template_source)
        self.assertIn("setTrackerActionError(error.message||'Could not update this item.')", template_source)
        self.assertIn('def api_sl_remove_item(request, token):', view_source)
        self.assertIn('WHERE id=:iid AND session_id=:sid', view_source)
        self.assertIn("'status_id': i[6]", view_source)
        self.assertIn("id IN :item_ids", view_source)
        self.assertNotIn(
            "LOWER(item_name)=LOWER(:name) LIMIT 1",
            view_source,
        )
        self.assertIn("name='api_sl_remove_item'", url_source)


class SoulslikeServiceWorkerTests(SimpleTestCase):
    def test_run_page_registers_worker_with_soulslike_scope(self):
        source = (TEMPLATES / 'sl_run_detail.html').read_text(
            encoding='utf-8'
        )

        self.assertIn(
            "register('/soulslike/sw.js', {scope: '/soulslike/'})",
            source,
        )
        self.assertNotIn(
            "register('/static/sw-soulslike.js', {scope: '/'})",
            source,
        )

    def test_worker_route_matches_its_allowed_scope(self):
        self.assertIn(
            'questlog_web/static/questlog_web/sw-soulslike.js',
            SOULSLIKE_SERVICE_WORKER_PATH.as_posix(),
        )
        self.assertEqual(
            reverse('soulslike_service_worker'),
            '/soulslike/sw.js',
        )

        response = soulslike_service_worker(
            RequestFactory().get('/soulslike/sw.js')
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response['Content-Type'],
            'application/javascript; charset=utf-8',
        )
        self.assertEqual(
            response['Service-Worker-Allowed'],
            '/soulslike/',
        )
        self.assertEqual(response['Cache-Control'], 'no-cache')
        self.assertNotIn(
            b"self.addEventListener('fetch'",
            response.content,
        )
        self.assertIn(b"self.clients.claim()", response.content)
        self.assertIn(b"caches.delete(name)", response.content)
