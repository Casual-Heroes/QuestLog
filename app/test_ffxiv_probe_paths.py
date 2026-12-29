"""Regression coverage for generated FFXIV IDs and the global probe filter."""
from django.test import RequestFactory, SimpleTestCase

from app.security_middleware import SecurityMiddleware
from questlog_ffxiv_journeys import views, workspace


class FFXIVProbePaths(SimpleTestCase):
    link = "/alfador-tracker/ffxiv/links/{}/"
    state = "/api/ffxiv/journeys/{}/state/"

    def test_generated_ids_reach_signed_out_views(self):
        for route, length, view, status in (
            (self.link, 32, views.browser, 302),
            (self.state, 22, workspace.snapshot, 401),
        ):
            for part in ("abc", "pma", "pMa", "PMA"):
                token = "0-_" + part + "A" * (length - 6)
                with self.subTest(route=route, part=part):
                    request = RequestFactory().get(route.format(token), secure=True)
                    request.session = {}
                    request.web_user = None
                    response = SecurityMiddleware(lambda req: view(req, token))(request)
                    self.assertEqual(response.status_code, status)
                    if status == 302:
                        self.assertTrue(response.url.startswith("/login/?next="))
                    else:
                        self.assertEqual(response["Content-Type"], "application/json")
                    self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    def test_other_patterns_malformed_ids_and_other_paths_still_blocked(self):
        middleware = SecurityMiddleware(lambda req: self.fail("Blocked path reached the view"))
        paths = ["/pma/", "/phpMyAdmin/", "/other/" + "pMa".ljust(32, "A") + "/",
                 self.state.format("pma".ljust(21, "A") + "Z"), "/some/../other/"]
        for route, length in ((self.link, 32), (self.state, 22)):
            token = "pMa".ljust(length, "A")
            paths.extend([
                route.format(token[:-1]), route.format(token + "A"),
                route.format("pMa.".ljust(length, "A")),
                route.format(token) + "more/", route.format(token).rstrip("/"),
                route.format("pMa../".ljust(length, "A")),
                route.format("pMaSecrets".ljust(length, "A")),
                route.format("phpinfo".ljust(length, "A")),
                route.upper().format(token),
            ])
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(middleware(RequestFactory().get(path)).status_code, 404)
