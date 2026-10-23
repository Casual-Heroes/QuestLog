import json
from pathlib import Path

from django.apps import apps
from django.template.loader import get_template
from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows


class LabsAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(apps.get_app_config("labs").name, "app.labs")

    def test_route_and_template_are_preserved(self):
        expected = json.loads(Path(__file__).with_name("route_contract.json").read_text())
        keys = {(row["route"], row["name"]) for row in expected}
        actual = [row for row in route_rows("*") if (row["route"], row["name"]) in keys]
        self.assertEqual(actual, expected)
        get_template("questlog_web/labs.html")

    def test_legacy_imports_alias_owned_modules(self):
        from app.labs import policy, views
        from app.questlog_web import labs as legacy_policy
        from app.questlog_web import views_labs as legacy_views

        self.assertIs(legacy_policy, policy)
        self.assertIs(legacy_views, views)
