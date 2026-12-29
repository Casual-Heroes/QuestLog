"""Offline dispatch checks for the temporary shared counter."""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.corvus_gateway import steam_activity
from app.utils import secure_http, steam_measurement as meter


def _attempts(folder: str) -> None:
    with patch.object(meter, "_FOLDER", Path(folder)), patch.object(meter, "_LIVE", True):
        for _ in range(10):
            meter.record_attempt()


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.reserve = self.enterContext(patch("app.utils.steam_quota.reserve", autospec=True))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(meter, "_FOLDER", self.folder))
        self.enterContext(patch.object(meter, "_LIVE", True))
        self.enterContext(patch.object(meter, "_OWNER", self.folder.stat().st_uid))
        self.clock = self.enterContext(patch.object(meter.time, "time", return_value=360001))
        self.counts = self.folder / "counts"
        self.gap = self.folder / "gap"
        self.gap.write_bytes(b"0")
        self.counts.write_bytes(meter.initial(359999))

    def test_hour_boundaries(self):
        self.clock.return_value = 359999
        meter.record_attempt()
        self.assertEqual(meter.status()["hourly"], [])
        self.assertEqual(meter.status()["completed"], [])
        self.assertIsNone(meter.status()["partial"])
        for minute in range(25 * 60):
            self.clock.return_value = 360000 + minute * 60
            self.assertFalse(meter.status(pulse=True)["window_elapsed"])
            if minute % 60 == 0:
                meter.record_attempt()
        self.clock.return_value = 125 * 3600
        meter.record_attempt()
        self.assertTrue(meter.status()["window_elapsed"])
        self.assertEqual(meter.status()["hourly"], [[i, 1] for i in range(101, 126)])

        self.assertEqual(meter.status()["completed"], [[i, 1] for i in range(100, 125)])
        self.assertEqual(meter.status()["partial"], [125, 1])

    def test_persistent_shared_totals(self):
        with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("fork")) as workers:
            list(workers.map(_attempts, [str(self.folder)] * 8))
        self.assertEqual(meter.status()["hourly"], [[100, 80]])

    def test_corruption_and_gaps(self):
        raw = self.counts.read_bytes()
        self.counts.write_bytes(raw[:-1])
        meter.record_attempt()
        self.counts.write_bytes(raw)
        with self.assertRaises(ValueError):
            meter.status()
        self.gap.write_bytes(b"0")
        for when in (359998, 360150, 172 * 3600):
            self.clock.return_value = when
            with self.assertRaises(ValueError):
                meter.status(pulse=True)

    def test_untrusted_directory(self):
        self.folder.chmod(0o770)
        original = self.counts.read_bytes()
        meter.record_attempt()
        self.assertEqual(self.counts.read_bytes(), original)
        self.assertEqual(self.gap.read_bytes(), b"0")
        with self.assertRaises(ValueError):
            meter.status()

    def test_no_symlink_and_no_suppression(self):
        self.counts.unlink()
        self.counts.symlink_to(self.gap)
        with patch.object(secure_http.requests, "get") as get:
            secure_http.steam_api_get(steam_activity.STEAM_URL, "synthetic")
            get.assert_called_once()
        self.assertEqual(self.gap.read_bytes(), b"1")

    def test_dispatches(self):
        with patch.object(secure_http.requests, "get", side_effect=TimeoutError), \
                patch.object(secure_http.subprocess, "run", side_effect=TimeoutError), \
                patch.object(steam_activity.requests, "Session") as session:
            session.return_value.__enter__.return_value.get.side_effect = TimeoutError
            for call in (
                lambda: secure_http.steam_api_get(steam_activity.STEAM_URL, "synthetic"),
                lambda: secure_http.steam_owned_games_get("synthetic"),
                lambda: secure_http.steam_owned_games_get("synthetic", max_response_bytes=4096),
                lambda: steam_activity._fetch_player("1"*17, "synthetic"),
            ):
                with self.assertRaises(OSError):
                    call()
            with self.assertRaises(ValueError):
                secure_http.steam_api_get(steam_activity.STEAM_URL, "")
            with self.assertRaises(ValueError):
                secure_http.steam_owned_games_get("synthetic", max_response_bytes=0)
        self.assertEqual(meter.status()["hourly"], [[100, 4]])
        self.assertEqual(self.reserve.call_count, 4)
        self.assertNotIn(b"synthetic", self.counts.read_bytes())
