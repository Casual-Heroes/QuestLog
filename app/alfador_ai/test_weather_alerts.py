"""Offline route checks. Credentials and provider payloads are synthetic."""

from datetime import datetime, UTC
import json
import os
from unittest.mock import patch
from sqlalchemy import update
from . import weather_alerts as f, personal_read as api, test_personal_read as legacy

CAPTURES = []
NOW = int(datetime(2026, 1, 5, 19, 30, tzinfo=UTC).timestamp())


def event(number=1, action="NEW", age=60, level="Severe"):
    return {
        "properties": dict(
            status="Actual",
            messageType="Alert" if action == "NEW" else "Update",
            sent=f.stamp(NOW - age),
            onset=f.stamp(NOW - 1800),
            ends=f.stamp(NOW + 3600 - age),
            expires=f.stamp(NOW + 500),
            severity=level,
            event="Winter Storm Warning",
            description="SENSITIVE",
            areaDesc="SENSITIVE",
            instruction="SENSITIVE",
            parameters={"VTEC": [f"/O.{action}.KXXX.WS.W.{number:04d}.260105T1900Z-260105T2100Z/"]},
        )
    }


class Feeds(legacy.SimpleTestCase):
    db = legacy.PersonalReadsTests.db
    pending = legacy.PersonalReadsTests.pending
    approved = legacy.PersonalReadsTests.approved
    issued = legacy.PersonalReadsTests.issued
    post = legacy.PersonalReadsTests.post
    request_data = legacy.PersonalReadsTests.request_data
    enable = legacy.PersonalReadsTests.enable

    def setUp(self):
        legacy.PersonalReadsTests.setUp(self)
        self.enterContext(
            patch.dict(
                os.environ,
                dict(
                    ALFADOR_WEATHER_PROVIDER="weatherapi",
                    ALFADOR_WEATHER_ALERTS_ENABLED="true",
                    ALFADOR_WEATHERAPI_KEY="synthetic",
                ),
            )
        )
        self.now = NOW
        api.time.time.return_value = NOW
        self.owner_grant, _ = self.issued(observation=False)

        self.enable(personal_enabled=True)
        with self.db() as db:
            api.set_alerts(db, 1, True)
        self.city = dict(label="Example City", latitude=40.2, longitude=-72.3)
        self.settings = dict(units="fahrenheit", place=self.city, zone="America/New_York")
        self.saved = {"day": self.settings, "tickers": ["TEST"]}
        self.enterContext(
            patch.object(
                api.dashboard_personal, "read", side_effect=lambda *_: json.loads(json.dumps(self.saved))
            )
        )
        self.periods(NOW - 1800)
        self.events = [event()]
        self.calls = []
        self.hook = lambda: None
        self.warning_failure = False
        self.point = dict(
            gridId="XXX",
            gridX=1,
            gridY=2,
            timeZone=self.settings["zone"],
            forecastHourly="https://invalid.example/",
        )
        self.enterContext(patch.object(f, "fetch", side_effect=self.source))

    def periods(self, first):
        def local(t):
            return datetime.fromtimestamp(t, f.ZoneInfo("America/New_York")).isoformat()

        self.hours = [
            dict(
                startTime=local(first + i * 3600),
                endTime=local(first + (i + 1) * 3600),
                shortForecast="Light Rain",
                temperature=41,
                temperatureUnit="F",
                windGust=dict(unitCode="wmoUnit:km_h-1", value=35),
                probabilityOfPrecipitation=dict(unitCode="wmoUnit:percent", value=80),
            )
            for i in range(25)
        ]
        self.layer = dict(
            uom="wmoUnit:degC", values=[dict(validTime=f.stamp(first) + "/P1DT1H", value=2)]
        )
        self.grid = dict(apparentTemperature=self.layer)

    async def source(self, url, params, headers=None):
        self.calls.append(url)
        if url == f.NWS + "/alerts/active":
            if self.warning_failure:
                raise TimeoutError
            return dict(type="FeatureCollection", features=self.events)
        if url.startswith(f.NWS + "/points/"):
            return {"properties": self.point}
        if url == f.NWS + "/gridpoints/XXX/1,2":
            return {"properties": self.grid}
        self.assertEqual(url, f.NWS + "/gridpoints/XXX/1,2/forecast/hourly")
        self.hook()
        return {"properties": {"periods": self.hours}}

    def capture(self, name, op=f.ALERT, args=None, http=200, status="ready", **kw):
        code, body = self.post(op, args, **kw)
        self.assertEqual(
            (code, body.get("status", body.get("error"))), (http, status), body.get("error")
        )
        self.assertLess(len(json.dumps(body)), 64000)
        for private in ("SENSITIVE", "latitude", "longitude", "device_id", "synthetic", "40.2", "-72.3"):
            self.assertNotIn(private, json.dumps(body))
        if status != "ready":
            self.assertEqual(
                set(body), {"schema", "operation", "status"} if code == 200 else {"schema", "error"}
            )
        elif op in f.READS:
            self.assertEqual(body["source"], "National Weather Service")
            self.assertEqual(
                set(body),
                set(
                    "schema operation status city units time_zone source hours warnings_status warnings".split()
                ),
            )
            self.assertEqual(
                [h["start"] for h in body["hours"]],
                [f.stamp(self.now // 3600 * 3600 + i * 3600) for i in range(24)],
            )
            for h in body["hours"]:
                self.assertEqual(
                    set(h),
                    set(
                        "start condition kind temperature feels_like wind_gust precipitation_chance".split()
                    ),
                )
            for w in body["warnings"]:
                self.assertEqual(set(w), set("id event severity starts_at ends_at issuer".split()))
        CAPTURES.append(
            dict(
                case=name,
                operation=op,
                args={} if args is None else args,
                setup=f.stamp(self.now) + " " + name.replace("_", " "),
                http=code,
                body=body,
            )
        )
        return body

    def test_failure(self):
        self.hook = lambda: (_ for _ in ()).throw(TimeoutError())
        for op in sorted(f.READS):
            self.capture(op + "_timeout", op, status="unavailable")
        self.advance(299)
        self.assertEqual(self.post(f.ALERT)[0], 429)
        self.advance(1)
        self.hook = lambda: None
        self.capture("retry_at_five_minutes")

    def advance(self, seconds):
        self.now += seconds
        api.time.time.return_value = self.now
        self.owner_grant, _ = self.issued(observation=False)

    def test_denials(self):
        self.capture("override", args={"city": "Other"}, http=400, status="invalid_request")
        self.capture("wrong_device", device="another-device", http=401, status="invalid_grant")
        self.enable(personal_enabled=False)
        for op in sorted(f.READS):
            self.capture(op + "_off", op, http=403, status="permission_denied")
        self.assertFalse(self.calls)

    def test_consent_change(self):
        self.hook = lambda: self.enable(personal_enabled=False)
        for op in sorted(f.READS):
            self.enable(personal_enabled=True)
            with self.db() as db:
                api.set_alerts(db, 1, True)
            self.capture(op + "_revoked", op, http=403, status="permission_denied")

    def test_device_change(self):
        def revoke():
            with self.db() as db:
                db.execute(update(f.schema.grants).values(revoked_at=NOW))

        self.hook = revoke
        for op in sorted(f.READS):
            self.advance(0)
            self.capture(op + "_lost_grant", op, http=401, status="invalid_grant")

    def test_changed_city(self):
        self.hook = lambda: self.city.update(label="Different")
        self.capture("city_changed", status="unavailable")

    def test_no_city(self):
        self.settings.pop("place")
        for op in f.READS:
            self.capture(op + "_no_city", op, status="no_saved_city")
        self.assertFalse(self.calls)

    def test_unavailable_warnings(self):
        self.warning_failure = True
        r = self.capture("warning_timeout")
        self.assertEqual((r["warnings_status"], r["warnings"]), ("unavailable", []))

    def test_outside(self):
        self.city.update(latitude=48.9, longitude=2.3)
        self.settings.update(zone="Europe/Paris")
        self.capture("outside", status="unavailable")
        self.assertFalse(self.calls)

    def test_none(self):
        self.events = []
        r = self.capture("no_warnings")
        self.assertEqual((r["warnings_status"], r["warnings"]), ("ready", []))

    def test_limit_and_updates(self):
        first = self.capture("original")["warnings"][0]
        self.assertEqual(first["ends_at"], f.stamp(NOW + 3540))
        self.advance(899)
        self.capture("too_early", http=429, status="rate_limited")
        for i in range(2):
            self.advance(1 if i == 0 else 900)
            self.events.insert(0, event(action="EXT", age=30 - i))
            for e in self.events:
                e["properties"]["expires"] = f.stamp(self.now + 500)
            w = self.capture("updated_" + str(i))["warnings"][0]
            self.assertEqual(w["id"], first["id"])
            self.assertGreater(w["ends_at"], first["ends_at"])

    def test_retired(self):
        cancel = event(action="CAN", age=0)
        cancel["properties"]["messageType"] = "Cancel"
        test = event(2)
        test["properties"]["status"] = "Test"
        expired = event(3)
        expired["properties"]["ends"] = f.stamp(NOW)
        self.events = [cancel, test, expired, event()]
        self.assertEqual(self.capture("cancelled_test_expired")["warnings"], [])

    def test_many(self):
        self.events = [event(i) for i in range(1, 25)] + [event(25, level="Extreme")]
        w = self.capture("many")["warnings"]
        self.assertEqual((len(w), w[0]["severity"]), (20, "Extreme"))

    def test_unknown(self):
        self.events[0]["properties"].pop("parameters")
        self.assertEqual(self.capture("missing_identity")["warnings_status"], "unavailable")

    def test_units(self):
        self.settings.update(units="celsius")
        self.hours[1].pop("windGust")
        self.hours[1].pop("probabilityOfPrecipitation")
        self.hours[2]["probabilityOfPrecipitation"]["value"] = 95
        self.hours[3]["probabilityOfPrecipitation"]["value"] = 0
        self.hours[3]["windGust"]["value"] = 0
        hours = self.capture("celsius_missing_zero")["hours"]
        self.assertEqual((hours[0]["temperature"], hours[0]["wind_gust"]), (5, 35))
        self.assertIsNone(hours[1]["wind_gust"])
        self.assertIsNone(hours[1]["precipitation_chance"])
        self.assertEqual(hours[2]["precipitation_chance"], 95)
        self.assertEqual(hours[3]["precipitation_chance"], 0)

    def test_boundary(self):
        self.advance(1799)
        self.hook = lambda: setattr(api.time.time, "return_value", self.now + 1)
        self.capture("crossed_hour", status="unavailable")

    def test_dst(self):
        self.events = []
        for m, d in [(3, 8), (11, 1)]:
            self.advance(int(datetime(2026, m, d, 5, tzinfo=UTC).timestamp()) - self.now)
            self.periods(self.now)
            for h in self.hours:
                for k in ("startTime", "endTime"):
                    h[k] = f.instant(h[k]).astimezone(f.ZoneInfo(self.settings["zone"])).isoformat()
            self.capture("clock_change_" + str(m))

    def test_bad_hour(self):
        self.hours.pop(4)
        self.capture("gap", status="unavailable")

    def test_codes(self):
        for text, kind in [
            ("Drizzle", "rain"),
            ("Sleet", "ice"),
            ("Freezing Rain", "ice"),
            ("Showers And Thunderstorms", "thunderstorm"),
            ("Heavy Snow", "snow"),
            ("Mostly Clear", "clear"),
            ("Fog", "fog"),
            ("Partly Sunny", "cloud"),
        ]:
            self.assertEqual(f.condition(text)[0], kind)
        self.assertRaises(ValueError, f.condition, "Unknown")

    def test_missing_warning_identity(self):
        self.events[0]["properties"]["parameters"] = {"VTEC": ["no stable event"]}
        self.assertEqual(self.capture("bad_vtec")["warnings_status"], "unavailable")

    def test_null(self):
        self.hours[0]["windGust"]["value"] = None
        self.hours[0]["windSpeed"] = "15 mph"
        self.hours[0]["probabilityOfPrecipitation"]["value"] = None
        h = self.capture("nulls")["hours"][0]
        self.assertIsNone(h["wind_gust"])
        self.assertIsNone(h["precipitation_chance"])

    def test_grid_only_gust(self):
        for h in self.hours:
            h.pop("windGust")
        self.grid["windGust"] = dict(
            uom="wmoUnit:km_h-1", values=[dict(validTime=f.stamp(NOW - 1800) + "/PT2H", value=35)]
        )
        h = self.capture("grid_gust")["hours"]
        self.assertEqual([i["wind_gust"] for i in h[:3]], [22, 22, None])
        self.assertEqual(h[0]["feels_like"], 36)

    def test_grid_gap(self):
        self.layer["values"][0]["validTime"] = f.stamp(NOW - 1800) + "/PT23H"
        self.capture("grid_gap", status="unavailable")

    def test_null_apparent(self):
        self.layer["values"][0]["value"] = None
        self.capture("missing_feels_like", status="unavailable")

    def test_overlap(self):
        self.layer["values"] *= 2
        self.capture("conflict", status="unavailable")

    def test_malformed(self):
        self.hours[0]["temperatureUnit"] = "K"
        self.capture("bad_units", status="unavailable")

    def test_duplicate_hour(self):
        self.hours.append(self.hours[0])
        self.capture("duplicate", status="unavailable")

    def test_wrong_zone(self):
        self.point["timeZone"] = "America/Chicago"
        self.capture("wrong_zone", status="unavailable")
        self.assertEqual(len(self.calls), 4)

    def test_alias(self):
        self.settings["zone"] = "US/Eastern"
        self.assertEqual(self.capture("alias")["time_zone"], "America/New_York")

    def test_other_dashboard_zone(self):
        self.settings["zone"] = "America/Chicago"
        self.assertEqual(self.capture("separate_zone")["time_zone"], "America/New_York")
        self.assertEqual(self.settings["zone"], "America/Chicago")

    def test_bad_final_offset(self):
        self.hours[23]["endTime"] = f.instant(self.hours[23]["endTime"]).isoformat()
        self.capture("wrong_end_offset", status="unavailable")

    def test_nonexistent_local_hour(self):
        z = f.point_zone("America/New_York")
        self.assertRaises(ValueError, f.local_instant, "2026-03-08T02:00:00-05:00", z)
        self.assertEqual(
            f.local_instant("2026-11-01T01:00:00-05:00", z)
            - f.local_instant("2026-11-01T01:00:00-04:00", z),
            f.timedelta(hours=1),
        )

    def test_unknown_zone(self):
        self.point["timeZone"] = "Invalid/Zone"
        self.capture("invalid_zone", status="unavailable")
        self.assertEqual(len(self.calls), 1)

    def test_redirect_grid(self):
        self.point["gridId"] = "../OTHER"
        self.capture("invalid_grid", status="unavailable")
        self.assertEqual(len(self.calls), 1)

    def test_outage(self):
        with patch.object(f, "fetch", side_effect=TimeoutError()) as get:
            self.capture("outage", status="unavailable")
            get.assert_awaited_once_with(f.NWS + "/points/40.2,-72.3", {})

    def test_only_nws(self):
        os.environ["ALFADOR_WEATHER_PROVIDER"] = "open_meteo"
        os.environ.pop("ALFADOR_WEATHERAPI_KEY", None)
        os.environ.pop("ALFADOR_OPEN_METEO_API_KEY", None)
        self.city.update(latitude=40.2111, longitude=-72.3123)
        self.hours[0]["shortForecast"] = "Freezing Rain"
        self.assertEqual(self.capture("nws_ice")["hours"][0]["kind"], "ice")
        self.assertCountEqual(
            self.calls,
            [
                f.NWS + path
                for path in (
                    "/points/40.2,-72.3",
                    "/alerts/active",
                    "/gridpoints/XXX/1,2",
                    "/gridpoints/XXX/1,2/forecast/hourly",
                )
            ],
        )

    def test_revocation_over_failure(self):
        def deny():
            self.enable(personal_enabled=False)
            raise TimeoutError

        self.hook = deny
        self.capture("revoked_on_timeout", http=403, status="permission_denied")

    def test_duplicates(self):
        with self.assertRaises(ValueError):
            json.loads('{"days":2,"days":1}', object_pairs_hook=f.unique)

    def test_grant_isolation(self):
        self.other, _ = self.issued(observation=False, owner=2)
        for op in sorted(f.READS):
            self.capture(op + "_wrong_owner", op, grant=self.other, http=403, status="not_authorized")
        self.assertFalse(self.calls)

    def toggle(self, **values):
        with self.db() as db:
            api.set_alerts(db, 1, values["enabled"])

    def test_off(self):
        self.toggle(enabled=False)
        self.capture("alerts_switch_off", http=403, status="permission_denied")
        self.assertFalse(self.calls)
        self.assertEqual(self.post("read_alert_permission")[1]["weather_alerts"], False)

    @patch.object(api, "WEATHER_READER_RELEASED", False)
    def test_unreleased_reader_denies_even_with_flag(self):
        self.assertEqual(self.post(f.ALERT)[0], 400)
        self.assertTrue(self.post("read_alert_permission")[1]["weather_alerts"])
        self.assertFalse(self.calls)

    def test_disabled_release_has_no_outbound_calls(self):
        os.environ.pop("ALFADOR_WEATHER_ALERTS_ENABLED", None)
        self.assertEqual(self.post(f.ALERT)[0], 400)
        self.assertTrue(self.post("read_alert_permission")[1]["weather_alerts"])
        self.assertFalse(self.calls)

    def test_reader_requires_explicit_service_flag(self):
        for value in ("false", "", "True", "1", "true "):
            with self.subTest(value=value), patch.dict(os.environ, ALFADOR_WEATHER_ALERTS_ENABLED=value):
                self.assertFalse(api.panel(1)["weather_reader_enabled"])
                self.assertEqual(self.post(f.ALERT)[0], 400)
                self.assertFalse(self.calls)
        self.assertTrue(api.panel(1)["weather_reader_enabled"])
        self.assertEqual(self.post(f.ALERT)[1]["status"], "ready")

    def test_permission_limit_is_separate(self):
        for _ in range(12):
            self.assertTrue(self.post("read_alert_permission")[1]["weather_alerts"])
        self.assertEqual(self.post("read_alert_permission")[0], 429)
        self.assertEqual(self.post(f.ALERT)[1]["status"], "ready")
        self.assertEqual(self.post("read_alert_permission")[0], 429)

    def test_permission_independent(self):
        self.assertTrue(self.post("read_alert_permission")[1]["weather_alerts"])
        self.capture("with_permission")
        self.assertEqual(self.post(f.ALERT)[0], 429)
        self.assertTrue(self.post("read_alert_permission")[1]["weather_alerts"])
        for name in ("read_stock_quotes", "read_weather"):
            self.assertEqual(self.post(name)[0], 400)

    def test_alert_revoked_during_fetch(self):
        self.hook = lambda: self.toggle(enabled=False)
        self.capture("alerts_switch_revoked", http=403, status="permission_denied")
        self.assertTrue(self.calls)

    def test_alert_reapproval(self):
        def replace():
            self.toggle(enabled=False)
            self.toggle(enabled=True)

        self.hook = replace
        self.capture("alerts_switch_reapproved", http=403, status="permission_denied")

    def test_personal_reset(self):
        self.enable(personal_enabled=False)
        self.enable(personal_enabled=True)
        self.assertFalse(api.panel(1)["weather_alerts"])
        self.capture("alerts_personal_reenabled", http=403, status="permission_denied")
        self.assertFalse(self.calls)

    def test_owner_form(self):
        from django.test import RequestFactory
        from django.conf import settings
        from django.http import Http404
        from types import SimpleNamespace

        def save(owner=1, csrf=True, **data):
            request = RequestFactory(enforce_csrf_checks=True).post(
                "/alfador/settings/personal-access/", data, secure=True, HTTP_ORIGIN="https://testserver"
            )
            request.session = {"web_user_id": owner}
            if csrf:
                request.COOKIES[settings.CSRF_COOKIE_NAME] = "s" * 32
                request.META["HTTP_X_CSRFTOKEN"] = "s" * 32
            with patch(
                "app.alfador_ai.web_body.get_web_user",
                return_value=SimpleNamespace(id=owner, is_admin=True),
            ):
                return api.manage(request).status_code

        self.assertEqual(save(weather_alerts="no", csrf=False), 403)
        with self.assertRaises(Http404):
            save(owner=2, weather_alerts="no")
        self.assertEqual(save(weather_alerts=["yes", "no"]), 400)
        self.assertEqual(save(weather_alerts="yes", enabled="yes"), 400)
        self.assertTrue(api.panel(1)["weather_alerts"])
        self.assertEqual(save(weather_alerts="no"), 302)
        self.assertFalse(api.panel(1)["weather_alerts"])
        self.assertEqual(save(enabled="no"), 302)
        self.assertEqual(save(weather_alerts="yes"), 302)
        self.assertEqual(save(enabled="yes"), 302)
        self.assertFalse(api.panel(1)["weather_alerts"])
        self.assertEqual(save(weather_alerts="yes"), 302)
        self.assertTrue(api.panel(1)["weather_alerts"])
        self.assertEqual(self.post(f.ALERT)[0], 200)

    def test_migrate(self):
        with self.db() as db:
            api.alerts.drop(self.engine)
            api.alerts.create(self.engine)
        self.assertTrue(api.panel(1)["personal_enabled"])
        self.assertFalse(api.panel(1)["weather_alerts"])
        self.assertEqual(self.post(f.ALERT)[0], 403)
        self.assertFalse(self.calls)

    def test_spoken_after_poll(self):
        auto = self.capture("nws05_poll")
        self.advance(17)
        answer = self.capture("nws05_question", "read_weather_hourly")
        self.assertEqual(answer, dict(auto, operation="read_weather_hourly"))
        self.capture("nws05_early_poll", http=429, status="rate_limited")
        self.assertTrue(self.post("read_alert_permission")[1]["weather_alerts"])

    def test_question_limit_is_separate(self):
        for _ in range(12):
            self.assertEqual(self.post("read_weather_hourly")[1]["status"], "ready")
        count = len(self.calls)
        self.capture("nws05_limit", "read_weather_hourly", http=429, status="rate_limited")
        self.assertEqual(len(self.calls), count)
        self.assertEqual(self.post(f.ALERT)[0], 200)
        self.advance(60)
        self.assertEqual(self.post("read_weather_hourly")[0], 200)

    def test_failed_question_does_not_shorten_poll_interval(self):
        self.assertEqual(self.post(f.ALERT)[0], 200)
        self.advance(17)
        self.warning_failure = True
        self.assertEqual(self.post("read_weather_hourly")[1]["warnings_status"], "unavailable")
        self.warning_failure = False
        self.advance(882)
        self.assertEqual(self.post(f.ALERT)[0], 429)
        self.advance(1)
        self.assertEqual(self.post(f.ALERT)[0], 200)

    def test_question_during_failed_poll_cooldown(self):
        self.warning_failure = True
        self.assertEqual(self.post(f.ALERT)[1]["warnings_status"], "unavailable")
        self.warning_failure = False
        self.advance(17)
        self.assertEqual(self.post("read_weather_hourly")[1]["status"], "ready")
        self.advance(282)
        self.assertEqual(self.post(f.ALERT)[0], 429)
        self.advance(1)
        self.assertEqual(self.post(f.ALERT)[0], 200)

    def test_question_boundary(self):
        op = "read_weather_hourly"
        with patch.dict(os.environ, ALFADOR_WEATHER_ALERTS_ENABLED="false"):
            self.assertEqual(self.post(op)[0], 400)
        self.assertEqual(self.post(op, device="other-device")[0], 401)
        self.capture("nws05_override", op, {"days": 1}, http=400, status="invalid_request")
        self.toggle(enabled=False)
        self.capture("nws05_off", op, http=403, status="permission_denied")
        self.assertFalse(self.calls)
        self.toggle(enabled=True)
        self.hook = lambda: self.toggle(enabled=False)
        self.capture("nws05_revoked", op, http=403, status="permission_denied")

    def test_question_changed_input_and_hour(self):
        op = "read_weather_hourly"
        self.hook = lambda: self.city.update(label="Different")
        self.assertEqual(self.post(op)[1]["status"], "unavailable")
        self.advance(1799)
        self.hook = lambda: self.advance(1)
        self.assertEqual(self.post(op)[1]["status"], "unavailable")

    def test_coastal_rounding(self):
        # Synthetic coast at 40.22. North is land, south is water.
        self.city.update(latitude=40.24, longitude=-72.31)
        marine = event()
        marine["properties"].update(
            event="Storm Warning",
            areaDesc="Synthetic waters",
            affectedZones=["https://api.weather.gov/zones/forecast/XXZ001"],
            parameters={"VTEC": ["/O.NEW.KXXX.SR.W.0001.260105T1900Z-260105T2100Z/"]},
        )
        points = []

        async def coastal(url, params, headers=None):
            if url == f.NWS + "/alerts/active":
                self.assertEqual(set(params), {"point"})
                points.append(params["point"])
                water = float(params["point"].split(",")[0]) < 40.22
                return dict(type="FeatureCollection", features=[marine] if water else [])
            return await self.source(url, params, headers)

        with patch.object(f, "fetch", side_effect=coastal):
            for op in (f.ALERT, f.HOURLY):
                code, body = self.post(op)
                self.assertEqual((code, body["warnings_status"]), (200, "ready"))
                warning, = body["warnings"]
                self.assertEqual(warning["event"], "Storm Warning")
                self.assertIn(".SR.W.", warning["id"])
                self.assertNotIn("Synthetic waters", json.dumps(body))
                self.assertNotIn("XXZ001", json.dumps(body))
            self.city.update(latitude=40.26)
            self.assertEqual(self.post(f.HOURLY)[1]["warnings"], [])
        self.assertEqual(points, ["40.2,-72.3", "40.2,-72.3", "40.3,-72.3"])
        self.assertEqual(self.calls.count(f.NWS + "/points/40.2,-72.3"), 2)


class Transport(legacy.SimpleTestCase):
    def test_reject_invalid_provider_responses(self):
        class Stream(f.httpx.AsyncByteStream):
            async def __aiter__(self):
                yield content

        for status, content in (
            (302, b"{}"),
            (200, b"x" * 524289),
            (200, b'{"x":0,"x":1}'),
            (200, b"[]"),
            (200, b"{}"),
        ):
            response = f.httpx.Response(status, stream=Stream())
            with patch.object(
                f.httpx.AsyncHTTPTransport, "handle_async_request", return_value=response
            ) as send:

                def request():
                    return f.asyncio.run(f.fetch("https://api.weather.gov/alerts/active", {}))

                if (status, content) == (200, b"{}"):
                    self.assertEqual(request(), {})
                else:
                    self.assertRaises(ValueError, request)
                self.assertEqual(send.await_count, 1)
                self.assertTrue(response.is_closed)

    def test_budget(self):
        async def slow(*args):
            await f.asyncio.sleep(2)
            return {"status": "ready"}

        start = f.time.monotonic()
        with patch.object(f, "read", side_effect=slow):
            self.assertEqual(f.load(f.ALERT, (), NOW, start - 7.95), f.FAILED)
        self.assertLess(f.time.monotonic() - start, 1)
