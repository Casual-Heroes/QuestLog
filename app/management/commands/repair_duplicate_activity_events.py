"""Safely reverse duplicate XP/Legacy evidence groups without deleting history."""

import json
import time
from collections import defaultdict

from django.core.management.base import BaseCommand, CommandError

from app.db import get_db_session
from app.questlog_web.helpers import reverse_legacy_award, reverse_xp_award
from app.questlog_web.models import (
    AdminAuditLog,
    WebLegacyEvent,
    WebUser,
    WebXpEvent,
)


def _reversed_event_ids(events, reversal_action):
    reversed_ids = set()
    for event in events:
        if event.action_type != reversal_action or not event.ref_id:
            continue
        try:
            prefix, value = str(event.ref_id).split(':', 1)
            if prefix == 'event':
                reversed_ids.add(int(value))
        except (TypeError, ValueError):
            continue
    return reversed_ids


def _duplicate_plan(events, reversal_action):
    """Keep the earliest active event in each evidence group; reverse later ones."""
    reversed_ids = _reversed_event_ids(events, reversal_action)
    groups = defaultdict(list)
    for event in events:
        if (
            event.id in reversed_ids
            or event.action_type == reversal_action
            or int(getattr(event, 'xp', getattr(event, 'points', 0)) or 0) <= 0
            or not event.ref_id
        ):
            continue
        groups[(event.user_id, event.action_type, event.ref_id)].append(event)

    plan = []
    for group_events in groups.values():
        if len(group_events) < 2:
            continue
        ordered = sorted(group_events, key=lambda event: (event.created_at, event.id))
        keep = ordered[0]
        for duplicate in ordered[1:]:
            plan.append({
                'event_id': duplicate.id,
                'keep_event_id': keep.id,
                'user_id': duplicate.user_id,
                'action': duplicate.action_type,
                'amount': int(
                    getattr(duplicate, 'xp', getattr(duplicate, 'points', 0)) or 0
                ),
            })
    return sorted(plan, key=lambda item: item['event_id'])


class Command(BaseCommand):
    help = (
        'Dry-run or reverse later events in duplicate evidence groups. '
        'Original rows are preserved and negative reversal events are added.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--ledger', choices=('xp', 'legacy'), required=True)
        parser.add_argument('--action', required=True)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--admin-username')
        parser.add_argument('--reason')

    def handle(self, *args, **options):
        ledger = options['ledger']
        action = options['action'].strip()
        model = WebXpEvent if ledger == 'xp' else WebLegacyEvent
        reversal_action = f'{ledger}_reversal'

        with get_db_session() as db:
            events = db.query(model).filter(
                model.action_type.in_((action, reversal_action))
            ).order_by(model.created_at.asc(), model.id.asc()).all()
            for event in events:
                db.expunge(event)

        plan = _duplicate_plan(events, reversal_action)
        summary = {
            'mode': 'apply' if options['apply'] else 'dry-run',
            'ledger': ledger,
            'action': action,
            'duplicate_events': len(plan),
            'amount_to_reverse': sum(item['amount'] for item in plan),
            'events': plan,
        }
        if not options['apply']:
            self.stdout.write(json.dumps(summary, indent=2, sort_keys=True))
            return

        username = (options.get('admin_username') or '').strip()
        reason = (options.get('reason') or '').strip()
        if not username:
            raise CommandError('--admin-username is required with --apply.')
        if len(reason) < 10 or len(reason) > 500:
            raise CommandError('--reason must be between 10 and 500 characters.')

        with get_db_session() as db:
            admin = db.query(WebUser).filter_by(username=username).first()
            if not admin or not admin.is_admin:
                raise CommandError('The supplied QuestLog user is not an administrator.')
            admin_id = admin.id
            admin_name = admin.username

        reverse = reverse_xp_award if ledger == 'xp' else reverse_legacy_award
        results = []
        for item in plan:
            result = reverse(item['event_id'])
            if result is None:
                raise CommandError(
                    f"Event {item['event_id']} could not be reversed; stopping."
                )
            results.append({'event_id': item['event_id'], 'result': result})
            # Each mutation gets its own durable reason so a partial command
            # failure can never leave an unaudited reversal behind.
            with get_db_session() as db:
                db.add(AdminAuditLog(
                    admin_user_id=admin_id,
                    admin_username=admin_name,
                    action=f'repair_duplicate_{ledger}_event',
                    target_type=f'{ledger}_event',
                    target_id=item['event_id'],
                    details=json.dumps({
                        'reason': reason,
                        'action_type': action,
                        'kept_event_id': item['keep_event_id'],
                        'result': result,
                    }),
                    ip_address='cli-local',
                    user_agent='manage.py repair_duplicate_activity_events',
                    created_at=int(time.time()),
                ))
                db.commit()

        summary['results'] = results
        self.stdout.write(json.dumps(summary, indent=2, sort_keys=True))
