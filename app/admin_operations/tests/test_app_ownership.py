import json
from pathlib import Path

from django.apps import apps
from django.contrib.staticfiles import finders
from django.template.loader import get_template
from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows


class AdminOperationsAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(
            apps.get_app_config("admin_operations").name,
            "app.admin_operations",
        )

    def test_route_contract_is_unchanged(self):
        expected = json.loads(Path(__file__).with_name("route_contract.json").read_text())
        keys = {(row["route"], row["name"]) for row in expected}
        actual = [row for row in route_rows("*") if (row["route"], row["name"]) in keys]
        self.assertEqual(actual, expected)

    def test_templates_and_static_asset_are_owned(self):
        root = Path("app/admin_operations/templates")
        templates = sorted(root.rglob("*.html"))
        self.assertEqual(len(templates), 15)
        for path in templates:
            get_template(path.relative_to(root).as_posix())
        found = finders.find("questlog_web/quest_control_bloodyboss.js")
        self.assertEqual(
            Path(found).resolve(),
            Path("app/admin_operations/static/questlog_web/quest_control_bloodyboss.js").resolve(),
        )

    def test_legacy_imports_alias_owned_modules(self):
        from app.admin_operations import views_admin, views_operations
        from app.admin_operations import quest_control_mods, quest_control_rcon
        from app.questlog_web import views_admin as legacy_admin
        from app.questlog_web import views_operations as legacy_operations
        from app.questlog_web import quest_control_mods as legacy_mods
        from app.questlog_web import quest_control_rcon as legacy_rcon

        self.assertIs(legacy_admin, views_admin)
        self.assertIs(legacy_operations, views_operations)
        self.assertIs(legacy_mods, quest_control_mods)
        self.assertIs(legacy_rcon, quest_control_rcon)
