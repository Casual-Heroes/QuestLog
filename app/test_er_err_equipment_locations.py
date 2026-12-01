from collections import Counter

from django.test import SimpleTestCase

from app.questlog_web.er_err_armor_release import (
    SOURCE_ARCHIVE_SHA256 as ARMOR_ARCHIVE_SHA256,
    armor_records, armor_world_markers,
)
from app.questlog_web.er_err_equipment_locations import (
    player_exact_locations, player_map_locations, projected_coordinate,
)
from app.questlog_web.er_err_talisman_release import (
    SOURCE_ARCHIVE_SHA256 as TALISMAN_ARCHIVE_SHA256,
    talisman_records, talisman_world_markers,
)


class ErErrEquipmentExactLocationTests(SimpleTestCase):
    def test_unified_archive_is_authoritative_for_both_catalogs(self):
        expected = "194da9741fadc6b761dc8de23b5335a12bba48770bf9e6ae47c32581e1764f7f"
        self.assertEqual(ARMOR_ARCHIVE_SHA256, expected)
        self.assertEqual(TALISMAN_ARCHIVE_SHA256, expected)
        self.assertEqual(len(armor_records("elden_ring")), 587)
        self.assertEqual(len(armor_records("err")), 771)
        self.assertEqual(len(talisman_records("elden_ring")), 154)
        self.assertEqual(len(talisman_records("err")), 168)

    def test_level_zero_projection_is_calibrated_to_site_canvas(self):
        godfrey = next(
            row for row in talisman_records("err") if row["name"] == "Godfrey Icon"
        )
        locations = player_exact_locations(godfrey)
        self.assertEqual(len(locations), 1)
        self.assertEqual(
            projected_coordinate(locations[0]),
            {"layer": "lands_between", "x": 2898.38, "y": 3798.07},
        )

    def test_all_distinct_projected_spawns_are_published(self):
        for game in ("elden_ring", "err"):
            for records, markers in (
                (armor_records, armor_world_markers),
                (talisman_records, talisman_world_markers),
            ):
                with self.subTest(game=game, category=records.__name__):
                    expected = Counter(
                        (record["stable_id"], location.get("map_id"),
                         location.get("lot_id"), tuple(projected_coordinate(location).values()))
                        for record in records(game) for location in player_map_locations(record)
                    )
                    actual = Counter(
                        (marker["loot"][0]["id"], marker["source_map_id"], marker["lot_id"],
                         (marker["layer"], marker["x"], marker["y"]))
                        for marker in markers(game)
                    )
                    self.assertTrue(expected)
                    self.assertEqual(actual, expected)

    def test_interior_coordinates_are_retained_without_fake_world_projection(self):
        knight = next(
            row for row in armor_records("elden_ring") if row["name"] == "Knight Armor"
        )
        self.assertEqual(knight["exact_locations"][0]["map_id"], "m11_10_00_00")
        self.assertIsNone(projected_coordinate(knight["exact_locations"][0]))
        self.assertFalse(any(
            row["label"] == "Knight Armor" for row in armor_world_markers("elden_ring")
        ))

    def test_dynamic_reward_map_is_retained_without_fabricated_pin(self):
        helm = next(
            row for row in armor_records("elden_ring") if row["name"] == "Fingerprint Helm"
        )
        self.assertEqual(helm["exact_locations"], [])
        self.assertEqual(helm["map_area_locations"][0]["map_id"], "m60_54_56_00")
        self.assertFalse(any(
            row["label"] == "Fingerprint Helm" for row in armor_world_markers("elden_ring")
        ))
