"""Regression coverage for generated FFXIV IDs and the global probe filter."""
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from app.security_middleware import SecurityMiddleware
from questlog_ffxiv_journeys import views, workspace


class FFXIVProbePaths(SimpleTestCase):
    link = "/alfador-tracker/ffxiv/links/{}/"
    state = "/api/ffxiv/journeys/{}/state/"

    journey = "/ffxiv/tools/journeys/{}/"
    invite = "/ffxiv/journey-share/{}/"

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

    def test_generated_journey_and_invite_ids_reach_view_unchanged(self):
        middleware = SecurityMiddleware(lambda req: HttpResponse(req.path))
        for route, size, endings in ((self.journey, 22, "AQgw"), (self.invite, 43, "AEIMQUYcgkosw048")):
            for ending in endings:
                path = route.format("pMa-_".ljust(size - 1, "A") + ending)
                with self.subTest(route=route, ending=ending):
                    self.assertEqual(middleware(RequestFactory().get(path)).content, path.encode())

    def test_other_patterns_malformed_ids_and_other_paths_still_blocked(self):
        middleware = SecurityMiddleware(lambda req: self.fail("Blocked path reached the view"))
        paths = ["/pma/", "/phpMyAdmin/", "/other/" + "pMa".ljust(32, "A") + "/",
                 self.state.format("pma".ljust(21, "A") + "Z"), "/some/../other/"]
        paths.extend([self.journey.format("pma".ljust(21, "A") + "Z"),
                      self.invite.format("pma".ljust(42, "A") + "Z")])
        for route, length in ((self.link, 32), (self.state, 22), (self.invite, 43), (self.journey, 22)):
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
