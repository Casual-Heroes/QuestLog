import inspect
import json
from contextlib import contextmanager
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.er_err_curios import curio_name_for_goods
from app.questlog_web.views_er_err_catalog import (
    _curio_map_locations,
    _name_index,
    _prepared_map_locations,
    _system_catalog_rows,
    api_er_err_reference_catalog,
    er_err_catalog_detail,
)
from app.questlog_web.views_pages import api_sl_err_curios


class ErrCurioCatalogTests(SimpleTestCase):
    NAMES = (
        "Academy", "Dragonscale", "Fanatic", "Gate", "Knifeprint",
        "Physician", "Poacher", "Ranah", "Scadutear",
    )

    def tearDown(self):
        _system_catalog_rows.cache_clear()
        _name_index.cache_clear()

    def _rows(self):
        payload = {"curios": [{
            "name": name,
            "trigger": f"{name} trigger",
            "choices": [{"name": "Choice", "description": "Effect"}],
            "acquisition": f"Verified acquisition guidance for {name}.",
        } for name in self.NAMES]}
        _system_catalog_rows.cache_clear()
        with patch(
            "app.questlog_web.views_er_err_catalog._view_json_payload",
            return_value=payload,
        ):
            return _system_catalog_rows("err", "curios")

    def test_curios_join_regulation_items_for_icons_and_lore(self):
        academy = next(row for row in self._rows() if row["name"] == "Academy")

        self.assertEqual(academy["base_goods_name"], "Academy Curio")
        self.assertEqual(academy["sealed_goods_name"], "Sealed Academy Curio")
        self.assertTrue(academy["image_url"])
        self.assertIn("Count Ymir", academy["lore"])
        self.assertIn("/goods/goods-1308000-academy-curio/", academy["goods_url"])
        self.assertEqual(curio_name_for_goods("Academy Curio"), "Academy")
        self.assertEqual(curio_name_for_goods("Sealed Curio of Ranah"), "Ranah")

    def test_every_regulation_curio_variant_resolves_to_its_family(self):
        curio_goods = [
            row for row in _name_index("err", "goods").values()
            if 1_301_000 <= int(row.get("id") or 0) <= 1_309_999
            and "curio" in row["name"].casefold()
        ]

        self.assertEqual(len(curio_goods), 117)
        family_counts = {name: 0 for name in self.NAMES}
        for source in curio_goods:
            with self.subTest(goods=source["name"], goods_id=source["id"]):
                family = curio_name_for_goods(source["name"], source["id"])
                self.assertIn(family, family_counts)
                family_counts[family] += 1
                self.assertTrue(_prepared_map_locations("err", "goods", source))

        self.assertEqual(set(family_counts.values()), {13})

    def test_upgraded_and_specialized_curios_link_to_the_family_page(self):
        expectations = {
            "Academy Curio +1": "Academy",
            "Studied Academy Curio +2": "Academy",
            "Physician's Oracle Curio +1": "Physician",
            "Zealous Fanatic's Curio +2": "Fanatic",
        }
        goods = tuple(_name_index("err", "goods").values())
        request = RequestFactory().get("/")
        request.web_user = None
        for goods_name, family in expectations.items():
            source = next(row for row in goods if row["name"] == goods_name)
            with (
                self.subTest(goods=goods_name),
                patch(
                    "app.questlog_web.views_er_err_catalog._route_index",
                    return_value={source["route_key"]: source},
                ),
                patch("app.questlog_web.views_er_err_catalog.render") as render_view,
            ):
                inspect.unwrap(er_err_catalog_detail)(
                    request, "elden-ring-reforged", "goods", source["route_key"],
                )
                item = render_view.call_args.args[2]["item"]
                self.assertTrue(item["map_locations"])
                self.assertTrue(item["related_url"].endswith(f"/curios/{family.casefold()}/"))

    def test_every_curio_has_acquisition_guidance_and_a_map_surface(self):
        exact = anchors = 0
        request = RequestFactory().get("/")
        request.web_user = None
        for source in self._rows():
            with (
                self.subTest(curio=source["name"]),
                patch(
                    "app.questlog_web.views_er_err_catalog._route_index",
                    return_value={source["route_key"]: source},
                ),
                patch("app.questlog_web.views_er_err_catalog.render") as render_view,
            ):
                inspect.unwrap(er_err_catalog_detail)(
                    request, "elden-ring-reforged", "curios", source["route_key"],
                )
                item = render_view.call_args.args[2]["item"]
                self.assertTrue(item["acquisition"])
                self.assertTrue(item["map_locations"])
                for location in item["map_locations"]:
                    self.assertTrue(location["map_url"])
                    exact += location["location_accuracy"] == "exact"
                    anchors += location["location_accuracy"] == "route_anchor"

        self.assertEqual(exact, 7)
        self.assertEqual(anchors, 3)

    def test_goods_and_curio_pages_share_a_map_surface_for_every_curio(self):
        goods = tuple(_name_index("err", "goods").values())
        for curio in self._rows():
            for goods_name in (
                curio["base_goods_name"], curio["sealed_goods_name"],
            ):
                source = next(row for row in goods if row["name"] == goods_name)
                with self.subTest(curio=curio["name"], goods=goods_name):
                    goods_locations = _prepared_map_locations(
                        "err", "goods", source,
                    )
                    curio_locations = _curio_map_locations("err", curio)
                    self.assertTrue(goods_locations)
                    self.assertEqual(
                        goods_locations[0]["map_url"],
                        curio_locations[0]["map_url"],
                    )
                    self.assertEqual(
                        goods_locations[0]["location_accuracy"],
                        curio_locations[0]["location_accuracy"],
                    )

    def test_academy_goods_tiers_use_the_exact_sealed_pickup(self):
        request = RequestFactory().get("/")
        request.web_user = None
        goods = tuple(_name_index("err", "goods").values())
        for goods_name in ("Academy Curio", "Academy Curio +1", "Academy Curio +2"):
            source = next(row for row in goods if row["name"] == goods_name)
            with (
                self.subTest(goods=goods_name),
                patch(
                    "app.questlog_web.views_er_err_catalog._route_index",
                    return_value={source["route_key"]: source},
                ),
                patch("app.questlog_web.views_er_err_catalog.render") as render_view,
            ):
                inspect.unwrap(er_err_catalog_detail)(
                    request, "elden-ring-reforged", "goods", source["route_key"],
                )
            item = render_view.call_args.args[2]["item"]

            self.assertTrue(item["map_locations"])
            self.assertEqual(item["map_locations"][0]["location_accuracy"], "exact")
            self.assertIn("err%3Atreasure%3A4052", item["map_locations"][0]["map_url"])

        plus_one = next(row for row in goods if row["name"] == "Academy Curio +1")
        response = inspect.unwrap(er_err_catalog_detail)(
            request, "elden-ring-reforged", "goods", plus_one["route_key"],
        )
        html = response.content.decode()
        self.assertNotIn("No map location is available for this record", html)
        self.assertIn("Show on map", html)

    def test_goods_api_reports_all_117_curio_variants_with_map_coverage(self):
        request = RequestFactory().get("/")
        response = inspect.unwrap(api_er_err_reference_catalog)(
            request, "err", "goods",
        )
        rows = {
            row["name"]: row for row in json.loads(response.content)["goods"]
        }
        goods_ids = {
            source["name"]: int(source["id"])
            for source in _name_index("err", "goods").values()
        }
        curio_rows = [
            row for row in rows.values()
            if 1_301_000 <= goods_ids.get(row["name"], 0) <= 1_309_999
        ]
        self.assertEqual(len(curio_rows), 117)
        for row in curio_rows:
            with self.subTest(goods=row["name"]):
                self.assertGreater(row["location_count"], 0)
                self.assertNotEqual(
                    row["location_summary"], "Location not yet verified",
                )

    def test_curio_api_exposes_the_regulation_item_icon(self):
        class Result:
            def __init__(self, one=None, rows=()):
                self.one = one
                self.rows = rows

            def fetchone(self):
                return self.one

            def fetchall(self):
                return self.rows

        class Session:
            def execute(self, statement):
                if "section='system'" in str(statement):
                    return Result(one=("Curio overview",))
                return Result(rows=[(
                    "Academy", "Cast a spell", "Studied: Effect", None, None,
                    "Southwest of the Cathedral of Manus Metyr.",
                )])

        @contextmanager
        def session():
            yield Session()

        request = RequestFactory().get("/")
        with patch("app.questlog_web.views_pages.get_db_session", session):
            response = inspect.unwrap(api_sl_err_curios)(request)
        academy = json.loads(response.content)["curios"][0]

        self.assertEqual(academy["base_item_name"], "Academy Curio")
        self.assertEqual(academy["sealed_item_name"], "Sealed Academy Curio")
        self.assertTrue(academy["image_url"])
