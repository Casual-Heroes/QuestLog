import json
import os
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from . import foreverdb


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                                      "LOCATION": "wowf-foreverdb-tests"}})
@patch.dict(os.environ, {"FOREVER_DB": "test-value"})
class ForeverDBTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @patch.object(foreverdb.requests, "Session")
    def test_server_side_exact_lookup_is_cached_and_projects_verified_fields(self, factory):
        session = factory.return_value.__enter__.return_value
        response = session.get.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_content.return_value = [json.dumps({
            "data": {"id": 182, "name": "The Troll Cave", "level": 4, "requiredLevel": 1,
                     "zone": {"n": "Dun Morogh"}, "knownInForever": True, "url": "https://example.org/quest/182"},
            "meta": {"build": "fixture-build"},
        }).encode()]
        result = foreverdb.search_quests("182", 1)
        self.assertEqual(result["quests"][0]["zone_name"], "Dun Morogh")
        self.assertEqual(result["quests"][0]["url"], "")
        self.assertEqual(result, foreverdb.search_quests("182", 1))
        session.get.assert_called_once()
        self.assertEqual(session.get.call_args.args[0], foreverdb.API_URL + "/182")
        self.assertEqual(session.get.call_args.kwargs["headers"]["X-API-Key"], "test-value")
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    @patch.object(foreverdb.requests, "Session")
    def test_rate_limit_pauses_uncached_queries(self, factory):
        session = factory.return_value.__enter__.return_value
        response = session.get.return_value.__enter__.return_value
        response.status_code = 429
        response.headers = {"Retry-After": "90"}
        self.assertIsNone(foreverdb.search_quests("first", 1))
        self.assertIsNone(foreverdb.search_quests("second", 1))
        session.get.assert_called_once()
