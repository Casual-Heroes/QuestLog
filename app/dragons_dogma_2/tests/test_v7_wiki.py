import json
import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase
from django.urls import NoReverseMatch, reverse

from app.dragons_dogma_2.management.commands.ensure_game_wiki import DDL, UPGRADES
from app.dragons_dogma_2.importer import (
    DD2Authority, _enemy_completeness, build_import_plan,
)
from app.dragons_dogma_2.calculations import (
    active_vocation_status_boost, build_attack_totals, enemy_matchup_payload,
    ordinary_damage, player_stats,
)
from app.dragons_dogma_2.catalog import (
    ARCHIVE_SHA256,
    DD2_ADAPTER,
    GAME_ID,
    MANIFEST_SHA256,
    RELEASE_ID,
    RELEASE_REVISION,
    builder_catalog,
    normalize_build_state,
    present_dd2_entity,
    select_enemy_family_variant,
)
from app.dragons_dogma_2.game_wiki import (
    entity_detail, project_entity, search_entities, stable_route_key,
)
from app.dragons_dogma_2.views import (
    _DD2_MAP_LAYER_LABELS,
    _DD2_UNRESOLVED_MAP_NPC_ID,
    _dd2_enrich_detail_relationships,
    _dd2_enrich_shop,
    _dd2_item_acquisition_routes,
    _dd2_map_url,
    _dd2_map_encounter_index,
    _dd2_map_entity_ids,
    _dd2_npc_page_has_public_facts,
    _dd2_public_map_kind,
    _dd2_world_map_placement_clause,
)
from app.questlog_web.soulslike_database_release import (
    soulslike_database, soulslike_weapon_detail,
)


_AUTHORITY_PATH = os.environ.get("DD2_V7_AUTHORITY_ARCHIVE", "").strip()
AUTHORITY = Path(_AUTHORITY_PATH).expanduser() if _AUTHORITY_PATH else None


class DD2V7AuthorityTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not AUTHORITY or not AUTHORITY.is_file():
            cls.authority = None
            cls.plan = None
            return
        cls.authority = DD2Authority(AUTHORITY)
        cls.plan = build_import_plan(cls.authority)

    @classmethod
    def tearDownClass(cls):
        if cls.authority:
            cls.authority.close()
        super().tearDownClass()

    def require_authority(self):
        if not self.authority:
            self.skipTest("DD2 V7 R7 authority artifact is not mounted")

    def test_dd2_weapon_catalog_uses_shared_database_template(self):
        request = RequestFactory().get(
            "/soulslike/database/dragons-dogma-2/",
            {"category": "weapons", "view": "detailed"},
        )
        request.web_user = None
        catalog = {"steam_build_id": 25290080, "weapons": [{"name": "Test Bow"}]}
        view = soulslike_database.__wrapped__.__wrapped__
        with patch(
            "app.dragons_dogma_2.catalog.builder_catalog", return_value=catalog,
        ), patch(
            "app.questlog_web.soulslike_database_release.render",
        ) as render:
            view(request, game_slug="dragons-dogma-2")
        template = render.call_args.args[1]
        context = render.call_args.args[2]
        self.assertEqual(template, "questlog_web/soulslike_database.html")
        self.assertEqual(context["database_game"], "dragons_dogma_2")
        self.assertEqual(context["database_category"], "weapons")

    def test_dd2_weapon_detail_uses_shared_detail_template_and_real_fields(self):
        request = RequestFactory().get(
            "/soulslike/database/weapons/Test%20Bow/",
            {"game": "dragons_dogma_2"},
        )
        request.web_user = None
        catalog = {
            "steam_build_id": 25290080,
            "weapons": [{
                "id": "dd2:item:1", "name": "Test Bow",
                "description": "A test weapon.", "weight_kg": 2.5,
                "requirement_label": "Archer, Warfarer",
                "enhancement_profile_id": "dd2:enhancement:weapon:1",
                "combat": {
                    "physical_attack": 100, "magick_attack": 20,
                    "knockdown_power": 30,
                },
            }],
            "enhancements": [{
                "id": "dd2:enhancement:weapon:1",
                "steps": [{
                    "rank": 1, "style_id": "battahli",
                    "style_name": "Battahli",
                    "stat_deltas": {
                        "physical_attack": 12, "magick_attack": 4,
                        "knockdown_power": 2,
                    },
                }],
            }],
            "enhancement_styles": [],
        }
        view = soulslike_weapon_detail.__wrapped__.__wrapped__
        with patch(
            "app.dragons_dogma_2.catalog.builder_catalog", return_value=catalog,
        ), patch(
            "app.questlog_web.soulslike_database_release.render",
        ) as render:
            view(request, "Test Bow")
        template = render.call_args.args[1]
        context = render.call_args.args[2]
        self.assertEqual(template, "questlog_web/soulslike_weapon_detail.html")
        self.assertTrue(context["dd2_weapon_detail"])
        self.assertEqual(context["affinity_rows"][0]["physical_attack"], 100)
        self.assertEqual(context["affinity_rows"][1]["physical_attack"], 12)
        self.assertEqual(
            context["affinity_rows"][1]["requirement_label"],
            "Archer, Warfarer",
        )

    def test_release_identity_and_manifest_are_pinned(self):
        self.require_authority()
        self.assertEqual(self.authority.manifest["release_id"], RELEASE_ID)
        self.assertEqual(
            self.authority.manifest["release_revision"], RELEASE_REVISION,
        )
        self.assertEqual(len(self.authority.manifest["files"]), 1239)
        self.assertEqual(self.authority.readiness["blocked"], [])
        self.assertEqual(self.authority.archive_sha256, ARCHIVE_SHA256)
        self.assertEqual(
            self.authority.manifest["release_revision"], RELEASE_REVISION,
        )

    def test_enemy_completeness_receipt_preserves_missing_fields(self):
        coverage = _enemy_completeness([{
            "stable_id": "dd2:enemy_variant:skeleton",
            "entity_type": "enemy_variant", "is_public": False,
            "payload": {"matchup_readiness": {
                "hp": False, "defenses": False, "element_masks": False,
                "locations": True, "status_buildup_thresholds": False,
                "drops": True,
            }},
        }, {
            "stable_id": "dd2:enemy_variant:goblin",
            "entity_type": "enemy_variant", "is_public": False,
            "payload": {"matchup_readiness": {
                "hp": True, "defenses": True, "element_masks": True,
                "locations": True, "status_buildup_thresholds": True,
                "drops": True,
            }},
        }])

        self.assertEqual(coverage["variant_count"], 2)
        self.assertEqual(coverage["ready_variant_counts"]["hp"], 1)
        self.assertEqual(
            coverage["missing_variant_ids"]["hp"],
            ["dd2:enemy_variant:skeleton"],
        )

    def test_normalized_counts_and_master_join_correction(self):
        self.require_authority()
        self.assertEqual(self.plan["counts"]["weapon"], 462)
        self.assertEqual(self.plan["counts"]["armor"], 539)
        self.assertEqual(self.plan["counts"]["ring"], 90)
        self.assertEqual(self.plan["counts"]["enemy"], 96)
        self.assertEqual(self.plan["counts"]["enemy_variant"], 239)
        self.assertEqual(self.plan["counts"]["boss"], 86)
        self.assertEqual(self.plan["counts"]["enhancement"], 466)
        self.assertEqual(self.plan["counts"]["internal_item"], 445)
        self.assertEqual(self.plan["counts"]["enemy_status"], 239)
        self.assertEqual(self.plan["counts"]["status_profile"], 200)
        self.assertEqual(self.plan["counts"]["status_target"], 253)
        self.assertEqual(self.plan["counts"]["level_increment"], 998)
        self.assertEqual(self.plan["counts"]["quest"], 164)
        self.assertEqual(self.plan["counts"]["quest_reward"], 223)
        self.assertEqual(len(self.plan["map_layers"]), 2)
        self.assertEqual(len(self.plan["map_regions"]), 47)
        self.assertEqual(len(self.plan["map_local_layers"]), 226)
        self.assertEqual(len(self.plan["map_placements"]), 37293)
        self.assertEqual(
            sum(row["has_loot"] for row in self.plan["map_placements"]), 869,
        )
        self.assertEqual(
            sum(not row["is_public"] for row in self.plan["map_placements"]), 1,
        )
        item_refs = [
            row for row in self.plan["map_placement_refs"]
            if row["ref_type"] == "item"
        ]
        self.assertEqual(len(item_refs), 992)
        self.assertTrue(all(row["ref_stable_id"].startswith("dd2:item:") for row in item_refs))
        first = self.plan["map_placements"][0]
        self.assertAlmostEqual(first["pixel_x"], first["world_x"] + 4096)
        self.assertAlmostEqual(first["pixel_y"], first["world_z"] + 4096)
        self.assertEqual(self.plan["counts"]["npc"], 1706)
        self.assertEqual(self.plan["counts"]["npc_schedule"], 5010)
        self.assertEqual(self.plan["counts"]["affinity_action"], 44)
        self.assertEqual(self.plan["counts"]["pawn_badge"], 59)
        self.assertEqual(self.plan["counts"]["merchant"], 51)
        self.assertEqual(self.plan["counts"]["internal_shop_table"], 45)
        self.assertEqual(self.plan["counts"]["tutorial"], 138)
        self.assertEqual(self.plan["counts"]["loading_tip"], 357)
        self.assertEqual(self.plan["counts"]["pawn_inclination"], 4)
        self.assertEqual(self.plan["counts"]["pawn_specialization"], 9)
        self.assertEqual(self.plan["counts"]["pawn_generation_rule"], 16)
        self.assertEqual(self.plan["counts"]["pawn_runtime_catalog"], 8)
        self.assertEqual(
            {row["item_id"] for row in self.plan["excluded_source_records"]},
            {1014, 2008},
        )
        active_ids = {row["stable_id"] for row in self.plan["entities"]}
        self.assertNotIn("dd2:enhancement:weapon:1014", active_ids)
        self.assertNotIn("dd2:enhancement:weapon:2008", active_ids)
        relation_keys = {row[:3] for row in self.plan["relations"]}
        self.assertEqual(len(relation_keys), len(self.plan["relations"]))
        self.assertEqual(len(self.plan["relations"]), 74422)
        public_counts = {}
        for row in self.plan["entities"]:
            if row["is_public"]:
                public_counts[row["entity_type"]] = public_counts.get(
                    row["entity_type"], 0,
                ) + 1
        self.assertEqual(public_counts["quest"], 123)
        self.assertEqual(public_counts["quest_reward"], 184)
        self.assertEqual(public_counts["npc"], 1058)
        self.assertEqual(public_counts["npc_schedule"], 5008)
        self.assertEqual(public_counts["pawn_badge"], 19)
        self.assertEqual(public_counts["merchant"], 51)
        self.assertEqual(public_counts["enemy"], 92)
        self.assertEqual(public_counts["tutorial"], 115)
        self.assertEqual(public_counts["loading_tip"], 353)
        self.assertEqual(public_counts["pawn_inclination"], 4)
        self.assertEqual(public_counts["pawn_specialization"], 9)
        self.assertGreater(sum(row[3] for row in self.plan["relations"]), 0)
        hidden_by_type = {}
        for row in self.plan["entities"]:
            if row["spoiler_hidden"]:
                hidden_by_type[row["entity_type"]] = hidden_by_type.get(
                    row["entity_type"], 0
                ) + 1
        self.assertEqual(hidden_by_type["enemy"], 4)
        self.assertEqual(hidden_by_type["enemy_variant"], 143)
        self.assertEqual(hidden_by_type["boss"], 47)
        self.assertEqual(hidden_by_type["npc_schedule"], 5010)
        self.assertEqual(sum(
            hidden_by_type.get(key, 0)
            for key in ("item", "weapon", "armor", "ring")
        ), 94)

    def test_assets_are_manifest_backed_pngs(self):
        self.require_authority()
        self.assertEqual(len(self.plan["assets"]), 1139)
        self.assertTrue(all(row["mime_type"] == "image/png" for row in self.plan["assets"]))
        self.assertTrue(all(len(row["sha256"]) == 64 for row in self.plan["assets"]))

    def test_skeleton_uses_one_family_route_with_exact_variants(self):
        self.require_authority()
        rows = [
            row for row in self.plan["entities"]
            if row["stable_id"] == "dd2:enemy_family:name:skeleton"
        ]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["entity_type"], "enemy")
        self.assertTrue(row["is_public"])
        payload = json.loads(row["payload_json"])
        self.assertEqual(payload["variant_count"], 18)
        self.assertEqual(payload["health_summary"]["minimum"], 1000)
        self.assertEqual(payload["health_summary"]["maximum"], 4200)
        self.assertEqual(len(payload["locations"]), 10)
        family_guide = present_dd2_entity({
            **row, "payload": payload, "label": row["canonical_label"],
        }, reveal=True)["enemy_page"]
        self.assertEqual(len(family_guide["location_details"]), 10)
        self.assertFalse(family_guide["exact_variant_selected"])
        self.assertEqual(
            family_guide["location_details"][0]["variant_scope"], "1 variant",
        )
        scrap_rates = sorted(
            drop["rate"] for drop in family_guide["drops"]
            if drop["name"] == "Scrap Iron"
        )
        self.assertEqual(scrap_rates, [10, 20, 40, 60, 80, 90])
        selected = select_enemy_family_variant(
            payload, "dd2:enemy_variant:ch226000_00",
        )
        guide = present_dd2_entity({
            **row, "payload": selected, "label": row["canonical_label"],
        }, reveal=True)["enemy_page"]
        self.assertEqual(guide["hp"], 1300)
        self.assertEqual(guide["physical_defense"], 53)
        self.assertEqual(guide["magick_defense"], 53)
        self.assertEqual(guide["weaknesses"], ["Light"])
        self.assertEqual(guide["variant_count"], 18)
        self.assertTrue(guide["exact_variant_selected"])
        self.assertEqual(guide["location_details"], [])

    def test_verified_player_stat_and_damage_golden_observations(self):
        self.require_authority()
        progression = self.authority.json(
            "formulas/player_stat_progression.json"
        )
        formula = self.authority.json("formulas/player_stat_formula.json")
        stats = player_stats({
            "level": 4,
            "vocation_id": "dd2:vocation:3",
            "leveling_path": [3, 3, 3],
        }, progression, formula)
        self.assertEqual(str(stats["Attack"]), "37.2")
        self.assertEqual(str(stats["Defence"]), "42.2")
        self.assertEqual(str(stats["MagicAttack"]), "72.6")
        self.assertEqual(str(stats["MagicDefence"]), "86.2")
        result = ordinary_damage(
            attack_base="137.39999389648438", enemy_defense="33",
            action_rate="0.1599999964237213",
        )
        self.assertTrue(result["available"])
        self.assertAlmostEqual(float(result["raw_damage"]), 16.703998650074027)
        self.assertFalse(ordinary_damage(
            attack_base="20", enemy_defense="33", action_rate="1",
        )["available"])

    def test_player_stats_apply_verified_active_vocation_bonus(self):
        self.require_authority()
        progression = self.authority.json(
            "formulas/player_stat_progression.json"
        )
        formula = self.authority.json("formulas/player_stat_formula.json")
        fighter = {"level": 1, "vocation_id": "dd2:vocation:1"}
        archer = {"level": 1, "vocation_id": "dd2:vocation:2"}

        without_bonus = player_stats(fighter, progression, {})
        with_bonus = player_stats(fighter, progression, formula)
        self.assertEqual(with_bonus["Defence"] - without_bonus["Defence"], 15)
        self.assertEqual(
            active_vocation_status_boost(archer, formula)["Stamina"], 100,
        )
        # Browser-supplied numeric boosts are never trusted.
        injected = player_stats({
            **fighter,
            "acquired_extra_status_boost": {"Attack": 999999},
        }, progression, formula)
        self.assertEqual(injected, with_bonus)

    def test_level_999_growth_is_complete_for_arisen_and_pawn_paths(self):
        self.require_authority()
        progression = self.authority.json(
            "formulas/player_stat_progression.json"
        )
        formula = self.authority.json("formulas/player_stat_formula.json")
        path = [1] * 249 + [2] * 249 + [3] * 250 + [4] * 250
        arisen = player_stats({
            "level": 999,
            "vocation_id": "dd2:vocation:2",
            "leveling_path": path,
        }, progression, formula)
        pawn = player_stats({
            "level": 999,
            "planner_role": "main_pawn",
            "vocation_id": "dd2:vocation:2",
            "leveling_path": path,
        }, progression, formula)
        self.assertEqual(len(path), 998)
        self.assertEqual(arisen, pawn)
        self.assertEqual(arisen["Stamina"], 1350)

    def test_build_damage_uses_only_the_selected_active_weapon(self):
        self.require_authority()
        progression = self.authority.json(
            "formulas/player_stat_progression.json"
        )
        db = MagicMock()
        result = MagicMock()
        result.mappings.return_value.all.return_value = [{
            "stable_id": "weapon-one",
            "payload_json": json.dumps({
                "combat": {"physical_attack": 100, "magick_attack": 10},
            }),
        }, {
            "stable_id": "weapon-two",
            "payload_json": json.dumps({
                "combat": {"physical_attack": 250, "magick_attack": 80},
            }),
        }]
        db.execute.return_value = result
        state = {
            "level": 1,
            "vocation_id": "dd2:vocation:3",
            "slots": {
                "primary_weapon": "weapon-one",
                "secondary_weapon": "weapon-two",
            },
            "active_weapon_slot": "secondary_weapon",
        }

        base = player_stats(state, progression)
        totals = build_attack_totals(db, 1, state, progression)

        self.assertEqual(totals["Attack"], base["Attack"] + 250)
        self.assertEqual(totals["MagicAttack"], base["MagicAttack"] + 80)


class DD2WikiContractTests(SimpleTestCase):
    def test_unresolved_treasure_container_is_presented_as_loot(self):
        self.assertEqual(
            _dd2_public_map_kind({
                "placement_kind": "npc",
                "entity_stable_id": _DD2_UNRESOLVED_MAP_NPC_ID,
                "has_loot": 1,
            }),
            "loot",
        )
        self.assertEqual(
            _dd2_public_map_kind({
                "placement_kind": "npc",
                "entity_stable_id": "dd2:npc:real",
                "has_loot": 1,
            }),
            "npc",
        )

    @patch(
        "app.dragons_dogma_2.views._active_entity_rows",
        return_value=(None, []),
    )
    def test_item_sources_collapse_drops_and_defer_to_exact_map(self, _rows):
        entity = {"entity_type": "item"}
        relations = [
            {
                "relation_type": "acquired_from",
                "is_concealed": False,
                "payload": {
                    "kind": "enemy_drop",
                    "identity": {},
                    "player_facing_areas": [{"name": "Headwater Cavern"}],
                },
                "relation_payload": {"data": {"rate": 10, "quantity": 420}},
            },
            {
                "relation_type": "acquired_from",
                "is_concealed": False,
                "payload": {
                    "kind": "enemy_drop",
                    "identity": {},
                    "player_facing_areas": [
                        {"name": "Headwater Cavern"},
                        {"name": "Mt. Alles Tunnel"},
                    ],
                },
                "relation_payload": {"data": {"rate": 30, "quantity": 300}},
            },
            {
                "relation_type": "acquired_from",
                "is_concealed": False,
                "payload": {
                    "kind": "gimmick_drop",
                    "player_facing_areas": [{"name": "Strange Corridor"}],
                },
                "relation_payload": {"data": {}},
            },
            {
                "relation_type": "acquired_from",
                "is_concealed": False,
                "payload": {"kind": "gimmick_drop"},
                "relation_payload": {"data": {}},
            },
        ]

        routes = _dd2_item_acquisition_routes(
            entity, relations, map_facts={"locations": [{"canonical_label": "Chest"}]},
        )
        self.assertEqual([row["method"] for row in routes], ["enemy_drop"])
        summary = " ".join(routes[0]["details"])
        self.assertIn("Headwater Cavern", summary)
        self.assertIn("Mt. Alles Tunnel", summary)
        self.assertIn("10–30%", summary)
        self.assertNotIn("Quantity", summary)
        self.assertNotIn("Found while exploring", summary)
        self.assertEqual(routes[0]["more_count"], 0)

        without_map = _dd2_item_acquisition_routes(entity, relations)
        world_find = next(
            row for row in without_map if row["method"] == "world_find"
        )
        self.assertEqual(world_find["details"], ["Found in Strange Corridor"])

    def test_map_entity_ids_use_exact_runtime_variants(self):
        self.assertEqual(
            _dd2_map_entity_ids({
                "stable_id": "dd2:boss:test",
                "entity_type": "boss",
                "payload": {"character_variant": "ch250000_01"},
            }),
            ["dd2:boss:test", "dd2:enemy_variant:ch250000_01"],
        )

    def test_map_encounter_index_links_families_without_legacy_family_id(self):
        rows = [{
            "stable_id": "dd2:enemy_family:name:nokken",
            "entity_type": "enemy",
            "canonical_label": "Nokken",
            "safe_label": "Nokken",
            "spoiler_hidden": 0,
            "route_key": "nokken-route",
            "payload": {
                "combat_variants": [{
                    "entity_id": "dd2:enemy_variant:ch221006_00",
                }],
            },
        }]
        _dd2_map_encounter_index.cache_clear()
        try:
            with patch(
                "app.dragons_dogma_2.views._active_entity_rows",
                return_value=({"id": 1}, rows),
            ):
                index = _dd2_map_encounter_index(reveal_spoilers=True)
        finally:
            _dd2_map_encounter_index.cache_clear()

        linked = index["dd2:enemy_variant:ch221006_00"]
        self.assertEqual(linked["label"], "Nokken")
        self.assertIn("/enemy/nokken-route/", linked["url"])
        self.assertEqual(
            _dd2_map_entity_ids({
                "stable_id": "dd2:enemy_family:test",
                "entity_type": "enemy",
                "payload": {
                    "family_id": "test",
                    "combat_variants": [
                        {"entity_id": "dd2:enemy_variant:a"},
                        {"entity_id": "dd2:enemy_variant:b"},
                    ],
                },
            }),
            [
                "dd2:enemy_family:test", "dd2:enemy_variant:a",
                "dd2:enemy_variant:b",
            ],
        )

    def test_map_uses_named_layers_and_interactive_navigation(self):
        template = get_template("questlog_web/game_wiki_map.html")
        source = template.template.source

        self.assertEqual(
            _DD2_MAP_LAYER_LABELS["dlc_2593290"],
            "Dark Arisen Expansion",
        )
        self.assertEqual(
            _DD2_UNRESOLVED_MAP_NPC_ID, "dd2:npc:1857826560",
        )
        self.assertIn("max-width:none!important", source)
        self.assertIn("addEventListener('pointerdown'", source)
        self.assertIn("requestController?.abort()", source)
        self.assertIn("The icon shows what is there", source)
        self.assertIn(
            "icons={enemy:'👹',npc:'🧑',treasure:'💰',town:'🏘️',area:'🗺️',poi:'📍'}",
            source,
        )
        self.assertIn("kind==='town'||kind==='area'", source)
        self.assertIn("markerLabel.textContent=first.label", source)
        self.assertIn("mapContext||state.kinds.has(point.placement_kind)", source)
        self.assertIn("return(mapContext||state.kinds.has(point.placement_kind))", source)
        self.assertIn("content_scope:state.layer,limit:500", source)
        self.assertIn("if(state.zoom<2)p.set('cluster','1')", source)
        self.assertIn("clusterRadius=state.zoom>=8?0", source)
        self.assertIn("clusterRadius===0?null:clusters.find", source)
        self.assertIn("<clusterRadius", source)
        self.assertIn("if(state.zoom>=8){const placed=[]", source)
        self.assertIn("slot<96", source)
        self.assertIn("className='dd2-marker-leg'", source)
        self.assertIn('id="dd2-zoom" type="range" min="0.5" max="18"', source)
        self.assertIn("state.zoom=Math.min(18", source)
        self.assertIn("row.marker_count||1", source)
        self.assertIn("item.placement_kind!=='town'&&item.placement_kind!=='area'", source)
        self.assertIn("state.kinds.size?[...state.kinds].join(','):'__none__'", source)
        self.assertIn("if(first.url&&!(first.links?.length>1))location.assign(first.url)", source)
        self.assertIn("const links=row.links?.length?row.links", source)
        self.assertIn("function renderRegions()", source)
        self.assertIn("function renderLocations()", source)
        self.assertIn("marker:qs.get('marker_id')||''", source)
        self.assertIn("point.stable_id===state.marker", source)
        self.assertIn("button.dataset.focused='true'", source)
        self.assertNotIn("item.content_scope==='dlc_2593290'", source)
        self.assertIn("switches the map image and markers", source)
        self.assertIn("content_scope:state.layer", source)
        self.assertIn('data-kind="mixed" aria-hidden="true">👹🧑</i>', source)
        self.assertNotIn('data-kind="mixed" aria-hidden="true">🔀</i>', source)
        self.assertIn("dd2-marker-count", source)
        self.assertNotIn("dd2_spoiler_control", source)
        self.assertIn("const spans=()", source)
        self.assertIn("8192-halfWidth", source)
        self.assertNotIn("DLC 2593290", source)

    def test_world_map_excludes_dungeon_floor_placements(self):
        clause = _dd2_world_map_placement_clause("placement")

        self.assertIn("sl_wiki_map_local_layers dungeon_layer", clause)
        self.assertIn("dungeon_layer.is_dungeon=1", clause)
        self.assertIn("dungeon_ref.ref_type='location'", clause)
        self.assertIn("placement.stable_id", clause)
        with self.assertRaises(ValueError):
            _dd2_world_map_placement_clause("untrusted_alias")

    def test_map_url_preserves_view_and_filters_by_canonical_region(self):
        map_url = _dd2_map_url(
            layer_scope="base",
            anchor={"pixel_x": 3655, "pixel_y": 3483},
            zoom=.5,
            region_ids=("dd2:player_area:210", "dd2:player_area:214"),
            marker_id="dd2:map_marker:base:mapicondata:26",
        )
        parsed = urlparse(map_url)
        params = parse_qs(parsed.query)

        self.assertEqual(
            parsed.path,
            "/soulslike/database/dragons-dogma-2/map/",
        )
        self.assertEqual(params["layer"], ["base"])
        self.assertEqual(params["x"], ["3655.000"])
        self.assertEqual(params["y"], ["3483.000"])
        self.assertEqual(params["zoom"], ["0.5"])
        self.assertEqual(
            params["region"],
            ["dd2:player_area:210,dd2:player_area:214"],
        )
        self.assertEqual(
            params["marker_id"],
            ["dd2:map_marker:base:mapicondata:26"],
        )
        self.assertEqual(params["kinds"], ["enemy,npc,loot,poi"])

    def test_map_url_rejects_untrusted_identifiers_and_layers(self):
        map_url = _dd2_map_url(
            layer_scope="not-a-layer",
            location_id="dd2:location:test&kinds=enemy",
            marker_id="dd2:marker:test&region=unsafe",
        )
        params = parse_qs(urlparse(map_url).query)

        self.assertEqual(params["layer"], ["base"])
        self.assertNotIn("location", params)
        self.assertNotIn("marker_id", params)
        self.assertEqual(params["kinds"], ["enemy,npc,loot,poi"])

    def test_map_url_caps_zoom_at_eighteen(self):
        map_url = _dd2_map_url(
            anchor={"pixel_x": 4096, "pixel_y": 4096}, zoom=99,
        )

        self.assertEqual(parse_qs(urlparse(map_url).query)["zoom"], ["18"])

    def test_location_template_uses_player_facing_map_copy(self):
        source = get_template(
            "questlog_web/dd2_wiki_detail.html"
        ).template.source

        self.assertIn("location_page.authority_label", source)
        self.assertIn("Open this location on the map", source)
        self.assertIn("location_page.local_layers", source)
        self.assertIn("NPCs found here", source)
        self.assertNotIn("No loot is listed for this location yet.", source)
        self.assertNotIn("No enemy habitats are listed", source)
        self.assertNotIn("No description is available", source)
        self.assertIn("map_facts.map_url", source)
        self.assertIn("Treasure locations", source)
        self.assertNotIn("Nearby landmarks", source)
        self.assertNotIn("R7 location catalog", source)
        self.assertNotIn("exact linked placement", source)
        self.assertNotIn("Named NPCs placed here", source)
        self.assertNotIn("tied directly to this location", source)

        matchup_source = get_template(
            "questlog_web/dd2_matchup.html"
        ).template.source
        weapon_source = get_template(
            "questlog_web/soulslike_weapon_detail.html"
        ).template.source
        self.assertIn("fight.map_facts.map_url", matchup_source)
        self.assertIn("fight.map_facts.placement_count", matchup_source)
        self.assertIn("region.placement_count", matchup_source)
        self.assertIn("region.url", matchup_source)
        self.assertNotIn(
            "No location is listed for this encounter yet.", matchup_source,
        )
        self.assertNotIn(
            "Reward source not identified in the supplied data.",
            matchup_source,
        )
        self.assertIn("dd2_map_facts.map_url", weapon_source)

    def test_map_placements_make_an_npc_page_publishable(self):
        self.assertTrue(_dd2_npc_page_has_public_facts(
            {"description": "", "npc_schedules": [], "npc_shops": []},
            [],
            {"placement_count": 3, "map_url": "/map/"},
        ))
        self.assertFalse(_dd2_npc_page_has_public_facts(
            {"description": "", "npc_schedules": [], "npc_shops": []},
            [],
        ))

    def test_quest_rewards_are_deduplicated_by_identity_and_contents(self):
        entity = {"entity_type": "quest"}
        reward = {
            "stable_id": "dd2:quest_reward:1",
            "route_key": "reward-one",
            "entity_type": "quest_reward",
            "payload": {"quest_reward": {
                "experience": {"integer_value": 220000},
                "gold": {"integer_value": 35000},
                "rift_crystals": {"integer_value": 3000},
            }},
        }
        same_contents = {
            **reward,
            "stable_id": "dd2:quest_reward:2",
            "route_key": "reward-two",
        }

        _dd2_enrich_detail_relationships(
            entity,
            [reward.copy(), reward.copy(), same_contents],
        )

        self.assertEqual(len(entity["quest_rewards"]), 1)
        self.assertEqual(
            entity["quest_rewards"][0]["reward_summary"],
            "220,000 XP · 35,000 gold · 3,000 RC",
        )

    def test_shop_inventory_partial_renders_outside_a_loop(self):
        rendered = get_template(
            "questlog_web/partials/dd2_shop_inventory.html"
        ).render({
            "shop": {
                "route_key": "585ae4171ddfaaef87599259",
                "label": "Awaran",
                "merchant": {"visible_inventory": [], "more_inventory": []},
            },
        })

        self.assertIn(
            'id="shop-stock-585ae4171ddfaaef87599259"', rendered,
        )
        self.assertIn(
            "The extracted shop tables contain no stock entries", rendered,
        )

    def test_shop_location_falls_back_to_operator_schedule(self):
        location = {
            "stable_id": "dd2:local_area:1",
            "entity_type": "location",
            "route_key": "location-route",
            "canonical_label": "Vernworth",
            "payload": {"name": {"key": "Location_Vernworth"}},
        }
        schedule = {
            "stable_id": "dd2:npc_schedule:1",
            "entity_type": "npc_schedule",
            "payload": {
                "npc_ref": "dd2:npc:1",
                "schedule": {
                    "local_area_symbol": "Location_Vernworth",
                },
            },
        }
        shop = {
            "label": "Shopkeeper",
            "payload": {
                "npc_refs": ["dd2:npc:1"],
                "merchant": {"inventory": []},
            },
        }

        _dd2_enrich_shop(shop, {
            location["stable_id"]: location,
            schedule["stable_id"]: schedule,
        })

        self.assertEqual(shop["location_label"], "Vernworth")
        self.assertEqual(shop["locations"][0]["label"], "Vernworth")
        self.assertIn("/location/location-route/", shop["locations"][0]["url"])

    def test_matchup_api_selects_an_exact_family_variant(self):
        db = MagicMock()
        db.execute.return_value.mappings.return_value.first.return_value = {
            "canonical_label": "Skeleton", "safe_label": "Skeleton",
            "spoiler_hidden": 0,
            "payload_json": json.dumps({
                "family_id": "dd2:enemy_family:name:skeleton",
                "representative_variant_id": "dd2:enemy_variant:first",
                "combat_variants": [{
                    "entity_id": "dd2:enemy_variant:first",
                    "normal": {
                        "mode": "normal",
                        "combat_stats": {"defense": 53, "magick_defense": 53},
                        "vitality": {"hp": 1300},
                    },
                    "status": {"mode": "normal", "join_status": "joined"},
                }, {
                    "entity_id": "dd2:enemy_variant:second",
                    "normal": {
                        "mode": "normal",
                        "combat_stats": {"defense": 83, "magick_defense": 120},
                        "vitality": {"hp": 4200},
                    },
                    "status": {"mode": "normal", "join_status": "joined"},
                }],
                "default_combat": {}, "default_status": {},
            }),
        }

        result = enemy_matchup_payload(
            db, 1, "dd2:enemy_family:name:skeleton",
            variant_id=stable_route_key("dd2:enemy_variant:second"),
        )

        self.assertEqual(
            result["variant_id"], stable_route_key("dd2:enemy_variant:second"),
        )
        self.assertEqual(result["hp"], 4200)
        self.assertEqual(result["physical_defense"], 83)
        self.assertEqual(result["magick_defense"], 120)

    def test_relation_schema_supports_server_side_spoiler_filtering(self):
        schema = "\n".join(DDL)
        self.assertIn("spoiler_hidden TINYINT(1) NOT NULL DEFAULT 0", schema)
        self.assertTrue(any(
            table == "sl_wiki_relations" and column == "spoiler_hidden"
            for table, column, _statement in UPGRADES
        ))
        self.assertIn("CREATE TABLE IF NOT EXISTS sl_wiki_map_placements", schema)
        self.assertIn("idx_sl_wiki_map_viewport", schema)
        self.assertIn("CREATE TABLE IF NOT EXISTS sl_wiki_map_placement_refs", schema)

    def test_adapter_uses_canonical_identity_and_route(self):
        self.assertEqual(DD2_ADAPTER.game_id, GAME_ID)
        self.assertEqual(DD2_ADAPTER.route_slug, "dragons-dogma-2")
        self.assertIn("vocation", DD2_ADAPTER.entity_types)
        self.assertIn("boss", DD2_ADAPTER.entity_types)
        self.assertIn("quest", DD2_ADAPTER.entity_types)
        self.assertIn("merchant", DD2_ADAPTER.entity_types)

    def test_stable_routes_do_not_embed_spoiler_names(self):
        key = stable_route_key("dd2:item:304")
        self.assertEqual(len(key), 24)
        self.assertNotIn("platinum", key)

    def test_hidden_projection_removes_name_description_and_icon(self):
        row = {
            "stable_id": "dd2:item:304",
            "route_key": stable_route_key("dd2:item:304"),
            "entity_type": "item",
            "canonical_label": "Platinum Myrmecoleon Card",
            "safe_label": "Undiscovered item",
            "content_scope": "base_catalog",
            "icon_stable_id": "dd2:icon:item:icon_2021",
            "spoiler_hidden": 1,
            "payload_json": json.dumps({
                "description": "Secret description",
                "content_scope": "base_catalog",
            }),
        }
        projected = project_entity(row, DD2_ADAPTER, reveal=False)
        self.assertEqual(projected["label"], "Undiscovered item")
        self.assertEqual(projected["canonical_label"], "")
        self.assertIsNone(projected["icon_stable_id"])
        self.assertEqual(projected["description"], "")

    def test_builder_rejects_vocation_incompatible_equipment(self):
        catalog = {
            "release_id": RELEASE_ID,
            "vocations": [{"id": "dd2:vocation:1"}],
            "weapons": [{
                "id": "dd2:item:2000", "vocation_mask": 4,
                "enhancement_profile_id": "",
            }],
            "armor": [], "rings": [], "skills": [], "augments": [],
            "enhancements": [],
        }
        with patch("app.dragons_dogma_2.catalog.builder_catalog", return_value=catalog):
            with self.assertRaisesRegex(ValueError, "incompatible"):
                normalize_build_state({
                    "vocation_id": "dd2:vocation:1",
                    "slots": {"primary_weapon": "dd2:item:2000"},
                })

    def test_main_pawn_requires_eligible_vocation_and_inclination(self):
        catalog = {
            "release_id": RELEASE_ID,
            "vocations": [
                {"id": "dd2:vocation:1", "pawn_eligible": True},
                {"id": "dd2:vocation:7", "pawn_eligible": False},
            ],
            "weapons": [], "armor": [], "rings": [], "skills": [],
            "augments": [], "enhancements": [],
            "pawn_inclinations": [{"id": "dd2:pawn_inclination:1"}],
            "pawn_specializations": [{"id": "dd2:pawn_specialization:1"}],
        }
        with patch("app.dragons_dogma_2.catalog.builder_catalog", return_value=catalog):
            with self.assertRaisesRegex(ValueError, "available to Pawns"):
                normalize_build_state({
                    "planner_role": "main_pawn",
                    "vocation_id": "dd2:vocation:7",
                })
            state = normalize_build_state({
                "planner_role": "main_pawn",
                "vocation_id": "dd2:vocation:1",
                "pawn_inclination_id": "dd2:pawn_inclination:1",
                "pawn_specialization_id": "dd2:pawn_specialization:1",
            })
        self.assertEqual(state["schema_version"], 2)
        self.assertEqual(state["pawn_inclination_id"], "dd2:pawn_inclination:1")

    def test_builder_catalog_omits_concealed_metadata_until_reveal(self):
        rows = [{
            "stable_id": "dd2:item:304",
            "route_key": stable_route_key("dd2:item:304"),
            "entity_type": "weapon",
            "canonical_label": "Spoiler weapon",
            "safe_label": "Undiscovered equipment",
            "spoiler_hidden": 1,
            "payload": {
                "game_item_id": 304,
                "vocation_mask": 64,
                "equipment": {"attack": 999},
            },
        }]
        release = {"release_id": RELEASE_ID, "steam_build_id": 25290080}
        with patch(
            "app.dragons_dogma_2.catalog._active_entity_rows",
            return_value=(release, rows),
        ):
            self.assertEqual(builder_catalog(reveal=False)["weapons"], [])
            revealed = builder_catalog(reveal=True)["weapons"]
        self.assertEqual(revealed[0]["name"], "Spoiler weapon")
        self.assertEqual(revealed[0]["equipment"]["attack"], 999)

    def test_builder_catalog_explains_enhancement_styles_and_keeps_knockdown(self):
        rows = [{
            "stable_id": "dd2:enhancement:weapon:2010",
            "route_key": stable_route_key("dd2:enhancement:weapon:2010"),
            "entity_type": "enhancement",
            "canonical_label": "Lindworm Fang enhancement",
            "safe_label": "Lindworm Fang enhancement",
            "spoiler_hidden": 0,
            "payload": {"steps": [{
                "rank": 1, "style_id": "dwarven", "style_name": "Dwarven",
                "stat_deltas": {
                    "physical_attack": 39, "magick_attack": 36,
                    "knockdown_power": 57,
                },
            }]},
        }]
        release = {"release_id": RELEASE_ID, "steam_build_id": 25290080}
        with patch(
            "app.dragons_dogma_2.catalog._active_entity_rows",
            return_value=(release, rows),
        ):
            catalog = builder_catalog(reveal=True)
        self.assertEqual(
            catalog["enhancements"][0]["steps"][0]["stat_deltas"]["knockdown_power"],
            57,
        )
        styles = {row["id"]: row for row in catalog["enhancement_styles"]}
        self.assertEqual(styles["dwarven"]["focus"], "Knockdown")
        self.assertEqual(styles["wyrmfire"]["focus"], "Final enhancement")

    def test_builder_corrects_zero_based_vocation_icon_sequence(self):
        rows = [{
            "stable_id": f"dd2:vocation:{job_id}",
            "route_key": stable_route_key(f"dd2:vocation:{job_id}"),
            "entity_type": "vocation",
            "canonical_label": f"Job {job_id}",
            "safe_label": f"Job {job_id}",
            "spoiler_hidden": 0,
            "payload": {
                "icon_ref": {
                    "sprite_id": f"dd2:icon:vocation:job_{job_id}",
                },
            },
        } for job_id in range(1, 11)]
        release = {"release_id": RELEASE_ID, "steam_build_id": 25290080}
        with patch(
            "app.dragons_dogma_2.catalog._active_entity_rows",
            return_value=(release, rows),
        ):
            vocations = {
                row["id"]: row for row in builder_catalog(reveal=True)["vocations"]
            }
        for job_id in range(1, 11):
            self.assertEqual(
                vocations[f"dd2:vocation:{job_id}"]["icon"]["sprite_id"],
                f"dd2:icon:vocation:job_{job_id - 1}",
            )

    def test_builder_groups_runtime_weapon_copies_and_preserves_aliases(self):
        rows = []
        for item_id, attack, profile in (
            (9308, 520, "dd2:enhancement:weapon:9308"),
            (9312, 530, None),
            (9327, 560, None),
        ):
            rows.append({
                "stable_id": f"dd2:item:{item_id}",
                "route_key": str(item_id),
                "entity_type": "weapon",
                "canonical_label": "Broken Cage",
                "safe_label": "Broken Cage",
                "spoiler_hidden": 0,
                "payload": {
                    "game_item_id": item_id, "kind": "weapon",
                    "vocation_mask": 8,
                    "enhancement_profile_id": profile,
                    "combat": {
                        "physical_attack": attack, "magick_attack": 740,
                    },
                },
            })
        release = {"release_id": RELEASE_ID, "steam_build_id": 25290080}
        with patch(
            "app.dragons_dogma_2.catalog._active_entity_rows",
            return_value=(release, rows),
        ):
            catalog = builder_catalog(reveal=True)
            self.assertEqual(len(catalog["weapons"]), 1)
            self.assertEqual(catalog["weapons"][0]["combat"]["physical_attack"], 520)
            self.assertEqual(len(catalog["weapons"][0]["catalog_ids"]), 3)
            catalog["vocations"] = [{
                "id": "dd2:vocation:3", "pawn_eligible": True,
            }]
            with patch(
                "app.dragons_dogma_2.catalog.builder_catalog",
                return_value=catalog,
            ):
                state = normalize_build_state({
                    "vocation_id": "dd2:vocation:3",
                    "slots": {"primary_weapon": "dd2:item:9327"},
                })
        self.assertEqual(state["slots"]["primary_weapon"], "dd2:item:9308")

    def test_builder_groups_bosses_and_keeps_exact_versions(self):
        rows = []
        for stable_id, hp, defense, location in (
            ("dd2:boss:one", 40000, 57, "Riverside Cavern"),
            ("dd2:boss:two", 120000, 500, "Mt. Alles Tunnel"),
        ):
            rows.append({
                "stable_id": stable_id, "route_key": stable_id.rsplit(":", 1)[-1],
                "entity_type": "boss", "canonical_label": "Cyclops",
                "safe_label": "Cyclops", "spoiler_hidden": 0,
                "payload": {"combat_modes": [{
                    "mode": "normal",
                    "vitality": {"hp": hp},
                    "combat_stats": {
                        "physical_defense": defense,
                        "magick_defense": defense,
                    },
                }], "locations": [{"name": location}]},
            })
        release = {"release_id": RELEASE_ID, "steam_build_id": 25290080}
        with patch(
            "app.dragons_dogma_2.catalog._active_entity_rows",
            return_value=(release, rows),
        ):
            bosses = builder_catalog(reveal=True)["bosses"]
        self.assertEqual(len(bosses), 1)
        self.assertEqual(bosses[0]["name"], "Cyclops")
        self.assertEqual(len(bosses[0]["variants"]), 2)
        self.assertEqual(
            {row["id"] for row in bosses[0]["variants"]},
            {"dd2:boss:one", "dd2:boss:two"},
        )

    def test_builder_template_exposes_stats_and_boss_version_controls(self):
        template = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_builder_shared.html"
        ).read_text(encoding="utf-8")
        self.assertIn("Character stats", template)
        self.assertIn("api_dd2_build_stats", template)
        self.assertIn('id="ddb-boss-variant"', template)
        self.assertIn("physical_attack", template)
        self.assertIn("equipment_bonus", template)

    def test_merchant_projection_keeps_stock_visible(self):
        value = {
            "entity_type": "merchant",
            "payload": {"merchant": {"inventory": [
                {"id": "visible", "spoiler": {"hidden_by_default": False}},
                {"id": "hidden", "spoiler": {"hidden_by_default": True}},
            ]}},
        }

        concealed = present_dd2_entity(value.copy(), reveal=False)
        revealed = present_dd2_entity(value.copy(), reveal=True)

        self.assertEqual(
            [row["id"] for row in concealed["merchant"]["inventory"]],
            ["visible", "hidden"],
        )
        self.assertEqual(
            [row["id"] for row in revealed["merchant"]["inventory"]],
            ["visible", "hidden"],
        )

    def test_monsters_are_not_subject_to_quest_outcome_spoilers(self):
        value = {
            "entity_type": "enemy",
            "label": "Asp",
            "canonical_label": "Asp",
            "icon_stable_id": "dd2:icon:enemy:asp",
            "payload": {"combat_modes": [{
                "mode": "normal", "vitality": {"hp": 15000},
            }]},
        }

        concealed = present_dd2_entity(value.copy(), reveal=False)
        revealed = present_dd2_entity(value.copy(), reveal=True)

        self.assertFalse(concealed.get("is_concealed", False))
        self.assertEqual(concealed["label"], "Asp")
        self.assertEqual(concealed["canonical_label"], "Asp")
        self.assertEqual(concealed["icon_stable_id"], "dd2:icon:enemy:asp")
        self.assertEqual(concealed["enemy_page"]["hp"], 15000)
        self.assertEqual(revealed["label"], "Asp")
        self.assertEqual(revealed["enemy_page"]["hp"], 15000)

    def test_enemy_projection_exposes_player_facing_fight_guide(self):
        entity = present_dd2_entity({
            "entity_type": "enemy",
            "payload": {
                "combat_modes": [{
                    "mode": "normal",
                    "combat_stats": {
                        "attack": 800, "magick_attack": 700,
                        "defense": 100, "magick_defense": 90,
                        "reaction_attack": 85, "stamina_attack": 20,
                    },
                    "vitality": {
                        "hp": 15000, "health_gauge_count": 2,
                        "body_region_count": 2,
                        "regions": [{"max_hp": 15000}, {"max_hp": 5000}],
                    },
                    "weaknesses": {
                        "weaknesses": {"elements": ["fire"]},
                        "resistances": {"elements": ["ice"]},
                    },
                    "status_buildup": {"status_matchup_inputs": [{
                        "status_name": "Stone",
                        "buildup_endurance": [{"enabled": True, "threshold": 8000}],
                    }]},
                }],
                "locations": {"player_facing_areas": [
                    {"name": "Headwater Cavern"},
                ]},
                "acquisition": {"drops": [{
                    "item_name": "Beast-Skin",
                    "drop": {"rate": 60, "quantity": 1},
                }]},
            },
        }, reveal=True)

        guide = entity["enemy_page"]
        self.assertEqual(guide["hp"], 15000)
        self.assertEqual(guide["physical_defense"], 100)
        self.assertEqual(guide["weaknesses"], ["Fire"])
        self.assertEqual(guide["resistances"], ["Ice"])
        self.assertEqual(guide["statuses"], [
            {
                "name": "Petrification", "threshold": 8000,
                "trigger_label": "8000 buildup",
                "triggers_on_application": False,
            },
        ])
        self.assertEqual(guide["locations"], ["Headwater Cavern"])
        self.assertEqual(guide["drops"][0]["name"], "Beast-Skin")

    @patch("app.dragons_dogma_2.game_wiki.active_release", return_value={"id": 8})
    @patch("app.dragons_dogma_2.game_wiki.get_db_session")
    def test_detail_filters_hidden_relations_in_sql(
        self, get_db_session, _active_release,
    ):
        db = MagicMock()
        get_db_session.return_value.__enter__.return_value = db
        entity_result = MagicMock()
        entity_result.mappings.return_value.first.return_value = {
            "stable_id": "dd2:quest:10030",
            "route_key": stable_route_key("dd2:quest:10030"),
            "entity_type": "quest",
            "canonical_label": "Gaoled Awakening",
            "safe_label": "Undiscovered quest",
            "content_scope": "base_game",
            "icon_stable_id": None,
            "spoiler_hidden": 0,
            "payload_json": "{}",
        }
        relation_result = MagicMock()
        relation_result.mappings.return_value.all.return_value = []
        db.execute.side_effect = [entity_result, relation_result]

        entity_detail(
            GAME_ID, "quest", stable_route_key("dd2:quest:10030"),
            reveal=False,
        )

        sql = str(db.execute.call_args_list[1].args[0])
        params = db.execute.call_args_list[1].args[1]
        self.assertIn("r.spoiler_hidden=0", sql)
        self.assertEqual(params["reveal"], 0)

    @patch("app.dragons_dogma_2.game_wiki.active_release", return_value={"id": 8})
    @patch("app.dragons_dogma_2.game_wiki.get_db_session")
    def test_related_search_filters_hidden_edges(
        self, get_db_session, _active_release,
    ):
        db = MagicMock()
        get_db_session.return_value.__enter__.return_value = db
        db.execute.return_value.mappings.return_value.all.return_value = []

        search_entities(
            GAME_ID, "", related_to="dd2:npc:1", reveal=False,
        )

        sql = str(db.execute.call_args.args[0])
        params = db.execute.call_args.args[1]
        self.assertEqual(sql.count("spoiler_hidden=0"), 2)
        self.assertEqual(params["reveal"], 0)

    def test_routes_and_templates_use_shared_namespaces(self):
        self.assertEqual(
            reverse("questlog_web_database_dragons_dogma_2"),
            "/soulslike/database/dragons-dogma-2/",
        )
        self.assertEqual(
            reverse("questlog_web_soulslike_dragons_dogma_2"),
            "/soulslike/dragons-dogma-2/",
        )
        self.assertEqual(
            reverse("questlog_web_soulslike_builder") + "?game=dragons_dogma_2",
            "/soulslike/builder/?game=dragons_dogma_2",
        )
        self.assertEqual(
            reverse("questlog_web_wiki_search", kwargs={
                "game_slug": "dragons-dogma-2",
            }),
            "/soulslike/database/dragons-dogma-2/search/",
        )
        self.assertEqual(
            reverse("questlog_web_wiki_map", kwargs={
                "game_slug": "dragons-dogma-2",
            }),
            "/soulslike/database/dragons-dogma-2/map/",
        )
        with self.assertRaises(NoReverseMatch):
            reverse("questlog_web_dd2_compare")
        for template in (
            "questlog_web/game_wiki_home.html",
            "questlog_web/game_wiki_map.html",
            "questlog_web/dd2_game_hub.html",
            "questlog_web/dd2_wiki_index.html",
            "questlog_web/dd2_wiki_search.html",
            "questlog_web/dd2_wiki_detail.html",
            "questlog_web/dd2_database_overview.html",
            "questlog_web/dd2_database_index.html",
            "questlog_web/dd2_database_search.html",
            "questlog_web/game_wiki_index.html",
            "questlog_web/game_wiki_search.html",
            "questlog_web/game_wiki_detail.html",
            "questlog_web/game_wiki_detail_v7.html",
            "questlog_web/game_wiki_structured_detail.html",
            "questlog_web/dd2_builder.html",
            "questlog_web/dd2_builder_v7.html",
            "questlog_web/dd2_builder_integrated.html",
            "questlog_web/dd2_builder_shared.html",
            "questlog_web/dd2_matchup.html",
            "questlog_web/partials/dd2_game_landing.html",
        ):
            get_template(template)

    def test_game_landing_explains_dd2_and_routes_players_by_goal(self):
        shared = (
            APP_ROOT
            / "questlog_web/templates/questlog_web/soulslike_game_home.html"
        ).read_text(encoding="utf-8")
        landing = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/partials/dd2_game_landing.html"
        ).read_text(encoding="utf-8")

        self.assertIn("game_page.mode == 'dragons_dogma_2'", shared)
        self.assertIn('partials/dd2_game_landing.html', shared)
        for copy in (
            "single-player action RPG",
            "Your tale as the Arisen",
            "Create a Main Pawn and hire up to two more Pawns",
            "What are you trying to do?",
            "Guides and database",
            "Turn information into your next move.",
        ):
            self.assertIn(copy, landing)
        for href in (
            "/soulslike/database/dragons-dogma-2/vocation/",
            "/soulslike/database/dragons-dogma-2/quest/",
            "/soulslike/database/dragons-dogma-2/merchant/",
            "/soulslike/database/dragons-dogma-2/boss/",
        ):
            self.assertIn(href, landing)
        self.assertNotIn("loading_tip", landing)

    def test_builder_has_release_scoped_draft_and_account_save(self):
        source = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_builder_shared.html"
        ).read_text(encoding="utf-8")
        self.assertIn("questlog:dd2:build:", source)
        self.assertIn("api_dd2_build_save", source)
        self.assertIn("csrfFetch", source)
        self.assertIn("data-enhance-item", source)
        self.assertNotIn("dangerouslySetInnerHTML", source)

    def test_builder_uses_the_canonical_game_selector(self):
        integrated = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_builder_shared.html"
        ).read_text(encoding="utf-8")
        menu = (
            APP_ROOT
            / "questlog_web/templates/questlog_web/partials/"
            "soulslike_builder_game_menu.html"
        ).read_text(encoding="utf-8")

        self.assertIn("soulslike_builder_game_menu.html", integrated)
        self.assertIn("sl-builder-frame", integrated)
        self.assertIn("sl-workspace-heading", integrated)
        self.assertIn("?game=dragons_dogma_2", menu)
        self.assertIn("Dragon's Dogma 2", menu)
