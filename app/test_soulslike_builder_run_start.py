from pathlib import Path

from django.test import SimpleTestCase


class SoulslikeBuilderRunStartTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/soulslike_builder.html'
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

    def test_game_mode_visibility_does_not_hide_the_run_name(self):
        run_name = self.source.index('<label class="text-xs text-gray-400 uppercase tracking-wider block mb-1">Run Name</label>')
        game_panel = self.source.index('<div id="run-game-mode-panel">')
        game_label = self.source.index('<label class="text-xs text-gray-400 uppercase tracking-wider block mb-1">Game</label>')

        self.assertLess(run_name, game_panel)
        self.assertLess(game_panel, game_label)
