import json
import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import Resolver404, resolve, reverse

from app.questlog_web import views_pages
from app.questlog_web.soulslike_intelligence import (
    _game_label,
    _run_game_key,
    _run_mode,
)
from app.questlog_web.views_soulslike import _normalize_session_game
from app.questlog_web.mortal_shell_2_releases import (
    INTERNAL_BUILD_ID,
    STEAM_BUILD_ID,
    active_release,
    integration_status,
    mortal_shell_2_boss_registry,
    reference_catalog,
)
from app.questlog_web.mortal_shell_2_reference import (
    SHELL_BOND_TIER_THRESHOLDS,
    SHELL_MAX_GLIMPSES,
    shell_reference_rows,
    tarstone_reference_rows,
    weapon_reference_detail,
    weapon_reference_rows,
)
from app.questlog_web.mortal_shell_2_builds import (
    compare_snapshots, present_snapshot,
    normalize_snapshot,
)
from app.questlog_web.soulslike_games import (
    get_discovery_soulslike_games,
    get_soulslike_game,
)


ROOT = Path(__file__).resolve().parent
TEMPLATE = (
    ROOT / "questlog_web/templates/questlog_web/soulslike_mortal_shell_2.html"
)


class MortalShell2IntegrationTests(SimpleTestCase):
    def test_builder_uses_the_shared_loadout_first_workspace(self):
        source = (
            ROOT / "questlog_web/templates/questlog_web/mortal_shell_2_builder.html"
        ).read_text(encoding="utf-8")
        self.assertNotIn('lg:grid-cols-3', source)
        self.assertIn('#ms2-col-equipment{grid-column:1/-1;grid-row:1}', source)
        self.assertIn('<strong>Build the loadout</strong>', source)
        self.assertIn('<strong>Shape the shell</strong>', source)
        self.assertIn('<strong>Review the build</strong>', source)
        self.assertIn('#ms2-panel-armament:not(.hidden)', source)

    def _write_release_fixture(self, root):
        source = root / "normalized_tables"
        (source / "datasets").mkdir(parents=True)
        weapon_levels = [float(level) for level in range(21)]
        level_csv = "weapon_id,gameplay_tag,level,DamageMultiplier\n" + "".join(
            f"Axatana,Weapon.Axatana,{level},{float(level)}\n"
            for level in range(21)
        )
        files = {
            "release_readiness.csv": "domain,status\nreference,source_ready\n",
            "dataset_inventory.csv": "dataset,status,row_count\nweapons,typed,1\n",
            "data_dictionary.csv": "dataset,field\nweapons,name\n",
            "unresolved_impact.json": json.dumps({"count": 0}),
            "unresolved_site_impact.csv": "path,status\n",
            "media_inventory.json": json.dumps({"derivatives": []}),
            "datasets/shopitems.json": json.dumps({
                "dataset": "shopitems",
                "schema_version": 1,
                "game": "Mortal Shell II",
                "steam_build_id": STEAM_BUILD_ID,
                "source_table": "DT_ShopItems",
                "source_file": "fixture",
                "row_count": 1,
                "rows": [{"row_id": "ShopItem", "fields": {}}],
            }),
            "datasets/weapon_progression/weapon_progression.json": json.dumps({
                "dataset": "ms2_weapon_progression",
                "schema_version": 1,
                "game": "Mortal Shell II",
                "steam_build_id": STEAM_BUILD_ID,
                "source_table": "DT_WeaponProgression",
                "weapon_count": 1,
                "weapons": [{
                    "id": "Axatana",
                    "gameplay_tag": "Weapon.Axatana",
                    "source_object": "WeaponProgression_Axatana",
                    "status": "decoded",
                    "calculation_ready": False,
                    "max_level": 20,
                    "metrics": {
                        "DamageMultiplier": {
                            "enabled": True,
                            "label": "Damage",
                            "suffix": "%",
                            "levels": weapon_levels,
                        },
                    },
                }],
            }),
            "datasets/weapon_progression/weapon_progression_levels.csv": level_csv,
        }
        artifacts = []
        for relative, content in files.items():
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = content.encode("utf-8")
            path.write_bytes(payload)
            artifacts.append({
                "path": relative,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
        (source / "release_manifest.json").write_text(json.dumps({
            "game": "Mortal Shell II",
            "steam_build_id": STEAM_BUILD_ID,
            "internal_build_id": INTERNAL_BUILD_ID,
            "ready_datasets": 2,
            "ready_rows": 2,
            "artifacts": artifacts,
        }), encoding="utf-8")
        return source

    def test_game_has_a_registered_soulslike_identity(self):
        game = get_soulslike_game("mortal_shell_2")

        self.assertEqual(game.name, "Mortal Shell II")
        self.assertEqual(game.steam_app_id, 2584270)
        self.assertEqual(
            get_discovery_soulslike_games(name="Mortal Shell 2"),
            (game,),
        )

    def test_game_hub_route_resolves(self):
        path = reverse("questlog_web_soulslike_mortal_shell_2")

        self.assertEqual(path, "/soulslike/mortal-shell-2/")
        self.assertIs(resolve(path).func, views_pages.soulslike_mortal_shell_2)

    def test_removed_data_status_pages_are_not_routable(self):
        with self.assertRaises(Resolver404):
            resolve('/soulslike/mortal-shell-2/data/')
        self.assertEqual(
            self.client.get(
                '/soulslike/mortal-shell-2/data/', secure=True,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                '/soulslike/database/mortal-shell-2/?category=data',
                secure=True,
            ).status_code,
            404,
        )

    def test_weapon_route_resolves(self):
        path = reverse("questlog_web_ms2_weapons")

        self.assertEqual(path, "/soulslike/mortal-shell-2/weapons/")
        self.assertIs(resolve(path).func, views_pages.mortal_shell_2_weapons)

    def test_weapon_detail_route_resolves(self):
        path = reverse("questlog_web_ms2_weapon_detail", args=("Axatana",))

        self.assertEqual(path, "/soulslike/mortal-shell-2/weapons/Axatana/")
        self.assertIs(resolve(path).func, views_pages.mortal_shell_2_weapon_detail)

    def test_boss_route_resolves(self):
        path = reverse("questlog_web_ms2_bosses")

        self.assertEqual(path, "/soulslike/mortal-shell-2/bosses/")
        self.assertIs(resolve(path).func, views_pages.mortal_shell_2_bosses)

    def test_shell_and_tarstone_routes_resolve(self):
        shell_path = reverse("questlog_web_ms2_shells")
        tarstone_path = reverse("questlog_web_ms2_tarstones")

        self.assertEqual(shell_path, "/soulslike/mortal-shell-2/shells/")
        self.assertEqual(tarstone_path, "/soulslike/mortal-shell-2/tarstones/")
        self.assertIs(resolve(shell_path).func, views_pages.mortal_shell_2_shells)
        self.assertIs(resolve(tarstone_path).func, views_pages.mortal_shell_2_tarstones)

    def test_tarstone_catalog_has_search_and_slot_filters(self):
        template = (
            ROOT
            / "questlog_web/templates/questlog_web/mortal_shell_2_tarstones.html"
        ).read_text(encoding="utf-8")

        self.assertIn('id="ms2-tarstone-search"', template)
        self.assertIn('data-csp-input="filterMs2Tarstones()"', template)
        self.assertIn("filterMs2Tarstones('melee')", template)
        self.assertIn("filterMs2Tarstones('sidearm')", template)
        self.assertIn("filterMs2Tarstones('support')", template)

    def test_shared_navigation_is_one_stable_non_wrapping_row(self):
        navigation = (
            ROOT / "questlog_web/templates/questlog_web/partials/ms2_nav.html"
        ).read_text(encoding="utf-8")

        self.assertIn('data-ms2-primary-nav', navigation)
        self.assertIn('overflow-x-auto', navigation)
        self.assertIn('min-w-max', navigation)
        self.assertNotIn('flex flex-wrap gap-2', navigation)

    def test_build_routes_resolve(self):
        builder = reverse("questlog_web_soulslike_builder")
        legacy_builder = reverse("questlog_web_ms2_builder_legacy")
        builds = reverse("questlog_web_ms2_builds")
        detail = reverse("questlog_web_ms2_build_detail", args=("shared",))

        self.assertEqual(builder, "/soulslike/builder/")
        self.assertEqual(legacy_builder, "/soulslike/mortal-shell-2/builder/")
        self.assertEqual(builds, "/soulslike/mortal-shell-2/builds/")
        self.assertEqual(detail, "/soulslike/mortal-shell-2/builds/shared/")
        self.assertIs(resolve(builder).func, views_pages.soulslike_builder)
        self.assertIs(
            resolve(legacy_builder).func,
            views_pages.mortal_shell_2_builder_legacy_redirect,
        )
        self.assertIs(resolve(builds).func, views_pages.mortal_shell_2_my_builds)
        self.assertIs(resolve(detail).func, views_pages.mortal_shell_2_build_detail)

        response = self.client.get(
            f"{legacy_builder}?weapon=Axatana", secure=True,
        )
        self.assertEqual(response.status_code, 301)
        self.assertEqual(
            response["Location"],
            "/soulslike/builder/?weapon=Axatana&game=mortal_shell_2",
        )

    def test_builder_uses_the_shared_soulslike_builder_contract(self):
        template = (
            ROOT
            / "questlog_web/templates/questlog_web/mortal_shell_2_builder.html"
        ).read_text(encoding="utf-8")
        main_builder = (
            ROOT / "questlog_web/templates/questlog_web/soulslike_builder.html"
        ).read_text(encoding="utf-8")

        self.assertIn(
            '{% extends "questlog_web/soulslike_builder.html" %}', template,
        )
        self.assertIn('{% block game_builder_panel %}', template)
        self.assertIn('class="sl-panel"', template)
        self.assertIn('data-ms2-column="character"', main_builder)
        self.assertIn('data-ms2-column="equipment"', main_builder)
        self.assertIn('data-ms2-column="summary"', main_builder)
        self.assertIn('data-ms2-equip-tab="armament"', template)
        self.assertIn('id="ms2-shell-profile"', template)
        self.assertIn('data-shell-upgrade-level', template)
        self.assertIn('selectedShellUpgrades', template)
        self.assertIn('Assign Shell Points', template)
        self.assertIn('Glimpses unlock Bond rows only', template)
        self.assertIn('They do not give you Shell Points', template)
        self.assertIn('How it works:', template)
        self.assertIn('Tracked in Combat Snapshot', template)
        self.assertIn('Tarstone build impact', template)
        self.assertIn('id="ms2-shell-point-bar"', template)
        self.assertIn('Combat Snapshot', template)
        self.assertIn("metric.label+' multiplier'", template)
        self.assertIn('Share With QuestLog', template)
        self.assertIn('data.tarstoneSlots', template)
        self.assertIn('id="primary-tarstone-slots"', template)
        self.assertIn('id="support-tarstone-slots"', template)
        self.assertIn('data-ms2-combobox-placeholder="Choose or search shells', template)
        self.assertIn('data-ms2-combobox-placeholder="Choose or search weapons', template)
        self.assertIn('function enhanceEquipmentSelect(', template)
        self.assertIn("enhanceEquipmentSelect(select,label.replace(' slot',' Tarstones'))", template)
        self.assertIn("wrapper.classList.toggle('open-up'", template)
        self.assertNotIn('Share publicly', template)
        self.assertIn("data.shellRoster.averageHealth", template)
        self.assertIn("questlog_web_ms2_build_detail", main_builder)
        self.assertIn("game=mortal_shell_2", main_builder)
        self.assertIn(
            'Mortal Shell II <i class="fas fa-check text-red-500',
            main_builder,
        )
        self.assertNotIn(
            'Mortal Shell II <i class="fas fa-arrow-right',
            main_builder,
        )
        self.assertNotIn('<main class=', template)
        self.assertNotIn('id="ms2-game-selector"', template)

        boss_template = (
            ROOT
            / "questlog_web/templates/questlog_web/mortal_shell_2_bosses.html"
        ).read_text(encoding="utf-8")
        self.assertIn("url 'questlog_web_soulslike_builder'", boss_template)
        self.assertIn("game=mortal_shell_2", boss_template)
        self.assertNotIn(
            "url 'questlog_web_soulslike_mortal_shell_2' %}\" class=\"mt-4",
            boss_template,
        )

    def test_builder_accepts_partial_loadouts_and_rejects_bad_compatibility(self):
        references = {
            "shells": [{"source_id": "Eredrim"}],
            "weapons": [{
                "source_id": "Axatana",
                "kind": "melee",
                "compatible_upgrades": [
                    {"source_id": "Melee_One", "category": "melee", "color": "blue"},
                    {"source_id": "Melee_Two", "category": "melee", "color": "blue"},
                    {"source_id": "Melee_Three", "category": "melee", "color": "purple"},
                    {"source_id": "Melee_Four", "category": "melee", "color": "red"},
                ],
            }],
            "support_tarstones": [
                {"source_id": f"Support_{index}", "max_level": 3}
                for index in range(1, 6)
            ],
        }
        with patch(
            "app.questlog_web.mortal_shell_2_builds.build_reference_data",
            return_value=references,
        ):
            partial = normalize_snapshot({"name": "First pass"})
            self.assertEqual(partial["name"], "First pass")
            self.assertEqual(partial["primary_weapon_id"], "")
            valid = normalize_snapshot({
                "primary_weapon_id": "Axatana",
                "primary_weapon_level": 99,
                "primary_tarstone_ids": ["Melee_One"],
            })
            self.assertEqual(valid["primary_weapon_level"], 20)
            self.assertEqual(valid["primary_tarstone_ids"], ["Melee_One"])
            self.assertEqual(valid["primary_tarstone_levels"], {"Melee_One": 1})
            with self.assertRaisesMessage(ValueError, "one blue"):
                normalize_snapshot({
                    "primary_weapon_id": "Axatana",
                    "primary_tarstone_ids": ["Melee_One", "Melee_Two"],
                })
            with self.assertRaisesMessage(ValueError, "four Support"):
                normalize_snapshot({
                    "support_tarstone_ids": [
                        "Support_1", "Support_2", "Support_3",
                        "Support_4", "Support_5",
                    ],
                })
            with self.assertRaisesMessage(ValueError, "does not work"):
                normalize_snapshot({
                    "primary_weapon_id": "Axatana",
                    "primary_tarstone_ids": ["Wrong_Stone"],
                })

    def test_saved_build_calculations_use_the_exact_snapshot(self):
        references = {
            "shells": [{
                "source_id": "Eredrim",
                "name": "Eredrim",
                "shell_health": 110,
                "resistance_average": 7.5,
                "combat_values": {"ability_energy_cost": 60},
                "upgrade_count": 12,
            }],
            "weapons": [{
                "source_id": "Axatana",
                "name": "Axatana",
                "kind": "melee",
                "enabled_metrics": [{
                    "label": "Damage",
                    "display_mode": "multiplier",
                    "display_levels": [1 + (level / 20) for level in range(21)],
                    "suffix": "×",
                }],
                "compatible_upgrades": [{
                    "source_id": "Melee_One", "name": "Melee One",
                }],
            }],
            "support_tarstones": [],
        }
        with patch(
            "app.questlog_web.mortal_shell_2_builds.build_reference_data",
            return_value=references,
        ):
            loadout = present_snapshot({
                "name": "Exact revision",
                "shell_id": "Eredrim",
                "primary_weapon_id": "Axatana",
                "primary_weapon_level": 10,
                "primary_tarstone_ids": ["Melee_One"],
            })

        self.assertEqual(loadout["primary"]["metrics"][0]["value"], 1.5)
        self.assertEqual(loadout["calculations"]["invested_levels"], 10)
        self.assertEqual(loadout["calculations"]["possible_levels"], 20)
        self.assertEqual(loadout["calculations"]["equipped_tarstones"], 1)
        self.assertEqual(loadout["calculations"]["compatible_options"], 1)
        self.assertEqual(loadout["calculations"]["completeness"], 80)
        self.assertEqual(loadout["calculations"]["shell_health"], 110)
        self.assertEqual(loadout["calculations"]["shell_resistance_average"], 7.5)
        self.assertEqual(loadout["calculations"]["shell_ability_energy"], 60)
        self.assertEqual(loadout["calculations"]["shell_upgrade_options"], 12)

    def test_build_revision_changes_are_player_facing(self):
        changes = compare_snapshots(
            {"shell_id": "Eredrim", "primary_weapon_level": 3},
            {"shell_id": "Tiel", "primary_weapon_level": 7},
        )
        self.assertEqual(
            [row["label"] for row in changes],
            ["Shell", "Primary weapon level"],
        )

    def test_shell_and_tarstone_adapters_preserve_source_records(self):
        release = {"steam_build_id": STEAM_BUILD_ID}
        payloads = {
            "datasets/shellmemories.json": {
                "steam_build_id": STEAM_BUILD_ID,
                "row_count": 1,
                "rows": [{"fields": {
                    "ShellName": {"TagName": "CharacterId.Player.Shell.Eredrim"},
                    "Cost": 500,
                    "Reward": 1000,
                }}],
            },
            "datasets/tarstones_melee.json": {
                "steam_build_id": STEAM_BUILD_ID,
                "source_table": "DT_Tarstones_Melee",
                "row_count": 1,
                "rows": [{
                    "row_id": "Melee_InflictPerforation",
                    "fields": {
                        "DisplayName": "Sapper's Stone",
                        "Description": "Melee attacks inflict <Perforation>Perforation</>",
                    },
                }],
            },
            "datasets/tarstones_sidearm.json": {
                "steam_build_id": STEAM_BUILD_ID, "row_count": 0, "rows": [],
            },
            "datasets/tarstones_support.json": {
                "steam_build_id": STEAM_BUILD_ID, "row_count": 0, "rows": [],
            },
        }
        with patch(
            "app.questlog_web.mortal_shell_2_reference.load_release_artifact_json",
            side_effect=lambda path, release=None: payloads[path],
        ):
            self.assertEqual(shell_reference_rows(release), [{
                "source_id": "Eredrim",
                "name": "Eredrim",
                "gameplay_tag": "CharacterId.Player.Shell.Eredrim",
                "memory_count": 1,
                "total_memory_cost": 500,
                "total_memory_reward": 1000,
                "uses_source_label": True,
            }])
            self.assertEqual(tarstone_reference_rows(release), [{
                "source_id": "Melee_InflictPerforation",
                "asset_id": "",
                "name": "Sapper's Stone",
                "description": "Melee attacks inflict Perforation",
                "category": "melee",
                "slot": "weapon",
                "color": "blue",
                "max_level": 1,
                "levels": [],
                "has_exact_values": False,
                "impact_keys": [],
                "source_table": "DT_Tarstones_Melee",
                "uses_source_label": False,
            }])

    def test_tarstones_expose_scoped_build_impacts_from_exact_values(self):
        stones = tarstone_reference_rows(active_release())
        by_name = {row["name"]: row for row in stones}

        deadman = by_name["Deadman's Stone"]["levels"][2]
        self.assertEqual(deadman["effect"], "Melee attacks have 18% Critical Chance")
        self.assertEqual(deadman["metrics"][0]["impact_key"], "critical")

        devout = by_name["Devout Stone"]["levels"][2]
        self.assertEqual(devout["effect"], "Generates 28 Resolve")
        self.assertEqual(devout["metrics"][0]["impact_key"], "resolve")

        bulwark = by_name["Bulwark Stone"]["levels"][2]
        self.assertIn("70% Damage Reduction", bulwark["effect"])
        self.assertIn("defense", by_name["Bulwark Stone"]["impact_keys"])
        reduction = next(
            metric for metric in bulwark["metrics"]
            if metric["label"] == "Damage reduction"
        )
        self.assertEqual(reduction["display"], "70%")

        gloom = by_name["Gloombound Stone"]["levels"][0]
        bonus = next(
            metric for metric in gloom["metrics"]
            if metric["label"] == "Gloom bonus"
        )
        self.assertEqual(bonus["display"], "30%")
        self.assertEqual(bonus["impact_key"], "economy")

    def test_shell_reference_includes_combat_stats_and_upgrade_paths(self):
        release = {"steam_build_id": STEAM_BUILD_ID}
        payloads = {
            "datasets/shellmemories.json": {
                "steam_build_id": STEAM_BUILD_ID,
                "row_count": 1,
                "rows": [{"fields": {
                    "ShellName": {
                        "TagName": "CharacterId.Player.Shell.Eredrim.Default",
                    },
                    "Cost": 500,
                    "Reward": 1000,
                }}],
            },
            "datasets/attributes_shell_eredrim.json": {
                "rows": [
                    {"row_id": "SpartaHealthSet.MaxShellHealth", "fields": {"BaseValue": 110}},
                    {"row_id": "SpartaHealthSet.FrostResistance", "fields": {"BaseValue": 7}},
                    {"row_id": "SpartaHealthSet.ShockResistance", "fields": {"BaseValue": 7}},
                    {"row_id": "SpartaHealthSet.CurseResistance", "fields": {"BaseValue": 6}},
                    {"row_id": "SpartaHealthSet.BleedResistance", "fields": {"BaseValue": 10}},
                    {"row_id": "ShellAbilityAttributeSet.PrimaryEnergyCost", "fields": {"BaseValue": 60}},
                    {"row_id": "ShellAbilityAttributeSet.DamageReduction", "fields": {"BaseValue": 0.25}},
                ],
            },
            "datasets/upgradepool_eredrim.json": {
                "rows": [{
                    "row_id": "Eredrim_1",
                    "fields": {"ItemClass": {"AssetPath": {
                        "AssetName": "ID_Eredrim_Alacrity_C",
                    }}},
                }, {
                    "row_id": "Eredrim_Tier_1",
                    "fields": {"ItemClass": {"AssetPath": {
                        "AssetName": "ID_Eredrim_Tier_1_C",
                    }}},
                }],
            },
        }
        with patch(
            "app.questlog_web.mortal_shell_2_reference.load_release_artifact_json",
            side_effect=lambda path, release=None: payloads.get(path, {}),
        ):
            shell = shell_reference_rows(release)[0]

        self.assertEqual(shell["shell_health"], 110)
        self.assertEqual(shell["resistance_average"], 7.5)
        self.assertEqual(shell["upgrade_count"], 1)
        self.assertEqual(shell["upgrades"][0]["source_id"], "ID_Eredrim_Alacrity")
        self.assertEqual(shell["upgrades"][0]["name"], "Alacrity")
        self.assertIn({
            "key": "damage_reduction",
            "label": "Damage reduction",
            "value": 0.25,
            "display": "25%",
            "mode": "ratio",
        }, shell["combat_stats"])

    def test_shell_upgrades_are_validated_and_change_supported_totals(self):
        references = {
            "shells": [{
                "source_id": "Gragu",
                "name": "Gragu",
                "shell_health": 120,
                "resistance_average": 8,
                "combat_values": {
                    "ability_energy_cost": 60,
                    "ability_damage": 100,
                },
                "upgrade_count": 1,
                "shell_point_capacity": 40,
                "upgrades": [{
                    "source_id": "ID_Gragu_Escalation",
                    "name": "Escalation",
                    "description": "Improves Staggering Blow.",
                    "max_level": 3,
                    "bond_tier": 1,
                    "levels": [{
                        "level": 1,
                        "effect": "Staggering Blow deals 1.5\u00d7 damage",
                        "metrics": [{
                            "tag": "UpgradeStat.Shell.Ability.Damage",
                            "label": "Damage",
                            "value": 1.5,
                            "display": "1.5\u00d7",
                            "calculation_key": "ability_damage",
                        }],
                    }, {
                        "level": 2,
                        "effect": "Staggering Blow deals 1.65\u00d7 damage",
                        "metrics": [{
                            "tag": "UpgradeStat.Shell.Ability.Damage",
                            "label": "Damage",
                            "value": 1.65,
                            "display": "1.65\u00d7",
                            "calculation_key": "ability_damage",
                        }],
                    }],
                }],
            }],
            "weapons": [],
            "support_tarstones": [],
            "shell_progression": {
                "max_glimpses": 27,
                "tier_thresholds": [1, 5, 15, 27],
            },
        }
        with patch(
            "app.questlog_web.mortal_shell_2_builds.build_reference_data",
            return_value=references,
        ):
            snapshot = normalize_snapshot({
                "shell_id": "Gragu",
                "shell_upgrade_levels": ["ID_Gragu_Escalation:2"],
            })
            loadout = present_snapshot(snapshot)
            with self.assertRaisesMessage(ValueError, "does not belong"):
                normalize_snapshot({
                    "shell_id": "Gragu",
                    "shell_upgrade_levels": ["ID_Tiel_Escalation:2"],
                })

        self.assertEqual(
            snapshot["shell_upgrade_levels"],
            {"ID_Gragu_Escalation": 2},
        )
        self.assertEqual(loadout["calculations"]["shell_ability_damage"], 165)
        self.assertEqual(loadout["calculations"]["shell_upgrades_selected"], 1)
        self.assertEqual(loadout["calculations"]["shell_points_assigned"], 2)
        self.assertEqual(loadout["calculations"]["shell_point_capacity"], 40)
        self.assertEqual(loadout["calculations"]["shell_points_remaining"], 38)
        self.assertEqual(loadout["calculations"]["shell_bond_tier"], 1)
        self.assertEqual(loadout["calculations"]["shell_glimpses_invested"], 1)

    def test_glimpse_bonding_and_shell_point_capacity_are_separate(self):
        shells = shell_reference_rows(active_release())

        self.assertEqual(SHELL_MAX_GLIMPSES, 27)
        self.assertEqual(SHELL_BOND_TIER_THRESHOLDS, (1, 5, 15, 27))
        self.assertTrue(shells)
        self.assertTrue(all(row["upgrade_count"] == 12 for row in shells))
        self.assertEqual({
            row["source_id"]: row["shell_point_capacity"] for row in shells
        }, {
            "Eredrim": 42, "Genessa": 44, "Gragu": 40,
            "KnightLady": 44, "Necrophage": 42, "Smert": 42,
            "Thorn": 40, "Tiel": 40,
        })
        self.assertTrue(all(
            [upgrade["bond_tier"] for upgrade in row["upgrades"]]
            == [1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4]
            for row in shells
        ))
        first_shell = shells[0]
        all_paths = normalize_snapshot({
            "shell_id": first_shell["source_id"],
            "shell_bond_tier": 4,
            "shell_upgrade_levels": [
                f"{upgrade['source_id']}:1"
                for upgrade in first_shell["upgrades"]
            ],
        })
        self.assertEqual(len(all_paths["shell_upgrade_levels"]), 12)
        self.assertEqual(sum(all_paths["shell_upgrade_levels"].values()), 12)
        self.assertEqual(all_paths["shell_glimpses_invested"], 27)

        references = {
            "shells": [{
                "source_id": "Gragu",
                "name": "Gragu",
                "shell_point_capacity": 3,
                "upgrades": [
                    {"source_id": "Upgrade_A", "max_level": 3, "bond_tier": 1},
                    {"source_id": "Upgrade_B", "max_level": 3, "bond_tier": 2},
                ],
            }],
            "weapons": [],
            "support_tarstones": [],
            "shell_progression": {
                "max_glimpses": 27,
                "tier_thresholds": [1, 5, 15, 27],
            },
        }
        with patch(
            "app.questlog_web.mortal_shell_2_builds.build_reference_data",
            return_value=references,
        ):
            with self.assertRaisesMessage(ValueError, "3 Shell Points"):
                normalize_snapshot({
                    "shell_id": "Gragu",
                    "shell_bond_tier": 2,
                    "shell_upgrade_levels": ["Upgrade_A:2", "Upgrade_B:2"],
                })
            with self.assertRaisesMessage(ValueError, "requires Bond Tier 2"):
                normalize_snapshot({
                    "shell_id": "Gragu",
                    "shell_bond_tier": 1,
                    "shell_upgrade_levels": ["Upgrade_B:1"],
                })

    def test_shell_upgrade_values_follow_extracted_display_rules(self):
        shells = shell_reference_rows(active_release())
        by_shell = {row["name"]: row for row in shells}

        eredrim = by_shell["Eredrim"]
        self.assertEqual(eredrim["resistance_average"], 7.5)
        self.assertEqual(
            {row["key"]: row["value"] for row in eredrim["resistances"]}["frost"],
            7,
        )
        apathy = next(
            row for row in eredrim["upgrades"] if row["name"] == "Apathy"
        )
        self.assertEqual(apathy["levels"][0]["effect"], "Eredrim has 50% Frost mitigation")
        self.assertEqual(apathy["levels"][0]["metrics"][0]["display"], "50%")
        self.assertEqual(apathy["levels"][1]["metrics"][0]["display"], "100%")
        self.assertEqual(apathy["levels"][2]["effect"], "Eredrim deals 200% damage to Frozen enemies")

        oppression = next(
            row for row in eredrim["upgrades"] if row["name"] == "Oppression"
        )
        self.assertIn("costs 20 more Resolve", oppression["levels"][2]["effect"])
        self.assertNotIn("--", oppression["levels"][2]["effect"])

        gragu = by_shell["Gragu"]
        harvest = next(
            row for row in gragu["upgrades"] if row["name"] == "Harvest"
        )
        self.assertIn("up to 1 time", harvest["levels"][1]["effect"])
        self.assertIn("up to 5 times", harvest["levels"][3]["effect"])

        knight = by_shell["Knight Lady"]
        biohunter = next(
            row for row in knight["upgrades"] if row["name"] == "Biohunter"
        )
        self.assertIn("0.5% permanent damage increase", biohunter["levels"][0]["effect"])
        self.assertIn("up to 15%", biohunter["levels"][0]["effect"])

        all_effects = [
            level["effect"]
            for shell in shells
            for upgrade in shell["upgrades"]
            for level in upgrade["levels"]
        ]
        self.assertEqual(sum(len(shell["upgrades"]) for shell in shells), 96)
        self.assertFalse(any("{" in effect or "--" in effect for effect in all_effects))

    def test_status_mitigation_is_separate_from_base_resistance(self):
        snapshot = normalize_snapshot({
            "shell_id": "Eredrim",
            "shell_upgrade_levels": ["ID_Eredrim_Apathy:1"],
        })
        loadout = present_snapshot(snapshot)

        self.assertEqual(loadout["calculations"]["shell_resistance_average"], 7.5)
        self.assertEqual(
            loadout["calculations"]["shell_status_mitigations"],
            [{
                "key": "frost",
                "label": "Frost",
                "value": 0.5,
                "display": "50%",
            }],
        )

        immune_snapshot = normalize_snapshot({
            "shell_id": "Eredrim",
            "shell_upgrade_levels": ["ID_Eredrim_Apathy:2"],
        })
        immune = present_snapshot(immune_snapshot)
        self.assertEqual(
            immune["calculations"]["shell_status_mitigations"][0]["display"],
            "100%",
        )

    def test_direct_shell_damage_defense_and_cooldown_upgrades_change_totals(self):
        anguish = present_snapshot(normalize_snapshot({
            "shell_id": "Eredrim",
            "shell_upgrade_levels": ["ID_Eredrim_Anguish:1"],
        }))["calculations"]
        self.assertEqual(anguish["shell_base_ability_damage"], 50)
        self.assertEqual(anguish["shell_ability_damage"], 75)

        fortress = present_snapshot(normalize_snapshot({
            "shell_id": "KnightLady",
            "shell_upgrade_levels": ["ID_Proxima_Fortress:4"],
        }))["calculations"]
        self.assertEqual(fortress["shell_base_damage_reduction"], 0.5)
        self.assertAlmostEqual(fortress["shell_damage_reduction"], 0.665)

        furnace = present_snapshot(normalize_snapshot({
            "shell_id": "Necrophage",
            "shell_upgrade_levels": ["ID_Lazlo_Furnace:2"],
        }))["calculations"]
        self.assertAlmostEqual(furnace["shell_base_damage_reduction"], 0.1)
        self.assertAlmostEqual(furnace["shell_damage_reduction"], 0.2)

        synthesis = present_snapshot(normalize_snapshot({
            "shell_id": "Thorn",
            "shell_upgrade_levels": ["ID_Sariel_Synthesis:3"],
        }))["calculations"]
        self.assertEqual(synthesis["shell_base_ability_cooldown"], 3)
        self.assertAlmostEqual(synthesis["shell_ability_cooldown"], 1.8, places=6)

    def test_hub_is_player_facing_and_connects_the_live_tools(self):
        source = TEMPLATE.read_text(encoding="utf-8")

        self.assertIn("Your shell. Your weapons. Every fight.", source)
        self.assertIn("Weapon lab", source)
        self.assertIn("Boss walls", source)
        self.assertIn("Build intelligence", source)
        self.assertIn("Build first, then start", source)
        self.assertIn("Every run begins with a saved build", source)
        self.assertIn("Open builder", source)
        self.assertNotIn("Already mapped", source)
        self.assertNotIn("Steam build", source)
        self.assertNotIn("normalized", source.lower())
        self.assertNotIn("source authority", source.lower())
        self.assertNotIn("release gate", source.lower())
        self.assertNotIn("version-pinned", source.lower())
        self.assertNotIn("The first player tools are live", source)

    def test_mortal_shell_journeys_use_their_own_storage_identity(self):
        self.assertEqual(
            _normalize_session_game("mortal_shell_2", "vanilla"),
            ("mortal_shell_2", "retail"),
        )
        row = {"game": "mortal_shell_2", "game_mode": "retail"}
        self.assertEqual(_run_game_key(row), "mortal_shell_2")
        self.assertEqual(_run_mode(row), "retail")
        self.assertEqual(_game_label(row), "Mortal Shell II")

    def test_boss_api_does_not_fall_back_to_elden_ring(self):
        request = RequestFactory().get(
            "/api/soulslike/bosses/",
            {"game": "mortal_shell_2", "mode": "retail"},
        )
        with patch(
            "app.questlog_web.mortal_shell_2_releases.mortal_shell_2_boss_registry",
            return_value=[],
        ):
            response = views_pages.api_sl_boss_registry(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["game"], "mortal_shell_2")
        self.assertEqual(payload["mode"], "retail")
        self.assertEqual(payload["bosses"], [])

    def test_boss_registry_preserves_source_identity_and_tier(self):
        release = {"steam_build_id": STEAM_BUILD_ID}
        payloads = {
            "datasets/bossspawntypes.json": {
                "steam_build_id": STEAM_BUILD_ID,
                "source_table": "DT_BossSpawnTypes",
                "row_count": 1,
                "rows": [{
                    "row_id": "TarGolemBase",
                    "fields": {
                        "EnemyName": "Tar Golem",
                        "GloomOnDeath": 2500,
                        "GoldOnDeath": 0,
                        "ItemDropTable": [],
                    },
                }],
            },
            "datasets/minibossspawntypes.json": {
                "steam_build_id": STEAM_BUILD_ID,
                "source_table": "DT_MiniBossSpawnTypes",
                "row_count": 1,
                "rows": [{
                    "row_id": "Sicario",
                    "fields": {
                        "EnemyName": "Sicario Miniboss",
                        "GloomOnDeath": 1200,
                        "GoldOnDeath": 5,
                        "ItemDropTable": ["SicarioDrop"],
                    },
                }],
            },
            "datasets/attributes_targolem.json": {
                "rows": [
                    {"row_id": "SpartaHealthSet.MaxHealth", "fields": {"BaseValue": 2100}},
                    {"row_id": "SpartaHealthSet.MaxPoise", "fields": {"BaseValue": 125}},
                    {"row_id": "SpartaHealthSet.MaxBreakResistance", "fields": {"BaseValue": 175}},
                    {"row_id": "SpartaHealthSet.BleedResistance", "fields": {"BaseValue": 20}},
                    {"row_id": "SpartaHealthSet.FrostResistance", "fields": {"BaseValue": 17}},
                    {"row_id": "SpartaHealthSet.ShockResistance", "fields": {"BaseValue": 12}},
                    {"row_id": "SpartaHealthSet.CurseResistance", "fields": {"BaseValue": 15}},
                ],
            },
            "datasets/attributes_sicariominiboss.json": {
                "rows": [
                    {"row_id": "SpartaHealthSet.MaxHealth", "fields": {"BaseValue": 3200}},
                    {"row_id": "SpartaHealthSet.MaxPoise", "fields": {"BaseValue": 180}},
                    {"row_id": "SpartaHealthSet.MaxBreakResistance", "fields": {"BaseValue": 150}},
                    {"row_id": "SpartaHealthSet.BleedResistance", "fields": {"BaseValue": 22}},
                    {"row_id": "SpartaHealthSet.FrostResistance", "fields": {"BaseValue": 12}},
                    {"row_id": "SpartaHealthSet.ShockResistance", "fields": {"BaseValue": 8}},
                    {"row_id": "SpartaHealthSet.CurseResistance", "fields": {"BaseValue": 12}},
                ],
            },
        }
        with patch(
            "app.questlog_web.mortal_shell_2_releases.active_release",
            return_value=release,
        ), patch(
            "app.questlog_web.mortal_shell_2_releases.load_release_artifact_json",
            side_effect=lambda path, release=None: payloads[path],
        ):
            self.assertEqual(mortal_shell_2_boss_registry(), [{
                "key": "ms2:boss:TarGolemBase",
                "name": "Orrem, the Discarded Golem",
                "location": "",
                "region": "",
                "tier": "Boss",
                "source_id": "TarGolemBase",
                "source_table": "DT_BossSpawnTypes",
                "coverage": "source_identity",
                "gloom_reward": 2500,
                "gloom_reward_display": "2,500",
                "gold_reward": 0,
                "gold_reward_display": "0",
                "drop_count": 0,
                "combat_profile_available": True,
                "health": 2100.0,
                "health_display": "2,100",
                "poise": 125.0,
                "poise_display": "125",
                "break_resistance": 175.0,
                "break_resistance_display": "175",
                "parry_resistance": None,
                "parry_resistance_display": "-",
                "resistances": [
                    {"key": "bleed", "label": "Bleed", "value": 20.0, "display": "20"},
                    {"key": "frost", "label": "Frost", "value": 17.0, "display": "17"},
                    {"key": "shock", "label": "Shock", "value": 12.0, "display": "12"},
                    {"key": "curse", "label": "Curse", "value": 15.0, "display": "15"},
                ],
                "lowest_resistance": {"key": "shock", "label": "Shock", "value": 12.0, "display": "12"},
                "stasis_weakness": None,
                "stasis_weakness_display": "-",
                "stone_stun_time": None,
                "stone_stun_time_display": "-",
            }, {
                "key": "ms2:miniboss:Sicario",
                "name": "Sicario Miniboss",
                "location": "",
                "region": "",
                "tier": "Miniboss",
                "source_id": "Sicario",
                "source_table": "DT_MiniBossSpawnTypes",
                "coverage": "source_identity",
                "gloom_reward": 1200,
                "gloom_reward_display": "1,200",
                "gold_reward": 5,
                "gold_reward_display": "5",
                "drop_count": 1,
                "combat_profile_available": True,
                "health": 3200.0,
                "health_display": "3,200",
                "poise": 180.0,
                "poise_display": "180",
                "break_resistance": 150.0,
                "break_resistance_display": "150",
                "parry_resistance": None,
                "parry_resistance_display": "-",
                "resistances": [
                    {"key": "bleed", "label": "Bleed", "value": 22.0, "display": "22"},
                    {"key": "frost", "label": "Frost", "value": 12.0, "display": "12"},
                    {"key": "shock", "label": "Shock", "value": 8.0, "display": "8"},
                    {"key": "curse", "label": "Curse", "value": 12.0, "display": "12"},
                ],
                "lowest_resistance": {"key": "shock", "label": "Shock", "value": 8.0, "display": "8"},
                "stasis_weakness": None,
                "stasis_weakness_display": "-",
                "stone_stun_time": None,
                "stone_stun_time_display": "-",
            }])

    def test_shipped_boss_data_resolves_reported_names_and_zmee_profile(self):
        encounters = {
            row["source_id"]: row for row in mortal_shell_2_boss_registry()
        }

        self.assertEqual(encounters["FinalBoss"]["name"], "Zmey, the Unbidden")
        self.assertEqual(encounters["HeadBoss"]["name"], "The Lost Child")
        self.assertEqual(encounters["RoyalGuard"]["name"], "Zmee, the Royal Guard")
        self.assertTrue(encounters["RoyalGuard"]["combat_profile_available"])
        self.assertEqual(encounters["RoyalGuard"]["health"], 1750.0)
        self.assertEqual(encounters["RoyalGuard"]["poise"], 200.0)

    def test_boss_page_exposes_rewards_filters_and_personal_evidence(self):
        source = (
            Path(__file__).parent
            / "questlog_web/templates/questlog_web/mortal_shell_2_bosses.html"
        ).read_text(encoding="utf-8")

        self.assertIn("Know the fight. Track the wall.", source)
        self.assertIn("Gloom reward", source)
        self.assertIn("Lowest resistance", source)
        self.assertIn("Break resistance", source)
        self.assertIn("Open full boss analysis", source)
        self.assertIn("data-filter=\"tracked\"", source)
        self.assertIn("data-csp-click=\"filterMs2Bosses('boss')\"", source)
        self.assertIn("data-csp-click=\"filterMs2Bosses('miniboss')\"", source)
        self.assertIn("data-csp-input=\"filterMs2Bosses()\"", source)
        self.assertIn("Build change detected", source)
        self.assertNotIn("Locations are coming next", source)

    def test_active_release_requires_exact_identity_and_verified_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            release_id = f"{STEAM_BUILD_ID}-fixture"
            release_dir = root / "releases" / release_id
            release_dir.mkdir(parents=True)
            (root / "active.json").write_text(
                json.dumps({"release_id": release_id}), encoding="utf-8",
            )
            metadata = {
                "release_id": release_id,
                "steam_build_id": STEAM_BUILD_ID,
                "internal_build_id": INTERNAL_BUILD_ID,
                "manifest_verified": True,
            }
            (release_dir / "release.json").write_text(
                json.dumps(metadata), encoding="utf-8",
            )

            with override_settings(MORTAL_SHELL_2_RELEASE_ROOT=root):
                self.assertEqual(active_release()["release_id"], release_id)
                self.assertFalse(integration_status()["reference_ready"])
                metadata["reference_status"] = "ready"
                (release_dir / "release.json").write_text(
                    json.dumps(metadata), encoding="utf-8",
                )
                self.assertTrue(integration_status()["reference_ready"])
                metadata["manifest_verified"] = False
                (release_dir / "release.json").write_text(
                    json.dumps(metadata), encoding="utf-8",
                )
                self.assertIsNone(active_release())

    def test_importer_verifies_and_stages_the_normalized_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self._write_release_fixture(root)
            runtime = root / "runtime"
            with override_settings(MORTAL_SHELL_2_RELEASE_ROOT=runtime):
                call_command(
                    "import_mortal_shell_2_release", source, "--activate",
                    verbosity=0,
                )
                release = active_release()
                self.assertIsNotNone(release)
                self.assertEqual(release["reference_status"], "staged")
                self.assertEqual(
                    release["dataset_summary"],
                    {"file_count": 2, "json_file_count": 2, "row_count": 2},
                )
                self.assertFalse(integration_status()["reference_ready"])
                self.assertTrue(integration_status()["reference_index_ready"])
                self.assertEqual(reference_catalog(), [{
                    "dataset": "ms2_weapon_progression",
                    "relative_path": "datasets/weapon_progression/weapon_progression.json",
                    "row_count": 1,
                    "schema_version": 1,
                    "source_file": "",
                    "source_table": "DT_WeaponProgression",
                }, {
                    "dataset": "shopitems",
                    "relative_path": "datasets/shopitems.json",
                    "row_count": 1,
                    "schema_version": 1,
                    "source_file": "fixture",
                    "source_table": "DT_ShopItems",
                }])
                self.assertEqual(weapon_reference_rows(), [{
                    "calculation_ready": False,
                    "enabled_metrics": [{
                        "display_level_0": 0.0,
                        "display_level_max": 20.0,
                        "display_levels": [float(level) for level in range(21)],
                        "display_mode": "multiplier",
                        "key": "DamageMultiplier",
                        "label": "Damage",
                        "level_0": 0.0,
                        "level_max": 20.0,
                        "levels": [float(level) for level in range(21)],
                        "suffix": "×",
                    }],
                    "field_count": 1,
                    "gameplay_tag": "Weapon.Axatana",
                    "max_level": 20,
                    "missing_metrics": [],
                    "name": "Axatana",
                    "progression_reference": "WeaponProgression_Axatana",
                    "schema_version": 1,
                    "source_id": "Axatana",
                    "source_table": "DT_WeaponProgression",
                    "status": "decoded",
                    "uses_source_label": True,
                }])
                detail = weapon_reference_detail("Axatana")
                self.assertEqual(len(detail["level_rows"]), 21)
                self.assertEqual(detail["level_rows"][0]["metrics"][0]["value"], 0.0)
                self.assertEqual(detail["level_rows"][20]["metrics"][0]["value"], 20.0)
                self.assertEqual(
                    detail["level_rows"][20]["metrics"][0]["display_mode"],
                    "multiplier",
                )
                self.assertIsNone(weapon_reference_detail("NotAWeapon"))

    def test_importer_rejects_a_tampered_artifact(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self._write_release_fixture(root)
            (source / "datasets/shopitems.json").write_text("{}", encoding="utf-8")
            with override_settings(
                MORTAL_SHELL_2_RELEASE_ROOT=root / "runtime",
            ):
                with self.assertRaisesRegex(
                    CommandError, "Manifest (byte length|SHA-256)",
                ):
                    call_command(
                        "import_mortal_shell_2_release", source, verbosity=0,
                    )

    def test_reference_adapter_rechecks_an_installed_artifact(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self._write_release_fixture(root)
            runtime = root / "runtime"
            with override_settings(MORTAL_SHELL_2_RELEASE_ROOT=runtime):
                call_command(
                    "import_mortal_shell_2_release", source, "--activate",
                    verbosity=0,
                )
                release = active_release()
                self.assertEqual(len(weapon_reference_rows()), 1)
                (release["_directory"] / "datasets/weapon_progression/weapon_progression.json").write_text(
                    "{}", encoding="utf-8",
                )
                self.assertEqual(weapon_reference_rows(), [])
