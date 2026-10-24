from django.test import SimpleTestCase

from app.soulslike.spell_catalog import (
    _apply_known_acquisition,
    _combat_presentation,
    _combat_profile_rows,
    _magic_acquisitions,
    _name_key,
)


class SpellCatalogPresentationTests(SimpleTestCase):
    def test_duplicate_contact_definitions_are_grouped_not_shown_as_hit_chain(self):
        profile = {
            "modes": [
                *(
                    {
                        "label": "Direct hit",
                        "flat_stance": 8.5,
                        "contacts": [{"source_id": source_id}],
                    }
                    for source_id in range(6)
                ),
                {
                    "label": "Direct hit",
                    "flat_stance": 3.5,
                    "contacts": [{"source_id": 7}],
                },
            ]
        }

        self.assertEqual(
            _combat_profile_rows(profile),
            [
                {
                    "label": "Direct hit",
                    "stance_damage": 8.5,
                    "variant_count": 6,
                    "verified_contacts": 6,
                },
                {
                    "label": "Direct hit",
                    "stance_damage": 3.5,
                    "variant_count": 1,
                    "verified_contacts": 1,
                },
            ],
        )

    def test_adula_contacts_use_player_facing_names(self):
        profile = {
            "modes": [
                *(
                    {
                        "label": "Direct hit",
                        "flat_stance": 8.5,
                        "contacts": [{"source_id": source_id}],
                    }
                    for source_id in range(6)
                ),
                {
                    "label": "Direct hit",
                    "flat_stance": 3.5,
                    "contacts": [{"source_id": 7}],
                },
            ]
        }

        presentation = _combat_presentation("Adula's Moonblade", profile)

        self.assertEqual(
            presentation["rows"],
            [
                {"label": "Magic blade hit", "stance_damage": 8.5},
                {"label": "Frost projectile hit", "stance_damage": 3.5},
            ],
        )
        self.assertIn("do not mean the spell hits six times", presentation["note"])

    def test_ambiguous_internal_contact_branches_are_not_published(self):
        presentation = _combat_presentation(
            "Unmapped Example",
            {"modes": [
                {"label": "Direct hit", "flat_stance": 8.5, "contacts": [{}]},
                {"label": "Direct hit", "flat_stance": 3.5, "contacts": [{}]},
            ]},
        )

        self.assertEqual(presentation, {"rows": [], "note": ""})

    def test_acquisition_catalog_includes_source_records_and_known_aliases(self):
        acquisitions = _magic_acquisitions()

        self.assertGreaterEqual(len(acquisitions), 216)
        for name in (
            "Adula's Moonblade",
            "Aspect of the Crucible: Breath",
            "Gurrang's Beast Claw",
            "Land of Shadow (Incantation)",
        ):
            with self.subTest(name=name):
                self.assertIn(_name_key(name), acquisitions)

    def test_adula_acquisition_uses_the_existing_map_location(self):
        record = {"name": "Adula's Moonblade"}

        _apply_known_acquisition(record, "elden_ring")

        self.assertEqual(record["location_region"], "Moonlight Altar")
        self.assertEqual(record["location_subarea"], "Cathedral of Manus Celes")
        self.assertEqual(record["acquisition_type"], "Boss reward")
        self.assertIn("Glintstone Dragon Adula", record["acquisition_detail"])
        self.assertIn("q=Glintstone+Dragon+Adula", record["map_url"])
