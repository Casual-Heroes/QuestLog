"""Synthetic route replays with no live calls or geographic data in the output."""

from datetime import datetime, timedelta, UTC
from unittest.mock import patch
from zoneinfo import ZoneInfo
from . import weather_alerts as nws, weather_week as week, test_weather_alerts as baseline
from . import personal_read as api

CASES = []


class Weekly(baseline.legacy.SimpleTestCase):
    db = baseline.Feeds.db
    pending = baseline.Feeds.pending
    approved = baseline.Feeds.approved
    issued = baseline.Feeds.issued
    post = baseline.Feeds.post
    request_data = baseline.Feeds.request_data
    enable = baseline.Feeds.enable
    periods = baseline.Feeds.periods
    advance = baseline.Feeds.advance

    def setUp(self):
        baseline.Feeds.setUp(self)
        self.enterContext(patch.dict("os.environ", ELRIC_NWS_WEEK_ENABLED="true"))
        self.fill()

    def fill(self):
        first = self.now // 3600 * 3600
        self.periods(first)
        self.grid["updateTime"] = nws.stamp(self.now - 300)
        self.layer["values"][0]["validTime"] = nws.stamp(first) + "/P7D"
        for key in ("quantitativePrecipitation", "snowfallAmount", "iceAccumulation"):
            self.grid[key] = dict(
                uom="wmoUnit:mm",
                values=[
                    dict(validTime=nws.stamp(first + i * 3600) + "/PT1H", value=1 if i == 0 else 0)
                    for i in range(168)
                ],
            )
        self.hours = []
        for i in range(168):
            start = datetime.fromtimestamp(first + i * 3600, UTC)
            local = ZoneInfo("America/New_York")
            self.hours.append(
                dict(
                    startTime=start.astimezone(local).isoformat(),
                    endTime=(start + timedelta(hours=1)).astimezone(local).isoformat(),
                    temperature=32 + i % 10,
                    temperatureUnit="F",
                    shortForecast="Snow",
                    probabilityOfPrecipitation=dict(value=75, unitCode="wmoUnit:percent"),
                )
            )

    async def source(self, url, params, headers=None):
        data = await baseline.Feeds.source(self, url, params, headers)
        if url.endswith("/forecast/hourly"):
            data["properties"]["updateTime"] = nws.stamp(self.now - 300)
        return data

    def record(self, case, args=None, op=week.WEEK, expected=200, **kwargs):
        code, body = self.post(op, args, **kwargs)
        self.assertEqual(code, expected, body.get("error"))
        for key in ("latitude", "longitude", "device_id", "token", "SENSITIVE"):
            self.assertNotIn(key, str(body))
        CASES.append(
            dict(case=case, operation=op, args=args or {}, http=code, body=body, now=nws.stamp(self.now))
        )
        return body

    def test_week_and_original_cadence(self):
        self.assertEqual(self.post(nws.ALERT)[0], 200)
        body = self.record("seven", {"days": 7})
        self.assertEqual(len(body["days"]), 7)
        day = body["days"][0]
        self.assertEqual((day["snow_cm"], day["ice_mm"], day["precipitation_mm"]), (0.1, 1, 1))
        self.assertIsNone(day["rain_mm"])
        self.assertEqual(body["days"][2]["date"], "2026-01-07")
        self.assertEqual(self.record("default")["days"], [day])
        self.assertEqual(len(self.record("three", {"days": 3})["days"]), 3)
        self.assertEqual(self.post(nws.ALERT)[0], 429)
        self.assertEqual(self.calls.count(nws.NWS + "/alerts/active"), 1)
        self.assertEqual(self.calls.count(nws.NWS + "/gridpoints/XXX/1,2/forecast/hourly"), 4)

    def test_calendar(self):
        for month, day, hours in [(3, 13, 23), (11, 6, 25)]:
            target = datetime(2027, month, day, 19, tzinfo=UTC)
            self.advance(int(target.timestamp()) - self.now)
            self.fill()
            row = self.record("dst_" + str(hours), {"days": 7})["days"][1]
            self.assertEqual(nws.instant(row["end"]) - nws.instant(row["start"]), timedelta(hours=hours))

    def test_incomplete_and_missing(self):
        self.hours.pop(53)
        self.assertEqual(self.record("short", {"days": 7})["status"], "unavailable")
        self.settings.pop("place")
        self.assertEqual(self.record("no_city")["status"], "no_saved_city")

    def test_unknown_is_not_zero(self):
        self.grid.pop("snowfallAmount")
        self.grid["iceAccumulation"]["values"][0]["value"] = None
        self.grid["quantitativePrecipitation"]["values"] = [
            dict(validTime=self.layer["values"][0]["validTime"], value=4)
        ]
        day = self.record("unknown")["days"][0]
        for key in ("snow_cm", "ice_mm", "precipitation_mm"):
            self.assertIsNone(day[key])
        hourly = self.record("amounts", op=week.AMOUNTS)
        self.assertEqual(len(hourly["hours"]), 24)
        self.assertIsNone(hourly["hours"][0]["precipitation_mm"])
        self.assertEqual(hourly["hours"][1]["ice_mm"], 0)
        self.assertNotIn("ice_mm", self.post(nws.HOURLY)[1]["hours"][0])

    def test_invalid(self):
        for i, args in enumerate(
            ({"days": 8}, {"days": True}, {"days": 0}, {"days": "2"}, {"city": "Other"})
        ):
            self.record("invalid_" + str(i), args, expected=400)
        self.record("hourly_invalid", {"days": 1}, week.AMOUNTS, 400)
        self.record("wrong_device", expected=401, device="other-device")
        with patch.dict("os.environ", ELRIC_NWS_WEEK_ENABLED="false"):
            self.record("off", expected=400)
        with self.db() as db:
            api.set_alerts(db, 1, False)
        self.record("no_permission", expected=403)
        self.assertFalse(self.calls)

    def test_revoke(self):
        def revoke():
            with self.db() as db:
                api.set_alerts(db, 1, False)

        self.hook = revoke
        self.record("revoked", expected=403)

    def test_change(self):
        self.hook = lambda: self.city.update(label="Changed")
        self.assertEqual(self.record("changed")["status"], "unavailable")

    def test_limits(self):
        for _ in range(12):
            self.assertEqual(self.post(week.WEEK)[0], 200)
        self.record("limit", expected=429)
        self.assertEqual(self.post(nws.HOURLY)[0], 200)
        for _ in range(11):
            self.assertEqual(self.post(week.AMOUNTS)[0], 200)
        self.assertEqual(self.post(nws.HOURLY)[0], 429)
        self.assertEqual(self.post(nws.ALERT)[0], 200)

    def test_rain_and_marine(self):
        self.events[0]["properties"]["event"] = "Storm Warning"
        self.events[0]["properties"]["parameters"]["VTEC"][
            0
        ] = "/O.NEW.KXXX.SR.W.0001.260105T1900Z-260105T2100Z/"
        self.grid["weather"] = {
            "values": [
                dict(validTime=self.layer["values"][0]["validTime"], value=[dict(weather="rain")])
            ]
        }
        for key in ("iceAccumulation", "snowfallAmount"):
            self.grid[key]["values"][0]["value"] = 0
        for row in self.hours:
            row["shortForecast"] = "Rain"
        body = self.record("rain_marine", op=week.AMOUNTS)
        self.assertEqual(body["hours"][0]["rain_mm"], 1)
        self.assertEqual(body["warnings"][0]["coverage"], "marine")
        self.assertEqual(week.warning_coverage("Winter Storm Warning"), "unverified")
        self.grid["weather"]["values"][0]["value"].append(dict(weather="snow"))
        self.assertIsNone(self.post(week.WEEK)[1]["days"][0]["rain_mm"])

    def test_freshness_and_owner(self):
        self.assertEqual(self.post(week.WEEK, grant=self.other)[0], 401)
        self.assertFalse(self.calls)
        self.grid["updateTime"] = nws.stamp(self.now - 86401)
        self.assertEqual(self.post(week.WEEK)[1]["status"], "unavailable")

    def test_invalid_and_overlapping_intervals(self):
        layer = self.grid["snowfallAmount"]
        layer["values"].append(layer["values"][0])
        self.assertEqual(week.totals(layer), [])
        self.assertEqual(week.totals(dict(uom="bad", values=[])), [])
        self.assertEqual(self.post(week.WEEK)[1]["days"][0]["snow_cm"], None)

    def test_dst_midnight_invalidates_result(self):
        day = self.post(week.WEEK)[1]
        self.assertFalse(nws.current(week.WEEK, day, self.now, self.now + 86400))
        self.assertFalse(nws.current(week.WEEK, day, self.now, self.now + 3600))

    def test_year_boundary(self):
        target = datetime(2026, 12, 29, 17, tzinfo=UTC)
        self.advance(int(target.timestamp()) - self.now)
        self.fill()
        body = self.record("new_year", {"days": 7})
        self.assertEqual(body["days"][-1]["date"], "2027-01-04")
        self.assertEqual(self.post(week.WEEK, {"days": 8})[0], 400)

    def test_six_hour_totals_across_midnight(self):
        # The same UTC blocks line up with midnight in Central standard
        # time, but straddle midnight in Eastern standard time.
        start = datetime(2026, 12, 30, tzinfo=UTC)
        rows = [
            (start + timedelta(hours=i), start + timedelta(hours=i + 6), 1.25) for i in range(0, 30, 6)
        ]
        for offset, expected in ((5, None), (6, 5.0)):
            midnight = start + timedelta(hours=offset)
            self.assertEqual(week.amount(rows, midnight, midnight + timedelta(days=1)), expected)
