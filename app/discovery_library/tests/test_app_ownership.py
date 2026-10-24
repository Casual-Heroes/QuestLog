import json
from pathlib import Path

from django.apps import apps
from django.template.loader import get_template
from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows


class DiscoveryLibraryAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(
            apps.get_app_config("discovery_library").name,
            "app.discovery_library",
        )

    def test_route_contract_is_unchanged(self):
        expected = json.loads(
            Path(__file__).with_name("route_contract.json").read_text(encoding="utf-8")
        )
        expected_keys = {(row["route"], row["name"]) for row in expected}
        actual = [
            row for row in route_rows("*")
            if (row["route"], row["name"]) in expected_keys
        ]
        self.assertEqual(actual, expected)

    def test_templates_are_owned_and_loadable(self):
        root = Path("app/discovery_library/templates")
        templates = sorted(root.rglob("*.html"))
        self.assertEqual(len(templates), 16)
        for path in templates:
            with self.subTest(template=path.name):
                get_template(path.relative_to(root).as_posix())

    def test_legacy_view_imports_alias_owned_modules(self):
        from app.discovery_library import views_discovery, views_game_library
        from app.questlog_web import views_discovery as legacy_discovery
        from app.questlog_web import views_game_library as legacy_library

        self.assertIs(legacy_discovery, views_discovery)
        self.assertIs(legacy_library, views_game_library)

    def test_legacy_template_locations_are_empty(self):
        old_names = (
            "discover.html",
            "game_library.html",
            "mockup_game_library.html",
            "steamquest.html",
        )
        for name in old_names:
            self.assertFalse(Path("app/questlog_web/templates/questlog_web", name).exists())
