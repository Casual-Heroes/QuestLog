from pathlib import Path

from django.test import SimpleTestCase


PROFILE_TEMPLATE = (
    Path(__file__).resolve().parent
    / "questlog_web"
    / "templates"
    / "questlog_web"
    / "profile.html"
)


class ProfileTabRegressionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = PROFILE_TEMPLATE.read_text(encoding="utf-8")

    def test_profile_tabs_do_not_use_csp_incompatible_alpine_expressions(self):
        for alpine_directive in ("x-data=", "x-show=", "@click=", ":class="):
            self.assertNotIn(alpine_directive, self.source)

    def test_overview_is_the_visible_no_javascript_fallback(self):
        self.assertIn(
            'data-profile-panel="overview" role="tabpanel" class="space-y-5"',
            self.source,
        )
        for tab_name in ("edit", "library", "connected", "content", "achievements"):
            self.assertRegex(
                self.source,
                rf'data-profile-panel="{tab_name}"[^>]*class="[^"]*hidden[^"]*"',
            )

    def test_each_primary_tab_has_a_matching_panel(self):
        for tab_name in ("overview", "edit", "library", "connected", "content", "achievements"):
            self.assertIn(f'data-profile-tab="{tab_name}"', self.source)
            self.assertIn(f'data-profile-panel="{tab_name}"', self.source)
            self.assertIn(f'aria-controls="profile-panel-{tab_name}"', self.source)

    def test_hash_navigation_and_internal_tab_links_use_profile_controller(self):
        self.assertIn("function profileTabFromHash()", self.source)
        self.assertIn("function showProfileTab(tabName, updateUrl)", self.source)
        self.assertIn("window.addEventListener('hashchange'", self.source)
        self.assertIn("[data-profile-tab-target]", self.source)
