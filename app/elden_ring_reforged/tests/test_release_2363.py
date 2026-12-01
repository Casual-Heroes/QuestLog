import json
import inspect
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.template.loader import render_to_string

from app.elden_ring_reforged.data_paths import CATALOG_ROOT, DATA_ROOT
from app.questlog_web.er_err_site_release import (
    _err_map_acquisition_supplement,
    _err_boss_map_replacement,
    _err_map_evidence_update,
    RELEASE_ID,
    ROUNDTABLE_HOLD_MAP_ANCHOR,
    ROUNDTABLE_HOLD_RELOCATED_MARKER_IDS,
    clear_release_cache,
    err_piece_markers,
    item_icon_url,
    map_payload,
    release_manifest,
)
from app.questlog_web.soulslike_database_release import (
    _boss_map_url,
    _soulslike_boss_combat,
    _soulslike_database_patch_history,
    soulslike_weapon_detail,
)
from app.questlog_web.views_er_err_catalog import (
    _ROUNDTABLE_HOLD_QUEST_STEP_IDS,
    _quest_coordinate_location,
    catalog_rows,
)
from app.questlog_web.views_er_err_catalog import er_err_catalog_detail
from app.questlog_web.views_pages import (
    _er_map_payload_with_quests,
    _er_quest_map_markers,
)


class Err2363ReleaseTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.regulation = json.loads(
            (DATA_ROOT / "err_builder_regulation_v2_3_6_3.json").read_text(
                encoding="utf-8"
            )
        )
        cls.goods = json.loads(
            (CATALOG_ROOT / "err_goods.json").read_text(encoding="utf-8")
        )
        cls.aow = json.loads(
            (
                Path(__file__).resolve().parents[2]
                / "questlog_web" / "data" / "soulslike_aow_regulation.json"
            ).read_text(encoding="utf-8")
        )

    def setUp(self):
        clear_release_cache()

    def test_active_release_and_map_are_version_pinned(self):
        self.assertEqual(
            RELEASE_ID, "er-25080141-err-2.3.6.3-complete-site-v7"
        )
        self.assertEqual(release_manifest()["source_release"], "ERR 2.3.6.3")
        self.assertEqual(release_manifest()["maps"]["err"]["marker_count"], 3903)
        payload = map_payload("err")
        self.assertEqual(payload["regulation_version"], "2.3.6.3")
        # The pinned base map remains 3,903 markers; current regulation-backed
        # armor, talisman, weapon, Curio, and item overlays expand the public
        # payload without mutating that source release.
        self.assertGreater(len(payload["markers"]), 8530)
        self.assertGreater(
            sum(not row.get("search_only") for row in payload["markers"]),
            4361,
        )
        self.assertEqual(
            payload["geometry_source"], "ERR 2.3.5.3 (verified unchanged)"
        )

    def test_arcane_knot_tear_uses_crystal_marker_category(self):
        marker = next(
            row for row in map_payload("err")["markers"]
            if row.get("id") == "err:treasure:2245"
        )
        self.assertEqual(marker["kind"], "crystal")
        self.assertEqual(marker["kinds"], ["crystal"])
        tear = next(
            row for row in marker["loot"]
            if row.get("name") == "Arcane-knot Crystal Tear"
        )
        self.assertEqual(tear["category"], "crystal")

    def test_verified_pickup_categories_are_corrected_by_stable_item_id(self):
        supplement = _err_map_acquisition_supplement()
        self.assertEqual(len(supplement["item_kind_overrides"]), 37)
        expected = {
            "err:goods:4361": "spell",
            "err:goods:10010": "golden",
            "err:goods:10020": "tear",
            "err:goods:311000": "spirit",
            "err:goods:2010000": "scadutree_fragment",
            "err:goods:2010100": "revered_spirit_ash",
        }
        for stable_id, category in expected.items():
            self.assertEqual(
                supplement["item_kind_overrides"][stable_id], category,
            )
            marker = next(
                row for row in map_payload("err")["markers"]
                if any(
                    item.get("id") == stable_id
                    for item in row.get("loot", [])
                )
            )
            self.assertIn(category, marker["kinds"])

    def test_exact_enemy_drop_and_radahn_markers_are_available(self):
        markers = map_payload("err")["markers"]
        duelist = next(
            row for row in markers
            if row.get("id")
            == "err:weapon:23040000:exact:340000000:0"
        )
        self.assertEqual((duelist["x"], duelist["y"]), (4991.01, 5793.68))
        self.assertEqual(duelist["kind"], "weapon")
        self.assertEqual(duelist["confidence"], "exact")
        self.assertEqual(duelist["source"], "weapon_exact_location_handoff")
        self.assertEqual(duelist["acquisition_source_type"], "enemy_drop")
        self.assertTrue(any(
            item.get("name") == "Duelist Greataxe"
            for item in duelist["loot"]
        ))
        radahn = next(
            row for row in markers
            if row.get("boss_key") == "Starscourge Radahn (Wailing Dunes)"
        )
        self.assertEqual(radahn["kind"], "boss")
        self.assertEqual((radahn["x"], radahn["y"]), (6228.5, 6825.9))
        self.assertFalse(radahn.get("search_only", False))

        request = RequestFactory().get("/?game=err")
        request.web_user = None
        with patch(
            "app.questlog_web.soulslike_database_release.render"
        ) as render_view:
            inspect.unwrap(soulslike_weapon_detail)(
                request, "Duelist Greataxe", game_id="err",
            )
        context = render_view.call_args.args[2]
        map_query = parse_qs(urlparse(context["weapon_map_url"]).query)
        self.assertEqual(map_query["marker"], [duelist["id"]])
        self.assertEqual(map_query["q"], ["Duelist Greataxe"])
        self.assertEqual(map_query["focus"], ["1"])

    def test_new_map_evidence_is_installed_without_projecting_interiors(self):
        evidence = _err_map_evidence_update()
        self.assertEqual(evidence["counts"]["bosses_newly_resolved_exact"], 10)
        self.assertEqual(evidence["counts"]["bosses_still_ambiguous"], 51)
        self.assertEqual(len(evidence["interior_drop_updates"]), 48)
        self.assertEqual(
            sum(row["placement_count"] for row in evidence["interior_drop_updates"]),
            1763,
        )

        markers = map_payload("err")["markers"]
        greyoll = next(
            row for row in markers
            if row.get("boss_key") == "Elder Dragon Greyoll (Dragonbarrow)"
        )
        self.assertEqual(greyoll["label"], "Elder Dragon Greyoll — Dragonbarrow")
        self.assertEqual(greyoll["layer"], "lands_between")
        self.assertEqual(greyoll["location"], "Dragonbarrow")
        self.assertEqual((greyoll["x"], greyoll["y"]), (5841.864, 6337.923))
        self.assertFalse(greyoll.get("search_only", False))
        self.assertFalse(any(
            row.get("source") == "verified_map_local_placements"
            for row in markers
        ))

    def test_complete_boss_feed_replaces_legacy_markers_by_boss_key(self):
        feed = _err_boss_map_replacement()
        self.assertEqual(len(feed["markers"]), 252)
        self.assertEqual(
            len({row["boss_key"] for row in feed["markers"]}), 252,
        )
        bosses = [
            row for row in map_payload("err")["markers"]
            if row.get("kind") == "boss"
        ]
        self.assertEqual(len(bosses), 252)
        self.assertEqual(len({row["boss_key"] for row in bosses}), 252)
        underground = [row for row in bosses if row.get("region") == "Underground"]
        self.assertEqual(len(underground), 14)
        self.assertTrue(all(row["layer"] == "underground" for row in underground))
        self.assertTrue(all(
            row["source"] == "verified_underground_area_anchor"
            for row in underground
        ))
        self.assertTrue(all(row["area_level"] for row in underground))
        self.assertTrue(all(
            "exact arena position is not available" in row["description"]
            for row in underground
        ))
        self.assertTrue(all(
            (row["x"], row["y"]) != (5248, 5248)
            for row in underground
        ))

        astel_key = "Astel, Naturalborn of the Void (Grand Cloister)"
        astel = next(row for row in bosses if row["boss_key"] == astel_key)
        query = parse_qs(urlparse(_boss_map_url(
            "err", astel_key, {"name": "Astel, Naturalborn of the Void"},
        )).query)
        self.assertEqual(query["marker"], [astel["id"]])
        self.assertEqual(query["layer"], ["underground"])

    def test_existing_exact_piece_placements_are_preserved(self):
        pieces = err_piece_markers()
        self.assertEqual(len(pieces), 869)
        self.assertEqual(
            sum(row["kind"] == "rune_piece" for row in pieces), 723
        )
        self.assertEqual(
            sum(row["kind"] == "ember_piece" for row in pieces), 146
        )

    def test_new_note_has_clean_text_icon_and_purchase(self):
        self.assertEqual(len(self.goods), 4250)
        note = next(row for row in self.goods if row["id"] == 8722)
        self.assertEqual(note["name"], "Gilded Note: Redemption Calls")
        self.assertIn("Open the item to examine it.", note["description"])
        self.assertEqual(
            note["acquisitions"],
            [{
                "type": "purchase",
                "label": "Merchant purchase",
                "price": 200,
                "quantity": 1,
                "source_id": 101897,
            }],
        )
        self.assertIn(
            "/icons/item/",
            item_icon_url("err", "item", "Gilded Note: Redemption Calls"),
        )

    def test_new_note_detail_context_exposes_purchase(self):
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request,
                "elden-ring-reforged",
                "goods",
                "goods-8722-gilded-note-redemption-calls",
            )
        item = render_view.call_args.args[2]["item"]
        self.assertEqual(item["acquisitions"][0]["price"], 200)
        self.assertTrue(item["image_url"])

    def test_changed_builder_rows_are_promoted(self):
        self.assertEqual(self.regulation["regulation_version"], "2.3.6.3")
        self.assertEqual(
            self.regulation["weapons"]["Buckler"]["Bestial"]["scaling"]["str"],
            0.75,
        )
        self.assertEqual(
            self.regulation["armor"]["Carian Knight Armor (Altered)"]["defense"]["mag"],
            11.8,
        )
        self.assertEqual(self.regulation["magic"]["Black Blade"]["fp_cost"], 440)
        self.assertEqual(self.regulation["magic"]["Rancorcall"]["fp_cost"], 260)

    def test_stoneshield_claws_are_published_from_v2_handoff(self):
        variants = self.regulation["weapons"]["Stoneshield Claws"]
        weapon = variants["Standard"]
        self.assertEqual(weapon["regulation_id"], 32400000)
        self.assertEqual(weapon["weapon_type_id"], 69)
        self.assertEqual(weapon["weapon_role"], "shields")
        self.assertEqual(weapon["max_upgrade"], 10)
        self.assertEqual(weapon["requirements"], {"str": 52, "dex": 8})
        self.assertEqual(weapon["attack"], {"0": 111})
        self.assertIn(
            "/icons/weapon/",
            item_icon_url("err", "weapon", "Stoneshield Claws"),
        )
        self.assertFalse(
            item_icon_url("elden_ring", "weapon", "Stoneshield Claws")
        )
        rule = self.aow["games"]["err"]["weapon_rules"]["Stoneshield Claws"]
        self.assertEqual(rule["native_skill"]["name"], "Stone Fortress")
        self.assertEqual(rule["native_skill"]["fp_cost"], 330)
        acquisition = map_payload("err")["markers"]
        marker = next(
            row for row in acquisition
            if row.get("id") == "err:interior:lake-of-rot:stoneshield-claws"
        )
        self.assertEqual(marker["layer"], "underground")
        self.assertEqual(marker["lot_id"], 12010450)

    def test_stoneshield_detail_has_skill_guard_and_acquisition(self):
        request = RequestFactory().get("/?game=err")
        request.web_user = None
        with patch("app.questlog_web.soulslike_database_release.render") as render_view:
            inspect.unwrap(soulslike_weapon_detail)(
                request, "Stoneshield Claws", game_id="err",
            )
        context = render_view.call_args.args[2]
        self.assertEqual(context["weapon_native_skill"]["name"], "Stone Fortress")
        self.assertEqual(context["weapon_native_skill"]["fp_cost"], 330)
        self.assertEqual(context["weapon_guard"]["physical"], 92)
        self.assertEqual(context["weapon_guard"]["guard_boost"], 68)
        self.assertEqual(len(context["weapon_acquisition"]), 1)
        acquisition = context["weapon_acquisition"][0]
        self.assertEqual(acquisition["source_label"], "Map pickup")
        self.assertEqual(acquisition["label"], "Corpse in the Lake of Rot")
        self.assertEqual(
            acquisition["description"], "Found on a corpse in the Lake of Rot."
        )
        map_query = parse_qs(urlparse(context["weapon_map_url"]).query)
        self.assertEqual(map_query["layer"], ["underground"])
        self.assertEqual(map_query["x"], ["2018"])
        self.assertEqual(map_query["y"], ["4830"])
        self.assertEqual(map_query["kinds"], ["weapon"])
        self.assertEqual(map_query["focus"], ["1"])
        self.assertEqual(
            map_query["marker"],
            ["err:interior:lake-of-rot:stoneshield-claws"],
        )
        player_copy = " ".join(
            str(acquisition.get(key) or "")
            for key in ("source_label", "label", "description")
        )
        for internal_term in (
            "12010450", "50003240", "m12_01", "verified", "shop listing",
        ):
            self.assertNotIn(internal_term, player_copy.lower())
        rendered = render_to_string(
            "questlog_web/soulslike_weapon_detail.html", context,
        )
        self.assertIn("Corpse in the Lake of Rot", rendered)
        self.assertIn("Found on a corpse in the Lake of Rot.", rendered)
        for internal_term in (
            "12010450", "50003240", "m12_01", "verified underground region",
            "Shop listing", "Item lot", "Shop lineup",
        ):
            self.assertNotIn(internal_term, rendered)

    def test_scepter_of_serenity_is_purchase_without_invented_map_pin(self):
        request = RequestFactory().get("/?game=err")
        request.web_user = None
        with patch(
            "app.questlog_web.soulslike_database_release.render"
        ) as render_view:
            inspect.unwrap(soulslike_weapon_detail)(
                request, "Scepter of Serenity", game_id="err",
            )
        context = render_view.call_args.args[2]
        self.assertEqual(context["weapon_map_url"], "")
        self.assertEqual(len(context["weapon_acquisition"]), 1)
        acquisition = context["weapon_acquisition"][0]
        self.assertEqual(acquisition["source_label"], "Purchased")
        self.assertEqual(acquisition["label"], "Merchant purchase")
        self.assertEqual(acquisition["price"], 10)
        player_copy = " ".join(str(value) for value in acquisition.values())
        self.assertNotIn("Mohgwyn", player_copy)
        self.assertNotIn("Bloodflame Talons", player_copy)

    def test_map_deep_links_open_the_requested_marker(self):
        template = (
            Path(__file__).resolve().parents[2]
            / "questlog_web" / "templates" / "questlog_web"
            / "er_err_world_map.html"
        ).read_text(encoding="utf-8")
        switcher = (
            Path(__file__).resolve().parents[2]
            / "questlog_web" / "templates" / "questlog_web"
            / "_map_game_switcher.html"
        ).read_text(encoding="utf-8")
        self.assertIn("focusRequestedMarker()", template)
        self.assertIn("params.get('focus')==='1'", template)
        self.assertIn("String(row.id)===markerId", template)
        self.assertIn("openPopup(target,false)", template)
        self.assertIn("'focus','marker'", switcher)

    def test_dung_eater_uses_verified_map_anchors(self):
        expected = {
            "dung-eater:001": ("lands_between", 4464.0, 3401.5),
            "dung-eater:003": ("lands_between", 4349.6, 3487.0),
            "dung-eater:004": ("lands_between", 4367.3, 3153.6),
            "dung-eater:005": ("lands_between", 4349.6, 3487.0),
        }
        for game in ("elden_ring", "err"):
            quest = next(
                row for row in catalog_rows(game, "quests")
                if row.get("quest_id") == "dung-eater"
            )
            actual = {
                row["step_id"]: (row["layer"], row["x"], row["y"])
                for row in quest["locations"]
            }
            self.assertEqual(actual, expected)
            self.assertNotIn("dung-eater:002", actual)

    def test_community_quest_pixels_keep_valid_relocated_destinations(self):
        for game in ("elden_ring", "err"):
            for quest in catalog_rows(game, "quests"):
                published = {
                    location.get("step_id")
                    for location in quest.get("locations") or ()
                }
                for step in quest.get("steps") or ():
                    if (step.get("coordinate") or {}).get("space") == "community_map_pixel":
                        if step.get("step_id") in _ROUNDTABLE_HOLD_QUEST_STEP_IDS:
                            self.assertIn(step.get("step_id"), published)
                            location = next(
                                row for row in quest["locations"]
                                if row.get("step_id") == step.get("step_id")
                            )
                            self.assertEqual(location.get("world"), ROUNDTABLE_HOLD_MAP_ANCHOR["world"])
                            self.assertLess(location["x"], 1800)
                            self.assertGreater(location["y"], 7400)
                            continue
                        self.assertIn(step.get("step_id"), published)

    def test_roundtable_hold_records_are_relocated_with_the_grace(self):
        for game in ("elden_ring", "err"):
            markers = map_payload(game)["markers"]
            marker_ids = {marker.get("id") for marker in markers}
            self.assertTrue(ROUNDTABLE_HOLD_RELOCATED_MARKER_IDS <= marker_ids)
            grace = next(
                row for row in markers
                if row.get("id") == ROUNDTABLE_HOLD_MAP_ANCHOR["marker_id"]
            )
            self.assertEqual(grace["layer"], "lands_between")
            self.assertAlmostEqual(grace["x"], 1706.33)
            self.assertAlmostEqual(grace["y"], 7471.78)
            for npc in catalog_rows(game, "npcs"):
                for location in npc.get("locations") or ():
                    self.assertNotIn(
                        location.get("marker_id"),
                        {f"n{marker_id}" for marker_id in range(1553, 1571)},
                    )
                    if location.get("marker_id") in {
                        f"reference:n{marker_id}" for marker_id in range(1553, 1571)
                    }:
                        self.assertLess(location["x"], 1800)
                        self.assertGreater(location["y"], 7400)

    def test_public_map_keeps_other_quests_out_of_roundtable_ocean_cluster(self):
        expected_counts = {"elden_ring": 54, "err": 60}
        for game, expected_count in expected_counts.items():
            _er_quest_map_markers.cache_clear()
            markers = [
                row for row in _er_map_payload_with_quests(game)["markers"]
                if row.get("kind") == "quest"
            ]
            self.assertEqual(len(markers), expected_count)
            self.assertFalse([
                row for row in markers
                if 2750 <= float(row["x"]) <= 2950
                and 7500 <= float(row["y"]) <= 7700
            ])

    def test_exact_err_world_quest_coordinates_are_projected_without_interiors(self):
        quests = json.loads(
            (CATALOG_ROOT / "err_quests.json").read_text(encoding="utf-8")
        )["records"]
        quest_steps = {
            step["step_id"]: step
            for quest in quests for step in quest.get("steps", [])
        }
        expected = {
            "asimi-silver-tear:002": ("lands_between", 5600.606, 6427.123),
            "trina-follower:004": ("lands_between", 3199.21, 3256.847),
            "trina-follower:005": ("lands_between", 1784.804, 4776.722),
            "trina-follower:007": ("lands_between", 1785.289, 4781.671),
        }
        for step_id, coordinates in expected.items():
            location = _quest_coordinate_location(quest_steps[step_id])
            self.assertEqual(location["layer"], coordinates[0])
            self.assertAlmostEqual(location["x"], coordinates[1], places=3)
            self.assertAlmostEqual(location["y"], coordinates[2], places=3)
            self.assertNotRegex(location["world"], r"m\d{2}_")
            self.assertNotIn("verified", location["world"].casefold())
        self.assertIsNone(
            _quest_coordinate_location(quest_steps["asimi-silver-tear:003"])
        )

    def test_roundtable_weapons_link_to_their_relocated_markers(self):
        marker_ids = {
            "Clinging Bone": "reference:i691",
            "Cipher Pata": "reference:i692",
            "Crepus's Black-Key Crossbow": "reference:i693",
        }
        for game in ("elden_ring", "err"):
            for weapon_name, marker_id in marker_ids.items():
                request = RequestFactory().get(f"/?game={game}")
                request.web_user = None
                with patch(
                    "app.questlog_web.soulslike_database_release.render"
                ) as render_view:
                    inspect.unwrap(soulslike_weapon_detail)(
                        request, weapon_name, game_id=game,
                    )
                context = render_view.call_args.args[2]
                map_query = parse_qs(urlparse(context["weapon_map_url"]).query)
                self.assertEqual(map_query["marker"], [marker_id])
                self.assertEqual(map_query["kinds"], ["weapon"])
                self.assertLess(int(map_query["x"][0]), 1800)
                self.assertGreater(int(map_query["y"][0]), 7400)
                self.assertEqual(len(context["weapon_acquisition"]), 1)
                acquisition = context["weapon_acquisition"][0]
                self.assertIn("Roundtable Hold", acquisition["label"])
                self.assertNotIn("[LD", acquisition["label"])
                rendered = render_to_string(
                    "questlog_web/soulslike_weapon_detail.html", context,
                )
                self.assertIn("Show on map", rendered)

    def test_changed_astel_row_and_patch_history_are_current(self):
        boss_release = _soulslike_boss_combat()["games"]["err"]
        self.assertEqual(boss_release["regulation_version"], "2.3.7.1")
        profile = boss_release["bosses"][
            "Astel, Naturalborn of the Void (Grand Cloister)"
        ]
        self.assertEqual(profile["hp"], 6766)
        self.assertEqual(profile["stance"], 140)
        self.assertEqual(
            profile["regulation_verification"]["game_version"], "2.3.7.1"
        )
        history = _soulslike_database_patch_history("err")
        self.assertEqual(history["current"], "2.3.7.1")
        self.assertEqual(history["compared_with"], "2.3.6.3")
