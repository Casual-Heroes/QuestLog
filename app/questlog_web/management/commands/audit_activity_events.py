"""Read-only integrity audit for QuestLog XP and Legacy events."""

import ast
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import func, text

from app.db import get_db_session
from app.questlog_web.helpers import XP_ACTIONS, LEGACY_ACTIONS
from app.questlog_web.models import WebXpEvent, WebLegacyEvent


AWARD_FUNCTIONS = {
    'award_xp': 'xp',
    'award_hero_points': 'xp',
    'award_legacy': 'legacy',
}


HISTORICAL_MISSING_REF_BASELINE = {
    'xp': 1193,
    'legacy': 0,
}


def _literal_award_calls(source_root):
    calls = []
    for path in sorted(source_root.rglob('*.py')):
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
            ledger = AWARD_FUNCTIONS.get(name)
            if not ledger or len(node.args) < 2:
                continue
            action_node = node.args[1]
            if not isinstance(action_node, ast.Constant) or not isinstance(action_node.value, str):
                continue
            has_ref = any(keyword.arg == 'ref_id' for keyword in node.keywords)
            calls.append({
                'ledger': ledger,
                'action': action_node.value,
                'file': str(path),
                'line': node.lineno,
                'has_ref': has_ref,
            })
    return calls


def _duplicate_summary(rows):
    """Aggregate duplicate evidence groups without exposing users or ref IDs."""
    summary = {}
    for row in rows:
        (
            _user_id,
            action,
            _ref_id,
            event_count,
            amount_sum,
            max_amount,
            first_source,
            last_source,
            first_seen,
            last_seen,
        ) = row
        source = first_source if first_source == last_source else 'mixed'
        key = (action, source or 'unknown')
        bucket = summary.setdefault(key, {
            'action': action,
            'source': source or 'unknown',
            'groups': 0,
            'excess_events': 0,
            'potential_excess_amount': 0,
            'first_seen': int(first_seen or 0),
            'last_seen': int(last_seen or 0),
        })
        bucket['groups'] += 1
        bucket['excess_events'] += max(0, int(event_count or 0) - 1)
        if int(max_amount or 0) > 0:
            bucket['potential_excess_amount'] += max(
                0, int(amount_sum or 0) - int(max_amount or 0)
            )
        bucket['first_seen'] = min(
            bucket['first_seen'] or int(first_seen or 0),
            int(first_seen or 0),
        )
        bucket['last_seen'] = max(bucket['last_seen'], int(last_seen or 0))
    return sorted(
        summary.values(),
        key=lambda item: (
            -item['excess_events'],
            -item['potential_excess_amount'],
            item['action'],
        ),
    )


class Command(BaseCommand):
    help = 'Audit configured/called XP and Legacy actions without changing data.'

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true', dest='as_json')
        parser.add_argument(
            '--check',
            action='store_true',
            help=(
                'Exit non-zero if active duplicate groups exist or historical '
                'missing-ref baselines increase.'
            ),
        )

    def handle(self, *args, **options):
        source_root = Path(__file__).resolve().parents[3]
        calls = _literal_award_calls(source_root)
        configured = {
            'xp': set(XP_ACTIONS),
            'legacy': set(LEGACY_ACTIONS),
        }
        called = {
            ledger: {call['action'] for call in calls if call['ledger'] == ledger}
            for ledger in ('xp', 'legacy')
        }
        report = {
            'notes': {
                'configured_without_literal_call': (
                    'These include dynamic provider-mapped and external bot/game '
                    'events. Presence in this list does not mean the action is broken.'
                ),
                'events_without_ref': (
                    'Historical rows cannot be proven unique from ledger evidence alone. '
                    'Do not reverse them solely because the ref is missing.'
                ),
                'potential_excess_amount': (
                    'An estimate that keeps one highest-value event per duplicate group. '
                    'Review before reversing.'
                ),
            },
            'configured': {key: len(value) for key, value in configured.items()},
            'literal_calls': len(calls),
            'called_but_unconfigured': {
                key: sorted(called[key] - configured[key]) for key in configured
            },
            'configured_without_literal_call': {
                key: sorted(configured[key] - called[key]) for key in configured
            },
            'literal_calls_without_ref_id': [
                call for call in calls if not call['has_ref']
            ],
        }

        try:
            with get_db_session() as db:
                ledger_stats = {}
                for name, model, amount in (
                    ('xp', WebXpEvent, WebXpEvent.xp),
                    ('legacy', WebLegacyEvent, WebLegacyEvent.points),
                ):
                    reversal_action = f'{name}_reversal'
                    reversal_refs = db.query(model.ref_id).filter(
                        model.action_type == reversal_action,
                        model.ref_id.like('event:%'),
                    ).all()
                    reversed_ids = set()
                    for row in reversal_refs:
                        try:
                            reversed_ids.add(int(str(row[0]).split(':', 1)[1]))
                        except (IndexError, TypeError, ValueError):
                            continue
                    active_award_filters = [amount > 0]
                    if reversed_ids:
                        active_award_filters.append(~model.id.in_(reversed_ids))

                    total, net_amount = db.query(
                        func.count(model.id),
                        func.coalesce(func.sum(amount), 0),
                    ).one()
                    missing_ref = db.query(func.count(model.id)).filter(
                        *active_award_filters,
                        model.ref_id.is_(None),
                    ).scalar() or 0
                    missing_breakdown_rows = (
                        db.query(
                            model.action_type,
                            model.source,
                            func.count(model.id),
                            func.coalesce(func.sum(amount), 0),
                        )
                        .filter(
                            *active_award_filters,
                            model.ref_id.is_(None),
                        )
                        .group_by(model.action_type, model.source)
                        .order_by(func.count(model.id).desc())
                        .all()
                    )
                    duplicate_rows = (
                        db.query(
                            model.user_id,
                            model.action_type,
                            model.ref_id,
                            func.count(model.id).label('event_count'),
                            func.coalesce(func.sum(amount), 0),
                            func.max(amount),
                            func.min(model.source),
                            func.max(model.source),
                            func.min(model.created_at),
                            func.max(model.created_at),
                        )
                        .filter(
                            *active_award_filters,
                            model.ref_id.isnot(None),
                        )
                        .group_by(model.user_id, model.action_type, model.ref_id)
                        .having(func.count(model.id) > 1)
                        .all()
                    )
                    ledger_stats[name] = {
                        'events': int(total or 0),
                        'reversed_awards': len(reversed_ids),
                        'events_without_ref': int(missing_ref or 0),
                        'events_without_ref_by_action': [
                            {
                                'action': row[0],
                                'source': row[1] or 'unknown',
                                'events': int(row[2] or 0),
                                'net_amount': int(row[3] or 0),
                            }
                            for row in missing_breakdown_rows
                        ],
                        'duplicate_ref_groups': len(duplicate_rows),
                        'duplicate_ref_groups_by_action': _duplicate_summary(
                            duplicate_rows
                        ),
                        'net_amount': int(net_amount or 0),
                    }
                report['ledger'] = ledger_stats

                def scalar(statement):
                    return int(db.execute(text(statement)).scalar() or 0)

                report['legacy_history'] = {
                    'records': scalar('SELECT COUNT(*) FROM web_legacy_records'),
                    'public_records': scalar(
                        'SELECT COUNT(*) FROM web_legacy_records WHERE is_public=1'
                    ),
                    'private_records': scalar(
                        'SELECT COUNT(*) FROM web_legacy_records WHERE is_public=0'
                    ),
                    'future_records_hidden_until_start': scalar(
                        'SELECT COUNT(*) FROM web_legacy_records '
                        'WHERE occurred_at > UNIX_TIMESTAMP()'
                    ),
                    'records_with_nonzero_points': scalar(
                        'SELECT COUNT(*) FROM web_legacy_records WHERE legacy_points<>0'
                    ),
                    'duplicate_evidence_groups': scalar("""
                        SELECT COUNT(*) FROM (
                            SELECT user_id, source_type, source_id
                            FROM web_legacy_records
                            GROUP BY user_id, source_type, source_id
                            HAVING COUNT(*) > 1
                        ) duplicate_receipts
                    """),
                    'cancelled_event_receipts': scalar("""
                        SELECT COUNT(*) FROM web_legacy_records r
                        JOIN web_community_events e
                          ON r.source_type='community_event'
                         AND BINARY r.source_id=BINARY CAST(e.id AS CHAR)
                         AND r.user_id=e.created_by
                        WHERE e.is_cancelled=1
                    """),
                    'active_event_receipts_missing': scalar("""
                        SELECT COUNT(*) FROM web_community_events e
                        LEFT JOIN web_legacy_records r
                          ON r.source_type='community_event'
                         AND BINARY r.source_id=BINARY CAST(e.id AS CHAR)
                         AND r.user_id=e.created_by
                        WHERE e.is_cancelled=0 AND r.id IS NULL
                    """),
                }
        except Exception as exc:
            report['ledger_error'] = str(exc)

        check_failures = []
        if options['check'] and 'ledger' in report:
            for name, stats in report['ledger'].items():
                baseline = HISTORICAL_MISSING_REF_BASELINE[name]
                if stats['events_without_ref'] > baseline:
                    check_failures.append(
                        f"{name}: missing refs increased from {baseline} to "
                        f"{stats['events_without_ref']}"
                    )
                if stats['duplicate_ref_groups']:
                    check_failures.append(
                        f"{name}: {stats['duplicate_ref_groups']} active duplicate "
                        'reference groups'
                    )
            history = report.get('legacy_history', {})
            for key in (
                'records_with_nonzero_points',
                'duplicate_evidence_groups',
                'cancelled_event_receipts',
                'active_event_receipts_missing',
            ):
                if history.get(key):
                    check_failures.append(
                        f"legacy history: {key}={history[key]}"
                    )
            report['check'] = {
                'passed': not check_failures,
                'failures': check_failures,
                'missing_ref_baseline': HISTORICAL_MISSING_REF_BASELINE,
            }

        if options['as_json']:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
            if check_failures:
                raise CommandError('Activity integrity check failed.')
            return

        self.stdout.write('QuestLog activity integrity audit')
        self.stdout.write(
            f"Configured: {report['configured']['xp']} XP / "
            f"{report['configured']['legacy']} Legacy"
        )
        self.stdout.write(f"Literal award calls: {report['literal_calls']}")
        for ledger in ('xp', 'legacy'):
            missing = report['called_but_unconfigured'][ledger]
            self.stdout.write(
                f"{ledger.upper()} called but unconfigured: "
                f"{', '.join(missing) if missing else 'none'}"
            )
        no_ref = report['literal_calls_without_ref_id']
        self.stdout.write(f'Literal calls without ref_id: {len(no_ref)}')
        for call in no_ref:
            self.stdout.write(
                f"  {call['file']}:{call['line']} "
                f"{call['ledger']}:{call['action']}"
            )
        if 'ledger' in report:
            for name, stats in report['ledger'].items():
                self.stdout.write(
                    f"{name.upper()} ledger: {stats['events']} events; "
                    f"{stats['events_without_ref']} without refs; "
                    f"{stats['duplicate_ref_groups']} duplicate ref groups; "
                    f"net {stats['net_amount']}"
                )
                for item in stats['events_without_ref_by_action']:
                    self.stdout.write(
                        f"  no ref: {item['action']} from {item['source']} "
                        f"= {item['events']} events / net {item['net_amount']}"
                    )
                for item in stats['duplicate_ref_groups_by_action']:
                    self.stdout.write(
                        f"  duplicate: {item['action']} from {item['source']} "
                        f"= {item['groups']} groups / {item['excess_events']} extra "
                        f"events / potential excess {item['potential_excess_amount']}"
                    )
        else:
            self.stdout.write(f"Ledger audit unavailable: {report['ledger_error']}")
        if 'legacy_history' in report:
            history = report['legacy_history']
            self.stdout.write(
                'Legacy history: '
                f"{history['records']} records; "
                f"{history['public_records']} public; "
                f"{history['private_records']} private; "
                f"{history['future_records_hidden_until_start']} future hidden; "
                f"{history['cancelled_event_receipts']} cancelled event receipts; "
                f"{history['active_event_receipts_missing']} active events missing receipts"
            )
        if check_failures:
            raise CommandError('; '.join(check_failures))
