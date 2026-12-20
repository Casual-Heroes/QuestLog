import json
from pathlib import Path
from unittest import TestCase


CATALOG = Path(__file__).parent / "ffxiv/static/data/ffxiv_gathering_nodes.json"


class GatheringZoneNamesTests(TestCase):
    def test_every_node_has_a_named_zone(self):
        nodes = json.loads(CATALOG.read_text(encoding="utf-8"))
        self.assertTrue(nodes)
        for node in nodes:
            with self.subTest(node_id=node["id"]):
                self.assertTrue(node["zone"].strip())
                self.assertNotRegex(node["zone"], r"^Zone \d+$")

    def test_known_nodes_use_their_verified_territory(self):
        nodes = json.loads(CATALOG.read_text(encoding="utf-8"))
        expected = {
            218: "East Shroud",  # The Honey Yard
            225: "Coerthas Central Highlands",  # Dragonhead
            239: "Middle La Noscea",  # Zephyr Drift
            248: "Middle La Noscea",  # Zephyr Drift
            305: "Coerthas Western Highlands",  # Black Iron Bridge
            310: "The Fringes",  # Mirage Creek
            321: "Coerthas Western Highlands",  # Riversmeet
            327: "The Sea of Clouds",  # Ok' Vundu Mok
        }
        zones = {node["id"]: node["zone"] for node in nodes}
        self.assertEqual({node_id: zones.get(node_id) for node_id in expected}, expected)
