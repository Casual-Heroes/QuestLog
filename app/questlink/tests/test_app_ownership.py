import json
from pathlib import Path

from django.apps import apps
from django.test import SimpleTestCase
from django.urls import URLPattern, URLResolver, get_resolver

from scripts.build_route_contract import route_rows


QUESTLINK_ROUTE_NAMES = {
    'api_questlink_auth_exchange',
    'api_questlink_devices',
    'api_questlink_account_device_revoke',
    'api_questlink_devices_revoke_all',
    'api_questlink_device_revoke',
    'api_questlink_receipts',
    'api_questlink_ticket_next',
}


class QuestLinkAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(apps.get_app_config('questlink').name, 'app.questlink')

    def test_route_contract_is_unchanged(self):
        expected = json.loads(
            Path(__file__).with_name('route_contract.json').read_text(
                encoding='utf-8'
            )
        )
        expected_keys = {(row['route'], row['name']) for row in expected}
        actual = [
            row for row in route_rows('*')
            if (row['route'], row['name']) in expected_keys
        ]
        self.assertEqual(actual, expected)

    def test_questlink_callbacks_are_owned_by_questlink_app(self):
        callbacks = {}

        def collect(patterns):
            for pattern in patterns:
                if isinstance(pattern, URLResolver):
                    collect(pattern.url_patterns)
                elif (
                    isinstance(pattern, URLPattern)
                    and pattern.name in QUESTLINK_ROUTE_NAMES
                ):
                    callbacks[pattern.name] = pattern.callback

        collect(get_resolver().url_patterns)
        self.assertEqual(set(callbacks), QUESTLINK_ROUTE_NAMES)
        self.assertTrue(
            all(callback.__module__ == 'app.questlink.views' for callback in callbacks.values())
        )

    def test_contracts_are_owned_by_questlink_app(self):
        contracts = sorted(Path('app/questlink/contracts').iterdir())
        self.assertEqual(len(contracts), 40)
        self.assertTrue(all(path.is_file() for path in contracts))
        legacy = Path('questlink/contracts')
        self.assertFalse(legacy.exists() and any(legacy.iterdir()))

    def test_legacy_imports_alias_owned_modules(self):
        from app.questlink import economy, protocol, schema, service, views
        from app.questlog_web import questlink_economy as legacy_economy
        from app.questlog_web import questlink_protocol as legacy_protocol
        from app.questlog_web import questlink_schema as legacy_schema
        from app.questlog_web import questlink_service as legacy_service
        from app.questlog_web import views_questlink as legacy_views

        self.assertIs(legacy_economy, economy)
        self.assertIs(legacy_protocol, protocol)
        self.assertIs(legacy_schema, schema)
        self.assertIs(legacy_service, service)
        self.assertIs(legacy_views, views)
