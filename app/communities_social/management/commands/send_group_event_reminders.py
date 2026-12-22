from time import time

from django.core.management.base import BaseCommand, CommandError

from app.communities_social import event_series
from app.communities_social.group_access import schema_ready
from app.communities_social.group_alerts import queue_due_reminders
from app.db import get_db_session
from app.questlog_web.models import WebCommunity, WebCommunityEvent


class Command(BaseCommand):
    help = 'Maintain open-ended event schedules and queue upcoming group reminders.'

    def handle(self, *args, **options):
        now = int(time())
        with get_db_session() as db:
            if not schema_ready(db):
                raise CommandError('Group access schema has not been installed.')
            count = queue_due_reminders(db, now)

        with get_db_session() as db:
            series_ids = []
            if event_series.schema_ready(db):
                series_ids = [root_id for (root_id,) in db.query(event_series.EventSeries.root_id).filter_by(
                    ends_at=None, cancelled=False,
                ).order_by(event_series.EventSeries.root_id).all()]

        created = sum(self.extend_series(root_id, now) for root_id in series_ids)
        self.stdout.write(f'{created} event dates created. {count} event reminders queued.')

    @staticmethod
    def extend_series(root_id, now):
        from app.discovery_library.views_discovery import _record_community_event_legacy, _sync_native_discord_event

        with get_db_session() as db:
            root = db.query(WebCommunityEvent).filter_by(id=root_id).with_for_update().first()
            if root is None:
                return 0
            community = db.query(WebCommunity).filter_by(
                id=root.community_id, is_active=True, is_banned=False,
            ).first()
            policy = event_series.locked_policy(db, root.id)
            if community is None or policy is None:
                return 0
            dates = event_series.replenish(db, root, policy, now)
            for occurrence in dates:
                _record_community_event_legacy(db, community, occurrence)
                if occurrence.create_discord_event:
                    _sync_native_discord_event(db, community, occurrence)
            return len(dates)
