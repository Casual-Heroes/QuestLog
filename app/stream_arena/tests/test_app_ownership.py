import json
from pathlib import Path

from django.apps import apps
from django.contrib.staticfiles import finders
from django.template.loader import get_template
from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows


class StreamArenaAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(apps.get_app_config("stream_arena").name, "app.stream_arena")

    def test_route_contract_is_unchanged(self):
        expected = json.loads(Path(__file__).with_name("route_contract.json").read_text())
        keys = {(row["route"], row["name"]) for row in expected}
        actual = [row for row in route_rows("*") if (row["route"], row["name"]) in keys]
        self.assertEqual(actual, expected)

    def test_templates_and_static_assets_are_owned(self):
        template_root = Path("app/stream_arena/templates")
        templates = sorted(template_root.rglob("*.html"))
        self.assertEqual(len(templates), 4)
        for path in templates:
            get_template(path.relative_to(template_root).as_posix())

        static_root = Path("app/stream_arena/static/questlog_web")
        assets = sorted(static_root.iterdir())
        self.assertEqual(len(assets), 4)
        for path in assets:
            self.assertEqual(Path(finders.find(f"questlog_web/{path.name}")).resolve(), path.resolve())

    def test_legacy_imports_alias_owned_modules(self):
        from app.stream_arena import catalog, views_api, views_site
        from app.questlog_web import stream_arena as legacy_catalog
        from app.questlog_web import views_stream_arena as legacy_api
        from app.questlog_web import views_stream_arena_site as legacy_site

        self.assertIs(legacy_catalog, catalog)
        self.assertIs(legacy_api, views_api)
        self.assertIs(legacy_site, views_site)
