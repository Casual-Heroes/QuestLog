import json
import os
from pathlib import Path
from unittest.mock import patch

from django.template.loader import get_template
from django.test import SimpleTestCase
from django.urls import reverse

from app.questlog_web.dd2_import import DD2Authority, build_import_plan
from app.questlog_web.dd2_calculations import ordinary_damage, player_stats
from app.questlog_web.dd2_wiki import (
    DD2_ADAPTER,
    GAME_ID,
    MANIFEST_SHA256,
    RELEASE_ID,
    builder_catalog,
    normalize_build_state,
)
from app.questlog_web.game_wiki import project_entity, stable_route_key


AUTHORITY = Path(os.environ.get(
    "DD2_V7_AUTHORITY_ARCHIVE",
    "/home/fulldata/EldenTracker/"
    "DD2_COMPLETE_V7_PRODUCTION_AUTHORITY_R2_build_25290080.zip",
))


class DD2V7AuthorityTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not AUTHORITY.is_file():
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
            self.skipTest("DD2 V7 R2 authority artifact is not mounted")

    def test_release_identity_and_manifest_are_pinned(self):
        self.require_authority()
        self.assertEqual(self.authority.package_manifest["release_id"], RELEASE_ID)
        self.assertEqual(
            self.authority.package_manifest["handoff_manifest_sha256"],
            MANIFEST_SHA256,
        )
        self.assertEqual(self.authority.readiness["blocked"], [])

    def test_normalized_counts_and_master_join_correction(self):
        self.require_authority()
        self.assertEqual(self.plan["counts"]["weapon"], 462)
        self.assertEqual(self.plan["counts"]["armor"], 539)
        self.assertEqual(self.plan["counts"]["ring"], 90)
        self.assertEqual(self.plan["counts"]["enemy"], 239)
        self.assertEqual(self.plan["counts"]["boss"], 86)
        self.assertEqual(self.plan["counts"]["enhancement"], 466)
        self.assertEqual(self.plan["counts"]["internal_item"], 445)
        self.assertEqual(self.plan["counts"]["enemy_status"], 239)
        self.assertEqual(self.plan["counts"]["status_profile"], 200)
        self.assertEqual(self.plan["counts"]["status_target"], 253)
        self.assertEqual(self.plan["counts"]["level_increment"], 998)
        self.assertEqual(
            {row["item_id"] for row in self.plan["excluded_source_records"]},
            {1014, 2008},
        )
        active_ids = {row["stable_id"] for row in self.plan["entities"]}
        self.assertNotIn("dd2:enhancement:weapon:1014", active_ids)
        self.assertNotIn("dd2:enhancement:weapon:2008", active_ids)
        relation_keys = {row[:3] for row in self.plan["relations"]}
        self.assertEqual(len(relation_keys), len(self.plan["relations"]))
        hidden_by_type = {}
        for row in self.plan["entities"]:
            if row["spoiler_hidden"]:
                hidden_by_type[row["entity_type"]] = hidden_by_type.get(
                    row["entity_type"], 0
                ) + 1
        self.assertEqual(hidden_by_type["enemy"], 143)
        self.assertEqual(hidden_by_type["boss"], 47)
        self.assertEqual(sum(
            hidden_by_type.get(key, 0)
            for key in ("item", "weapon", "armor", "ring")
        ), 94)

    def test_assets_are_manifest_backed_pngs(self):
        self.require_authority()
        self.assertEqual(len(self.plan["assets"]), 1108)
        self.assertTrue(all(row["mime_type"] == "image/png" for row in self.plan["assets"]))
        self.assertTrue(all(len(row["sha256"]) == 64 for row in self.plan["assets"]))

    def test_verified_player_stat_and_damage_golden_observations(self):
        self.require_authority()
        progression = self.authority.json(
            "handoff/formulas/player_stat_progression.json"
        )
        formula = self.authority.json("handoff/formulas/player_stat_formula.json")
        stats = player_stats({
            "level": 4,
            "vocation_id": "dd2:vocation:3",
            "leveling_path": [3, 3, 3],
        }, progression, formula)
        self.assertEqual(str(stats["Attack"]), "37.2")
        self.assertEqual(str(stats["Defence"]), "42.2")
        self.assertEqual(str(stats["MagicAttack"]), "72.6")
        self.assertEqual(str(stats["MagicDefence"]), "71.2")
        result = ordinary_damage(
            attack_base="137.39999389648438", enemy_defense="33",
            action_rate="0.1599999964237213",
        )
        self.assertTrue(result["available"])
        self.assertAlmostEqual(float(result["raw_damage"]), 16.703998650074027)
        self.assertFalse(ordinary_damage(
            attack_base="20", enemy_defense="33", action_rate="1",
        )["available"])


class DD2WikiContractTests(SimpleTestCase):
    def test_adapter_uses_canonical_identity_and_route(self):
        self.assertEqual(DD2_ADAPTER.game_id, GAME_ID)
        self.assertEqual(DD2_ADAPTER.route_slug, "dragons-dogma-2")
        self.assertIn("vocation", DD2_ADAPTER.entity_types)
        self.assertIn("boss", DD2_ADAPTER.entity_types)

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
        with patch("app.questlog_web.dd2_wiki.builder_catalog", return_value=catalog):
            with self.assertRaisesRegex(ValueError, "incompatible"):
                normalize_build_state({
                    "vocation_id": "dd2:vocation:1",
                    "slots": {"primary_weapon": "dd2:item:2000"},
                })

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
            "app.questlog_web.dd2_wiki._active_entity_rows",
            return_value=(release, rows),
        ):
            self.assertEqual(builder_catalog(reveal=False)["weapons"], [])
            revealed = builder_catalog(reveal=True)["weapons"]
        self.assertEqual(revealed[0]["name"], "Spoiler weapon")
        self.assertEqual(revealed[0]["equipment"]["attack"], 999)

    def test_routes_and_templates_use_shared_namespaces(self):
        self.assertEqual(
            reverse("questlog_web_database_dragons_dogma_2"),
            "/soulslike/database/dragons-dogma-2/",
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
            reverse("questlog_web_dd2_compare"),
            "/soulslike/database/dragons-dogma-2/compare/",
        )
        for template in (
            "questlog_web/game_wiki_home.html",
            "questlog_web/game_wiki_index.html",
            "questlog_web/game_wiki_search.html",
            "questlog_web/game_wiki_detail.html",
            "questlog_web/game_wiki_detail_v7.html",
            "questlog_web/dd2_builder.html",
            "questlog_web/dd2_builder_v7.html",
            "questlog_web/dd2_equipment_compare.html",
            "questlog_web/dd2_matchup.html",
        ):
            get_template(template)

    def test_builder_has_release_scoped_draft_and_account_save(self):
        source = (
            Path(__file__).resolve().parent
            / "questlog_web/templates/questlog_web/dd2_builder_v7.html"
        ).read_text(encoding="utf-8")
        self.assertIn("questlog:dd2:build:", source)
        self.assertIn("api_dd2_build_save", source)
        self.assertIn("csrfFetch", source)
        self.assertNotIn("dangerouslySetInnerHTML", source)
