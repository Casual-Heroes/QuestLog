import inspect
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.no_rest_for_the_wicked.views import (
    _present_gem, _present_rune, nrftw_item_detail,
)


class NrftwOrphanModifierPageTests(SimpleTestCase):
    def test_orphan_runes_and_gems_receive_stable_detail_urls(self):
        rune = {
            "id": "123", "_alias_ids": ["123"],
            "presentation": {"internal_name": "TestRune"},
            "compatible_weapon_classes": [],
        }
        gem = {
            "id": "456", "presentation": {"internal_name": "TestGem"},
            "families": ["fire"],
        }
        rune_row = _present_rune(rune, {}, "", {})
        gem_row = _present_gem(gem, {}, "", set(), {})
        self.assertIn("/items/", rune_row["url"])
        self.assertTrue(rune_row["url"].endswith("-123/"))
        self.assertIn("/items/", gem_row["url"])
        self.assertTrue(gem_row["url"].endswith("-456/"))

    def test_orphan_rune_detail_uses_modifier_record_instead_of_404(self):
        rune = {
            "id": "123", "_alias_ids": ["123"],
            "presentation": {"internal_name": "TestRune"},
            "compatible_weapon_classes": [],
        }
        request = RequestFactory().get(
            "/soulslike/database/no-rest-for-the-wicked/items/testrune-123/"
        )
        request.web_user = None
        with (
            patch("app.no_rest_for_the_wicked.views._catalog_items", return_value=[]),
            patch("app.no_rest_for_the_wicked.views._canonical_runes", return_value=[rune]),
            patch("app.no_rest_for_the_wicked.views._gem_records", return_value=[]),
            patch("app.no_rest_for_the_wicked.views.load_dataset", return_value={}),
            patch("app.no_rest_for_the_wicked.views._base_context", return_value={}),
            patch("app.no_rest_for_the_wicked.views._media_revision", return_value=""),
            patch("app.no_rest_for_the_wicked.views._equipment_detail", return_value={}),
            patch("app.no_rest_for_the_wicked.views.render") as render_view,
        ):
            response = inspect.unwrap(nrftw_item_detail)(request, "testrune-123")
        self.assertIs(response, render_view.return_value)
        context = render_view.call_args.args[2]
        self.assertEqual(context["item"]["id"], "123")
        self.assertEqual(context["item"]["category"], "rune")
        self.assertTrue(context["rune_detail"])
