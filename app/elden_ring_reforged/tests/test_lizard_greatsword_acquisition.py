from collections import Counter
from copy import deepcopy
import gzip
import json
from unittest.mock import patch

from django.test import SimpleTestCase

from app.elden_ring_reforged.acquisition_corrections import (
    MAP_COUNTS, apply_acquisition_corrections,
)
from app.questlog_web.er_err_weapon_release import RELEASES, weapon_record, weapon_release
from app.questlog_web.er_err_equipment_locations import projected_coordinate
from app.questlog_web.views_er_err_catalog import weapon_player_profile


class LizardGreatswordCorrectionTests(SimpleTestCase):
    def test_exact_actor_placements_and_verified_projections(self):
        row = weapon_record("err", "Lizard Greatsword")
        locations = row["exact_locations"]
        self.assertEqual(len(locations), 21)
        self.assertEqual(Counter(p["map_id"] for p in locations), MAP_COUNTS)
        self.assertIn(30080313, {p["entity_id"] for p in locations})
        self.assertNotIn(30080311, {p["entity_id"] for p in locations})
        self.assertEqual([p["entity_id"] for p in locations if projected_coordinate(p)], [30080313])
        self.assertTrue(all(p.get("site_xy") for p in locations))
        self.assertEqual({p["lot_id"] for p in locations}, {587000580})

    def test_other_records_and_combat_fields_preserved(self):
        spec = RELEASES["err"]
        original = json.loads(gzip.decompress((spec["root"] / spec["file"]).read_bytes()))
        saved = deepcopy(original)
        corrected = apply_acquisition_corrections(original)
        self.assertEqual(original, saved)
        for old, new in zip(original["records"], corrected["records"]):
            if old["stable_id"] != "err:weapon:3520000":
                self.assertEqual(old, new)
            else:
                for key in old.keys() - {"exact_locations", "location_coverage"}:
                    self.assertEqual(old[key], new[key])
        self.assertEqual(corrected["release_summary"]["exact_location_instances"], 22001)
        er = weapon_release("elden_ring")
        self.assertIs(apply_acquisition_corrections(er), er)

    def test_player_profile_has_named_enemy_and_three_areas(self):
        profile = weapon_player_profile("err", "Lizard Greatsword")
        rows = [r for r in profile["acquisitions"] if r["source_type"] == "enemy_drop"]
        self.assertEqual(len(rows), 1)
        self.assertIn("Imp (Lion Head)", rows[0]["label"])
        self.assertEqual({p["area_name"] for p in rows[0]["placements"]}, {
            "Fog Rift Catacombs", "Scorpion River Catacombs", "Sainted Hero's Grave",
        })
        self.assertIn("2%", rows[0]["description"])

    def test_checksum_failure_is_not_silently_ignored(self):
        with patch("app.elden_ring_reforged.acquisition_corrections.CORRECTION_SHA256", "invalid"):
            with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                apply_acquisition_corrections({"game": "err", "version": "2.3.8.1"})

    def test_corrected_drops_match_installed_regulation(self):
        from app.questlog_web.er_err_regulation_release import category_payload
        locations = weapon_record("err", "Lizard Greatsword")["exact_locations"]
        npcs = {r["id"]: r["fields"] for r in category_payload("err", "npc")["rows"]}
        from app.elden_ring_reforged.acquisition_corrections import CORRECTION_FILE
        eligible = json.loads(CORRECTION_FILE.read_bytes())["record"]["acquisition"]["eligible_npc_param_ids"]
        self.assertEqual(len(eligible), 11)
        self.assertTrue(all(npcs[npc]["itemLotId_enemy"] == 587000580 for npc in eligible))
        self.assertTrue(all(p["npc_param_id"] in eligible for p in locations))
        lot = next(r["fields"] for r in category_payload("err", "enemy_item_lot")["rows"] if r["id"] == 587000580)
        self.assertEqual(lot["lotItemId02"], 3520000)
        total = sum(lot[f"lotItemBasePoint{i:02}"] for i in range(1, 9))
        self.assertEqual(100 * lot["lotItemBasePoint02"] / total, 2)

    def test_corvus_and_weapon_detail_share_corrected_evidence(self):
        from app.corvus_gateway.views import _public_record
        from app.questlog_web.views_er_err_catalog import catalog_rows
        from app.questlog_web.soulslike_database_release import weapon_acquisition_records
        row = next(r for r in catalog_rows("err", "weapons") if r["name"] == "Lizard Greatsword")
        public = _public_record("err", {**row, "type": "weapons", "catalog_entity_type": "weapons"})
        expected = weapon_player_profile("err", "Lizard Greatsword")["acquisitions"]
        self.assertEqual(public["data"]["acquisitions"], expected)
        self.assertEqual(list(weapon_acquisition_records("err", "Lizard Greatsword")), expected)

    def test_map_search_exposes_one_verified_imp(self):
        from app.questlog_web.er_err_site_release import map_payload

        markers = map_payload("err")["markers"]
        pins = [row for row in markers if row["id"].startswith("err:weapon:3520000:interior:")]
        self.assertEqual(len(pins), 1)
        pin = pins[0]
        self.assertEqual(pin["id"], "err:weapon:3520000:interior:m30_08_00_00:30080313")
        locations = weapon_record("err", "Lizard Greatsword")["exact_locations"]
        point = projected_coordinate(next(p for p in locations if p["marker_id"] == pin["id"]))
        self.assertEqual({axis: pin[axis] for axis in point}, point)
        self.assertEqual(pin["acquisition_label"], "Imp (Lion Head)")
        self.assertEqual(pin["loot"][0]["name"], "Lizard Greatsword")
        methods = weapon_player_profile("err", "Lizard Greatsword")["acquisitions"]
        links = [p["map_url"] for m in methods for p in m.get("placements", []) if p["map_url"]]
        self.assertEqual(len(links), 1)
        self.assertIn("30080313", links[0])
