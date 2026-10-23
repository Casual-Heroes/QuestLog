from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_soulslike import _requested_run_visibility


class SoulslikeBuilderRunStartTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/soulslike_builder.html'
        ).read_text(encoding='utf-8')
        cls.ms2_build_detail_source = (
            Path(__file__).parent
            / 'mortal_shell_2/templates/questlog_web/mortal_shell_2_build_detail.html'
        ).read_text(encoding='utf-8')

    def test_legacy_listener_page_redirects_to_eldentracker(self):
        response = self.client.get('/soulslike/listener/', secure=True)

        self.assertEqual(response.status_code, 301)
        self.assertEqual(response['Location'], '/soulslike/tracker/')

    def test_start_run_modal_has_no_obsolete_listener_ocr_pitch(self):
        self.assertNotIn('/soulslike/listener/', self.source)
        self.assertNotIn('auto-detection of deaths via OCR', self.source)
        self.assertNotIn('run-listener-note', self.source)

    def test_loaded_err_build_starts_an_err_manual_run(self):
        self.assertIn("BUILD.game === 'err' ? 'err' : 'vanilla'", self.source)
        self.assertIn("timing_mode:  'manual'", self.source)
        self.assertNotIn("window.innerWidth < 768", self.source)

    def test_start_run_uses_loaded_game_and_has_no_fake_location_modes(self):
        self.assertIn("err: 'Elden Ring Reforged'", self.source)
        self.assertIn("early_access: 'No Rest for the Wicked'", self.source)
        self.assertIn("spoiler_mode: 'blind'", self.source)
        self.assertNotIn('Region Hints', self.source)
        self.assertNotIn('Full Guide', self.source)
        self.assertNotIn('run-spoiler-btn', self.source)

    def test_hardcore_is_available_and_submitted_for_every_loaded_game(self):
        self.assertIn('id="hc-toggle-btn"', self.source)
        self.assertIn("is_hardcore:  _runHardcore ? 1 : 0", self.source)
        self.assertNotIn("BUILD.game === 'nrftw' ? false", self.source)

    def test_run_visibility_is_explicit_and_defaults_to_build_sharing(self):
        self.assertIn('id="run-public"', self.source)
        self.assertIn(
            'runPublic.checked = Boolean(buildPublic?.checked)', self.source
        )
        self.assertIn(
            "is_public:    Boolean(document.getElementById('run-public')?.checked)",
            self.source,
        )
        self.assertEqual(_requested_run_visibility({}, True), 1)
        self.assertEqual(_requested_run_visibility({}, False), 0)
        self.assertEqual(_requested_run_visibility({'is_public': True}, False), 1)
        self.assertEqual(_requested_run_visibility({'is_public': False}, True), 0)

    def test_game_mode_visibility_does_not_hide_the_run_name(self):
        run_name = self.source.index('<label class="text-xs text-gray-400 uppercase tracking-wider block mb-1">Run Name</label>')
        game_panel = self.source.index('<div id="run-game-mode-panel">')
        game_label = self.source.index('<label class="text-xs text-gray-400 uppercase tracking-wider block mb-1">Game</label>')

        self.assertLess(run_name, game_panel)
        self.assertLess(game_panel, game_label)

    def test_ms2_autostart_waits_for_shared_csrf_helper(self):
        self.assertIn(
            "window.csrfFetch('/api/soulslike/session/create/'",
            self.ms2_build_detail_source,
        )
        self.assertIn(
            "window.addEventListener('DOMContentLoaded',startMs2BuildRun,{once:true})",
            self.ms2_build_detail_source,
        )
        self.assertNotIn(
            '{% if autostart %}startMs2BuildRun();{% endif %}',
            self.ms2_build_detail_source,
        )
