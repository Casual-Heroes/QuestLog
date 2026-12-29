"""Synthetic Steam quota regressions. No configured database or upstream."""
import json
import os
import time
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_ai import steam_library
from app.corvus_gateway import steam_activity
from app.utils import secure_http, steam_quota as quota


class BudgetTests(SimpleTestCase):
    def test_rolling_window(self):
        charge = quota.charge
        raw = charge("[[100,98998]]", 100)
        self.assertEqual(raw, "[[100,98999]]")
        raw = charge(raw, 123)
        self.assertEqual(raw, "[[100,98999],[123,1]]")
        for hour in (122, 123, 124):
            with self.assertRaises(ValueError):
                charge(raw, hour)
        self.assertEqual(charge(raw, 125), "[[123,1],[125,1]]")
        self.assertEqual(charge(raw, 148), "[[148,1]]")
        history = json.dumps([[i, 1] for i in range(25)])
        self.assertEqual(json.loads(charge(history, 25)), [[i, 1] for i in range(1, 26)])

    def test_corruption_never_resets_usage(self):
        for raw in (None, "bad", "[]", "{}", "[[]]", "[[1,true]]", "[[true,1]]",
                    "[[2,1],[1,2]]", "[[1,1],[1,1]]", "[[1,-1]]", "[[1,0]]",
                    "[[1,99001]]", "[[1,99000],[2,1]]", "[[1,1],[26,2]]"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                quota.charge(raw, 200)

    def test_fail_closed_before_dispatch(self):
        with patch.object(quota, "engine", side_effect=SQLAlchemyError("fixture")), \
                patch.object(secure_http.requests, "get") as get, \
                patch.object(secure_http.subprocess, "run") as run, \
                patch.object(steam_activity.requests, "Session") as session:
            for call, args, kwargs in (
                (secure_http.steam_api_get, (steam_activity.STEAM_URL, "fixture"), {}),
                (secure_http.steam_owned_games_get, ("fixture",), {}),
                (secure_http.steam_owned_games_get, ("fixture",), {"max_response_bytes": 4096}),
                (steam_activity._fetch_player, ("1"*17, "fixture"), {}),
            ):
                with self.assertRaisesRegex(quota.SteamUnavailable, "^Steam unavailable$"):
                    call(*args, **kwargs)
            get.assert_not_called()
            run.assert_not_called()
            session.assert_not_called()

    def test_failed_commit_prevents_send(self):
        with patch.object(quota, "engine") as engine, patch.object(secure_http.requests, "get") as get:
            txn = engine.return_value.begin.return_value
            db = txn.__enter__.return_value
            db.execute.return_value.scalar_one.return_value = "[[1,2]]"
            db.execute.return_value.rowcount = 1
            db.scalar.return_value = 3600
            txn.__exit__.side_effect = SQLAlchemyError("commit failed")
            with self.assertRaises(quota.SteamUnavailable):
                secure_http.steam_api_get(steam_activity.STEAM_URL, "fixture")
            get.assert_not_called()

    def test_each_transport_reserves_once_even_on_timeout(self):
        with patch.object(quota, "reserve", autospec=True) as reserve, \
                patch.object(secure_http.requests, "get", side_effect=TimeoutError), \
                patch.object(secure_http.subprocess, "run", side_effect=TimeoutError), \
                patch.object(steam_activity.requests, "Session", side_effect=TimeoutError):
            for call, args, kwargs in (
                (secure_http.steam_api_get, (steam_activity.STEAM_URL, "fixture"), {}),
                (secure_http.steam_owned_games_get, ("fixture",), {}),
                (secure_http.steam_owned_games_get, ("fixture",), {"max_response_bytes": 4096}),
                (steam_activity._fetch_player, ("1"*17, "fixture"), {}),
            ):
                with self.assertRaises(OSError):
                    call(*args, **kwargs)
                reserve.assert_called_once_with()
                reserve.reset_mock()

    def test_library_reserves_each_call(self):
        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield (b'{"response":{"game_count":1,"games":['
                       b'{"appid":1,"name":"Example","playtime_forever":50}]}}')

        for allow, sent in [(0, 0), (1, 1), (2, 2)]:
            with patch.dict(os.environ, STEAM_API_KEY="fixture", ALFADOR_STEAM_LIBRARY_ENABLED="true"), \
                    patch.object(quota, "reserve", side_effect=[None]*allow + [quota.SteamUnavailable()]) as reserve, \
                    patch.object(httpx.AsyncHTTPTransport, "handle_async_request") as send:
                send.side_effect = [httpx.Response(200, headers={"Content-Type": "application/json"},
                                                   stream=Body()), httpx.ConnectTimeout("synthetic")]
                result = steam_library.load(("1"*17,), steam_library.options({"show": "recent"}), time.monotonic())
                self.assertEqual(result, {"status": "unavailable"})
                self.assertEqual(send.await_count, sent)
                self.assertEqual(reserve.call_count, min(2, allow+1))
