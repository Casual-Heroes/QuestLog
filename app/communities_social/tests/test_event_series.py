from contextlib import contextmanager
from datetime import datetime
from inspect import unwrap
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.communities_social import event_series as series, group_access
from app.discovery_library import views_discovery
from app.questlog_web.models import (
    PlatformType, WebCommunity, WebCommunityEvent, WebCommunityEventRSVP, WebCommunityPost, WebUser,
)


DAY = 86400
ZONE = ZoneInfo('America/New_York')
NOW = int(datetime(2026, 12, 22, tzinfo=ZONE).timestamp())


class EventSeriesTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        WebCommunityEvent.metadata.create_all(self.engine, tables=[
            WebUser.__table__, WebCommunity.__table__, WebCommunityEvent.__table__,
            WebCommunityEventRSVP.__table__, WebCommunityPost.__table__, series.EventSeries.__table__,
        ])
        self.db = Session(self.engine)
        self.addCleanup(self.db.close)
        self.db.add(WebCommunity(
            id=42, owner_id=7, name='Fixture community', platform=PlatformType.DISCORD,
            created_at=NOW, updated_at=NOW,
        ))
        self.root = WebCommunityEvent(
            community_id=42, created_by=7, title='Fixture weekly', recurrence='weekly',
            starts_at=NOW + DAY, duration_mins=60, created_at=NOW, updated_at=NOW,
        )
        self.db.add(self.root)
        self.db.flush()
        self.policy = series.new_policy(self.db, self.root, ZONE)

    def test_rollover_preserves_occurrences_and_stops_after_cancel(self):
        first = series.replenish(self.db, self.root, self.policy, NOW)
        self.assertEqual(len(first), 12)
        self.assertEqual(series.replenish(self.db, self.root, self.policy, NOW), [])
        first[-1].is_cancelled = True
        after = NOW + 70 * DAY
        later = series.replenish(self.db, self.root, self.policy, after)
        self.assertTrue(later)
        self.assertGreater(later[-1].starts_at, NOW + series.WINDOW)
        self.assertEqual(series.replenish(self.db, self.root, self.policy, after), [])
        dates = [row.starts_at for row in series.members(self.db, self.root)]
        self.assertEqual(len(dates), len(set(dates)))
        self.assertTrue(first[-1].is_cancelled)
        self.policy.cancelled = True
        self.assertEqual(series.replenish(self.db, self.root, self.policy, after + 70 * DAY), [])

    def test_single_occurrence_change_does_not_become_series_default(self):
        first = series.replenish(self.db, self.root, self.policy, NOW)
        first[0].title = 'One-time title'
        first[0].starts_at += 3600
        later = series.replenish(self.db, self.root, self.policy, NOW + 70 * DAY)
        self.assertTrue(later)
        self.assertEqual({row.title for row in later}, {'Fixture weekly'})
        self.assertEqual(first[0].title, 'One-time title')

    def test_time_shift_preserves_an_edited_date_and_rsvp(self):
        first = series.replenish(self.db, self.root, self.policy, NOW)
        exception = first[1]
        exception.starts_at += 3600
        original_times = {row.id: row.starts_at for row in [self.root, *first]}
        self.db.add(WebCommunityEventRSVP(
            event_id=exception.id, user_id=8, status='going', created_at=NOW,
        ))
        changed, _, removed = series.edit(
            self.db, self.root, self.root, self.policy, cadence='weekly',
            zone=ZONE, starts=self.root.starts_at + 1800, forever=True,
            details=series.details_from(self.root), now=NOW, confirmation=None,
        )
        self.assertEqual(removed, [])
        self.assertEqual({row.id: row.starts_at for row in changed},
                         {event_id: starts + 1800 for event_id, starts in original_times.items()})
        self.assertEqual(self.db.query(WebCommunityEventRSVP).one().event_id, exception.id)

    def test_cadence_conflict_keeps_rsvp_until_exact_confirmation(self):
        first = series.replenish(self.db, self.root, self.policy, NOW)
        kept, removed = first[1], first[0]
        for row in (kept, removed):
            self.db.add(WebCommunityEventRSVP(
                event_id=row.id, user_id=8, status='going', created_at=NOW,
            ))
        details = series.details_from(self.root)
        details['title'] = 'New title'

        def change(confirmation):
            return series.edit(
                self.db, self.root, self.root, self.policy, cadence='biweekly',
                zone=ZONE, starts=None, forever=True, details=details,
                now=NOW, confirmation=confirmation,
            )

        with self.assertRaises(series.SeriesError) as exc:
            change(None)
        self.assertEqual(exc.exception.status, 409)
        self.assertIsNotNone(exc.exception.confirmation)
        self.assertFalse(removed.is_cancelled)
        self.assertEqual(kept.title, 'Fixture weekly')
        changed, _, removed_rows = change(exc.exception.confirmation)
        self.assertIn(kept, changed)
        self.assertIn(removed, removed_rows)
        self.assertTrue(removed.is_cancelled)
        self.assertEqual(kept.title, 'New title')
        self.assertEqual(self.db.query(WebCommunityEventRSVP).count(), 2)

    def test_series_api_enforces_scope_and_cancellation(self):
        first = series.replenish(self.db, self.root, self.policy, NOW)
        event_id = first[0].id
        next_id = first[1].id
        root_id = self.root.id
        self.db.commit()
        path = reverse('questlog_web_api_community_event_detail', args=[42, event_id])
        self.assertIs(unwrap(resolve(path).func), unwrap(views_discovery.api_community_events))

        @contextmanager
        def fixture_db():
            with Session(self.engine, expire_on_commit=False) as db:
                yield db
                db.commit()

        def send(method, user, payload):
            request = RequestFactory().generic(
                method, path, data=json.dumps(payload), content_type='application/json',
            )
            request.web_user = SimpleNamespace(id=user)
            return unwrap(views_discovery.api_community_events)(request, 42, event_id)

        with (
            patch.object(views_discovery, 'get_db_session', fixture_db),
            patch.object(views_discovery, '_record_community_event_legacy'),
            patch('app.questlog_web.legacy_history.remove_legacy_history_source'),
            patch.object(group_access, 'officer', return_value=False),
            patch.object(group_access, 'schema_ready', return_value=False),
            patch.object(views_discovery, 'time', SimpleNamespace(time=lambda: NOW)),
        ):
            self.assertEqual(send('PUT', 8, {'edit_scope': 'series', 'title': 'Forbidden'}).status_code, 403)
            self.assertEqual(send('PUT', 7, {'edit_scope': 'occurrence', 'title': 'One date'}).status_code, 200)
            with Session(self.engine) as db:
                self.assertEqual(db.get(WebCommunityEvent, event_id).title, 'One date')
                self.assertEqual(db.get(WebCommunityEvent, next_id).title, 'Fixture weekly')

            self.assertEqual(send('PUT', 7, {'edit_scope': 'series', 'title': 'New series'}).status_code, 200)
            with Session(self.engine) as db:
                self.assertEqual(db.get(WebCommunityEvent, next_id).title, 'New series')

            self.assertEqual(send('DELETE', 7, {'cancel_series': True}).status_code, 200)
            with Session(self.engine) as db:
                root = db.get(WebCommunityEvent, root_id)
                policy = db.get(series.EventSeries, root_id)
                self.assertTrue(policy.cancelled)
                self.assertEqual(series.replenish(db, root, policy, NOW + 100 * DAY), [])

    def test_open_ended_creation_posts_only_one_discussion(self):
        self.db.commit()
        path = reverse('questlog_web_api_community_events', args=[42])
        request = RequestFactory().post(path, data=json.dumps({
            'title': 'New open-ended series', 'starts_at': NOW + 2 * DAY,
            'recurrence': 'weekly', 'never_ends': True, 'series_timezone': ZONE.key,
        }), content_type='application/json')
        request.web_user = SimpleNamespace(id=7)

        @contextmanager
        def fixture_db():
            with Session(self.engine, expire_on_commit=False) as db:
                yield db
                db.commit()

        with (
            patch.object(views_discovery, 'get_db_session', fixture_db),
            patch.object(views_discovery, '_record_community_event_legacy'),
            patch.object(views_discovery, '_fire_event_webhook') as announce,
            patch.object(group_access, 'schema_ready', return_value=False),
            patch.object(views_discovery, 'time', SimpleNamespace(time=lambda: NOW)),
        ):
            result = unwrap(resolve(path).func)(request, 42)
        self.assertEqual(result.status_code, 200)
        announce.assert_called_once()
        root_id = json.loads(result.content)['event_id']
        with Session(self.engine) as db:
            self.assertEqual(db.query(WebCommunityPost).filter_by(community_id=42).count(), 1)
            self.assertEqual(db.query(WebCommunityEvent).filter_by(recurrence_parent_id=root_id).count(), 12)
            policy = db.get(series.EventSeries, root_id)
            self.assertIsNone(policy.ends_at)
            self.assertEqual(policy.zone, ZONE.key)

    def test_calendar_preserves_local_time_through_dst_and_month_ends(self):
        start = int(datetime(2027, 3, 8, 9, tzinfo=ZONE).timestamp())
        next_week = datetime.fromtimestamp(series.occurrence_at(start, 'weekly', ZONE, 1), ZONE)
        self.assertEqual((next_week.day, next_week.hour), (15, 9))
        january = int(datetime(2027, 1, 31, 9, tzinfo=ZONE).timestamp())
        months = [datetime.fromtimestamp(series.occurrence_at(january, 'monthly', ZONE, i), ZONE)
                  for i in (1, 2)]
        self.assertEqual([(date.month, date.day, date.hour) for date in months], [(2, 28, 9), (3, 31, 9)])


class SchedulePlacementTests(SimpleTestCase):
    @skipUnless(shutil.which('node'), 'Node.js is required for the community tab replay')
    def test_events_stay_in_events_when_posts_opens(self):
        result = subprocess.run(
            ['node', str(Path(__file__).with_name('community_event_tabs.cjs'))],
            cwd=Path(__file__).resolve().parents[3], capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
