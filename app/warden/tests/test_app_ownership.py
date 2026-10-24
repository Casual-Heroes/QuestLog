from pathlib import Path

from django.template.loader import get_template
from django.test import SimpleTestCase

from app.warden.urls import urlpatterns


class WardenAppOwnershipTests(SimpleTestCase):
    def test_current_dashboard_callbacks_are_owned_by_warden_app(self):
        self.assertEqual(len(urlpatterns), 35)
        self.assertTrue(
            all(
                pattern.callback.__module__ == 'app.warden.views'
                for pattern in urlpatterns
            )
        )

    def test_complete_discord_template_tree_is_owned_and_loadable(self):
        root = Path('app/warden/templates/questlog')
        templates = sorted(root.rglob('*.html'))
        self.assertEqual(len(templates), 50)
        for path in templates:
            template_name = 'questlog/' + path.relative_to(root).as_posix()
            with self.subTest(template=template_name):
                get_template(template_name)

    def test_legacy_template_tree_no_longer_owns_discord_dashboard(self):
        self.assertFalse(Path('app/templates/questlog').exists())
