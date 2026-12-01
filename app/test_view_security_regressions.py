from inspect import unwrap
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.views import (
    _discord_login_url,
    _safe_csv_cell,
    _safe_redirect_target,
    api_igdb_keywords_search,
    ql_legacy_redirect,
)


class ViewSecurityRegressionTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_igdb_keyword_search_failure_keeps_exception_details_internal(self):
        request = self.factory.get('/keywords/', {'q': 'souls'})
        request.user = AnonymousUser()
        request.session = {'discord_user': {'id': '7'}}
        with (
            patch('app.discord_cache.get_cache') as get_cache,
            patch('app.db.get_db_session', side_effect=RuntimeError('database fixture detail')),
        ):
            get_cache.return_value.get.return_value = {'is_admin': True}
            response = unwrap(api_igdb_keywords_search)(request, '42')
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {'keywords': [], 'error': 'Keyword search failed.'})

    @override_settings(DASHBOARD_DOMAIN="questlog.example.test", ALLOWED_HOSTS=["testserver"])
    def test_untrusted_next_url_is_replaced_with_known_dashboard_url(self):
        request = self.factory.get("/callback/?next=https://attacker.example/phish")
        default = "https://questlog.example.test/questlog/"

        self.assertEqual(
            _safe_redirect_target(request, request.GET["next"], default),
            default,
        )

    @override_settings(DASHBOARD_DOMAIN="questlog.example.test", ALLOWED_HOSTS=["testserver"])
    def test_local_next_url_is_allowed(self):
        request = self.factory.get("/callback/?next=/questlog/profile/")

        self.assertEqual(
            _safe_redirect_target(request, request.GET["next"], "/questlog/"),
            "/questlog/profile/",
        )

    def test_login_redirect_url_encodes_the_return_path(self):
        request = self.factory.get("/questlog/path%20with%20spaces/")

        self.assertEqual(
            _discord_login_url(request),
            "/questlog/login/?next=%2Fquestlog%2Fpath+with+spaces%2F",
        )

    def test_legacy_redirect_cannot_become_protocol_relative(self):
        request = self.factory.get("/legacy/?next=https://attacker.example")

        response = ql_legacy_redirect(request, "//attacker.example/path")

        self.assertEqual(
            response["Location"],
            "/attacker.example/path?next=https%3A%2F%2Fattacker.example",
        )

    def test_csv_formula_prefixes_are_neutralized(self):
        for value in ("=CMD()", "+SUM(1,2)", "-2+3", "@IMPORTXML()", "  =1+1"):
            with self.subTest(value=value):
                self.assertTrue(_safe_csv_cell(value).startswith("'"))

        self.assertEqual(_safe_csv_cell("ordinary text"), "ordinary text")
