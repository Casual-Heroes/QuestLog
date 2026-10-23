import json
import re
from collections import Counter
from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.lfg_schema import (
    LFGSchemaError,
    builtin_schema,
    legacy_warden_schema,
    schema_checksum,
    validate_field_values,
    validate_schema,
)


class LFGSchemaPreservationTests(SimpleTestCase):
    app_root = Path(__file__).resolve().parents[2]
    template_root = app_root / "lfg" / "templates" / "questlog_web"

    def test_palworld_and_v_rising_do_not_share_roster_roles(self):
        palworld = builtin_schema("Palworld")
        vrising = builtin_schema("V Rising")
        self.assertEqual(
            [slot["label"] for slot in palworld["roster_slots"]],
            ["Combat", "Gatherer", "Breeder", "Builder"],
        )
        self.assertEqual(vrising["roster_slots"], [])

    def test_wow_dependency_map_survives_validation(self):
        wow = builtin_schema("World of Warcraft")
        specialization = next(field for field in wow["member_fields"] if field["key"] == "specialization")
        self.assertEqual(specialization["depends_on"], "class")
        self.assertEqual(
            [choice["value"] for choice in specialization["choices"]["Druid"]],
            ["Balance", "Feral", "Guardian", "Restoration"],
        )

    def test_eso_exclusion_and_role_mapping_survive_validation(self):
        eso = builtin_schema("The Elder Scrolls Online")
        subclass = next(field for field in eso["member_fields"] if field["key"] == "subclass")
        role = next(field for field in eso["member_fields"] if field["key"] == "role")
        self.assertEqual(subclass["exclude_same_as"], "class")
        self.assertEqual(role["choices"][0]["role"], "tank")

    def test_ffxiv_special_picker_and_dependent_worlds_are_preserved(self):
        schema = builtin_schema("Final Fantasy XIV Online")
        job = next(field for field in schema["member_fields"] if field["key"] == "job")
        world = next(field for field in schema["member_fields"] if field["key"] == "world")
        self.assertEqual(job["input"], "ffxiv_job")
        self.assertEqual(world["depends_on"], "data-center")
        self.assertIn("Sargatanas", [choice["value"] for choice in world["choices"]["Aether"]])

    def test_member_and_group_values_are_split(self):
        schema = builtin_schema("Palworld")
        member, group = validate_field_values(schema, {
            "Platform": "PC",
            "Experience": "Casual",
            "Server Type": ["PvE", "Private"],
            "Server Info": "NA East",
        })
        self.assertEqual(member, {"platform": "PC", "experience": "Casual"})
        self.assertEqual(group["server-type"], ["PvE", "Private"])
        self.assertEqual(group["server-info"], "NA East")

    def test_unknown_legacy_values_are_preserved_during_rollout(self):
        member, group = validate_field_values(
            builtin_schema("Unknown Future Game"),
            {"Deep Old Setting": "Do not lose me"},
        )
        self.assertEqual(member["Deep Old Setting"], "Do not lose me")
        self.assertEqual(group, {})

    def test_unlisted_game_has_a_useful_questlog_default(self):
        schema = builtin_schema("A Brand New IGDB Game")
        self.assertEqual(
            [field["label"] for field in schema["member_fields"]],
            ["Platform", "Experience"],
        )
        self.assertEqual(
            [field["label"] for field in schema["group_fields"]],
            ["Activity"],
        )
        self.assertEqual(schema["roster_slots"], [])

    def test_remnant_2_has_a_game_specific_default(self):
        schema = builtin_schema("Remnant II")
        self.assertEqual(schema["game_name"], "Remnant II")
        self.assertEqual(
            [field["label"] for field in schema["member_fields"]],
            ["Primary Archetype", "Secondary Archetype", "Platform"],
        )
        self.assertEqual(
            [field["label"] for field in schema["group_fields"]],
            ["Activity", "Difficulty", "Session Details"],
        )
        primary = next(field for field in schema["member_fields"] if field["key"] == "primary-archetype")
        secondary = next(field for field in schema["member_fields"] if field["key"] == "secondary-archetype")
        self.assertIn("Warden", [choice["value"] for choice in primary["choices"]])
        self.assertEqual(secondary["exclude_same_as"], "primary-archetype")
        self.assertEqual(
            [slot["label"] for slot in schema["roster_slots"]],
            ["Damage", "Support", "Flexible"],
        )
        self.assertEqual(sum(slot["capacity"] for slot in schema["roster_slots"]), 3)
        self.assertEqual(schema["group_size"]["default"], 3)
        self.assertEqual(schema["group_size"]["maximum"], 3)

    def test_remnant_2_name_variants_resolve_to_the_same_default(self):
        self.assertEqual(
            schema_checksum(builtin_schema("Remnant 2")),
            schema_checksum(builtin_schema("Remnant II")),
        )

    def test_legacy_lfg_surfaces_have_no_duplicate_template_keys(self):
        for filename in ("lfg_create.html", "lfg_detail.html", "lfg_browse.html"):
            source = (self.template_root / filename).read_text(encoding="utf-8")
            block = source.split("const GAME_TEMPLATES = {", 1)[-1].split("\n};", 1)[0]
            keys = re.findall(r"^\s{2}([a-z][a-z0-9_]*):\s*\[", block, re.MULTILINE)
            duplicates = sorted(key for key, count in Counter(keys).items() if count > 1)
            self.assertEqual(duplicates, [], f"{filename} repeats {duplicates}")

    def test_play_together_follows_the_personal_work_sections(self):
        source = (
            self.app_root / "questlog_web" / "templates" / "questlog_web"
            / "partials" / "member_home.html"
        ).read_text(encoding="utf-8")
        section = 'aria-labelledby="together-heading"'
        self.assertEqual(source.count(section), 1)
        self.assertGreater(
            source.index(section),
            source.index('Since You Were Here'),
        )

    def test_invalid_conditional_choice_is_rejected(self):
        with self.assertRaises(LFGSchemaError):
            validate_field_values(
                builtin_schema("World of Warcraft"),
                {"Class": "Mage", "Specialization": "Blood"},
            )

    def test_warden_export_keeps_nested_options_and_role_tags(self):
        schema = legacy_warden_schema("V Rising", {
            "role_detection_mode": "none",
            "max_group_size": 10,
            "custom_options": {"options": [
                {"name": "Platform", "choices": ["PC", "PlayStation"]},
                {"name": "Activity", "choices": [{"value": "Castle raid", "role": "dps"}]},
                {"name": "Server Info", "freetext": True, "placeholder": "Region"},
            ]},
        })
        self.assertEqual(schema["roster_slots"], [])
        self.assertEqual(schema["group_size"]["maximum"], 10)
        activity = next(field for field in schema["group_fields"] if field["key"] == "activity")
        self.assertEqual(activity["choices"][0]["role"], "dps")
        self.assertEqual(schema["legacy"]["role_detection_mode"], "none")

    def test_warden_overlay_keeps_deep_builtin_fields_it_does_not_redefine(self):
        schema = legacy_warden_schema("Final Fantasy XIV Online", {
            "role_detection_mode": "generic",
            "custom_options": {"options": [
                {"name": "PF Description", "freetext": True},
            ]},
        })
        member_keys = {field["key"] for field in schema["member_fields"]}
        group_keys = {field["key"] for field in schema["group_fields"]}
        self.assertTrue({"data-center", "world", "job"}.issubset(member_keys))
        self.assertIn("pf-description", group_keys)

    def test_checksum_is_stable_across_key_order(self):
        schema = builtin_schema("Palworld")
        reversed_keys = dict(reversed(list(schema.items())))
        self.assertEqual(schema_checksum(schema), schema_checksum(reversed_keys))

    def test_igdb_metadata_is_preserved_and_sanitized(self):
        schema = builtin_schema("Palworld")
        schema["game_metadata"] = {
            "source": "igdb",
            "igdb_id": "12345",
            "igdb_slug": "palworld",
            "cover_url": "https://images.igdb.com/igdb/image/upload/t_cover_big/example.jpg",
            "platforms": ["PC", "Xbox Series X|S"],
            "release_year": 2024,
            "steam_app_id": "1623730",
            "game_modes": ["Single player", "Multiplayer"],
        }

        cleaned = validate_schema(schema)["game_metadata"]

        self.assertEqual(cleaned["source"], "igdb")
        self.assertEqual(cleaned["igdb_id"], "12345")
        self.assertEqual(cleaned["platforms"], ["PC", "Xbox Series X|S"])
        self.assertEqual(cleaned["steam_app_id"], "1623730")

    def test_custom_game_metadata_rejects_unsafe_cover(self):
        schema = builtin_schema("Custom game")
        schema["game_metadata"] = {
            "source": "igdb",
            "igdb_id": "not-an-id",
            "cover_url": "javascript:alert(1)",
            "platforms": "PC, Custom console",
        }

        cleaned = validate_schema(schema)["game_metadata"]

        self.assertEqual(cleaned["source"], "custom")
        self.assertIsNone(cleaned["igdb_id"])
        self.assertEqual(cleaned["cover_url"], "")
        self.assertEqual(cleaned["platforms"], ["PC", "Custom console"])

    def test_duplicate_field_keys_are_rejected(self):
        schema = builtin_schema("Unknown")
        schema["member_fields"] = [
            {"key": "class", "label": "Class", "scope": "member", "input": "text"},
            {"key": "class", "label": "Class again", "scope": "member", "input": "text"},
        ]
        with self.assertRaises(LFGSchemaError):
            validate_schema(schema)
