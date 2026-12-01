import json
from pathlib import Path

from django.apps import apps
from django.template.loader import get_template
from django.test import SimpleTestCase
from django.urls import URLPattern, URLResolver, get_resolver

from scripts.build_route_contract import route_rows


CONTRACT_PATH = Path(__file__).resolve().parents[2] / 'refactor_contracts' / 'route_contract.json'
ROUTE_CONTRACT = [
    row for row in json.loads(CONTRACT_PATH.read_text(encoding='utf-8'))
    if row['name'] and 'creator_os' in row['name']
]
CREATOR_OS_ROUTE_NAMES = {
    row['name'] for row in ROUTE_CONTRACT
    if row['name'] and 'creator_os' in row['name']
}


class CreatorOSAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(apps.get_app_config('creator_os').name, 'app.creator_os')

    def test_route_contract_is_unchanged(self):
        expected_keys = {(row['route'], row['name']) for row in ROUTE_CONTRACT}
        actual = [
            row for row in route_rows('*')
            if (row['route'], row['name']) in expected_keys
        ]
        self.assertEqual(actual, ROUTE_CONTRACT)

    def test_creator_os_callbacks_are_owned_by_creator_os_app(self):
        callbacks = {}

        def collect(patterns):
            for pattern in patterns:
                if isinstance(pattern, URLResolver):
                    collect(pattern.url_patterns)
                elif isinstance(pattern, URLPattern) and pattern.name in CREATOR_OS_ROUTE_NAMES:
                    callbacks[pattern.name] = pattern.callback

        collect(get_resolver().url_patterns)
        self.assertEqual(set(callbacks), CREATOR_OS_ROUTE_NAMES)
        self.assertTrue(
            all(callback.__module__ == 'app.creator_os.views' for callback in callbacks.values())
        )

    def test_templates_are_owned_and_loadable(self):
        root = Path('app/creator_os/templates')
        templates = sorted(root.rglob('*.html'))
        self.assertEqual(len(templates), 8)
        self.assertIn(root / 'questlog_web/partials/creator_recording_inbox_card.html', templates)
        for path in templates:
            with self.subTest(template=path.name):
                get_template(path.relative_to(root).as_posix())

    def test_legacy_imports_alias_owned_modules(self):
        from app.creator_os import core, operating, views
        from app.questlog_web import creator_os as legacy_core
        from app.questlog_web import creator_os_operating as legacy_operating
        from app.questlog_web import views_creator_os as legacy_views

        self.assertIs(legacy_core, core)
        self.assertIs(legacy_operating, operating)
        self.assertIs(legacy_views, views)
