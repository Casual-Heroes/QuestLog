import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock

from alphador_core.assistant_modules.google_tools import Calendar, METRICS, YouTube


class GoogleToolsTests(unittest.IsolatedAsyncioTestCase):
    async def test_appointment_only_writes_after_exact_confirmation(self):
        client = AsyncMock()
        calendar = Calendar(client, "owner", ["primary"])
        start = datetime(2026, 11, 25, 23, tzinfo=timezone.utc)
        end = start.replace(hour=23, minute=30)
        appointment = calendar.draft("primary", "Maintenance", start, end, "America/New_York")
        self.assertEqual(appointment.start, "2026-11-25T18:00:00-05:00")
        confirmation = AsyncMock(return_value=False)
        with self.assertRaises(PermissionError):
            await calendar.create_confirmed(appointment, confirmation)
        client.json.assert_not_awaited()
        confirmation.assert_awaited_once_with("owner", appointment.digest)
        confirmation.return_value = True
        client.json.side_effect = [
            (409, {}),
            (200, {"id": appointment.event_id,
                   "extendedProperties": {"private": {"alfadorDraft": appointment.digest}}}),
        ]
        result = await calendar.create_confirmed(appointment, confirmation)
        self.assertEqual(result["id"], appointment.event_id)
        self.assertEqual(client.json.await_args_list[1].args[2], "GET")

    async def test_calendar_error_is_not_reported_as_free(self):
        client = AsyncMock()
        client.json.return_value = (200, {"calendars": {"primary": {"errors": [{"reason": "notFound"}]}}})
        start = datetime(2026, 11, 25, 23, tzinfo=timezone.utc)
        result = await Calendar(client, "owner", ["primary"]).free_busy(
            ["primary"], start, start.replace(minute=30),
        )
        self.assertEqual(result, {"primary": {"state": "unavailable"}})

    async def test_equal_upload_windows_keep_incomplete_reports_visible(self):
        client = AsyncMock()
        client.json.side_effect = [
            (200, {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "playlist"}}}]}),
            (200, {"items": [{"contentDetails": {"videoId": "12345678901",
                                                "videoPublishedAt": "2026-11-21T02:00:00Z"}}]}),
            (200, {"columnHeaders": [{"name": name} for name in ("day", *METRICS)],
                   "rows": [["2026-11-21", 15, 3, 12]]}),
        ]
        result = await YouTube(client, "owner").compare_uploads(days=2)
        report = result["uploads"][0]
        self.assertEqual(report["requested_start"], "2026-11-21")
        self.assertEqual(report["requested_end"], "2026-11-22")
        self.assertEqual(report["last_reported_day"], "2026-11-21")
        self.assertFalse(report["complete"])
