from django.apps import apps
from django.test import SimpleTestCase


class CreatorGatewayAppOwnershipTests(SimpleTestCase):
    def test_app_is_registered(self):
        self.assertEqual(
            apps.get_app_config("creator_gateway").name,
            "app.creator_gateway",
        )

    def test_legacy_imports_alias_owned_modules(self):
        from app.creator_gateway import billing, core, events, prompt_safety, schema
        from app.questlog_web import creator_gateway as legacy_core
        from app.questlog_web import creator_gateway_billing as legacy_billing
        from app.questlog_web import creator_gateway_events as legacy_events
        from app.questlog_web import creator_gateway_prompt_safety as legacy_safety
        from app.questlog_web import creator_gateway_schema as legacy_schema

        self.assertIs(legacy_core, core)
        self.assertIs(legacy_billing, billing)
        self.assertIs(legacy_events, events)
        self.assertIs(legacy_safety, prompt_safety)
        self.assertIs(legacy_schema, schema)
