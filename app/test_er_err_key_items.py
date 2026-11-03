import inspect
import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_er_err_catalog import (
    _name_index,
    _prepared_map_locations,
    _raw_catalog_rows,
    _route_index,
    api_er_err_reference_catalog,
    catalog_rows,
    er_err_catalog_detail,
)
from app.questlog_web.views_pages import (
    _er_goods_event_map_markers,
    _er_map_payload_with_quests,
)
from app.questlog_web.er_err_site_release import map_payload


class ErErrKeyItemCatalogTests(SimpleTestCase):
    def setUp(self):
        for cached in (catalog_rows, _raw_catalog_rows, _route_index, _name_index):
            cached.cache_clear()
        _er_goods_event_map_markers.cache_clear()
        map_payload.cache_clear()

    def test_mohgs_shackle_has_complete_record_and_area_anchored_pickup(self):
        expected_ids = {
            "elden_ring": "er:goods:2150",
            "err": "err:goods:2150",
        }
        for game, stable_id in expected_ids.items():
            with self.subTest(game=game):
                row = next(
                    item for item in catalog_rows(game, "goods")
                    if item.get("stable_id") == stable_id
                )
                self.assertEqual(row["kind"], "Reusable tool")
                self.assertEqual(row["category"], "reusable_tool")
                self.assertEqual(row["max_quantity"], 1)
                self.assertFalse(row["consumed_on_use"])
                self.assertEqual(row["behavior"]["effect_radius"], 25.0)
                self.assertEqual(
                    row["behavior"]["maximum_successful_uses_per_encounter"],
                    2,
                )
                self.assertEqual(row["behavior"]["restrain_duration_seconds"], 5)
                self.assertEqual(row["behavior"]["works_against"], [
                    "Mohg, the Omen", "Mohg, Lord of Blood",
                ])
                self.assertIn("five seconds", row["summary"])
                self.assertIn("stops working in Phase 2", row["behavior"]["limitations"])
                self.assertIn("Bloodboon Ritual (Nihil)", row["behavior"]["limitations"])
                self.assertIn("power—enough", row["caption"])

                locations = _prepared_map_locations(game, "goods", row)
                self.assertEqual(len(locations), 1)
                self.assertEqual(locations[0]["source_id"], 35000310)
                self.assertEqual(locations[0]["quantity"], 1)
                self.assertEqual(
                    locations[0]["description"],
                    "Found in the lower sewers of the Subterranean "
                    "Shunning-Grounds beneath Leyndell.",
                )
                marker = next(
                    value for value in map_payload(game)["markers"]
                    if value.get("id") == (
                        f"{stable_id}:m35_00_00_00:AEG099_990_9001"
                    )
                )
                self.assertTrue(marker["area_level"])
                self.assertEqual(marker["source_map_id"], "m35_00_00_00")
                self.assertEqual(marker["source_local_position"], {
                    "x": -101.524, "y": -138.364, "z": -256.396,
                })
                self.assertFalse(marker["in_chest"])
                self.assertIn("from the ground", marker["how_to_get"])
                public_copy = " ".join((
                    marker["description"], marker["how_to_get"],
                )).casefold()
                for internal_term in (
                    "record", "atlas", "coordinate", "map id", "preserved",
                ):
                    self.assertNotIn(internal_term, public_copy)

    def _payload(self, game):
        request = RequestFactory().get("/", {"kind": "key item"})
        response = inspect.unwrap(api_er_err_reference_catalog)(request, game, "goods")
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def test_each_game_exposes_its_complete_key_item_slice(self):
        er = self._payload("elden_ring")
        err = self._payload("err")

        self.assertEqual(er["count"], 282)
        self.assertEqual(err["count"], 449)
        self.assertTrue(all(row["kind"] == "Key item" for row in er["goods"] + err["goods"]))
        self.assertFalse(any(row["name"].startswith("[DEV]") for row in err["goods"]))

    def test_reforged_only_key_items_do_not_contaminate_elden_ring(self):
        er_names = {row["name"] for row in self._payload("elden_ring")["goods"]}
        err_names = {row["name"] for row in self._payload("err")["goods"]}

        self.assertNotIn("Academy Curio", er_names)
        self.assertIn("Academy Curio", err_names)
        self.assertNotIn("Asimi's Husk", er_names)
        self.assertIn("Asimi's Husk", err_names)

    def test_key_items_link_to_full_item_pages(self):
        row = next(
            item for item in self._payload("elden_ring")["goods"]
            if item["name"] == "Fingerslayer Blade"
        )

        self.assertIn("/elden-ring/goods/", row["detail_url"])
        self.assertTrue(row["image_url"])

    def test_goods_show_on_map_filters_to_the_selected_item(self):
        flesh = next(
            row for row in catalog_rows("elden_ring", "goods")
            if row["name"] == "Exalted Flesh"
        )
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring", "goods", flesh["route_key"]
            )
        locations = render_view.call_args.args[2]["item"]["map_locations"]

        self.assertEqual(len(locations), 3)
        for location in locations:
            query = parse_qs(urlparse(location["map_url"]).query)
            self.assertEqual(query["q"], ["Exalted Flesh"])

    @patch("app.questlog_web.views_er_err_catalog.map_item_acquisitions")
    def test_piece_goods_use_one_link_for_the_complete_marker_set(self, acquisitions):
        acquisitions.return_value = [
            {
                "map_layer": (
                    "lands_between" if index < 604 else "underground"
                ),
                "map_x": index,
                "map_y": index,
            }
            for index in range(723)
        ]
        source = {"name": "Rune Piece", "event_locations": []}

        locations = _prepared_map_locations("err", "goods", source)

        self.assertEqual(len(locations), 1)
        self.assertEqual(locations[0]["placement_count"], 723)
        self.assertEqual(
            locations[0]["display_label"], "723 exact mapped placements",
        )
        query = parse_qs(urlparse(locations[0]["map_url"]).query)
        self.assertEqual(query["kinds"], ["rune_piece"])
        self.assertEqual(query["q"], ["Rune Piece"])
        self.assertEqual(query["zoom"], ["1"])

    def test_area_level_goods_links_have_a_filterable_map_marker(self):
        painting = next(
            row for row in catalog_rows("elden_ring", "goods")
            if row["name"] == '"Champion\'s Song" Painting'
        )
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring", "goods", painting["route_key"]
            )
        map_url = render_view.call_args.args[2]["item"]["map_locations"][0]["map_url"]
        query = parse_qs(urlparse(map_url).query)
        matching_markers = [
            marker for marker in _er_map_payload_with_quests("elden_ring")["markers"]
            if marker.get("label") == painting["name"]
        ]

        self.assertEqual(query["q"], [painting["name"]])
        self.assertTrue(matching_markers)
        self.assertIn("not expose an exact pickup point", matching_markers[0]["description"])

    def test_shared_database_navigation_uses_full_reference_endpoint(self):
        release = Path("app/questlog_web/soulslike_database_release.py").read_text(encoding="utf-8")
        template = Path("app/questlog_web/templates/questlog_web/soulslike_database.html").read_text(encoding="utf-8")

        self.assertIn("('items', 'Quest & Key Items')", release)
        self.assertIn("goods/?kind=key%20item", template)
        self.assertNotIn("items: '/api/soulslike/err/items/'", template)
