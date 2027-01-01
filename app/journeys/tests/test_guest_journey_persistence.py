from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_soulslike import sl_runs


APP_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = APP_ROOT.parent
LEGACY_WEB_ROOT = SOURCE_ROOT / 'questlog_web'
VAULT = APP_ROOT / 'static/questlog_web/device_journey_vault.js'
GUEST_TEMPLATE = (
    LEGACY_WEB_ROOT / 'templates/questlog_web/sl_runs_guest.html'
)
BASE_TEMPLATE = LEGACY_WEB_ROOT / 'templates/questlog_web/base_web.html'
LANDING_CONTEXT = LEGACY_WEB_ROOT / 'landing_context.py'
SHARED_BUILDER = (
    LEGACY_WEB_ROOT / 'templates/questlog_web/soulslike_builder.html'
)
R2_BUILDER = SOURCE_ROOT / 'remnant_2/templates/questlog_web/r2_builder.html'
CRIMSON_BUILDER = (
    SOURCE_ROOT / 'crimson_desert/templates/questlog_web/crimson_desert_builder.html'
)
MS2_BUILDER = (
    SOURCE_ROOT / 'mortal_shell_2/templates/questlog_web/mortal_shell_2_builder.html'
)
MEMBER_TEMPLATE = LEGACY_WEB_ROOT / 'templates/questlog_web/sl_runs.html'
PLANNER_TEMPLATE = (
    APP_ROOT / 'templates/questlog_web/sl_journey_planner.html'
)
BUILDER_JOURNEY_PARTIAL = (
    APP_ROOT / 'templates/questlog_web/partials/'
    'builder_journey_connection.html'
)
SOULSLIKE_VIEWS = LEGACY_WEB_ROOT / 'views_soulslike.py'
PAGE_VIEWS = LEGACY_WEB_ROOT / 'views_pages.py'


class GuestJourneyPersistenceTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vault = VAULT.read_text(encoding='utf-8')
        cls.template = GUEST_TEMPLATE.read_text(encoding='utf-8')
        cls.base = BASE_TEMPLATE.read_text(encoding='utf-8')
        cls.landing = LANDING_CONTEXT.read_text(encoding='utf-8')
        cls.shared_builder = SHARED_BUILDER.read_text(encoding='utf-8')
        cls.r2_builder = R2_BUILDER.read_text(encoding='utf-8')
        cls.crimson_builder = CRIMSON_BUILDER.read_text(encoding='utf-8')
        cls.ms2_builder = MS2_BUILDER.read_text(encoding='utf-8')
        cls.member_template = MEMBER_TEMPLATE.read_text(encoding='utf-8')
        cls.planner_template = PLANNER_TEMPLATE.read_text(encoding='utf-8')
        cls.builder_journey_partial = BUILDER_JOURNEY_PARTIAL.read_text(
            encoding='utf-8',
        )
        cls.soulslike_views = SOULSLIKE_VIEWS.read_text(encoding='utf-8')
        cls.page_views = PAGE_VIEWS.read_text(encoding='utf-8')

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_guest_journey_page_renders_without_login_redirect(self, _user):
        request = RequestFactory().get('/soulslike/runs/?game=err')
        request.session = {}

        response = sl_runs(request)

        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('Start a Journey.', html)
        self.assertNotIn('Start a Journey without an account.', html)
        self.assertIn('<option value="err" selected>', html)
        self.assertIn('Private on this device', html)
        self.assertNotIn('name="next"', html)

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_unknown_game_is_replaced_by_safe_default(self, _user):
        request = RequestFactory().get(
            '/soulslike/runs/?game=../../arbitrary-table',
        )
        request.session = {}

        response = sl_runs(request)

        html = response.content.decode('utf-8')
        self.assertIn('<option value="elden_ring" selected>', html)
        self.assertNotIn('../../arbitrary-table', html)

    def test_vault_is_private_versioned_bounded_and_recoverable(self):
        self.assertIn("const STORAGE_KEY = 'questlog.device-journey-vault.v1'", self.vault)
        self.assertIn("const SCHEMA = 'questlog.device-journey.v1'", self.vault)
        self.assertIn('private: true', self.vault)
        self.assertIn('const MAX_PER_GAME = 20', self.vault)
        self.assertIn('const MAX_RECORD_BYTES = 128 * 1024', self.vault)
        self.assertIn('file.size > 5 * 1024 * 1024', self.vault)
        self.assertIn('exportFile, importFile', self.vault)

    def test_vault_allowlists_games_objectives_status_and_build_binding(self):
        for game in (
            'elden_ring', 'err', 'mortal_shell_2', 'remnant_2', 'nrftw',
            'crimson_desert',
        ):
            self.assertIn(f"'{game}'", self.vault)
        for objective_type in ('session_quest', 'long_term_goal', 'challenge'):
            self.assertIn(f"'{objective_type}'", self.vault)
        for status in ('active', 'paused', 'completed'):
            self.assertIn(f"'{status}'", self.vault)
        self.assertIn('source.build_ref.game === source.game', self.vault)
        self.assertIn('buildVault.get(id, game)', self.vault)
        self.assertIn('normalizeRecord(record, true)', self.vault)
        self.assertIn('normalizeRecord(source, true)', self.vault)

    def test_guest_content_uses_text_content_and_no_server_write(self):
        self.assertIn('.textContent = text', self.template)
        self.assertNotIn('No account required', self.template)
        self.assertIn('not uploaded automatically', self.template)
        self.assertNotIn('fetch(', self.template)
        self.assertNotIn('innerHTML', self.template)
        self.assertNotRegex(
            self.template,
            r'\son(?:click|input|change|submit|error)=',
        )

    def test_guest_journey_page_loads_its_vault_without_taxing_every_page(self):
        self.assertIn('device_journey_vault.js', self.template)
        self.assertNotIn('device_journey_vault.js', self.base)

    def test_landing_journey_actions_are_direct_guest_routes(self):
        self.assertNotIn("'requires_account': True", self.landing)
        for game in (
            'elden_ring', 'err', 'mortal_shell_2', 'remnant_2', 'nrftw',
            'crimson_desert',
        ):
            self.assertIn(f"/soulslike/runs/?game={game}", self.landing)

    def test_guest_builders_offer_device_save_and_direct_journey_start(self):
        self.assertIn('/soulslike/runs/?game=mortal_shell_2', self.shared_builder)
        self.assertIn("builder_game == 'err' %}err", self.shared_builder)
        self.assertIn("builder_game == 'nrftw' %}nrftw", self.shared_builder)
        self.assertIn("{% else %}elden_ring{% endif %}", self.shared_builder)
        self.assertIn('Save on This Device', self.shared_builder)
        self.assertIn(
            '/soulslike/runs/?game=remnant_2', self.r2_builder,
        )
        self.assertIn('Save on This Device', self.r2_builder)
        self.assertIn(
            '/soulslike/runs/?game=crimson_desert', self.crimson_builder,
        )
        self.assertIn('Saved on this device', self.crimson_builder)
        self.assertNotIn('Log in to save', self.crimson_builder)

    def test_member_creation_is_journey_first_and_build_optional(self):
        self.assertIn(
            'questlog_web/partials/sl_start_journey_form.html', self.member_template,
        )
        form = (
            MEMBER_TEMPLATE.parent / 'partials/sl_start_journey_form.html'
        ).read_text(encoding='utf-8')
        self.assertIn('Start with the game, not a build.', form)
        self.assertNotIn('Your next story starts with a build.', form)
        self.assertIn('id="member-journey-form"', form)
        self.assertIn('id="member-journey-build"', form)
        self.assertIn('member-journey-build-data', self.member_template)
        self.assertIn(
            'build_id: memberJourneyBuild.value', self.member_template,
        )
        self.assertIn('Connect a build when you are ready', self.planner_template)
        self.assertIn(
            "/api/soulslike/session/{{ token|escapejs }}/build/",
            self.planner_template,
        )
        self.assertIn('&amp;journey={{ token|urlencode }}', self.planner_template)

    def test_account_builders_expose_owned_journey_connection(self):
        self.assertIn('id="builder-journey-select"', self.builder_journey_partial)
        self.assertIn('name="journey_token"', self.builder_journey_partial)
        self.assertIn('connectSavedBuild(buildId)', self.builder_journey_partial)
        self.assertIn('/api/soulslike/session/', self.builder_journey_partial)
        self.assertIn('connected_builder_journey', self.builder_journey_partial)
        self.assertIn('Open Journey', self.builder_journey_partial)
        self.assertNotIn('data-has-build=', self.builder_journey_partial)
        self.assertNotIn('id="builder-journey-replace"', self.builder_journey_partial)
        self.assertIn('JSON.stringify({build_id: Number(buildId)})', self.builder_journey_partial)
        for source in (
            self.shared_builder, self.r2_builder, self.crimson_builder,
            self.ms2_builder,
        ):
            self.assertIn('builder_journey_connection.html', source)
        self.assertNotIn('replace_journey_build', self.page_views)

    def test_builder_empty_state_uses_canonical_game_label(self):
        self.assertIn('builder_game_label', self.builder_journey_partial)
        self.assertNotIn("builder_game|default:'game'|title", self.builder_journey_partial)

    def test_selected_build_does_not_replace_player_journey_name(self):
        self.assertIn(
            'Journey identity belongs to the Journey.', self.soulslike_views,
        )
        for adapter in ('ms2_build', 'cd_build', 'er_build', 'nrftw_build', 'r2_build'):
            self.assertNotIn(
                f"build_name = sanitize_text(str({adapter}",
                self.soulslike_views,
            )

    def test_crimson_idle_build_comparison_handles_mixed_collations(self):
        self.assertIn(
            's.build_name COLLATE utf8mb4_unicode_ci',
            self.soulslike_views,
        )
        self.assertIn('b.name COLLATE utf8mb4_unicode_ci', self.soulslike_views)
