from django.test import SimpleTestCase

from app.management.commands.repair_elden_ring_dlc_boss_catalog import (
    _load_catalog,
)


class EldenRingDlcBossCatalogTests(SimpleTestCase):
    def test_catalog_contains_only_unique_player_facing_encounters(self):
        bosses = _load_catalog()
        keys = {boss["key"] for boss in bosses}

        self.assertEqual(len(bosses), 46)
        self.assertEqual(len(keys), 46)
        self.assertIn(
            "Ancient Dragon Senessax (Jagged Peak)",
            keys,
        )
        self.assertIn(
            "Promised Consort Radahn (Enir-Ilim)",
            keys,
        )
        self.assertNotIn(
            "Aging Untethered Ancient Dragon (Shadow of the Erdtree)",
            keys,
        )

        forbidden_fragments = (
            "NAME_",
            "Horseback phase",
            "Enraged",
            "Sunflower",
            "Gloom-Eyed Queen",
            "Leda +",
        )
        rendered = "\n".join(
            f"{boss['name']} {boss['location']} {boss['tier']}"
            for boss in bosses
        )
        for fragment in forbidden_fragments:
            self.assertNotIn(fragment, rendered)

    def test_duplicate_jagged_peak_drakes_have_distinct_encounter_keys(self):
        drakes = [
            boss for boss in _load_catalog()
            if boss["name"] == "Jagged Peak Drake"
        ]

        self.assertEqual(
            {boss["location"] for boss in drakes},
            {"Foot of Jagged Peak", "Jagged Peak Mountainside"},
        )
