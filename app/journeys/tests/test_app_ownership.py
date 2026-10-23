import json
from pathlib import Path

from django.apps import apps
from django.contrib.staticfiles import finders
from django.template.loader import get_template
from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows


class JourneysAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(apps.get_app_config('journeys').name, 'app.journeys')

    def test_route_contract_is_unchanged(self):
        expected = json.loads(
            Path(__file__).with_name('route_contract.json').read_text(encoding='utf-8')
        )
        expected_keys = {(row['route'], row['name']) for row in expected}
        actual = [
            row for row in route_rows('*')
            if (row['route'], row['name']) in expected_keys
        ]
        self.assertEqual(actual, expected)

    def test_templates_are_owned_and_loadable(self):
        root = Path('app/journeys/templates')
        templates = sorted(root.rglob('*.html'))
        self.assertEqual(len(templates), 2)
        for path in templates:
            with self.subTest(template=path.name):
                get_template(path.relative_to(root).as_posix())

    def test_device_vault_is_owned_static_source(self):
        found = finders.find('questlog_web/device_journey_vault.js')
        self.assertEqual(
            Path(found).resolve(),
            Path('app/journeys/static/questlog_web/device_journey_vault.js').resolve(),
        )

    def test_legacy_state_import_aliases_owned_module(self):
        from app.journeys import state
        from app.questlog_web import journey_state as legacy_state

        self.assertIs(legacy_state, state)
