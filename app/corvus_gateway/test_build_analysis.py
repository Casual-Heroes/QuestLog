from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from app.lfg.lfg_api_auth import APIPrincipal
from app.questlog_web.views_pages import _sanitize_rune_inventory

from .auth import CORVUS_CALCULATE_SCOPE, CORVUS_READ_SCOPE
from .build_analysis import (
    ANALYSIS_SCHEMA,
    BOSS_COMPARE_SCHEMA,
    BOSS_MATCHUP_SCHEMA,
    COMPARE_SCHEMA,
    BuildAnalysisError,
    analyze_build,
    boss_matchup_analysis,
    compare_boss_matchups,
    compare_analyses,
)
from .build_audit import (
    BUILD_AUDIT_SCHEMA,
    _talisman_sections,
    build_audit as calculate_build_audit,
)
from .comparisons import compare_weapons
from .err_deep import weapon_rankings
from .spell_analysis import _spell_catalog, compare_spells
from .views import (
    _hydrate_analysis_equipment,
    _analysis_item_names,
    _validated_analysis_snapshot,
    build_analysis,
    build_analysis_saved,
    build_compare,
    boss_matchup,
    boss_compare,
    build_audit,
    build_audit_compare,
    weapon_compare,
    spell_compare,
    weapon_rankings_view,
)


class BuildAnalysisEngineTests(SimpleTestCase):
    def _snapshot(self, **updates):
        value = {
            "name": "Calculator fixture",
            "total_level": 20,
            "vigor": 15,
            "mind": 10,
            "endurance": 12,
            "strength": 14,
            "dexterity": 14,
            "intelligence": 10,
            "faith": 10,
            "arcane": 10,
            "weapon_upgrade_levels": {"rh1": 0},
        }
        value.update(updates)
        return value

    def test_real_er_analysis_uses_authoritative_weapon_calculator(self):
        result = analyze_build(
            "elden_ring",
            self._snapshot(),
            {
                "weapons": {
                    "rh1": {
                        "name": "Dagger",
                        "affinity": "Standard",
                        "upgrade_level": 0,
                    }
                },
                "armor": {},
                "talismans": [],
            },
        )
        weapon = result["calculated"]["weapon_ar"]["rh1"]
        self.assertEqual(result["schema"], ANALYSIS_SCHEMA)
        self.assertEqual(weapon["status"], "verified")
        self.assertGreater(weapon["ar"], 0)
        self.assertEqual(weapon["upgrade_level"], 0)
        self.assertEqual(len(result["regulation_sha256"]), 64)
        self.assertEqual(len(result["result_digest"]), 64)

    def test_real_err_analysis_applies_fortune_and_enkindling_stats(self):
        snapshot = self._snapshot(
            fortune_name="Apothecary",
            rh1_enkindle_affix="Acrobatic",
            rh1_enkindle_rarity="Rare",
            rune_inventory=[{
                "name": "Grafted Arcane",
                "effect": "+1 (+4) Arcane",
                "copies": 2,
            }],
        )
        result = analyze_build(
            "err",
            snapshot,
            {
                "weapons": {
                    "rh1": {
                        "name": "Dagger",
                        "affinity": "Standard",
                        "upgrade_level": 0,
                        "enkindling": {
                            "affix": "Acrobatic",
                            "rarity": "Rare",
                        },
                    }
                },
                "armor": {
                    "chest": {"name": "Battlemage Robe"},
                },
                "talismans": [],
            },
        )
        calculated = result["calculated"]
        self.assertEqual(calculated["effective_stats"]["arcane"], 15)
        self.assertEqual(calculated["effective_stats"]["dexterity"], 16)
        self.assertEqual(
            calculated["defenses"]["pieces"][0]["name"], "Battlemage Robe",
        )
        self.assertEqual(result["game"], "elden_ring_reforged")

    @patch("app.corvus_gateway.build_analysis._saved_build_matchup_context")
    def test_effective_stat_modifiers_do_not_increase_saved_rune_level(
        self, matchup_context,
    ):
        snapshot = self._snapshot(
            total_level=140,
            class_name="Vagabond",
            vigor=40,
            mind=15,
            endurance=24,
            strength=24,
            dexterity=16,
            intelligence=27,
            faith=29,
            arcane=44,
        )
        matchup_context.return_value = {
            "stats": {
                "vigor": 37,
                "mind": 15,
                "endurance": 25,
                "strength": 25,
                "dexterity": 16,
                "intelligence": 27,
                "faith": 30,
                "arcane": 49,
            },
            "armor": {},
        }

        result = analyze_build(
            "err", snapshot,
            {"weapons": {}, "armor": {}, "talismans": []},
        )

        calculated = result["calculated"]
        self.assertEqual(calculated["level"], 140)
        self.assertEqual(calculated["minimum_level"], 140)
        self.assertEqual(calculated["base_stats"]["vigor"], 40)
        self.assertEqual(calculated["effective_stats"]["vigor"], 37)
        self.assertEqual(calculated["stat_modifiers"], {
            "vigor": -3,
            "endurance": 1,
            "strength": 1,
            "faith": 1,
            "arcane": 5,
        })
        self.assertEqual(sum(calculated["stat_modifiers"].values()), 5)

    def test_err_resource_rune_multiplier_is_applied_once(self):
        base = analyze_build(
            "err", self._snapshot(),
            {"weapons": {}, "armor": {}, "talismans": []},
        )
        with_rune = analyze_build(
            "err",
            self._snapshot(rune_inventory=[{
                "name": "Cursed Health",
                "copies": 1,
            }]),
            {"weapons": {}, "armor": {}, "talismans": []},
        )
        base_hp = base["calculated"]["resources"]["hp"]
        rune_hp = with_rune["calculated"]["resources"]["hp"]
        self.assertEqual(rune_hp, int(base_hp * 1.00600004196167))

    def test_compare_is_deterministic_and_marks_changed_metrics(self):
        base = analyze_build(
            "elden_ring", self._snapshot(),
            {"weapons": {}, "armor": {}, "talismans": []},
        )
        changed = analyze_build(
            "elden_ring", self._snapshot(vigor=20),
            {"weapons": {}, "armor": {}, "talismans": []},
        )
        comparison = compare_analyses(base, changed, ["survivability"])
        self.assertEqual(comparison["schema"], COMPARE_SCHEMA)
        self.assertTrue(comparison["differences"][0]["changed"])
        self.assertEqual(
            comparison["result_digest"],
            compare_analyses(base, changed, ["survivability"])["result_digest"],
        )

    def test_frenzied_dual_wield_rankings_are_build_constrained(self):
        analysis = {
            "game_key": "err",
            "build": {"id": 11, "name": "Frenzied fixture"},
            "calculated": {
                "effective_stats": {
                    "vigor": 40,
                    "mind": 20,
                    "endurance": 30,
                    "strength": 40,
                    "dexterity": 30,
                    "intelligence": 20,
                    "faith": 30,
                    "arcane": 50,
                },
            },
        }
        result = weapon_rankings(
            analysis,
            affinity="Frenzied",
            wield_mode="dual_wield",
            weapon_scope="melee",
            objective="madness",
            limit=5,
        )
        self.assertEqual(result["schema"], "questlog.weapon-rankings.v1")
        self.assertEqual(result["affinity"], "Frenzied")
        self.assertGreater(result["candidate_weapon_count"], 1)
        self.assertGreater(result["page"]["total"], len(result["results"]))
        self.assertIsNone(result["overall_winner"])
        weapons = {
            row["candidate_id"]: row for row in result["weapons"]
        }
        for row in result["results"]:
            self.assertEqual(
                weapons[row["left_weapon_id"]]["weapon_type_id"],
                weapons[row["right_weapon_id"]]["weapon_type_id"],
            )
            self.assertEqual(
                row["compatibility"]["basis"],
                "matching EquipParamWeapon weapon_type_id",
            )

    def test_build_audit_deterministically_resolves_requested_sections(self):
        snapshot = self._snapshot(
            total_level=140, vigor=37, mind=15, endurance=25,
            strength=25, dexterity=16, intelligence=27, faith=30,
            arcane=49,
            curio_selections={
                "Fanatic": {"active": True, "effectIndex": 1},
            },
        )
        equipment = {"weapons": {}, "armor": {}, "talismans": []}
        analysis = analyze_build(
            "err", snapshot, equipment,
            build={"id": 11, "name": "Frenzied fixture", "revision": 7},
        )
        with patch(
            "app.corvus_gateway.build_audit._err_conditional_catalogs",
            return_value={
                "curios": [{
                    "name": "Fanatic",
                    "trigger_condition": "Triggers upon defeating a foe",
                    "effect_rank1": "Zealous: x1.08 Action Speed for 9 seconds",
                    "effect_rank2": "Inexorable: x0.7 All Damage Negation for 6 seconds",
                    "effect_rank3": "Boundless: x0.8 FP Cost for 8 seconds",
                    "acquisition_detail": "Verified fixture location",
                }],
                "runes": [],
            },
        ), patch(
            "app.corvus_gateway.build_audit._err_site_catalog",
            return_value=(),
        ):
            result = calculate_build_audit(
                analysis, snapshot, equipment,
                objectives=["madness"], affinity="Frenzied",
                wield_mode="dual_wield",
                sections=["stats", "weapons", "curios"],
                constraints={"preserve_rune_level": True},
            )
        self.assertEqual(result["schema"], BUILD_AUDIT_SCHEMA)
        self.assertEqual(result["canonical_rune_level"], 140)
        self.assertTrue(result["all_requested_sections_resolved"])
        self.assertEqual(result["sections"]["stats"]["status"], "complete")
        self.assertEqual(result["sections"]["weapons"]["status"], "complete")
        self.assertEqual(result["sections"]["curios"]["status"], "complete")
        self.assertEqual(
            result["sections"]["curios"]["current_selection"]
            ["selected_effect"]["name"],
            "Inexorable",
        )
        first = result["sections"]["weapons"]["recommendations"][0]
        self.assertEqual(first["left"]["name"], "Duelist Greataxe")
        self.assertEqual(first["right"]["name"], "Duelist Greataxe")
        self.assertEqual(first["metrics"]["combined_ar"], 1020)
        self.assertEqual(first["metrics"]["combined_madness"], 350)
        self.assertEqual(
            result["model_summary"]["full_result_digest"],
            result["result_digest"],
        )

    def test_build_audit_uses_deterministic_conditional_subsets(self):
        snapshot = self._snapshot(
            total_level=140,
            rune_inventory=[{
                "name": "Cursed Health", "copies": 2,
                "effect": "Increases maximum HP per copy",
            }],
            tear_1_name="Arcane-knot Crystal Tear",
            fortune_name="Apothecary",
            minor_fortune_name="Veteran",
        )
        equipment = {"weapons": {}, "armor": {}, "talismans": []}
        analysis = analyze_build("err", snapshot, equipment)
        with patch(
            "app.corvus_gateway.build_audit._err_conditional_catalogs",
            return_value={"curios": [], "runes": []},
        ), patch(
            "app.corvus_gateway.build_audit._err_site_catalog",
            return_value=(),
        ):
            result = calculate_build_audit(
                analysis, snapshot, equipment,
                objectives=["madness", "survivability", "stance"],
                affinity="Frenzied", wield_mode="single",
                sections=["runes", "crystal_tears", "fortunes"],
                constraints={"physick_active": True},
            )

        runes = result["sections"]["runes"]
        self.assertEqual(runes["status"], "complete")
        self.assertAlmostEqual(
            runes["selected"][0]["resource_multiplier"],
            1.0119999647140503,
        )
        tears = result["sections"]["crystal_tears"]
        self.assertEqual(tears["status"], "complete")
        self.assertEqual(tears["selected"][0]["activation"], "active")
        self.assertTrue(tears["selected"][0]["calculation_ready"])
        stance_pair = next(
            row for row in tears["recommendations"]
            if row["objective"] == "stance" and row["rank"] == 1
        )
        self.assertGreater(
            stance_pair["calculated_active_metrics"]
            ["poise_damage_multiplier"],
            1.0,
        )
        fortunes = result["sections"]["fortunes"]
        self.assertEqual(fortunes["status"], "complete")
        self.assertEqual(fortunes["current_major"], "Apothecary")
        self.assertEqual(fortunes["current_minor"], "Veteran")
        self.assertTrue(fortunes["conditional_minor_effects"])

    def test_talisman_candidates_reject_regulation_family_conflicts(self):
        regulation = {
            "talismans": {
                "Marika's Scarseal": {}, "Marika's Soreseal": {},
                "Radagon's Scarseal": {}, "Radagon's Soreseal": {},
            },
            "talisman_calculation_contract": {
                "regulation_version": "2.3.7.1",
                "talismans": {
                    "Marika's Scarseal": {}, "Marika's Soreseal": {},
                    "Radagon's Scarseal": {}, "Radagon's Soreseal": {},
                },
            },
        }
        section = _talisman_sections(regulation, ["casting"])

        self.assertEqual(section["status"], "insufficient_data")
        self.assertEqual(section["recommendations"], [])
        self.assertEqual(section["candidates"], [])
        self.assertGreater(
            section["evidence"][0]["rejected_family_conflicts"], 0,
        )

    def test_weapon_compare_supports_four_explicit_configs(self):
        analysis = {
            "game_key": "err",
            "build": {"id": 11},
            "calculated": {"effective_stats": {
                "vigor": 40, "mind": 20, "endurance": 30,
                "strength": 40, "dexterity": 30, "intelligence": 20,
                "faith": 30, "arcane": 50,
            }},
        }
        result = compare_weapons(analysis, [
            {"name": "Duelist Greataxe", "affinity": "Frenzied"},
            {"name": "Duelist Greataxe", "affinity": "Cold"},
            {"name": "Dagger", "affinity": "Frenzied", "upgrade_level": 10},
            {"name": "Dagger", "affinity": "Standard", "upgrade_level": 0},
        ], ["sheet_ar", "madness", "lightweight"])

        self.assertEqual(result["schema"], "questlog.weapon-compare.v1")
        self.assertEqual(len(result["weapons"]), 4)
        self.assertIsNone(result["overall_winner"])
        self.assertEqual(set(result["objective_rankings"]), {
            "sheet_ar", "madness", "lightweight",
        })

    def test_spell_compare_decodes_magic_bullet_and_attack_rows(self):
        analysis = analyze_build(
            "err", self._snapshot(intelligence=40),
            {"weapons": {}, "armor": {}, "talismans": []},
            build={"id": 11},
        )
        result = compare_spells(
            analysis, ["Glintstone Pebble"],
            objectives=["relative_power", "damage_per_fp", "stance"],
        )

        self.assertEqual(result["schema"], "questlog.spell-compare.v1")
        spell = result["spells"][0]
        self.assertEqual(spell["direct_motion_totals"]["magic"], 73.0)
        self.assertEqual(spell["direct_stance_total"], 2.5)
        self.assertEqual(spell["direct_components"][0]["bullet_id"], 10400000)
        self.assertFalse(result["calculation_contract"]["final_damage"])

    def test_spell_compare_accepts_documented_power_efficiency_objectives(self):
        analysis = analyze_build(
            "err", self._snapshot(intelligence=40),
            {"weapons": {}, "armor": {}, "talismans": []},
            build={"id": 11},
        )
        result = compare_spells(
            analysis, ["Glintstone Pebble"],
            objectives=["power_per_fp", "power_per_slot"],
        )

        self.assertEqual(set(result["objective_rankings"]), {
            "power_per_fp", "power_per_slot",
        })
        self.assertEqual(
            result["objective_rankings"]["power_per_fp"][0]["spell"],
            "Glintstone Pebble",
        )
        self.assertEqual(
            result["objective_rankings"]["power_per_slot"][0]["spell"],
            "Glintstone Pebble",
        )

    def test_spell_catalog_covers_every_player_facing_err_spell(self):
        from app.questlog_web.soulslike_database_release import (
            _err_builder_regulation,
        )
        from app.questlog_web.views_er_err_catalog import catalog_rows

        names = {
            row["name"]
            for row in catalog_rows("err", "goods")
            if row.get("kind") in {"Incantation", "Sorcery"}
            and not str(row.get("name") or "").startswith("[DEV]")
        }
        catalog = _spell_catalog(_err_builder_regulation())

        self.assertEqual(len(names), 282)
        self.assertEqual(names - set(catalog), set())
        self.assertEqual(catalog["Ancient Tracer"]["regulation_id"], 5200)
        self.assertEqual(catalog["Ancient Tracer"]["requirements"]["int"], 41)

        analysis = analyze_build(
            "err", self._snapshot(intelligence=60, faith=60, arcane=60),
            {"weapons": {}, "armor": {}, "talismans": []},
            build={"id": 11},
        )
        resolved = []
        ordered_names = sorted(names)
        for index in range(0, len(ordered_names), 4):
            resolved.extend(compare_spells(
                analysis, ordered_names[index:index + 4],
            )["spells"])

        self.assertEqual(len(resolved), 282)
        missing_calculation_evidence = [
            row["name"] for row in resolved
            if not row.get("direct_components")
            and not row.get("deterministic_effects")
            and row.get("calculation_mode") != "conditional_effect_contract"
        ]
        self.assertEqual(missing_calculation_evidence, [])

        carian_slicer = next(
            row for row in resolved if row["name"] == "Carian Slicer"
        )
        self.assertEqual(
            carian_slicer["direct_components"][0]["reference_type"],
            "direct_attack",
        )
        self.assertEqual(
            carian_slicer["direct_components"][0]["attack_id"], 44400,
        )
        bestial_vitality = next(
            row for row in resolved if row["name"] == "Bestial Vitality"
        )
        healing_tick = next(
            effect for effect in bestial_vitality["deterministic_effects"]
            if effect["sp_effect_id"] == 1685001
        )
        self.assertEqual(healing_tick["values"]["changeHpPoint"], -12)

    def test_build_audit_resolves_frenzyflame_armament_combat_contract(self):
        snapshot = self._snapshot(
            spells=["Frenzyflame Armament"],
        )
        equipment = {
            "weapons": {"rh1": {
                "name": "Frenzied Flame Seal", "affinity": "Standard",
                "upgrade_level": 10,
            }},
            "armor": {}, "talismans": [],
        }
        analysis = analyze_build("err", snapshot, equipment)

        result = calculate_build_audit(
            analysis, snapshot, equipment,
            objectives=["casting"], affinity="Standard",
            wield_mode="single", sections=["spells"], constraints={},
        )

        spells = result["sections"]["spells"]
        self.assertEqual(spells["status"], "complete")
        self.assertEqual(spells["evidence"][0]["resolved_spell_count"], 1)
        self.assertEqual(spells["evidence"][0]["rejected_spell_count"], 0)
        self.assertEqual(spells["rejected_spells"], [])
        resolved = spells["comparison"]["spells"][0]
        self.assertEqual(resolved["name"], "Frenzyflame Armament")
        self.assertEqual(
            resolved["calculation_mode"], "conditional_effect_contract",
        )
        self.assertEqual(
            resolved["conditional_effect_contract"]["weapon_coating"]
            ["on_hit_status"]["madness"],
            25,
        )
        self.assertEqual(resolved["direct_stance_total"], 25)
        self.assertGreater(resolved["catalyst_scaling"], 0)
        self.assertTrue(result["all_requested_sections_resolved"])

    def test_build_audit_contains_truly_unknown_spell_in_spell_section(self):
        snapshot = self._snapshot(
            spells=["Glintstone Pebble", "Not a Real Spell"],
        )
        equipment = {"weapons": {}, "armor": {}, "talismans": []}
        analysis = analyze_build("err", snapshot, equipment)

        result = calculate_build_audit(
            analysis, snapshot, equipment,
            objectives=["casting"], affinity="Standard",
            wield_mode="single", sections=["spells"], constraints={},
        )

        spells = result["sections"]["spells"]
        self.assertEqual(spells["status"], "insufficient_data")
        self.assertEqual(spells["evidence"][0]["resolved_spell_count"], 1)
        self.assertEqual(spells["evidence"][0]["rejected_spell_count"], 1)
        self.assertEqual(
            spells["rejected_spells"][0]["code"],
            "unknown_or_duplicate_spell",
        )
        self.assertEqual(
            spells["comparison"]["spells"][0]["name"],
            "Glintstone Pebble",
        )

    def test_real_boss_matchup_uses_versioned_website_engine(self):
        result = boss_matchup_analysis(
            "elden_ring",
            self._snapshot(),
            {
                "weapons": {
                    "rh1": {
                        "name": "Dagger",
                        "affinity": "Standard",
                        "upgrade_level": 0,
                    },
                },
                "armor": {},
                "talismans": [],
            },
            {"key": "Adan, Thief of Fire (Malefactor's Evergaol)"},
        )
        self.assertEqual(result["schema"], BOSS_MATCHUP_SCHEMA)
        self.assertEqual(result["boss"]["profile"]["name"], "Adan, Thief of Fire")
        self.assertEqual(result["equipped"][0]["name"], "Dagger")
        self.assertTrue(result["rankings"])
        self.assertIn("database_url", result["boss"])
        self.assertIn("database_url", result["equipped"][0])
        self.assertIn("available_conditional_effects", result["build_context"])
        self.assertEqual(len(result["release_payload_digest"]), 64)

    def test_boss_compare_selects_stronger_equipped_result(self):
        base = {
            "schema": BOSS_MATCHUP_SCHEMA,
            "game": "elden_ring_reforged",
            "game_key": "err",
            "boss": {
                "key": "Elden Beast (Elden Throne)",
                "journey_cycle": 0,
                "encounter_phase": "",
            },
            "result_digest": "a" * 64,
        }
        left_matchup = {
            **base,
            "build": {"name": "Haima"},
            "equipped": [{
                "name": "Greatsword", "normalized_damage": 500,
                "negation_adjusted_ar": 900, "requirements_met": True,
            }],
        }
        right_matchup = {
            **base,
            "build": {"name": "Flamelost"},
            "equipped": [{
                "name": "Duelist Greataxe", "normalized_damage": 425,
                "negation_adjusted_ar": 700, "requirements_met": True,
            }],
        }
        left_analysis = {
            "calculated": {
                "weapon_ar": {}, "spell_scaling": {"rh1:sorcery": 360},
                "resources": {"hp": 1500, "fp": 180, "stamina": 120},
                "defenses": {"totals": {"effective_poise": 40}},
                "status_buildup": {}, "equip_load": {"roll": "medium"},
            },
            "limitations": [],
            "result_digest": "d" * 64,
        }
        right_analysis = deepcopy(left_analysis)
        right_analysis["calculated"]["spell_scaling"] = {}
        right_analysis["calculated"]["resources"]["hp"] = 1800
        right_analysis["result_digest"] = "e" * 64
        result = compare_boss_matchups(
            {"matchup": left_matchup, "analysis": left_analysis},
            {"matchup": right_matchup, "analysis": right_analysis},
        )
        self.assertEqual(result["schema"], BOSS_COMPARE_SCHEMA)
        self.assertEqual(result["damage_comparison"]["leader"], "left")
        self.assertEqual(result["damage_comparison"]["difference"], 75)
        self.assertFalse(result["damage_comparison"]["is_dps"])
        self.assertIsNone(
            result["holistic_assessment"]["overall_winner"],
        )
        self.assertEqual(
            result["holistic_assessment"]["status"], "objective_required",
        )
        scorecard = {
            row["key"]: row
            for row in result["holistic_assessment"]["scorecard"]
        }
        self.assertEqual(scorecard["sorcery_scaling"]["left"], 360)
        self.assertEqual(scorecard["hp"]["leader"], "right")

    def test_unknown_snapshot_fields_are_rejected(self):
        with self.assertRaises(BuildAnalysisError) as raised:
            _validated_analysis_snapshot({"vigor": 10, "owner_user_id": 999})
        self.assertEqual(raised.exception.code, "unknown_snapshot_fields")

    @patch("app.questlog_web.views_pages.get_db_session")
    def test_rune_inventory_uses_canonical_server_data(self, get_db_session):
        query = MagicMock()
        query.fetchall.return_value = [
            ("Grafted Arcane", 4, "+1 (+4) Arcane", "Grafted Runes"),
        ]
        database = MagicMock()
        database.execute.return_value = query
        context = get_db_session.return_value
        context.__enter__.return_value = database
        context.__exit__.return_value = False

        sanitized = _sanitize_rune_inventory([{
            "name": "Grafted Arcane",
            "category": "attacker-controlled",
            "effect": "+999 Arcane",
            "copies": 999,
        }])

        self.assertEqual(sanitized, [{
            "name": "Grafted Arcane",
            "category": "Grafted Runes",
            "effect": "+1 (+4) Arcane",
            "copies": 4,
            "max_copies": 4,
        }])

    def test_equipment_id_hydration_is_bound_to_game(self):
        database = MagicMock()
        database.execute.return_value.fetchall.return_value = [(42, "Dagger")]

        names = _analysis_item_names(database, "sl_weapons", [42], "err")

        self.assertEqual(names, {42: "Dagger"})
        self.assertEqual(
            database.execute.call_args.args[1],
            {"ids": [42], "game": "err"},
        )

    def test_err_regulation_ids_hydrate_full_player_facing_equipment(self):
        database = MagicMock()
        database.execute.return_value.fetchall.return_value = []

        equipment = _hydrate_analysis_equipment(database, {
            "helm_id": 950000,
            "talisman_1_id": 8060,
        }, "err")

        helm = equipment["armor"]["helm"]
        self.assertEqual(helm["name"], "Fingerprint Helm")
        self.assertEqual(helm["regulation_id"], 950000)
        self.assertIn("defense", helm)
        self.assertIn("passive_effects", helm)
        self.assertIn("/armor/armor-950000-fingerprint-helm/", helm["database_url"])

        talisman = equipment["talismans"][0]
        self.assertEqual(talisman["name"], "Aged One's Exultation")
        self.assertEqual(talisman["regulation_id"], 8060)
        self.assertIn("effect", talisman)
        self.assertIn("exact_locations", talisman)
        self.assertIn(
            "/talismans/talisman-8060-aged-ones-exultation/",
            talisman["database_url"],
        )
        self.assertTrue(equipment["all_saved_selections_resolved"])
        self.assertEqual(equipment["resolution_errors"], [])

    def test_unresolved_saved_equipment_is_returned_as_specific_defect(self):
        database = MagicMock()
        database.execute.return_value.fetchall.return_value = []

        equipment = _hydrate_analysis_equipment(database, {
            "rh1_weapon_id": 999999997,
            "helm_id": 999999999,
            "talisman_1_id": 999999998,
        }, "err")

        self.assertFalse(equipment["all_saved_selections_resolved"])
        self.assertEqual(len(equipment["resolution_errors"]), 3)
        self.assertEqual(
            equipment["weapons"]["rh1"]["resolution_error"]["category"],
            "weapons",
        )
        self.assertEqual(
            equipment["armor"]["helm"]["resolution_error"]["code"],
            "saved_selection_not_in_player_catalog",
        )
        self.assertEqual(
            equipment["talismans"][0]["resolution_error"]["category"],
            "talismans",
        )


class BuildAnalysisEndpointTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.actor = SimpleNamespace(id=77, username="Ryven", display_name="Ryven")
        self.read_principal = APIPrincipal(
            key="client:test:actor:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE}),
            client_key="test",
            is_token=True,
        )
        self.calculate_principal = APIPrincipal(
            key="client:test:actor:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE, CORVUS_CALCULATE_SCOPE}),
            client_key="test",
            is_token=True,
        )
        self.analysis = {
            "schema": ANALYSIS_SCHEMA,
            "calculated": {},
            "result_digest": "a" * 64,
        }

    @patch("app.corvus_gateway.views._analyze_saved_build")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_saved_build_analysis_binds_authenticated_owner(
        self, resolve, analyze,
    ):
        resolve.return_value = self.read_principal
        analyze.return_value = self.analysis
        response = build_analysis_saved(
            self.factory.get(
                "/api/v1/corvus/me/builds/err/11/analysis/",
            ),
            "err",
            11,
        )
        self.assertEqual(response.status_code, 200)
        analyze.assert_called_once_with(77, "err", 11)

    @patch("app.corvus_gateway.views._analyze_snapshot")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_snapshot_analysis_requires_calculation_scope(
        self, resolve, analyze,
    ):
        resolve.return_value = self.read_principal
        response = build_analysis(self.factory.post(
            "/api/v1/corvus/build-analysis/",
            data=json.dumps({"game": "err", "build_snapshot": {"vigor": 10}}),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 403)
        analyze.assert_not_called()

    @patch("app.corvus_gateway.views._analyze_snapshot")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_snapshot_analysis_is_non_persistent(
        self, resolve, analyze,
    ):
        resolve.return_value = self.calculate_principal
        analyze.return_value = self.analysis
        response = build_analysis(self.factory.post(
            "/api/v1/corvus/build-analysis/",
            data=json.dumps({"game": "err", "build_snapshot": {"vigor": 10}}),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        analyze.assert_called_once_with(77, "err", {"vigor": 10})

    @patch("app.corvus_gateway.views._analysis_side")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_compare_resolves_both_sides_for_same_owner(self, resolve, side):
        resolve.return_value = self.calculate_principal
        side.side_effect = [self.analysis, self.analysis]
        response = build_compare(self.factory.post(
            "/api/v1/corvus/build-compare/",
            data=json.dumps({
                "game": "err",
                "left": {"saved_build_id": 11},
                "right": {"build_snapshot": {"vigor": 20}},
                "metrics": ["level"],
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(side.call_args_list[0].args[0], 77)
        self.assertEqual(side.call_args_list[1].args[0], 77)

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_calculation_rejects_actor_override(self, resolve):
        response = build_analysis(self.factory.post(
            "/api/v1/corvus/build-analysis/",
            data=json.dumps({"game": "err", "build_snapshot": {}}),
            content_type="application/json",
            HTTP_X_QUESTLOG_ACTOR_USER="999",
        ))
        self.assertEqual(response.status_code, 403)
        resolve.assert_not_called()

    @patch("app.corvus_gateway.views.boss_matchup_analysis")
    @patch("app.corvus_gateway.views._boss_matchup_inputs")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_boss_matchup_binds_build_to_authenticated_owner(
        self, resolve, inputs, calculate,
    ):
        resolve.return_value = self.calculate_principal
        inputs.return_value = ({"vigor": 20}, {"weapons": {}}, {"id": 11})
        calculate.return_value = {
            "schema": BOSS_MATCHUP_SCHEMA,
            "result_digest": "b" * 64,
        }
        response = boss_matchup(self.factory.post(
            "/api/v1/corvus/boss-matchup/",
            data=json.dumps({
                "game": "err",
                "boss": {"key": "Starscourge Radahn"},
                "build": {"saved_build_id": 11},
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        inputs.assert_called_once_with(
            77, "err", {"saved_build_id": 11},
        )

    @patch("app.corvus_gateway.views.compare_boss_matchups")
    @patch("app.corvus_gateway.views._boss_compare_side")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_boss_compare_resolves_saved_and_snapshot_sides_for_owner(
        self, resolve, side, compare,
    ):
        resolve.return_value = self.calculate_principal
        side.side_effect = [{"result_digest": "a"}, {"result_digest": "b"}]
        compare.return_value = {
            "schema": BOSS_COMPARE_SCHEMA,
            "result_digest": "c" * 64,
        }
        response = boss_compare(self.factory.post(
            "/api/v1/corvus/boss-compare/",
            data=json.dumps({
                "game": "err",
                "boss": {"key": "Elden Beast (Elden Throne)"},
                "left": {"build": {"build_snapshot": {"vigor": 37}}},
                "right": {"build": {"saved_build_id": 11}},
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(side.call_args_list[0].args[0], 77)
        self.assertEqual(side.call_args_list[1].args[0], 77)

    @patch("app.corvus_gateway.views.weapon_rankings")
    @patch("app.corvus_gateway.views._analysis_side")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_weapon_rankings_bind_saved_build_to_authenticated_owner(
        self, resolve, side, rankings,
    ):
        resolve.return_value = self.calculate_principal
        side.return_value = self.analysis
        rankings.return_value = {
            "schema": "questlog.weapon-rankings.v1",
            "results": [],
        }
        response = weapon_rankings_view(self.factory.post(
            "/api/v1/corvus/weapon-rankings/",
            data=json.dumps({
                "game": "err",
                "saved_build_id": 11,
                "affinity": "Frenzied",
                "wield_mode": "dual_wield",
                "weapon_scope": "melee",
                "objective": "madness",
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        side.assert_called_once_with(77, "err", {"saved_build_id": 11})
        self.assertEqual(rankings.call_args.kwargs["affinity"], "Frenzied")

    @patch("app.corvus_gateway.views.calculate_build_audit")
    @patch("app.corvus_gateway.views.analyze_build")
    @patch("app.corvus_gateway.views._boss_matchup_inputs")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_build_audit_binds_owner_and_requires_every_section_status(
        self, resolve, inputs, analyze, audit,
    ):
        resolve.return_value = self.calculate_principal
        inputs.return_value = (
            {"total_level": 140},
            {"weapons": {}, "armor": {}, "talismans": []},
            {"id": 11, "revision": 7},
        )
        analyze.return_value = self.analysis
        audit.return_value = {
            "schema": BUILD_AUDIT_SCHEMA,
            "sections": {"stats": {"status": "complete"}},
            "all_requested_sections_resolved": True,
        }
        response = build_audit(self.factory.post(
            "/api/v1/corvus/build-audit/",
            data=json.dumps({
                "game": "err",
                "saved_build_id": 11,
                "objectives": ["madness"],
                "sections": ["stats"],
                "constraints": {"physick_active": True},
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        inputs.assert_called_once_with(77, "err", {"saved_build_id": 11})
        self.assertEqual(audit.call_args.kwargs["sections"], ["stats"])
        self.assertEqual(audit.call_args.kwargs["objectives"], ["madness"])
        self.assertTrue(audit.call_args.kwargs["constraints"]["physick_active"])

    @patch("app.corvus_gateway.views.compare_weapons")
    @patch("app.corvus_gateway.views._analysis_side")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_weapon_compare_binds_owner_and_accepts_four_weapons(
        self, resolve, side, compare,
    ):
        resolve.return_value = self.calculate_principal
        side.return_value = {**self.analysis, 'game_key': 'err'}
        compare.return_value = {
            "schema": "questlog.weapon-compare.v1", "weapons": [],
        }
        weapons = [
            {"name": f"Weapon {index}", "affinity": "Frenzied"}
            for index in range(4)
        ]
        response = weapon_compare(self.factory.post(
            "/api/v1/corvus/weapon-compare/",
            data=json.dumps({
                "game": "err", "saved_build_id": 11,
                "weapons": weapons, "objectives": ["sheet_ar"],
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        side.assert_called_once_with(77, "err", {"saved_build_id": 11})
        compare.assert_called_once_with(side.return_value, weapons, ["sheet_ar"])

    @patch('app.corvus_gateway.views.compare_weapons')
    @patch('app.corvus_gateway.views._analysis_side')
    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_weapon_compare_reference_stats_never_load_private_builds(self, resolve, side, compare):
        resolve.return_value=self.calculate_principal
        compare.return_value={'schema':'questlog.weapon-compare.v1'}
        for game in ('elden_ring','err'):
            response=weapon_compare(self.factory.post('/api/v1/corvus/weapon-compare/',
                data=json.dumps({'game':game,'reference_stats':{'intelligence':60},
                                 'weapons':[{'name':'Academy Glintstone Staff'}]}),content_type='application/json'))
            self.assertEqual(response.status_code,200)
            analysis=compare.call_args.args[0]
            self.assertEqual(analysis['game_key'],game)
            self.assertEqual(analysis['calculated']['effective_stats']['intelligence'],60)
            self.assertEqual(analysis['calculated']['effective_stats']['strength'],10)
            self.assertEqual(analysis['build']['source'],'reference_stats')
        side.assert_not_called()

    @patch('app.corvus_gateway.views.compare_weapons')
    @patch('app.corvus_gateway.views._analysis_side')
    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_weapon_reference_stats_cannot_override_build_or_scope(self, resolve, side, compare):
        resolve.return_value=self.calculate_principal
        base={'game':'err','weapons':[{'name':'Dagger'}]}
        for change in ({'reference_stats':{'strength':True}}, {'reference_stats':{'strength':1.5}},
                       {'reference_stats':{'strength':100}}, {'reference_stats':{'owner':1}},
                       {'reference_stats':None}, {'saved_build_id':11,'reference_stats':{'strength':40}},
                       {'build':{}}, {'build':{'saved_build_id':11},'saved_build_id':12}):
            response=weapon_compare(self.factory.post('/api/v1/corvus/weapon-compare/',
                data=json.dumps({**base,**change}),content_type='application/json'))
            self.assertEqual(response.status_code,400,change)
        side.assert_not_called();compare.assert_not_called()
        resolve.return_value=self.read_principal
        response=weapon_compare(self.factory.post('/api/v1/corvus/weapon-compare/',
            data=json.dumps(base),content_type='application/json'))
        self.assertEqual(response.status_code,403)

    @patch('app.corvus_gateway.views._analysis_side')
    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_weapon_compare_cannot_switch_game_inside_build_selector(self, resolve, side):
        resolve.return_value=self.calculate_principal
        side.return_value={**self.analysis,'game_key':'elden_ring'}
        response=weapon_compare(self.factory.post('/api/v1/corvus/weapon-compare/',
            data=json.dumps({'game':'err','build':{'game':'elden_ring','saved_build_id':11},
                             'weapons':[{'name':'Dagger'}]}),content_type='application/json'))
        self.assertEqual(response.status_code,400)

    @patch("app.corvus_gateway.views.compare_build_audits")
    @patch("app.corvus_gateway.views._build_audit_side")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_build_audit_compare_binds_both_sides_to_owner(
        self, resolve, audit_side, compare,
    ):
        resolve.return_value = self.calculate_principal
        audit_side.side_effect = [
            {"schema": BUILD_AUDIT_SCHEMA, "result_digest": "a"},
            {"schema": BUILD_AUDIT_SCHEMA, "result_digest": "b"},
        ]
        compare.return_value = {
            "schema": "questlog.build-audit-compare.v1",
            "overall_winner": None,
        }
        response = build_audit_compare(self.factory.post(
            "/api/v1/corvus/build-audit-compare/",
            data=json.dumps({
                "game": "err",
                "left": {"saved_build_id": 11},
                "right": {"build_snapshot": {"vigor": 40}},
                "objectives": ["survivability"],
                "sections": ["stats"],
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(audit_side.call_args_list[0].args[:2], (77, "err"))
        self.assertEqual(audit_side.call_args_list[1].args[:2], (77, "err"))

    @patch("app.corvus_gateway.views.compare_spells")
    @patch("app.corvus_gateway.views._analysis_side")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_spell_compare_binds_saved_build_to_authenticated_owner(
        self, resolve, side, compare,
    ):
        resolve.return_value = self.calculate_principal
        side.return_value = self.analysis
        compare.return_value = {"schema": "questlog.spell-compare.v1"}
        response = spell_compare(self.factory.post(
            "/api/v1/corvus/spell-compare/",
            data=json.dumps({
                "game": "err", "saved_build_id": 11,
                "spells": ["Glintstone Pebble"],
                "objectives": ["damage_per_fp"],
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        side.assert_called_once_with(77, "err", {"saved_build_id": 11})

    @patch("app.corvus_gateway.views.compare_spells")
    @patch("app.corvus_gateway.views._analysis_side")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_spell_compare_endpoint_accepts_documented_power_objectives(
        self, resolve, side, compare,
    ):
        resolve.return_value = self.calculate_principal
        side.return_value = self.analysis
        compare.return_value = {"schema": "questlog.spell-compare.v1"}
        response = spell_compare(self.factory.post(
            "/api/v1/corvus/spell-compare/",
            data=json.dumps({
                "game": "err", "saved_build_id": 11,
                "spells": ["Glintstone Pebble"],
                "objectives": ["power_per_fp", "power_per_slot"],
            }),
            content_type="application/json",
        ))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(compare.call_args.kwargs["objectives"], [
            "power_per_fp", "power_per_slot",
        ])
