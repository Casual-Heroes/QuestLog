from datetime import datetime, timezone
from unittest import TestCase

from app.ffxiv.views_landing import maintenance_is_current


class MaintenanceNoticeTests(TestCase):
    def check(self, title, published, now):
        return maintenance_is_current(title, published, datetime.fromisoformat(now).replace(tzinfo=timezone.utc))

    def test_notice_ends_after_the_day_named_in_the_title(self):
        title, posted = '[Primal] Hyperion Emergency World Maintenance (Dec. 24)', '2026-12-25T02:50:00Z'
        self.assertTrue(self.check(title, posted, '2026-12-25T04:00'))
        self.assertFalse(self.check(title, posted, '2027-01-01T00:00'))

    def test_ranges_and_new_year_use_the_last_day(self):
        self.assertTrue(self.check('All Worlds Maintenance (Dec. 31-Jan. 1)', '2026-12-28T08:00:00Z', '2027-01-01T20:00'))
        self.assertTrue(self.check('All Worlds Maintenance (Jan. 5-6)', '2026-12-30T08:00:00Z', '2027-01-06T20:00'))
        self.assertFalse(self.check('All Worlds Maintenance (Jan. 5-6)', '2026-12-30T08:00:00Z', '2027-01-08T00:00'))

    def test_undated_notice_lasts_two_days_and_bad_dates_never_show(self):
        self.assertTrue(self.check('Lodestone Maintenance', '2026-12-30T08:00:00Z', '2026-12-31T08:00'))
        self.assertFalse(self.check('Lodestone Maintenance', '2026-12-30T08:00:00Z', '2027-01-02T08:00'))
        self.assertFalse(self.check('Lodestone Maintenance', '', '2027-01-02T08:00'))
