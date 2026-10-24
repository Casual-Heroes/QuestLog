import json
from pathlib import Path

from django.test import SimpleTestCase

from app.fluxer_guild.urls import dashboard_urlpatterns
from scripts.build_route_contract import route_rows


class FluxerRouteContractTests(SimpleTestCase):
    def test_public_route_contract_is_unchanged(self):
        expected = json.loads(
            Path(__file__).with_name("route_contract.json").read_text(
                encoding="utf-8",
            )
        )
        # Callback modules now correctly live below ``app.fluxer_guild``.
        # Filter the complete route table by the frozen route identities so
        # unrelated shared and Discord callbacks in the compatibility module
        # do not become part of this contract merely because of that module
        # path.
        expected_keys = {(row["route"], row["name"]) for row in expected}
        actual = [
            row for row in route_rows("*")
            if (row["route"], row["name"]) in expected_keys
        ]
        self.assertEqual(actual, expected)

    def test_dashboard_callbacks_are_owned_by_fluxer_app(self):
        self.assertEqual(len(dashboard_urlpatterns), 95)
        self.assertTrue(
            all(
                pattern.callback.__module__ == "app.fluxer_guild.views"
                for pattern in dashboard_urlpatterns
            )
        )
