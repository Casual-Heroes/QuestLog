import json
from pathlib import Path

from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows


class FfxivRouteContractTests(SimpleTestCase):
    def test_public_route_contract_is_unchanged(self):
        expected = json.loads(
            Path(__file__).with_name("route_contract.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(route_rows("ffxiv"), expected)
