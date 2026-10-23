import csv
import json
import re
from html import escape
from pathlib import Path

from django.template.loader import get_template, render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse

from app.enshrouded.catalog import (
    CATEGORY_META, _display_label, _enemy_label, catalog, category_page,
    record_detail, search, select_equipment_roll, select_weapon_roll,
)
from app.enshrouded.builder import builder_catalog
from app.enshrouded.builds import normalize_build_state
from app.enshrouded.views import (
    api_search, build_planner, catalog_index, wiki_home, wiki_search, world_map,
)
from app.questlog_web.views_soulslike import _normalize_session_game, _session_boss_rows


class EnshroudedCatalogTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.data = catalog()

    def test_current_build_catalog_has_all_major_authorities(self):
        self.assertEqual(self.data["revision"], "1265863")
        self.assertEqual(len(self.data["items"]), 4_262)
        self.assertEqual(self.data["counts"]["items"], 3_971)
        self.assertEqual(self.data["counts"]["crafting"], 2536)
        self.assertGreater(self.data["counts"]["weapons"], 500)
        self.assertGreater(self.data["counts"]["armor"], 600)
        self.assertGreater(self.data["counts"]["spells"], 100)
        self.assertEqual(self.data["counts"]["npcs"], 28)
        self.assertEqual(self.data["counts"]["quests"], 181)
        self.assertGreater(self.data["counts"]["enemies"], 100)
        self.assertGreater(self.data["counts"]["bosses"], 10)
        self.assertGreater(self.data["counts"]["dungeons"], 20)
        self.assertGreater(self.data["counts"]["locations"], 100)
        self.assertEqual(self.data["counts"]["skills"], 179)
        self.assertEqual(len(self.data["skill_nodes"]), 243)

    def test_builder_is_a_standalone_survival_hub_route(self):
        self.assertEqual(reverse("enshrouded_builder"), "/survival/enshrouded/builder/")
        self.assertIs(resolve("/survival/enshrouded/builder/").func, build_planner)
        html = render_to_string("enshrouded/builder.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "builder",
            "builder_catalog": builder_catalog(),
        })
        self.assertIn("Build Planner", html)
        self.assertIn("Skill tree", html)
        self.assertIn("Equipment", html)
        self.assertIn("Search skills", html)
        self.assertIn("enshrouded/builder.js?v=20261022-1", html)
        self.assertIn("Sign in to save &amp; play", html)
        self.assertIn("Find skill", html)
        self.assertIn("eb-tree-viewport", html)
        template = get_template("enshrouded/builder.html").template.source
        self.assertIn('include "enshrouded/_nav.html"', template)
        self.assertNotIn("soulslike_builder", template)
        self.assertEqual(
            reverse("api_enshrouded_build_save"),
            "/api/survival/enshrouded/builds/save/",
        )

    def test_builder_uses_an_enshrouded_manual_journey_scope(self):
        self.assertEqual(
            _normalize_session_game("enshrouded", "retail"),
            ("enshrouded", "retail"),
        )
        bosses = _session_boss_rows(None, "enshrouded", "retail")
        self.assertGreater(len(bosses), 10)
        self.assertTrue(all(len(row) == 5 for row in bosses))

    def test_builder_catalog_uses_real_skills_and_equipment(self):
        payload = builder_catalog()
        self.assertEqual(payload["max_skill_points"], 212)
        self.assertGreater(len(payload["skills"]), 150)
        self.assertGreater(len(payload["gear"]), 1_000)
        self.assertIn("Double Jump", {row["name"] for row in payload["skills"]})
        self.assertIn("Armour_Head", {row["slot"] for row in payload["gear"]})
        self.assertTrue(payload["skill_tree_ready"])
        self.assertEqual(len(payload["skill_nodes"]), 243)
        self.assertEqual(len(payload["skill_links"]), 312)
        # Forty-three active-skill nodes each have inactive and active art,
        # producing the export's 86 distinct skill icon resources.
        self.assertEqual(
            sum(1 for row in payload["skill_nodes"] if row["icon_url"]),
            43,
        )
        self.assertEqual(len(payload["slots"]), 13)
        self.assertEqual(payload["slots"][0]["key"], "main_hand")
        self.assertEqual(payload["slots"][0]["label"], "Hotbar weapon")
        ranged_slot = next(row for row in payload["slots"] if row["key"] == "ranged_weapon")
        self.assertEqual(ranged_slot["game_slots"], ["RangeWeapon"])
        ranged_gear = [
            row for row in payload["gear"]
            if row["slot"] in ranged_slot["game_slots"]
        ]
        self.assertEqual({row["family"] for row in ranged_gear}, {"Bow", "Staff"})
        weapon = next(row for row in payload["gear"] if row.get("family"))
        self.assertIn(weapon["source"], {"Scaling loot", "Crafted", "World or quest loot"})
        self.assertGreaterEqual(weapon["level_max"], weapon["level_min"])
        self.assertGreater(weapon["base_damage_max"], 0)
        self.assertTrue(weapon["possible_rarities"])
        self.assertTrue(weapon["detail_url"].startswith("/survival/enshrouded/wiki/"))
        self.assertIn("perks", weapon)
        self.assertEqual(weapon["type"], weapon["family"])

        fixed_weapon = next(
            row for row in payload["gear"]
            if row.get("family") and not row["is_random_roll"] and row["perks"]
        )
        self.assertTrue(fixed_weapon["can_configure"])
        self.assertTrue(fixed_weapon["can_upgrade"])
        self.assertEqual(
            fixed_weapon["can_select_level"],
            fixed_weapon["level_min"] != fixed_weapon["level_max"],
        )
        self.assertFalse(fixed_weapon["can_select_rarity"])
        self.assertEqual(fixed_weapon["possible_rarities"], [fixed_weapon["rarity"]])

        armor = next(
            row for row in payload["gear"]
            if row["slot"].startswith("Armour_") and row["armor_distribution"]
        )
        self.assertRegex(armor["armor_distribution"][0]["display"], r"^\d+(?:\.\d+)?%$")

    def test_export_117_weapon_perks_are_resolved_and_ordered(self):
        perks_path = Path(__file__).parents[1] / "data" / "perks.csv"
        assignments_path = Path(__file__).parents[1] / "data" / "item-perks.csv"
        with perks_path.open(encoding="utf-8", newline="") as handle:
            perks = list(csv.DictReader(handle))
        with assignments_path.open(encoding="utf-8", newline="") as handle:
            assignments = list(csv.DictReader(handle))
        self.assertEqual(len(perks), 365)
        self.assertEqual(len(assignments), 2_408)
        weapons = [row for row in self.data["items"] if row.get("weapon_profile")]
        self.assertEqual(sum(bool(row.get("weapon_perks")) for row in weapons), 484)
        self.assertEqual(sum(len(row.get("weapon_perks") or ()) for row in weapons), 2_408)
        staff = next(row for row in weapons if row["label"] == "Staff Of The Moor")
        self.assertEqual(
            [row["label"] for row in staff["weapon_perks"]],
            ["Necromancer", "Shroud Damage", "Mana Leech", "Shroud Damage", "All Magic Shroud Damage"],
        )
        selected = select_weapon_roll(staff, level=50, rarity="Rare", upgrade=2)
        self.assertEqual(
            [(row["position"], row["is_available"], row["is_unlocked"]) for row in selected["perk_slots"]],
            [(1, True, True), (2, True, True), (3, True, False), (4, False, False), (5, False, False)],
        )

    def test_export_121_equipment_perks_are_resolved_and_ordered(self):
        values_path = Path(__file__).parents[1] / "data" / "equipment-perk-values.csv"
        with values_path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        references = [
            row for row in rows
            if row["field_name"] == "perkReferences" and row["status"] == "exported"
        ]
        populated = [
            row for row in references
            if any(
                value != "00000000-0000-0000-0000-000000000000"
                for value in json.loads(row["field_value"])
            )
        ]
        self.assertEqual(len(rows), 2_727)
        self.assertEqual(len(references), 909)
        self.assertEqual(len(populated), 680)
        equipment = [
            row for row in self.data["items"] if row.get("equipment_profile")
        ]
        self.assertTrue(all(row["equipment_perk_data_exported"] for row in equipment))
        self.assertEqual(sum(bool(row["equipment_perks"]) for row in equipment), 680)

    def test_current_export_installs_valid_skill_configuration_values(self):
        path = Path(__file__).parents[1] / "data" / "skill-configuration-values.csv"
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 349)
        self.assertTrue(all(row["status"] == "exported" for row in rows))
        self.assertTrue(all(row["variant_type"] for row in rows))
        for row in rows:
            self.assertIsInstance(json.loads(row["value_json"]), dict)

    def test_builder_state_keeps_only_current_catalog_ids_and_valid_ranks(self):
        payload = builder_catalog()
        slot = payload["slots"][0]
        gear = next(
            row for row in payload["gear"] if row["slot"] in slot["game_slots"]
        )
        node = next(row for row in payload["skill_nodes"] if row["max_rank"] > 1)
        state = normalize_build_state({
            "slots": {slot["key"]: gear["id"], "fake": "missing"},
            "skills": {node["id"]: 999, "missing": 2},
        })
        self.assertEqual(state["slots"], {slot["key"]: gear["id"]})
        self.assertEqual(state["skills"], {node["id"]: node["max_rank"]})

    def test_builder_state_keeps_a_bounded_weapon_roll(self):
        payload = builder_catalog()
        weapon = next(row for row in payload["gear"] if row.get("family"))
        slot = next(
            row for row in payload["slots"] if weapon["slot"] in row["game_slots"]
        )
        state = normalize_build_state({
            "slots": {slot["key"]: weapon["id"]},
            "slot_options": {
                slot["key"]: {
                    "level": 999,
                    "rarity": "not-a-rarity",
                    "upgrade": 999,
                },
            },
            "skills": {},
        })
        selected = state["slot_options"][slot["key"]]
        self.assertEqual(selected["level"], weapon["level_max"])
        self.assertIn(selected["rarity"], weapon["possible_rarities"])
        self.assertGreaterEqual(selected["upgrade"], 0)
        self.assertLessEqual(selected["upgrade"], 5)

    def test_builder_keeps_upgrades_for_fixed_weapon_versions(self):
        payload = builder_catalog()
        weapon = next(
            row for row in payload["gear"]
            if row.get("family")
            and not row["is_random_roll"]
            and row["perks"]
            and row["rarity"] == "Rare"
        )
        slot = next(
            row for row in payload["slots"] if weapon["slot"] in row["game_slots"]
        )
        state = normalize_build_state({
            "slots": {slot["key"]: weapon["id"]},
            "slot_options": {slot["key"]: {
                "level": weapon["level_min"],
                "rarity": weapon["rarity"],
                "upgrade": 5,
            }},
            "skills": {},
        })
        selected = state["slot_options"][slot["key"]]
        self.assertEqual(selected["level"], weapon["level_min"])
        self.assertEqual(selected["rarity"], "Rare")
        self.assertEqual(selected["upgrade"], min(3, 55 - weapon["level_min"]))

    def test_builder_uses_exported_rarities_for_shields_armor_and_rings(self):
        payload = builder_catalog()
        legendary_shields = [
            row for row in payload["gear"]
            if row["slot"] == "Shield"
            and "Legendary" in row["possible_rarities"]
        ]
        self.assertEqual(len(legendary_shields), 28)
        scaling_shield = next(
            row for row in legendary_shields
            if row["name"] == "Hero's Shield — Scaling loot" and row["can_configure"]
        )
        self.assertEqual(
            scaling_shield["possible_rarities"],
            ["Common", "Uncommon", "Rare", "Epic", "Legendary"],
        )
        self.assertEqual(scaling_shield["roll_kind"], "Shield")
        self.assertGreater(sum(
            row["slot"].startswith("Armour_")
            and "Legendary" in row["possible_rarities"]
            for row in payload["gear"]
        ), 300)
        state = normalize_build_state({
            "slots": {"off_hand": scaling_shield["id"]},
            "slot_options": {"off_hand": {
                "level": scaling_shield["level_min"],
                "rarity": "Legendary",
                "upgrade": 5,
            }},
            "skills": {},
        })
        self.assertEqual(state["slots"]["off_hand"], scaling_shield["id"])
        self.assertEqual(state["slot_options"]["off_hand"]["rarity"], "Legendary")

    def test_armor_profiles_support_fixed_and_scaling_enhancements(self):
        armor = self.data["by_category"]["armor"]
        scaling = next(
            row for row in armor
            if (row.get("equipment_profile") or {}).get("is_random_roll")
            and "Legendary" in row["equipment_profile"]["rarities"]
            and row["equipment_profile"]["level_max"] == 50
        )
        selected = select_equipment_roll(
            scaling, level=50, rarity="Legendary", upgrade=5,
        )
        self.assertEqual(selected["effective_level"], 55)
        self.assertEqual(selected["upgrade_cap"], 5)
        self.assertTrue(selected["perk_data_exported"])
        boots = next(
            row for row in armor
            if row["label"] == "Adventurer Boots — Revelwood"
        )
        boots_selection = select_equipment_roll(boots)
        self.assertEqual(
            [(entry["damage_type"], entry["display"]) for entry in boots_selection["armor_distribution"]],
            [("physical", "4%"), ("magical", "2%")],
        )
        detail = record_detail("armor", boots["route_key"])
        detail["equipment_selection"] = boots_selection
        html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "armor",
            "category_meta": {"key": "armor", "label": "Armor"},
            "record": detail,
        })
        self.assertIn("Physical</strong> 4%", html)
        self.assertIn("Magical</strong> 2%", html)
        self.assertNotIn("0.03999999910593033", html)

        self.assertEqual(
            [perk["label"] for perk in boots_selection["perk_slots"]],
            [
                "Blunt Armor", "Piercing Armor", "Warrior's Path",
                "Health Regeneration", "Warrior's Path",
            ],
        )
        self.assertEqual(
            boots_selection["perk_slots"][0]["effect"],
            "Increases armor against blunt damage.",
        )
        rare = select_equipment_roll(boots, rarity="Rare", upgrade=3)
        self.assertEqual(
            [
                (perk["position"], perk["is_available"], perk["is_unlocked"])
                for perk in rare["perk_slots"]
            ],
            [
                (1, True, True), (2, True, True), (3, True, True),
                (4, False, False), (5, False, False),
            ],
        )

        payload = builder_catalog()
        equipment = [
            row for row in payload["gear"]
            if row["slot"] == scaling["equipment_slot"]
        ]
        self.assertTrue(equipment)
        self.assertTrue(all(row["can_upgrade"] for row in equipment))
        self.assertTrue(all(row["can_configure"] for row in equipment))

    def test_builder_rejects_non_ranged_items_from_equipped_ranged_slot(self):
        payload = builder_catalog()
        wand = next(row for row in payload["gear"] if row["family"] == "Wand")
        bow = next(row for row in payload["gear"] if row["family"] == "Bow")
        invalid = normalize_build_state({
            "slots": {"ranged_weapon": wand["id"]}, "skills": {},
        })
        self.assertNotIn("ranged_weapon", invalid["slots"])
        valid = normalize_build_state({
            "slots": {"ranged_weapon": bow["id"]}, "skills": {},
        })
        self.assertEqual(valid["slots"]["ranged_weapon"], bow["id"])

    def test_builder_state_rejects_more_than_212_skill_points(self):
        payload = builder_catalog()
        skills = {}
        points = 0
        for node in payload["skill_nodes"]:
            cost = int(node["cost"] or 0)
            if cost <= 0:
                continue
            skills[node["id"]] = node["max_rank"]
            points += cost * node["max_rank"]
            if points > payload["max_skill_points"]:
                break
        with self.assertRaisesRegex(ValueError, "cannot use more than 212"):
            normalize_build_state({"slots": {}, "skills": skills})
        trimmed = normalize_build_state(
            {"slots": {}, "skills": skills}, trim_over_budget=True
        )
        node_by_id = {row["id"]: row for row in payload["skill_nodes"]}
        trimmed_points = sum(
            rank * int(node_by_id[node_id]["cost"] or 0)
            for node_id, rank in trimmed["skills"].items()
        )
        self.assertLessEqual(trimmed_points, 212)

    def test_repeated_skill_tree_nodes_share_one_player_facing_entry(self):
        constitution = [
            row for row in self.data["by_category"]["skills"]
            if row["label"] == "Constitution"
        ]
        self.assertEqual(len(constitution), 1)
        self.assertEqual(constitution[0]["node_count"], 11)
        self.assertNotIn("%k", constitution[0]["description"])

        backstab = next(
            row for row in self.data["by_category"]["skills"]
            if row["label"] == "Backstab Mastery"
        )
        self.assertNotIn("%k", backstab["description"])
        self.assertEqual(backstab["cost_display"], "1")
        self.assertEqual(backstab["rank_display"], "3")

        opportunity = next(
            row for row in self.data["by_category"]["skills"]
            if row["label"] == "Opportunity"
        )
        self.assertEqual(
            opportunity["description"],
            "Increases the damage multiplier of Merciless Attacks by 40%. "
            "Ranks 1–3: 40% / 80% / 120%.",
        )
        self.assertNotIn("amount shown", opportunity["description"])

        bone_to_ash = next(
            row for row in self.data["by_category"]["skills"]
            if row["label"] == "Bone To Ash"
        )
        self.assertEqual(
            bone_to_ash["description"],
            "Damage against Hollow is increased by 5%. "
            "Ranks 1–3: 5% / 10% / 15%.",
        )

        descriptions = [
            row["description"] for row in self.data["by_category"]["skills"]
        ] + [row["description"] for row in self.data["skill_nodes"]]
        self.assertFalse(any("listed rank value" in text for text in descriptions))
        self.assertFalse(any("amount shown" in text for text in descriptions))
        self.assertFalse(any("[value unavailable]" in text for text in descriptions))
        self.assertFalse(any("value 1:" in text for text in descriptions))

        counterstrike = next(
            row for row in self.data["by_category"]["skills"]
            if row["label"] == "Counterstrike"
        )
        self.assertIn("Trigger chance: 8% / 16% / 24%", counterstrike["description"])
        self.assertIn("Reflected damage: 20% / 40% / 60%", counterstrike["description"])

        index_source = get_template("enshrouded/catalog_index.html").template.source
        self.assertIn("<th>Path</th><th>Cost</th><th>Ranks</th>", index_source)
        detail_html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "skills",
            "category_meta": {"key": "skills", "label": "Skills"},
            "record": backstab,
        })
        self.assertNotIn("%k", detail_html)
        self.assertNotIn("Maximum rank</dt><dd class=\"mt-1 font-bold text-white\">0", detail_html)

    def test_exported_icons_are_aligned_by_stable_item_guid(self):
        icon_items = [row for row in self.data["items"] if row.get("icon_path")]
        self.assertGreater(len(icon_items), 193)
        self.assertEqual(len({row["icon_path"] for row in icon_items}), 193)
        static_root = Path(__file__).parents[1] / "static"
        self.assertTrue(all(
            (static_root / row["icon_path"]).is_file() for row in icon_items
        ))

        fire_bolt = next(
            row for row in icon_items
            if row["stable_id"] == "3eb4fa1b-3443-495d-9ef9-60be8d24561f"
        )
        self.assertEqual(fire_bolt["label"], "Fire Bolt I")
        self.assertEqual(
            fire_bolt["icon_path"],
            "enshrouded/icons/907ff9e6-8afa-4117-ade8-e55f943c72ed.png",
        )

        ranked_bonestorm = [
            row for row in self.data["by_category"]["spells"]
            if row["label"].startswith("Bonestorm ")
        ]
        self.assertEqual(len(ranked_bonestorm), 5)
        self.assertTrue(all(row["icon_path"] for row in ranked_bonestorm))
        self.assertEqual(len({row["icon_path"] for row in ranked_bonestorm}), 1)

        index_source = get_template("enshrouded/catalog_index.html").template.source
        detail_source = get_template("enshrouded/catalog_detail.html").template.source
        self.assertIn("static row.icon_path", index_source)
        self.assertIn("static record.icon_path", detail_source)

    def test_client_localization_is_player_facing_and_complete(self):
        weapons = self.data["by_category"]["weapons"]
        self.assertEqual(len(weapons), len({row["label"].casefold() for row in weapons}))
        self.assertFalse(any("<" in row["label"] for row in weapons))
        self.assertTrue(any(
            row["label"] == "Fenrig's Axe — Scaling loot" for row in weapons
        ))
        self.assertTrue(any(
            row["label"] == "Fenrig's Axe — Springlands craft" for row in weapons
        ))
        self.assertTrue(all(row["name"] and row["description"] for row in self.data["by_category"]["skills"]))
        self.assertIn("Vorgoth, Champion of the Shroud", {
            row["label"] for row in self.data["by_category"]["bosses"]
        })

    def test_every_localized_weapon_uses_its_real_game_name(self):
        weapons = self.data["by_category"]["weapons"]
        for weapon in weapons:
            localized = _display_label(weapon.get("name", ""), weapon["source_name"])
            with self.subTest(source=weapon["source_name"]):
                self.assertTrue(
                    weapon["label"] == localized
                    or weapon["label"].startswith(f"{localized} — "),
                    weapon["label"],
                )
        labels = {weapon["label"] for weapon in weapons}
        self.assertFalse(any(
            re.match(r"^(?:Axe|Bow|Sword|Mace|Wand|Staff) 0?\d+$", label)
            for label in labels
        ))
        self.assertTrue({
            "Hatchet", "Wolf's Claw", "Enshrouded Axe", "Dark Cleaver",
            "Steel Moon Axe", "Jagged Obsidian Axe", "Nocturnal Axe",
        }.issubset(labels))

    def test_each_public_category_can_be_paged(self):
        for category in CATEGORY_META:
            with self.subTest(category=category):
                page = category_page(category, page=1)
                self.assertIsNotNone(page)
                self.assertGreater(page["total"], 0)
                self.assertLessEqual(len(page["rows"]), 60)

    def test_each_public_category_index_renders(self):
        categories = [
            {
                "key": key,
                "label": meta[0],
                "icon": meta[1],
                "description": meta[2],
            }
            for key, meta in CATEGORY_META.items()
        ]
        for category, meta in CATEGORY_META.items():
            with self.subTest(category=category):
                page = category_page(category, page=1)
                html = render_to_string("enshrouded/catalog_index.html", {
                    "web_user": None,
                    "active_page": "survival_hub",
                    "ens_categories": categories,
                    "selected_category": category,
                    "category_meta": {
                        "key": category,
                        "label": meta[0],
                        "icon": meta[1],
                        "description": meta[2],
                    },
                    "catalog_page": page,
                    "search_query": "",
                    "selected_type": "",
                    "selected_rarity": "",
                    "selected_sort": "name",
                })
                self.assertIn(escape(meta[0]), html)

    def test_recipe_relations_resolve_to_item_records(self):
        recipe = next(row for row in self.data["recipes"] if row["outputs"])
        detail = record_detail("crafting", recipe["route_key"])
        self.assertTrue(detail["outputs"])
        self.assertIn("count", detail["outputs"][0])

    def test_recipes_have_a_safe_player_facing_table_type(self):
        self.assertTrue(all(
            row["display_type"] == "Recipe" for row in self.data["recipes"]
        ))
        labels = [row["label"] for row in self.data["recipes"]]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertIn("Tar — Grilled Wolf Meat", labels)
        self.assertFalse(any(label.startswith("Recipe ") for label in labels))

    def test_crafting_pages_explain_station_purpose_and_real_requirements(self):
        skull = next(
            recipe for recipe in self.data["recipes"]
            if any(
                value.get("item")
                and value["item"]["label"] == "Skull Trophy V"
                for value in recipe["outputs"]
            )
        )
        detail = record_detail("crafting", skull["route_key"])
        self.assertEqual(detail["workshop_label"], "Bard")
        self.assertEqual(detail["crafting_duration_display"], "Immediate")
        self.assertEqual(detail["requirements"], [("Placement", "Must be sheltered")])
        self.assertIn("place or use Skull Trophy V", detail["purpose"])
        self.assertEqual(
            {npc["label"] for npc in detail["related_npcs"]},
            {"Valory", "Chester Loft"},
        )

        html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "crafting",
            "category_meta": {"key": "crafting", "label": "Crafting"},
            "record": detail,
        })
        self.assertIn("Why craft this?", html)
        self.assertIn("Craft with Valory or Chester Loft", html)
        self.assertIn("Must be sheltered", html)
        self.assertNotIn("Recipe level", html)
        self.assertNotIn("Energy / water", html)

    def test_every_recipe_has_a_player_facing_crafting_area_and_purpose(self):
        self.assertTrue(all(recipe["workshop_label"] for recipe in self.data["recipes"]))
        self.assertTrue(all(recipe["workshop_instruction"] for recipe in self.data["recipes"]))
        self.assertTrue(all(recipe["purpose"] for recipe in self.data["recipes"]))
        self.assertFalse(any(
            recipe["workshop_label"].isdigit() for recipe in self.data["recipes"]
        ))

    def test_spell_descriptions_and_crafting_purposes_are_clean_player_copy(self):
        spells = self.data["by_category"]["spells"]
        self.assertTrue(spells)
        for spell in spells:
            with self.subTest(spell=spell["label"]):
                for field in ("caption", "description", "lore", "acquisition_hint"):
                    self.assertNotRegex(spell.get(field, ""), r"<[^>]+>")

        shroud_meteor = next(
            recipe for recipe in self.data["recipes"]
            if any(
                value.get("item")
                and value["item"]["label"] == "Shroud Meteor"
                for value in recipe["outputs"]
            )
        )
        self.assertTrue(shroud_meteor["purpose"].startswith(
            "Craft Shroud Meteor to use this spell with a Staff."
        ))
        self.assertIn("Shroud Spell:", shroud_meteor["purpose"])
        self.assertNotRegex(shroud_meteor["purpose"], r"<[^>]+>")

    def test_enemies_and_bosses_include_combat_profiles(self):
        for category in ("enemies", "bosses"):
            with self.subTest(category=category):
                rows = self.data["by_category"][category]
                self.assertTrue(all(row.get("combat") for row in rows))
                self.assertTrue(all(
                    row["combat"]["level_display"] for row in rows
                ))

        dragon = next(
            row for row in self.data["by_category"]["bosses"]
            if row["source_name"] == "Enemy_Boss_Fog_Dragon"
        )
        self.assertEqual(dragon["combat"]["health_display"], "Scales with level")
        self.assertEqual(dragon["combat"]["server_health_display"], "225%")
        self.assertEqual(dragon["combat"]["server_damage_display"], "200%")
        self.assertIn("Fire", {
            value["name"] for value in dragon["combat"]["weaknesses"]
        })
        html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "bosses",
            "category_meta": {"key": "bosses", "label": "Bosses"},
            "record": dragon,
        })
        self.assertIn("Combat profile", html)
        self.assertIn("225% health", html)
        self.assertIn("Fire 1.2×", html)

    def test_filtered_search_prefers_requested_catalog(self):
        results = search("fire ball", category="spells")
        self.assertTrue(results)
        self.assertTrue(all(row["category_key"] == "spells" for row in results))
        self.assertTrue(all("spell" in row["source_name"].casefold() for row in results))

    def test_plant_fiber_is_a_searchable_material_with_recipe_links(self):
        results = search("plant fiber", category="materials")
        plant_fiber = next(
            row for row in results if row["source_name"] == "Material_T1_Plant_Fibre"
        )
        self.assertEqual(plant_fiber["label"], "Plant Fiber")
        self.assertEqual(plant_fiber["display_type"], "Material")
        detail = record_detail("materials", plant_fiber["route_key"])
        self.assertGreater(len(detail["used_by"]), 20)
        methods = {method["kind"]: method for method in detail["acquisition_methods"]}
        self.assertEqual(methods["gathering"]["amount_display"], "1–4 each")
        self.assertIn("Springlands", methods["gathering"]["regions"])
        self.assertIn("Shrub or Berry Bush Seedlings", methods["farming"]["description"])
        self.assertEqual(methods["enemy_drop"]["description"], "Defeat and loot early-game Scavengers.")
        html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "materials",
            "category_meta": {"key": "materials", "label": "Materials"},
            "record": detail,
        })
        self.assertIn("How to get Plant Fiber", html)
        self.assertIn("Harvest wild plants", html)
        self.assertIn("Maybe they can be used as strings?", html)
        self.assertNotIn("&lt;b&gt;", html)

    def test_aerated_banshee_gel_shows_how_to_get_it(self):
        results = search("Aerated Banshee Gel", category="materials")
        gel = next(
            row for row in results
            if row["stable_id"] == "ea998481-f8db-4414-b2fa-6f42425e39c2"
        )
        detail = record_detail("materials", gel["route_key"])
        self.assertEqual(detail["label"], "Aerated Banshee Gel")
        self.assertFalse(detail["crafted_by"])
        self.assertTrue(detail["used_by"])
        self.assertEqual(detail["acquisition_hint"], "Fell Banshees")
        self.assertEqual(detail["acquisition_methods"], [{
            "kind": "enemy_drop",
            "title": "Fell Banshee drop",
            "description": (
                "Defeat and loot Fell Banshees. "
                "Elite Fell Banshees drop the larger amount."
            ),
            "regions": [],
            "minimum": 2,
            "maximum": 4,
            "source_count": 2,
            "amount_display": "2–4 each",
        }])

        html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "materials",
            "category_meta": {"key": "materials", "label": "Materials"},
            "record": detail,
        })
        self.assertIn("How to get Aerated Banshee Gel", html)
        self.assertIn("Fell Banshee drop", html)
        self.assertIn("2–4 each", html)
        self.assertIn("Elite Fell Banshees drop the larger amount", html)
        self.assertIn("Used to make", html)

    def test_item_acquisition_covers_crafting_loot_quests_and_mining(self):
        kinds = set()
        covered = 0
        for item in self.data["by_category"]["items"]:
            detail = record_detail("items", item["route_key"])
            if detail["acquisition_methods"]:
                covered += 1
                kinds.update(method["kind"] for method in detail["acquisition_methods"])
        self.assertGreaterEqual(covered, 3_350)
        self.assertTrue({
            "crafting", "random_loot", "quest_reward", "gathering",
            "farming", "mining", "enemy_drop",
        }.issubset(kinds))

    def test_every_public_item_category_explains_acquisition(self):
        for category in (
            "items", "weapons", "armor", "spells", "ammo", "materials",
            "consumables", "building",
        ):
            with self.subTest(category=category):
                rows = self.data["by_category"][category]
                self.assertTrue(rows)
                for item in rows:
                    detail = record_detail(category, item["route_key"])
                    self.assertTrue(
                        detail["acquisition_methods"],
                        f"{category}: {detail['label']}",
                    )

    def test_internal_test_projectile_and_deprecated_items_are_not_public(self):
        source_names = {
            row["source_name"].casefold()
            for row in self.data["by_category"]["items"]
        }
        self.assertFalse(any("deprecated" in name for name in source_names))
        self.assertFalse(any("_projectile" in name for name in source_names))
        self.assertFalse(any("_test" in name for name in source_names))

    def test_every_concrete_recipe_item_resolves_to_the_item_catalog(self):
        concrete_values = [
            value
            for recipe in self.data["recipes"]
            for value in (*recipe["ingredients"], *recipe["outputs"])
            if value["item_ref"] != "00000000-0000-0000-0000-000000000000"
        ]
        self.assertTrue(concrete_values)
        self.assertTrue(all(value["item"] for value in concrete_values))

    def test_universal_search_reaches_non_item_catalogs(self):
        results = search("enemy", limit=50)
        self.assertTrue(any(row["category_key"] == "enemies" for row in results))

    def test_npcs_include_craftspeople_assistants_villagers_and_services(self):
        npcs = self.data["by_category"]["npcs"]
        self.assertEqual(
            {row["category"] for row in npcs},
            {"Craftsperson", "Assistant", "Villager"},
        )
        loraine = next(row for row in npcs if row["label"] == "Loraine Crim")
        self.assertEqual(loraine["role"], "Ancient Researcher")
        self.assertIn("Cinder's Ascent", loraine["location"])
        self.assertIn("Infusion Altar", loraine["stations"])
        self.assertGreater(len(loraine["recipes"]), 10)

        rochelle = next(row for row in npcs if row["label"] == "Rochelle Anders")
        self.assertEqual(rochelle["assistant_for"], "Oswald Anders")
        self.assertEqual(rochelle["role"], "Blacksmith")
        self.assertTrue(rochelle["recipes"])

        elio = next(row for row in npcs if row["label"] == "Elio Ricci")
        self.assertFalse(elio["recipes"])
        decoration_recipes = [
            recipe for recipe in self.data["recipes"]
            if recipe["workshop_id"] == "2308352196"
        ]
        self.assertTrue(decoration_recipes)
        self.assertTrue(all(
            recipe["workshop_label"] == "Decoration Workbench"
            for recipe in decoration_recipes
        ))

        villager = next(row for row in npcs if row["label"] == "Hannah Reed")
        self.assertFalse(villager["recipes"])
        self.assertIn("Does not automate", " ".join(villager["services"]))

        results = search("ancient researcher", category="npcs")
        self.assertEqual(results[0]["label"], "Loraine Crim")

        detail = record_detail("npcs", loraine["route_key"])
        html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "npcs",
            "category_meta": {"key": "npcs", "label": "NPCs"},
            "record": detail,
        })
        self.assertIn("What Loraine Crim does", html)
        self.assertIn("Recipes available through this role", html)
        self.assertNotIn("NPC_Workshop", html)

    def test_quests_link_objectives_npcs_rewards_items_and_recipe_unlocks(self):
        quests = self.data["by_category"]["quests"]
        self.assertEqual(len(quests), len({row["label"].casefold() for row in quests}))
        self.assertTrue(all(row["recommended_level_display"] for row in quests))
        self.assertTrue(any(
            row["recommended_level_display"].startswith("Level ") for row in quests
        ))
        self.assertTrue(any(
            row["recommended_level_display"] == "No recommended level"
            for row in quests
        ))
        alchemic = next(row for row in quests if row["label"] == "Alchemic Wisdom")
        self.assertEqual(alchemic["category"], "Main quest")
        self.assertEqual(len(alchemic["objectives"]), 5)
        self.assertEqual(
            alchemic["objectives"][0]["label"],
            "Reach The City Behind The Mountain Range",
        )
        self.assertEqual(
            {row["label"] for row in alchemic["related_npcs"]},
            {"Balthazar", "Lady LeClair"},
        )
        self.assertIn("Ripped Alchemist's Wall Hanging", {
            row["label"] for row in alchemic["reward_items"]
        })
        self.assertIn("Superior Health Potion", {
            row["label"] for row in alchemic["recipe_unlocks"]
        })

        reward = next(
            row for row in alchemic["reward_items"]
            if row["label"] == "Ripped Alchemist's Wall Hanging"
        )
        reward_detail = record_detail("items", reward["route_key"])
        self.assertIn("Alchemic Wisdom", {
            row["label"] for row in reward_detail["quest_rewards"]
        })

        html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "quests",
            "category_meta": {"key": "quests", "label": "Quests"},
            "record": alchemic,
        })
        self.assertIn("What to do", html)
        self.assertIn("Item rewards", html)
        self.assertIn("Recipes unlocked", html)
        self.assertIn("Spoiler protection on", html)
        self.assertIn("Show quest details", html)
        self.assertIn("data-quest-spoilers", html)
        self.assertIn("ql-wiki-quest-spoiler", html)
        self.assertIn(escape(alchemic["recommended_level_display"]), html)
        spoiler_tag = html[html.index("<details"):html.index(">", html.index("<details"))]
        self.assertNotIn(" open", spoiler_tag)
        self.assertGreater(html.index("What to do"), html.index("data-quest-spoilers"))
        protected_header = html[:html.index("data-quest-spoilers")]
        self.assertNotIn("Given by", protected_header)
        self.assertNotIn("Reach The City Behind The Mountain Range", protected_header)
        self.assertNotIn("33701b26", html)

        index_template = get_template(
            "enshrouded/catalog_index.html",
        ).template.source
        self.assertNotIn("row.source_label", index_template)

    def test_catalog_filters_and_level_sort_are_player_usable(self):
        weapons = category_page("weapons", rarity="Common", sort="level-desc")
        self.assertTrue(weapons["rows"])
        self.assertTrue(all(
            "Common" in row["weapon_profile"]["rarities"]
            for row in weapons["rows"]
        ))
        self.assertNotIn("Weapons", weapons["type_values"])
        self.assertEqual(
            weapons["rarity_values"],
            ["Common", "Uncommon", "Rare", "Epic", "Legendary"],
        )
        levels = [row["level"] for row in weapons["rows"]]
        self.assertEqual(levels, sorted(levels, reverse=True))

        bosses = category_page("bosses")
        self.assertTrue(bosses["rows"])
        self.assertTrue(all(row["is_boss"] for row in bosses["rows"]))
        self.assertFalse(any(row["is_boss"] for row in category_page("enemies")["rows"]))

    def test_weapon_index_lists_each_fixed_perk_chain_in_upgrade_order(self):
        page = category_page("weapons", query="Abyssal Wing Axe")
        self.assertEqual(len(page["rows"]), 1)
        html = render_to_string("enshrouded/catalog_index.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "weapons",
            "category_meta": {
                "key": "weapons",
                "label": "Weapons",
                "description": CATEGORY_META["weapons"][2],
            },
            "catalog_page": page,
            "search_query": "Abyssal Wing Axe",
            "selected_type": "",
            "selected_rarity": "",
            "selected_sort": "name",
        })
        self.assertIn("Enhancement path", html)
        self.assertIn("Fixed order; rarity controls how many positions can unlock.", html)
        self.assertLess(html.index("Renewal"), html.index("Critical Strike Damage"))
        self.assertLess(html.index("Critical Strike Damage"), html.index("Shroud Damage"))
        self.assertIn("Defeat an enemy to restore Durability", html)

    def test_armor_index_compares_profiles_and_lists_exported_perks(self):
        page = category_page(
            "armor", query="Adventurer Boots Revelwood Blunt Armor",
        )
        self.assertEqual(len(page["rows"]), 1)
        self.assertEqual(page["rows"][0]["label"], "Adventurer Boots — Revelwood")
        html = render_to_string("enshrouded/catalog_index.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "armor",
            "category_meta": {
                "key": "armor",
                "label": "Armor",
                "description": CATEGORY_META["armor"][2],
            },
            "catalog_page": page,
            "search_query": "Adventurer Boots Revelwood Blunt Armor",
            "selected_type": "",
            "selected_rarity": "",
            "selected_sort": "name",
        })
        self.assertIn("Equipment slot", html)
        self.assertIn("Protection / block", html)
        self.assertIn("Physical 4%", html)
        self.assertIn("Magical 2%", html)
        self.assertIn("Warrior", html)
        self.assertIn("Enhancement path", html)
        self.assertLess(html.index("Blunt Armor"), html.index("Piercing Armor"))
        self.assertLess(html.index("Piercing Armor"), html.index("Warrior&#x27;s Path"))
        self.assertIn("Increases armor against blunt damage.", html)

    def test_weapon_variants_have_unique_player_facing_names_and_level_ranges(self):
        weapons = self.data["by_category"]["weapons"]
        labels = [row["label"] for row in weapons]
        self.assertEqual(len(labels), len(set(labels)))
        springlands_axe = next(
            row for row in weapons if row["source_name"] == "Weapon_T1_1H_Axe_01"
        )
        revelwood_axe = next(
            row for row in weapons if row["source_name"] == "Weapon_T2_1H_Axe_01"
        )
        self.assertEqual(springlands_axe["label"], "Hatchet")
        self.assertEqual(revelwood_axe["label"], "Wolf's Claw")
        self.assertEqual(springlands_axe["level_display"], "1–50")
        template = get_template("enshrouded/catalog_index.html").template.source
        self.assertIn("row.level_display", template)

    def test_weapon_profiles_calculate_bounded_player_selected_rolls(self):
        hatchet = next(
            row for row in self.data["by_category"]["weapons"]
            if row["source_name"] == "Weapon_T1_1H_Axe_01"
        )
        profile = hatchet["weapon_profile"]
        self.assertEqual(profile["family"], "One-handed axe")
        self.assertTrue(profile["is_random_roll"])
        self.assertEqual(profile["rarities"], [
            "Common", "Uncommon", "Rare", "Epic", "Legendary",
        ])
        self.assertEqual(profile["base_damage_range_display"], "11–85")
        self.assertEqual(profile["tempo"], "Standard")

        selected = select_weapon_roll(
            hatchet, level="50", rarity="Legendary", upgrade="5",
        )
        self.assertEqual(selected["effective_level"], 55)
        self.assertEqual(selected["upgrade_cap"], 5)
        self.assertEqual(selected["upgrade_choices"], [0, 1, 2, 3, 4, 5])
        self.assertEqual(selected["base_damage"], 92)
        self.assertEqual(selected["upgrade_damage_gain"], 7)

        requested_above_drop_cap = select_weapon_roll(
            hatchet, level="55", rarity="Legendary", upgrade="5",
        )
        self.assertEqual(requested_above_drop_cap["level"], 50)
        self.assertEqual(requested_above_drop_cap["upgrade"], 5)
        self.assertEqual(requested_above_drop_cap["effective_level"], 55)
        self.assertFalse(requested_above_drop_cap["capped_by_item_range"])

        rare = select_weapon_roll(
            hatchet, level="50", rarity="Rare", upgrade="5",
        )
        self.assertEqual(rare["upgrade"], 3)
        self.assertEqual(rare["effective_level"], 53)

        dragonsbane = next(
            row for row in self.data["by_category"]["weapons"]
            if row["source_name"] == "Craft_Weapon_T5_1H_Lore_AxeEpic_ministory_30"
        )
        fixed_roll = select_weapon_roll(
            dragonsbane, level="26", rarity="Rare", upgrade="9",
        )
        self.assertFalse(dragonsbane["weapon_profile"]["is_random_roll"])
        self.assertEqual(fixed_roll["upgrade"], 3)
        self.assertEqual(fixed_roll["effective_level"], 29)
        self.assertFalse(fixed_roll["capped_by_item_range"])

        detail = record_detail("weapons", hatchet["route_key"])
        detail["weapon_selection"] = selected
        html = render_to_string("enshrouded/catalog_detail.html", {
            "web_user": None,
            "active_page": "survival_hub",
            "ens_categories": [],
            "selected_category": "weapons",
            "category_meta": {"key": "weapons", "label": "Weapons"},
            "record": detail,
        })
        self.assertIn("Weapon roll calculator", html)
        self.assertIn("Choose the version you found", html)
        self.assertIn("Base damage", html)
        self.assertIn("Enhancement path", html)
        self.assertIn("This is the fixed perk order exported for this weapon", html)
        self.assertIn("Legendary (+5 max)", html)
        self.assertIn("enshrouded/weapon-roll.js?v=20261020-1", html)
        self.assertNotIn("Damage modifier", html)

    def test_bosses_and_enemies_use_player_facing_names(self):
        self.assertEqual(_enemy_label("Enemy_Boss_Fog_Dragon"), "Fog Dragon")
        self.assertEqual(
            _enemy_label("Enemy_AncientConstruct_CritterSpider01"),
            "Ancient Construct Spider",
        )
        boss_names = {row["label"] for row in self.data["by_category"]["bosses"]}
        enemy_names = {row["label"] for row in self.data["by_category"]["enemies"]}
        self.assertIn("Fell Dragon Youngling", boss_names)
        self.assertIn("Scavenger Gorger Matron", boss_names)
        self.assertIn("Vukah Brawler", boss_names)
        self.assertIn("Fell Thunderbrute", boss_names)
        self.assertIn("Hollow Cyclops", boss_names)
        self.assertNotIn("Fell Dragon Youngling", enemy_names)
        self.assertIn("Ancient C.R.T.R. Construct", enemy_names)
        self.assertFalse(any(name.startswith(("Enemy ", "Boss ")) for name in boss_names | enemy_names))
        self.assertFalse(any(
            marker in name.casefold()
            for name in boss_names | enemy_names
            for marker in ("marker ", " automated testing", " prototype", " weapon ")
        ))

    def test_dungeons_and_locations_are_separate_clean_catalogs(self):
        dungeon_ids = {row["stable_id"] for row in self.data["by_category"]["dungeons"]}
        location_ids = {row["stable_id"] for row in self.data["by_category"]["locations"]}
        self.assertFalse(dungeon_ids & location_ids)
        for row in self.data["locations"]:
            self.assertNotIn("Map Label", row["label"])
            self.assertFalse(row["label"].startswith("Location Zone"))

    def test_recipe_item_relations_link_to_existing_detail_records(self):
        recipe = next(
            row for row in self.data["recipes"]
            if any(value["item"] for value in row["outputs"])
        )
        item = next(value["item"] for value in recipe["outputs"] if value["item"])
        self.assertIsNotNone(record_detail("items", item["route_key"]))

    def test_server_identifiers_become_player_facing_labels(self):
        self.assertEqual(
            _display_label(
                "Material_T6_01COMMON_FishingBait_improved",
                "Material_T6_01COMMON_FishingBait_improved",
            ),
            "Improved Fishing Bait",
        )
        self.assertEqual(
            _display_label("Health Potion", "Consumable_Potion_Health_T1"),
            "Health Potion",
        )
        self.assertEqual(
            _display_label(
                "8kLoreText_mapPiece_communityQuest_2025_01_mae",
                "8kLoreText_mapPiece_communityQuest_2025_01_mae",
            ),
            "Community Quest Map Piece — Mae (2025)",
        )
        self.assertEqual(
            _display_label(
                "8kLoreText_scroll_bard_song_01",
                "8kLoreText_scroll_bard_song_01",
            ),
            "Bard Song 1",
        )

    def test_internal_helpers_and_broken_records_are_not_public_items(self):
        page = category_page("items", page_size=5000)
        source_names = {row["source_name"] for row in page["rows"]}
        self.assertNotIn("Ability_Evade", source_names)
        self.assertNotIn("_060_Prop_Decoration_T5_Door_large_Fallgate_Steel_HASBUGS", source_names)
        self.assertFalse(any(name.startswith("Icon_") for name in source_names))

    def test_cards_use_readable_types_without_exposing_source_identifiers(self):
        page = category_page("items")
        self.assertTrue(all(row.get("display_type") for row in page["rows"]))
        template = get_template("enshrouded/catalog_index.html").template.source
        self.assertNotIn("row.source_name", template)
        self.assertIn("row.display_type", template)


class EnshroudedRouteAndApiTests(SimpleTestCase):
    def test_wiki_and_map_live_under_the_survival_hub(self):
        self.assertIs(resolve("/survival/enshrouded/wiki/").func, wiki_home)
        self.assertIs(resolve("/survival/enshrouded/map/").func, world_map)
        self.assertIs(
            resolve("/survival/enshrouded/wiki/weapons/").func,
            catalog_index,
        )
        self.assertEqual(reverse("enshrouded_wiki_home"), "/survival/enshrouded/wiki/")
        self.assertEqual(reverse("enshrouded_wiki_search"), "/survival/enshrouded/wiki/search/")

    def test_old_enemy_boss_urls_resolve_to_the_boss_catalog(self):
        boss = next(
            row for row in catalog()["by_category"]["bosses"]
            if row["source_name"] == "Enemy_Boss_Fog_Dragon"
        )
        old_key = f"enemy-boss-fog-dragon-{boss['stable_id'].replace('-', '')[:10]}"
        resolved = record_detail("enemies", old_key)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["canonical_category"], "bosses")
        self.assertEqual(resolved["route_key"], boss["route_key"])

    def test_universal_search_route_precedes_the_category_route(self):
        self.assertIs(resolve("/survival/enshrouded/wiki/search/").func, wiki_search)

    def test_templates_load(self):
        for template in (
            "enshrouded/wiki_home.html", "enshrouded/catalog_index.html",
            "enshrouded/catalog_detail.html", "enshrouded/world_map.html",
            "enshrouded/search_results.html",
        ):
            with self.subTest(template=template):
                self.assertIsNotNone(get_template(template))

    def test_navigation_exposes_first_class_boss_and_place_catalogs(self):
        template = get_template("enshrouded/_nav.html").template.source
        self.assertIn("grouped_database_navigation.html", template)
        shared_navigation = get_template(
            "questlog_web/partials/grouped_database_navigation.html",
        ).template.source
        self.assertIn("database_category_groups", shared_navigation)
        self.assertIn("database-category-select", shared_navigation)
        self.assertNotIn(">Search</a>", template)
        self.assertIn("bosses", CATEGORY_META)
        self.assertIn("dungeons", CATEGORY_META)
        self.assertIn("locations", CATEGORY_META)
        self.assertNotIn('name="boss"', get_template(
            "enshrouded/catalog_index.html",
        ).template.source)

    def test_enshrouded_uses_the_er_err_database_layout_contract(self):
        index = get_template("enshrouded/catalog_index.html").template.source
        detail = get_template("enshrouded/catalog_detail.html").template.source
        home = get_template("enshrouded/wiki_home.html").template.source
        self.assertIn("ens-desktop-table", index)
        self.assertIn("ens-mobile-cards", index)
        self.assertIn("ens-controls", index)
        self.assertIn("Choose what you want to explore.", home)
        self.assertIn('aria-label="Encounter overview"', detail)
        self.assertNotIn("At a glance", detail)

    def test_shared_wiki_design_contract_is_versioned(self):
        document = (
            Path(__file__).resolve().parents[2]
            / "docs/questlog_game_wiki_design.md"
        ).read_text(encoding="utf-8")
        self.assertIn("Elden Ring and", document)
        self.assertIn("Enemies and Bosses are always separate tabs", document)
        self.assertIn("Dungeons and Locations are also separate tabs", document)
        self.assertIn("quest solutions are protected", document)
        self.assertIn("closed spoiler panel", document)

    def test_player_pages_do_not_expose_developer_provenance(self):
        template_names = (
            "enshrouded/wiki_home.html", "enshrouded/catalog_index.html",
            "enshrouded/catalog_detail.html", "enshrouded/world_map.html",
            "enshrouded/search_results.html",
        )
        combined = "\n".join(
            get_template(name).template.source for name in template_names
        )
        for unwanted in (
            "Authority", "Technical record", "Stable ID", "KFC",
            "revision 1265863", "source_name", "Current build database",
            "current-build",
        ):
            with self.subTest(unwanted=unwanted):
                self.assertNotIn(unwanted, combined)

    def test_search_api_returns_bot_ready_links(self):
        request = RequestFactory().get(
            "/api/survival/enshrouded/search/",
            {"q": "fire ball", "category": "spells"},
        )
        response = api_search(request)
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["results"])
        self.assertEqual(payload["results"][0]["category"], "spells")
        self.assertNotIn("source_name", payload["results"][0])
        self.assertIn("/survival/enshrouded/wiki/spells/", payload["results"][0]["detail_url"])

    def test_search_api_returns_native_quest_details(self):
        request = RequestFactory().get(
            "/api/survival/enshrouded/search/",
            {"q": "Alchemic Wisdom", "category": "quests"},
        )
        response = api_search(request)
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["results"][0]["name"], "Alchemic Wisdom")
        self.assertEqual(payload["results"][0]["category"], "quests")
        self.assertIn("Given by: Alchemist", payload["results"][0]["facts"])
        self.assertIn("Objectives: 5", payload["results"][0]["facts"])
