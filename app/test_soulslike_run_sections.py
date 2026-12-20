from contextlib import contextmanager
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from django.urls import resolve
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, event
from sqlalchemy.orm import Session

from app.questlog_web import views_soulslike
from app.questlog_web.views_soulslike import (
    SOULSLIKE_SERVICE_WORKER_PATH,
    _featured_journey_first,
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
    def test_run_action_bar_boss_matchup_has_real_catalog_fallback(self):
        source = (TEMPLATES / 'sl_run_detail.html').read_text(
            encoding='utf-8'
        )

        self.assertNotIn('id="run-boss-matchup" href="#"', source)
        self.assertIn(
            '/soulslike/database/elden-ring-reforged/', source,
        )
        self.assertIn('?category=bosses&amp;build=', source)
        self.assertIn(
            "matchupLink.dataset.catalogUrl = matchupLink.href", source,
        )
        self.assertIn("matchupUrl.hash = 'against-build'", source)

    def test_run_boss_death_correction_button_has_registered_route(self):
        path = '/api/soulslike/session/example/boss/clear-deaths/'
        match = resolve(path)

        self.assertEqual(match.url_name, 'api_sl_boss_clear_deaths')
        self.assertEqual(
            reverse(match.url_name, kwargs={'token': 'example'}), path,
        )

    def test_home_journey_is_first_without_reordering_other_runs(self):
        runs = [
            {'token': 'newest', 'is_featured': False},
            {'token': 'home', 'is_featured': True},
            {'token': 'oldest', 'is_featured': False},
        ]

        ordered = _featured_journey_first(runs)

        self.assertEqual(
            [run['token'] for run in ordered],
            ['home', 'newest', 'oldest'],
        )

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

        self.assertIn('Active Journeys', source)
        self.assertIn('Choose Your Next Journey', source)
        self.assertIn('Completed Journeys', source)
        self.assertIn(
            'partials/sl_personal_run_card.html',
            source,
        )
        self.assertIn('/api/soulslike/runs/featured/', source)

    def test_active_run_card_has_explicit_home_selection(self):
        source = (
            TEMPLATES / 'partials/sl_personal_run_card.html'
        ).read_text(encoding='utf-8')

        self.assertIn('Show on Home', source)
        self.assertIn('Remove from Home', source)
        self.assertIn('data-featured-run-token', source)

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

    def test_community_runs_are_grouped_by_state(self):
        source = (
            TEMPLATES / 'sl_community_runs.html'
        ).read_text(encoding='utf-8')

        self.assertIn('Playing Now', source)
        self.assertIn('Paused Journeys', source)
        self.assertIn('Completed Journeys', source)
        self.assertIn(
            'partials/sl_community_run_card.html',
            source,
        )

    def test_dd2_and_crimson_desert_public_journeys_use_the_selected_game(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        schema = MetaData()
        users = Table(
            'web_users', schema, Column('id', Integer), Column('username', String),
            Column('avatar_url', String), Column('is_banned', Integer),
            Column('is_live', Integer), Column('live_platform', String),
            Column('twitch_username', String), Column('live_url', String),
        )
        runs = Table(
            'sl_collection_sessions', schema,
            *(Column(name, String) for name in ('session_token', 'build_name', 'game', 'game_mode', 'timing_mode')),
            *(Column(name, Integer) for name in (
                'id', 'user_id', 'is_public', 'is_archived', 'death_count', 'ended_at',
                'started_at', 'is_hardcore', 'hc_score', 'listener_session_sec',
                'total_survival_sec', 'listener_last_ping', 'listener_game_running', 'session_start_ts',
            )),
        )
        Table('sl_session_bosses', schema, Column('session_id', Integer), Column('is_defeated', Integer))
        Table('sl_collection_item_status', schema, Column('session_id', Integer),
              Column('is_collected', Integer))
        schema.create_all(engine)

        @event.listens_for(engine, 'before_cursor_execute', retval=True)
        def sqlite_table_inventory(connection, cursor, statement, parameters, context, many):
            if 'FROM information_schema.TABLES' in statement:
                return "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('r2_runs', 'r2_builds')", ()
            return statement, parameters

        @contextmanager
        def db_session():
            with Session(engine) as db:
                yield db

        with engine.begin() as connection:
            connection.execute(users.insert().values(id=1, username='fixture', is_banned=0))
            for identity, (game, mode, name, public) in enumerate((
                ('elden_ring', 'vanilla', 'Vanilla fixture', 1),
                ('elden_ring', 'err', 'Reforged fixture', 1),
                ('dragons_dogma_2', 'online', 'Vermund fixture', 1),
                ('dragons_dogma_2', 'online', 'Private DD2 fixture', 0),
                ('crimson_desert', 'manual', 'Pywel fixture', 1),
            ), start=1):
                connection.execute(runs.insert().values(
                    id=identity, user_id=1, game=game, game_mode=mode, build_name=name,
                    is_public=public, is_archived=0, started_at=identity,
                    session_token=f'fixture-run-{identity}', timing_mode='manual',
                ))

        path = reverse('questlog_web_sl_community_runs')
        for game, heading, label, token in (
            ('dragons_dogma_2', 'Vermund fixture', "Dragon's Dogma 2", 'fixture-run-3'),
            ('crimson_desert', 'Pywel fixture', 'Crimson Desert', 'fixture-run-5'),
        ):
            with (
                self.subTest(game=game),
                patch.object(views_soulslike, 'get_db_session', db_session),
                patch('app.questlog_web.helpers.get_web_user', return_value=None),
            ):
                request = RequestFactory().get(path, {'game': game})
                request.session = {}
                response = resolve(path).func(request)
                self.assertEqual(response.status_code, 200)
                cards = BeautifulSoup(response.content, 'html.parser').select('article.community-journey-card')
                self.assertEqual(len(cards), 1)
                self.assertEqual(cards[0].select_one('h3').get_text(strip=True), heading)
                self.assertIn(label, cards[0].get_text(' ', strip=True))
                self.assertEqual(cards[0].select_one('a')['href'], f'/soulslike/runs/{token}/')

    def test_community_ready_builds_require_public_visibility(self):
        source = VIEWS.read_text(encoding='utf-8')
        community_start = source.index('def sl_community_runs(request):')
        community_end = source.index(
            'def sl_leaderboards(request):',
            community_start,
        )
        community_source = source[community_start:community_end]

        self.assertIn('FROM sl_collection_sessions s', community_source)
        self.assertIn('WHERE s.is_public=1 AND u.is_banned=0', community_source)
        self.assertIn(
            "playing_runs = [run for run in runs if run['activity_state'] == 'playing']",
            community_source,
        )
        self.assertIn(
            "paused_runs = [run for run in runs if run['activity_state'] == 'paused']",
            community_source,
        )
        self.assertIn(
            "completed_runs = [run for run in runs if run['activity_state'] == 'completed']",
            community_source,
        )

    def test_personal_journeys_use_their_own_name_and_display_game_label(self):
        source = VIEWS.read_text(encoding='utf-8')
        personal_start = source.index('def sl_runs(request):')
        personal_end = source.index('def sl_community_runs(request):', personal_start)
        personal_source = source[personal_start:personal_end]
        self.assertIn('SELECT s.session_token,\n                   s.build_name,', personal_source)
        self.assertNotIn('COALESCE(eb.name, vb.name, s.build_name)', personal_source)
        self.assertIn("'game_label':", personal_source)
        template = (TEMPLATES / 'partials/sl_personal_run_card.html').read_text(
            encoding='utf-8'
        )
        self.assertIn('{{ run.game_label }}', template)
        self.assertNotIn('{{ run.game|title }}', template)

    def test_personal_builds_and_journeys_include_enshrouded(self):
        run_source = VIEWS.read_text(encoding='utf-8')
        personal_start = run_source.index('def sl_runs(request):')
        personal_end = run_source.index(
            'def sl_community_runs(request):', personal_start,
        )
        personal_source = run_source[personal_start:personal_end]
        build_source = PAGES.read_text(encoding='utf-8')
        builds_start = build_source.index('def sl_my_builds(request):')
        builds_end = build_source.index(
            'def api_sl_classes(request):', builds_start,
        )
        builds_source = build_source[builds_start:builds_end]
        build_template = (TEMPLATES / 'sl_my_builds.html').read_text(
            encoding='utf-8'
        )
        run_template = (TEMPLATES / 'sl_runs.html').read_text(
            encoding='utf-8'
        )

        self.assertIn("('enshrouded', 'Enshrouded')", personal_source)
        self.assertIn("game_id='enshrouded'", personal_source)
        self.assertIn("'enshrouded': ('enshrouded', 'retail')", personal_source)
        self.assertNotIn('ORDER BY s.started_at DESC LIMIT 30', personal_source)
        self.assertIn("game_id='enshrouded'", builds_source)
        self.assertIn("key='enshrouded'", builds_source)
        self.assertIn('/survival/enshrouded/builder/', builds_source)
        self.assertIn('/api/survival/enshrouded/builds/', builds_source)
        self.assertIn('My QuestLog', build_template)
        self.assertIn('My QuestLog', run_template)
        self.assertNotIn('SoulsLike Hub', build_template)
        self.assertNotIn('SoulsLike Hub', run_template)

    def test_personal_journey_list_does_not_block_on_intelligence_reports(self):
        source = VIEWS.read_text(encoding='utf-8')
        personal_start = source.index('def sl_runs(request):')
        personal_end = source.index(
            'def api_sl_feature_run(request):', personal_start,
        )
        personal_source = source[personal_start:personal_end]
        card = (TEMPLATES / 'partials/sl_personal_run_card.html').read_text(
            encoding='utf-8'
        )

        self.assertNotIn('load_owned_boss_wall_analysis(', personal_source)
        self.assertNotIn('load_owned_play_sessions(', personal_source)
        self.assertNotIn('run.current_fight', card)
        self.assertIn('/soulslike/intelligence/sessions/', card)

    def test_journey_rename_is_one_click_and_syncs_to_app_payloads(self):
        template = (TEMPLATES / 'sl_run_detail.html').read_text(
            encoding='utf-8'
        )
        source = VIEWS.read_text(encoding='utf-8')
        rename_start = source.index('def api_sl_rename_run(')
        rename_end = source.index(
            '@csrf_exempt', rename_start,
        )
        rename_source = source[rename_start:rename_end]

        self.assertEqual(
            reverse('api_sl_rename_run', kwargs={'token': 'journey-token'}),
            '/api/soulslike/session/journey-token/rename/',
        )
        self.assertIn('id="run-rename-open"', template)
        self.assertIn('id="run-rename-form"', template)
        self.assertIn("openButton.addEventListener('click'", template)
        self.assertIn("form.addEventListener('submit'", template)
        self.assertIn("body: JSON.stringify({name})", template)
        self.assertIn('UPDATE sl_collection_sessions SET build_name=:name', rename_source)
        self.assertIn("'event': 'journey_renamed'", rename_source)
        self.assertIn("'app_sync': sync", rename_source)
        self.assertGreaterEqual(source.count("'journey_name':"), 4)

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
        formatter_start = source.index('function renderRunDuration(secs)')
        formatter = source[
            formatter_start:
            source.index("document.addEventListener('DOMContentLoaded'", formatter_start)
        ]

        self.assertIn('var totalHours = Math.floor(secs / 3600)', formatter)
        self.assertIn("String(totalHours).padStart(2, '0') + ':'", formatter)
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
