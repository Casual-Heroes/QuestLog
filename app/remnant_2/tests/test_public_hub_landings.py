from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse


class PublicExtractedHubLandingTests(SimpleTestCase):
    """Extracted public hubs must still initialize anonymous web-user context."""

    def test_anonymous_extracted_hub_landings_render(self):
        cases = (
            (
                "questlog_web_soulslike_dragons_dogma_2",
                "app.questlog_web.views_pages.render_soulslike_live_game",
            ),
            (
                "questlog_web_soulslike_mortal_shell_2",
                "app.mortal_shell_2.views.render_soulslike_live_game",
            ),
            (
                "questlog_web_soulslike_r2",
                "app.questlog_web.views_pages.render_soulslike_live_game",
            ),
        )
        for route_name, renderer_path in cases:
            with self.subTest(route_name=route_name):
                request = RequestFactory().get(reverse(route_name), secure=True)
                with (
                    patch("app.questlog_web.helpers.get_web_user", return_value=None),
                    patch(renderer_path, return_value=HttpResponse("ok")),
                ):
                    response = resolve(request.path).func(request)
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(request.web_user)
