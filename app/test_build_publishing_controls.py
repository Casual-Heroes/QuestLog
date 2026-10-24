from pathlib import Path

from django.test import SimpleTestCase

from app.mortal_shell_2.views import _requested_build_visibility


APP_ROOT = Path(__file__).parent
QUESTLOG_ROOT = APP_ROOT / "questlog_web"


class BuildPublishingControlTests(SimpleTestCase):
    def setUp(self):
        self.soulslike = (
            QUESTLOG_ROOT / "templates/questlog_web/soulslike_builder.html"
        ).read_text(encoding="utf-8")
        self.remnant = (
            APP_ROOT / "remnant_2/templates/questlog_web/r2_builder.html"
        ).read_text(encoding="utf-8")
        self.mortal_shell = (
            APP_ROOT / "mortal_shell_2/templates/questlog_web/mortal_shell_2_builder.html"
        ).read_text(encoding="utf-8")
        self.nrftw_panel = (
            APP_ROOT / "no_rest_for_the_wicked/templates/questlog_web/partials/nrftw_builder_panel.html"
        ).read_text(encoding="utf-8")
        self.nrftw_script = (
            APP_ROOT / "no_rest_for_the_wicked/static/questlog_web/nrftw_builder_20260811_20.js"
        ).read_text(encoding="utf-8")

    def test_explicit_visibility_action_overrides_legacy_field(self):
        self.assertTrue(_requested_build_visibility({
            "publish_action": "publish", "is_public": "0",
        }))
        self.assertFalse(_requested_build_visibility({
            "publish_action": "private", "is_public": "1",
        }))
        self.assertTrue(_requested_build_visibility({"is_public": "1"}))
        self.assertFalse(_requested_build_visibility({}))

    def test_every_account_builder_names_private_and_public_actions(self):
        for source in (
            self.soulslike, self.remnant, self.mortal_shell, self.nrftw_panel,
        ):
            self.assertIn("Save privately", source)
            self.assertIn("Save &amp; Publish", source)
            self.assertIn("other players can discover it on QuestLog", source)
            self.assertNotIn("Share With QuestLog", source)

    def test_soulslike_actions_set_existing_visibility_field(self):
        self.assertIn("saveBuild(false)", self.soulslike)
        self.assertIn("saveBuild(true)", self.soulslike)
        self.assertIn("visibilityControl.checked = publicVisibility", self.soulslike)
        self.assertIn("is_public: document.getElementById('build-public').checked", self.soulslike)

    def test_remnant_actions_set_existing_visibility_field(self):
        self.assertIn('data-csp-click="saveBuild(false)"', self.remnant)
        self.assertIn('data-csp-click="saveBuild(true)"', self.remnant)
        self.assertEqual(
            self.remnant.count('data-r2-save-action data-csp-click'), 2,
        )
        header = self.remnant[
            self.remnant.index('<!-- Header row - matches ER builder exactly -->'):
            self.remnant.index('<div id="r2-shared-banner"')
        ]
        self.assertNotIn('saveBuild(false)', header)
        self.assertNotIn('saveBuild(true)', header)
        self.assertIn("document.getElementById('build-public').checked = publicVisibility", self.remnant)
        self.assertIn("is_public:document.getElementById('build-public').checked ? 1 : 0", self.remnant)

    def test_mortal_shell_actions_post_server_authoritative_intent(self):
        self.assertIn('name="publish_action" value="private"', self.mortal_shell)
        self.assertIn('name="publish_action" value="publish"', self.mortal_shell)

    def test_nrftw_actions_pass_visibility_to_existing_save_api(self):
        self.assertIn("nrftwBuilderSave?.(publicVisibility)", self.soulslike)
        self.assertIn("async function save(publicVisibility)", self.nrftw_script)
        self.assertIn("checked = publicVisibility", self.nrftw_script)
        self.assertIn("is_public:Boolean(byId('nrftw-build-public')?.checked)", self.nrftw_script)

    def test_shared_builder_header_uses_flat_nonduplicated_actions(self):
        header = self.soulslike[
            self.soulslike.index('<!-- Row 2: game selector + action buttons -->'):
            self.soulslike.index('<!-- end row 2 -->')
        ]
        for label in ('Explore', 'Play', 'Reset'):
            self.assertIn(f'>{label}<', header)
        self.assertNotIn('>More<', header)
        self.assertNotIn('<details', header)
        self.assertNotIn('data-builder-action="save-private-build"', header)
        self.assertNotIn('data-builder-action="publish-build"', header)
        self.assertIn('{% if not web_user %}', header)
        self.assertIn('Save on This Device', header)
        self.assertIn('data-builder-action="reset-build"', header)
        self.assertIn('id="delete-current-build-button"', header)
        self.assertEqual(header.count('id="header-start-run"'), 1)
        self.assertEqual(header.count('id="ms2-reset-build"'), 1)
