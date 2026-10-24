import inspect
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_er_err_catalog import (
    _name_index,
    _quest_goods_link_index,
    _quest_boss_links,
    _quest_npc_link_index,
    _quest_related_catalog_links,
    _quest_reference_index,
    _raw_catalog_rows,
    _route_index,
    _remembrance_exchange_links,
    catalog_rows,
    er_err_catalog_detail,
)
from app.questlog_web.views_pages import (
    _er_map_payload_with_quests,
    _er_quest_map_markers,
    _present_er_map_marker,
)


class ErErrQuestCatalogTests(SimpleTestCase):
    def setUp(self):
        for cached in (
            catalog_rows, _raw_catalog_rows, _route_index, _name_index,
            _quest_reference_index, _quest_npc_link_index,
            _quest_goods_link_index,
        ):
            cached.cache_clear()
        _er_quest_map_markers.cache_clear()

    def test_complete_handoff_counts_load_for_each_game(self):
        er = catalog_rows("elden_ring", "quests")
        err = catalog_rows("err", "quests")

        self.assertEqual(len(er), 41)
        self.assertEqual(sum(len(row["steps"]) for row in er), 256)
        self.assertEqual(len(err), 43)
        self.assertEqual(sum(len(row["steps"]) for row in err), 270)

    def test_npc_death_and_hostility_warnings_are_preserved_for_every_quest(self):
        for game in ("elden_ring", "err"):
            for quest in catalog_rows(game, "quests"):
                original = [
                    str(value).strip() for value in quest.get("failure_conditions") or []
                    if str(value or "").strip()
                ]
                partitioned = list(quest["npc_consequences"]) + list(quest["other_failure_conditions"])
                self.assertCountEqual(partitioned, original, quest["quest_id"])

    def test_alexander_documents_early_kill_reward_and_final_reward_loss(self):
        for game in ("elden_ring", "err"):
            alexander = next(
                row for row in catalog_rows(game, "quests")
                if row["quest_id"] == "alexander"
            )
            outcome = alexander["alternate_outcomes"][0]

            self.assertIn("first meeting", outcome["when"])
            self.assertEqual(outcome["reward_links"][0]["name"], "Warrior Jar Shard")
            self.assertIn("Shard of Alexander", {row["name"] for row in outcome["forfeit_links"]})
            expected_slug = "elden-ring-reforged" if game == "err" else "elden-ring"
            self.assertIn(f"/{expected_slug}/", outcome["reward_links"][0]["url"])
            oil_step = next(step for step in alexander["steps"] if step["step_id"] == "alexander:003")
            gelmir_step = next(step for step in alexander["steps"] if step["step_id"] == "alexander:004")
            self.assertTrue(oil_step["optional"])
            self.assertIn("does not block", oil_step["warning_or_failure_condition"])
            self.assertEqual(gelmir_step["prerequisites"], ["alexander:002"])
            self.assertFalse(any("No oil, no Shard" in value for value in alexander["failure_conditions"]))

    def test_reforged_only_quests_do_not_contaminate_elden_ring(self):
        er_ids = {row["quest_id"] for row in catalog_rows("elden_ring", "quests")}
        err_ids = {row["quest_id"] for row in catalog_rows("err", "quests")}

        self.assertNotIn("asimi-silver-tear", er_ids)
        self.assertNotIn("trina-follower", er_ids)
        self.assertIn("asimi-silver-tear", err_ids)
        self.assertIn("trina-follower", err_ids)

    def test_quest_npc_filter_includes_real_and_quest_only_characters(self):
        er = catalog_rows("elden_ring", "npcs")
        err = catalog_rows("err", "npcs")

        self.assertEqual(sum(row["kind"] == "Quest NPC" for row in er), 54)
        self.assertEqual(sum(row["kind"] == "Quest NPC" for row in err), 56)
        self.assertEqual(
            next(row for row in er if row["name"] == "Alexander, Warrior Jar")["kind"],
            "Quest NPC",
        )
        self.assertNotIn("Asimi, Silver Tear", {row["name"] for row in er})
        self.assertIn("Asimi, Silver Tear", {row["name"] for row in err})

    def test_only_safely_projected_steps_receive_map_locations(self):
        er = catalog_rows("elden_ring", "quests")
        err = catalog_rows("err", "quests")

        self.assertEqual(sum(len(row["locations"]) for row in er), 54)
        self.assertEqual(sum(len(row["locations"]) for row in err), 56)
        self.assertEqual(
            {location["layer"] for row in err for location in row["locations"]},
            {"lands_between", "underground", "shadow_realm"},
        )

    def test_safe_quest_steps_are_visible_and_linked_on_each_map(self):
        self.assertEqual(len(_er_quest_map_markers("elden_ring")), 54)
        self.assertEqual(len(_er_quest_map_markers("err")), 56)

        payload = _er_map_payload_with_quests("err")
        quest_kind = next(row for row in payload["kinds"] if row["id"] == "quest")
        marker = next(row for row in payload["markers"] if row.get("kind") == "quest")
        presented = _present_er_map_marker("err", marker)

        self.assertEqual(quest_kind["count"], 56)
        self.assertTrue(quest_kind["image_url"])
        self.assertIn("/elden-ring-reforged/quests/", presented["url"])
        self.assertIn("#", presented["url"])

    def test_err_only_quest_markers_use_the_current_map_projection(self):
        markers = {row["id"]: row for row in _er_quest_map_markers("err")}
        expected = {
            "err:quest:asimi-silver-tear:001": (5600.6063232421875, 6425.438980102539),
            "err:quest:trina-follower:001": (1786.3323211669922, 4790.952880859375),
        }

        for marker_id, (x, y) in expected.items():
            marker = markers[marker_id]
            self.assertEqual(marker["layer"], "lands_between")
            self.assertAlmostEqual(marker["x"], x)
            self.assertAlmostEqual(marker["y"], y)

    def test_detail_context_contains_start_to_finish_route(self):
        ranni = next(
            row for row in catalog_rows("elden_ring", "quests")
            if row["quest_id"] == "ranni"
        )
        request = RequestFactory().get("/")
        request.web_user = None

        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring", "quests", ranni["route_key"]
            )

        context = render_view.call_args.args[2]
        item = context["item"]
        self.assertEqual(item["name"], "Ranni the Witch")
        self.assertGreaterEqual(len(item["steps"]), 10)
        self.assertTrue(item["failure_conditions"])
        self.assertTrue(item["rewards"])
        self.assertTrue(any(step["map_url"] for step in item["steps"]))
        self.assertTrue(item["npc_links"])
        self.assertTrue(all(
            npc["url"].startswith("/soulslike/database/elden-ring/npcs/")
            for npc in item["npc_links"]
        ))
        self.assertIn("Fingerslayer Blade", {
            linked_item["name"] for linked_item in item["quest_item_links"]
        })
        self.assertIn("Dark Moon Ring", {
            linked_item["name"] for linked_item in item["quest_item_links"]
        })
        self.assertTrue(all(
            not quest["url"] or "/elden-ring/quests/" in quest["url"]
            for quest in item["related_quest_links"]
        ))

    def test_fia_quest_links_exact_items_equipment_magic_and_bosses(self):
        fia = next(
            row for row in catalog_rows("err", "quests")
            if row["quest_id"] == "fia"
        )

        goods = {
            row["name"] for row in _quest_goods_link_index("err")[0][fia["route_key"]]
        }
        related = {
            row["name"]: row for row in _quest_related_catalog_links("err", fia)
        }
        bosses = {
            row["name"]: row for row in _quest_boss_links("err", fia)
        }

        self.assertIn("Remembrance of the Lichdragon", goods)
        self.assertIn("Cursemark of Death", goods)
        self.assertIn("Twinned Armor", related)
        self.assertIn("Stargazer Heirloom", related)
        self.assertIn("Fia's Mist", related)
        self.assertIn("Inseparable Sword", related)
        self.assertNotIn("Dagger", related)
        self.assertIn("Fia's Champions", bosses)
        self.assertIn("Lichdragon Fortissax", bosses)
        self.assertTrue(all("game=err" in row["url"] for row in bosses.values()))

    def test_fia_detail_exposes_shared_relationship_sections(self):
        fia = next(
            row for row in catalog_rows("err", "quests")
            if row["quest_id"] == "fia"
        )
        request = RequestFactory().get("/")
        request.web_user = None

        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring-reforged", "quests", fia["route_key"]
            )

        item = render_view.call_args.args[2]["item"]
        self.assertTrue(item["map_locations"])
        self.assertTrue(item["quest_item_links"])
        self.assertTrue(item["related_catalog_links"])
        self.assertTrue(item["boss_links"])

    def test_player_facing_template_has_full_quest_sections(self):
        template = Path(
            "app/questlog_web/templates/questlog_web/er_err_catalog_detail.html"
        ).read_text(encoding="utf-8")

        self.assertIn("Start-to-finish quest steps", template)
        self.assertIn("Choices and failure points", template)
        self.assertIn("Quest rewards", template)
        self.assertIn("Other choices and their rewards", template)
        self.assertIn("Death, hostility, and quest lockouts", template)
        self.assertIn("data-quest-spoilers", template)
        self.assertIn("wiki_quest_spoiler_summary.html", template)
        self.assertNotIn("<details open", template)
        self.assertNotIn("QuestLog will add exact steps", template)

    def test_npc_page_links_quests_items_and_map_without_cross_game_urls(self):
        ranni_npc = next(
            row for row in catalog_rows("elden_ring", "npcs")
            if row["name"] == "Ranni the Witch"
        )
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring", "npcs", ranni_npc["route_key"]
            )
        item = render_view.call_args.args[2]["item"]

        self.assertIn("Ranni the Witch", {quest["name"] for quest in item["quest_links"]})
        self.assertIn("Dark Moon Ring", {goods["name"] for goods in item["quest_item_links"]})
        self.assertTrue(all(
            "/elden-ring/" in quest["url"] and "elden-ring-reforged" not in quest["url"]
            for quest in item["quest_links"]
        ))
        self.assertTrue(any(quest["map_url"] for quest in item["quest_links"]))

    def test_npc_show_on_map_filters_to_that_npc(self):
        alexander = next(
            row for row in catalog_rows("elden_ring", "npcs")
            if row["name"] == "Alexander, Warrior Jar"
        )
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring", "npcs", alexander["route_key"]
            )
        map_url = render_view.call_args.args[2]["item"]["map_locations"][0]["map_url"]
        query = parse_qs(urlparse(map_url).query)

        self.assertEqual(query["q"], ["Alexander, Warrior Jar"])
        self.assertEqual(query["kinds"], ["npc"])

    def test_goods_page_links_back_to_quest_and_characters(self):
        ring = next(
            row for row in catalog_rows("elden_ring", "goods")
            if row["name"] == "Dark Moon Ring"
        )
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring", "goods", ring["route_key"]
            )
        quest = next(
            row for row in render_view.call_args.args[2]["item"]["quest_links"]
            if row["name"] == "Ranni the Witch"
        )

        self.assertTrue(quest["url"].endswith("/quests/quest-ranni-ranni-the-witch/"))
        self.assertIn("Ranni the Witch", {npc["name"] for npc in quest["npc_links"]})

    def test_lichdragon_remembrance_shows_verified_err_exchanges_and_costs(self):
        remembrance = next(
            row for row in catalog_rows("err", "goods")
            if row["id"] == 2960
        )
        rewards = {
            row["name"]: row
            for row in _remembrance_exchange_links("err", remembrance)
        }

        self.assertEqual(
            set(rewards),
            {"Fortissax's Lightning Spear", "Death Lightning"},
        )
        self.assertTrue(all(row["rune_cost"] == 10000 for row in rewards.values()))
        self.assertTrue(all(row["quantity"] == 1 for row in rewards.values()))
        self.assertTrue(all(
            "/elden-ring-reforged/goods/" in row["url"]
            for row in rewards.values()
        ))

        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request,
                "elden-ring-reforged",
                "goods",
                remembrance["route_key"],
            )
        item = render_view.call_args.args[2]["item"]
        self.assertEqual(len(item["remembrance_exchanges"]), 2)
        self.assertEqual(item["sell_value"], 30000)
        self.assertEqual(item["acquisitions"], [])

    def test_reforged_custom_quest_npcs_and_items_stay_in_reforged(self):
        err_npcs = catalog_rows("err", "npcs")
        er_npcs = catalog_rows("elden_ring", "npcs")
        asimi = next(row for row in err_npcs if row["name"] == "Asimi, Silver Tear")

        self.assertTrue(asimi["quest_only"])
        self.assertNotIn("Asimi, Silver Tear", {row["name"] for row in er_npcs})
        quests = _quest_npc_link_index("err")[1][asimi["route_key"]]
        goods = _quest_goods_link_index("err")[0][quests[0]["route_key"]]
        self.assertIn("Asimi's Husk", {row["name"] for row in goods})
        self.assertTrue(all(
            "/elden-ring-reforged/" in link["url"]
            for link in _quest_npc_link_index("err")[0][quests[0]["route_key"]]
        ))

    def test_database_exposes_quests_and_rebuild_preserves_handoff(self):
        release = Path("app/questlog_web/soulslike_database_release.py").read_text(encoding="utf-8")
        command = Path(
            "app/management/commands/build_er_err_reference_catalogs.py"
        ).read_text(encoding="utf-8")

        self.assertIn("('npcs', 'NPCs'), ('quests', 'Quests')", release)
        self.assertIn("preserved quest routes", command)
        self.assertNotIn('self._write(output / f"{game}_quests.json", [])', command)
