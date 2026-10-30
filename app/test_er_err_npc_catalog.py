import inspect
from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_er_err_catalog import (
    _name_index,
    _raw_catalog_rows,
    _route_index,
    catalog_rows,
    er_err_catalog_detail,
)


class ErErrNpcCatalogTests(SimpleTestCase):
    def setUp(self):
        for cached in (catalog_rows, _raw_catalog_rows, _route_index, _name_index):
            cached.cache_clear()

    def test_abandoned_merchant_has_player_facing_location_context(self):
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request,
                "elden-ring-reforged",
                "npcs",
                "npc-1-abandoned-merchant",
            )
        item = render_view.call_args.args[2]["item"]

        self.assertEqual(item["npc_role"], "Merchant")
        self.assertEqual(item["area_names"], ("Siofra River",))
        self.assertIn("Siofra River", item["description"])
        self.assertEqual(
            item["map_locations"][0]["nearest_grace"],
            "Worshippers' Woods",
        )
        self.assertIn("Closest mapped Site of Grace", item["map_locations"][0]["description"])
        self.assertIn("marker=n1575", item["map_locations"][0]["map_url"])

    def test_npc_template_uses_npc_specific_sections(self):
        detail = Path(
            "app/questlog_web/templates/questlog_web/er_err_catalog_detail.html"
        ).read_text(encoding="utf-8")

        self.assertIn('aria-label="NPC overview"', detail)
        self.assertIn("Where to find {{ item.name }}", detail)
        self.assertIn("{{ item.npc_role }}", detail)
