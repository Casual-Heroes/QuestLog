import json
from pathlib import Path

from django.apps import apps
from django.template.loader import get_template
from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows


class LearningOSAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(apps.get_app_config("learning_os").name, "app.learning_os")

    def test_route_contract_is_unchanged(self):
        expected = json.loads(
            Path(__file__).with_name("route_contract.json").read_text(encoding="utf-8")
        )
        keys = {(row["route"], row["name"]) for row in expected}
        actual = [row for row in route_rows("*") if (row["route"], row["name"]) in keys]
        self.assertEqual(actual, expected)

    def test_templates_are_owned_and_loadable(self):
        root = Path("app/learning_os/templates")
        templates = sorted(root.rglob("*.html"))
        self.assertEqual(len(templates), 3)
        for path in templates:
            with self.subTest(template=path.name):
                get_template(path.relative_to(root).as_posix())

    def test_legacy_imports_alias_owned_modules(self):
        from app.learning_os import core, views
        from app.questlog_web import learning_os as legacy_core
        from app.questlog_web import views_learning_os as legacy_views

        self.assertIs(legacy_core, core)
        self.assertIs(legacy_views, views)
