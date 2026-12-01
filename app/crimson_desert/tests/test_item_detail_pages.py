import inspect
from unittest.mock import patch

from django.http import Http404
from django.test import RequestFactory, SimpleTestCase

from app.crimson_desert.views import crimson_desert_item_detail


class CrimsonDesertItemDetailPageTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get(
            "/soulslike/database/crimson-desert/items/123/"
        )
        self.request.web_user = None

    @patch("app.crimson_desert.views.render")
    @patch("app.crimson_desert.views.release_status", return_value={"build": "test"})
    @patch("app.crimson_desert.views.catalog")
    def test_catalog_record_has_stable_detail_page(self, catalog_rows, _status, render_view):
        catalog_rows.return_value = ({"id": "123", "name": "Test Item"},)
        response = inspect.unwrap(crimson_desert_item_detail)(
            self.request, "items", "123"
        )
        self.assertIs(response, render_view.return_value)
        self.assertEqual(render_view.call_args.args[2]["item"]["name"], "Test Item")

    @patch("app.crimson_desert.views.catalog", return_value=())
    def test_unknown_record_is_404(self, _catalog_rows):
        with self.assertRaisesMessage(Http404, "Crimson Desert item not found"):
            inspect.unwrap(crimson_desert_item_detail)(
                self.request, "items", "999"
            )
