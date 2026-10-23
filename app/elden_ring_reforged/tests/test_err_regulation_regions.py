from pathlib import Path
from tempfile import TemporaryDirectory
import json

from django.test import SimpleTestCase

from app.elden_ring_reforged.regulation_regions import (
    BossRegionEvidence,
    canonical_location,
    canonical_region,
    corrected_registry_location,
    load_game_area_evidence,
    match_boss_evidence,
    registry_key_location,
)


class ErrRegulationRegionTests(SimpleTestCase):
    def test_base_and_shadow_regions_are_preserved(self):
        self.assertEqual(canonical_region("Sage's Cave"), "Altus Plateau")
        self.assertEqual(canonical_region("Stormfoot Catacombs"), "Limgrave")
        self.assertEqual(
            canonical_region("Minor Erdtree Catacombs"), "Caelid"
        )
        self.assertEqual(canonical_region("Stone Platform"), "Leyndell")
        self.assertEqual(canonical_region("Caelid - Redmane Castle"), "Caelid")
        self.assertEqual(canonical_region("Scadu Altus"), "Scadu Altus")
        self.assertEqual(canonical_region("Jagged Peak"), "Jagged Peak")
        self.assertEqual(
            canonical_region("Specimen Storehouse"), "Scadu Altus"
        )
        self.assertEqual(
            canonical_region("Stone Coffin Fissure"), "Cerulean Coast"
        )
        self.assertEqual(
            canonical_region("Scorpion River Catacombs"),
            "Ancient Ruins of Rauh",
        )
        self.assertEqual(
            canonical_region("Fog Rift Catacombs"), "Gravesite Plain"
        )
        self.assertEqual(canonical_region("Bonny Gaol"), "Scadu Altus")

    def test_ambiguous_finger_ruins_are_not_guessed(self):
        self.assertEqual(canonical_region("Finger Ruins"), "")

    def test_region_prefix_is_removed_from_location(self):
        self.assertEqual(
            canonical_location("Caelid - Redmane Castle"),
            "Redmane Castle",
        )
        self.assertEqual(canonical_location("Sage's Cave"), "Sage's Cave")

    def test_xml_parser_ignores_non_encounter_rows(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "GameAreaParam.param.xml"
            path.write_text(
                '<param><rows>'
                '<row id="1" paramdexName="[Sage\'s Cave] Necromancer Garris" />'
                '<row id="2" paramdexName="Not an encounter" />'
                '</rows></param>',
                encoding="utf-8",
            )
            rows = load_game_area_evidence(path)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].region, "Altus Plateau")
        self.assertEqual(rows[0].location, "Sage's Cave")

    def test_supplemental_json_parser_uses_named_boss_areas(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "supplemental.json"
            path.write_text(json.dumps({
                "boss_areas": [{
                    "param_id": 11050800,
                    "area": "Leyndell Ashen Capital",
                    "boss_name": "Hoarah Loux",
                }],
            }), encoding="utf-8")

            rows = load_game_area_evidence(path)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].boss_name, "Hoarah Loux")
        self.assertEqual(rows[0].region, "Leyndell")

    def test_unique_name_corrects_a_conflicting_location(self):
        evidence = [BossRegionEvidence(
            param_id=10,
            boss_name="Necromancer Garris",
            area="Sage's Cave",
            location="Sage's Cave",
            region="Altus Plateau",
        )]

        matched = match_boss_evidence(
            "Necromancer Garris", "Hidden Path to the Haligtree", evidence
        )

        self.assertEqual(matched, evidence[0])

    def test_duplicate_names_require_location_evidence(self):
        evidence = [
            BossRegionEvidence(1, "Night's Cavalry", "Liurnia - East Gate", "East Gate", "Liurnia of the Lakes"),
            BossRegionEvidence(2, "Night's Cavalry", "Caelid - South", "South", "Caelid"),
        ]

        self.assertIsNone(match_boss_evidence("Night's Cavalry", "Unknown", evidence))
        self.assertEqual(
            match_boss_evidence("Night's Cavalry", "East Gate", evidence),
            evidence[0],
        )

    def test_registry_duplicate_does_not_use_lone_incomplete_evidence(self):
        evidence = [BossRegionEvidence(
            1, "Ulcerated Tree Spirit", "Mt. Gelmir - Minor Erdtree",
            "Minor Erdtree", "Mt. Gelmir",
        )]

        self.assertIsNone(match_boss_evidence(
            "Ulcerated Tree Spirit",
            "Giants' Mountaintop Catacombs",
            evidence,
            allow_unlocated_unique=False,
        ))

    def test_consecrated_snowfield_beats_mountaintops_prefix(self):
        self.assertEqual(
            canonical_region(
                "Mountaintops of the Giants - Consecrated Snowfield"
            ),
            "Consecrated Snowfield",
        )

    def test_specific_existing_location_is_not_replaced_by_macro_region(self):
        evidence = BossRegionEvidence(
            1, "Rellana, Twin Moon Knight", "Gravesite Plain",
            "Gravesite Plain", "Gravesite Plain",
        )

        self.assertEqual(
            corrected_registry_location(
                "Rellana, Twin Moon Knight", "Castle Ensis",
                "Shadow of the Erdtree", evidence,
            ),
            "Castle Ensis",
        )

    def test_known_bad_location_is_corrected(self):
        evidence = BossRegionEvidence(
            1, "Necromancer Garris", "Sage's Cave",
            "Sage's Cave", "Altus Plateau",
        )

        self.assertEqual(
            corrected_registry_location(
                "Necromancer Garris", "Hidden Path to the Haligtree",
                "Altus Plateau", evidence,
            ),
            "Sage's Cave",
        )

    def test_original_location_is_recovered_from_stable_boss_key(self):
        self.assertEqual(
            registry_key_location(
                "Putrid Avatar (Dragonbarrow)", "Putrid Avatar"
            ),
            "Dragonbarrow",
        )
        self.assertEqual(
            registry_key_location(
                "Hallowed Avatar (Erdtree (Post-Game))", "Hallowed Avatar"
            ),
            "Erdtree (Post-Game)",
        )

    def test_key_location_disambiguates_shared_minor_erdtree_label(self):
        evidence = [
            BossRegionEvidence(
                1, "Putrid Avatar", "Caelid - Minor Erdtree",
                "Minor Erdtree", "Caelid",
            ),
            BossRegionEvidence(
                2, "Putrid Avatar",
                "Greyoll's Dragonbarrow - Minor Erdtree",
                "Minor Erdtree", "Dragonbarrow",
            ),
        ]

        self.assertIsNone(match_boss_evidence(
            "Putrid Avatar", "Minor Erdtree", evidence,
            allow_unlocated_unique=False,
        ))
        self.assertEqual(
            match_boss_evidence(
                "Putrid Avatar", "Dragonbarrow", evidence,
                allow_unlocated_unique=False,
            ),
            evidence[1],
        )
