#!/usr/bin/env python3
"""Check or explicitly apply one online Dispatcher index. No DML or restarts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
TABLE = 'web_handoff_review_events'
INDEX = 'ix_handoff_dispatcher_snapshot'
COLUMNS = ['action', 'review_id', 'revision', 'created_at']
ADD = ('ALTER TABLE web_handoff_review_events ADD INDEX ix_handoff_dispatcher_snapshot '
       '(action, review_id, revision, created_at), ALGORITHM=INPLACE, LOCK=NONE')
DROP = ('ALTER TABLE web_handoff_review_events DROP INDEX ix_handoff_dispatcher_snapshot, '
        'ALGORITHM=INPLACE, LOCK=NONE')
PLAN = {'schema': 'questlog.dispatcher.online-index-plan.v1', 'table': TABLE, 'index': INDEX,
        'columns': COLUMNS, 'add_sql': ADD, 'rollback_sql': DROP, 'engine': 'InnoDB',
        'maximum_table_bytes': 512 * 1024 * 1024, 'metadata_lock_wait_seconds': 3,
        'blocking_algorithm_fallback': False, 'row_changes': False, 'service_restart': False}
PLAN_SHA256 = hashlib.sha256(json.dumps(PLAN, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def index_columns(rows):
    found = sorted((r for r in rows if r['Key_name'] == INDEX), key=lambda r: r['Seq_in_index'])
    if not found:
        return None
    if (any(r['Non_unique'] != 1 or r.get('Sub_part') is not None for r in found)
            or [r['Column_name'] for r in found] != COLUMNS):
        raise ValueError('same_named_index_has_different_definition')
    return COLUMNS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--rollback', action='store_true')
    parser.add_argument('--plan-sha256')
    args = parser.parse_args()
    if (args.apply or args.rollback) and args.plan_sha256 != PLAN_SHA256:
        raise ValueError('exact_reviewed_plan_hash_required')
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    from django.conf import settings
    settings.DATABASES  # Approved environment loader, without app startup/cache hooks.
    from app.db import get_database_url
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool
    db = create_engine(get_database_url(), poolclass=NullPool, hide_parameters=True,
                       connect_args={'connect_timeout': 3, 'read_timeout': 180, 'write_timeout': 3})
    with db.connect() as connection:
        status = connection.execute(text("SHOW TABLE STATUS LIKE 'web_handoff_review_events'")).mappings().one()
        if status['Engine'] != PLAN['engine']:
            raise ValueError('expected_innodb_table_required')
        if status['Data_length'] + status['Index_length'] > PLAN['maximum_table_bytes']:
            raise ValueError('larger_table_requires_separate_review')
        existing = index_columns(connection.execute(text('SHOW INDEX FROM ' + TABLE)).mappings().all())
        report = {'plan': PLAN, 'plan_sha256': PLAN_SHA256, 'index_present': existing is not None,
                  'estimated_rows': status['Rows'], 'table_data_bytes': status['Data_length'],
                  'table_index_bytes': status['Index_length'],
                  'database_version': connection.execute(text('SELECT VERSION()')).scalar(),
                  'ddl_performed': False, 'records_changed': False, 'services_changed': False}
        try:
            datadir = Path(connection.execute(text('SELECT @@datadir')).scalar())
            free = shutil.disk_usage(datadir).free
            report['database_filesystem_free_bytes'] = free
        except OSError:
            report['database_filesystem_free_bytes'] = None
        if args.apply and not existing:
            if report['database_filesystem_free_bytes'] is None:
                raise ValueError('database_filesystem_capacity_unverified')
            reserve = max(512 * 1024 * 1024, 3 * status['Data_length'])
            if report['database_filesystem_free_bytes'] < reserve:
                raise ValueError('insufficient_online_build_reserve')
            connection.exec_driver_sql('SET SESSION lock_wait_timeout=3')
            connection.exec_driver_sql(ADD)
            report['ddl_performed'] = True
        elif args.rollback and existing:
            connection.exec_driver_sql('SET SESSION lock_wait_timeout=3')
            connection.exec_driver_sql(DROP)
            report['ddl_performed'] = True
        report['index_present'] = index_columns(connection.execute(text('SHOW INDEX FROM ' + TABLE)).mappings().all()) is not None
        if args.apply and not report['index_present']:
            raise ValueError('postcondition_index_missing_do_not_replay')
        if args.rollback and report['index_present']:
            raise ValueError('rollback_index_still_present_do_not_replay')
        report['status'] = ('online_index_verified' if args.apply else
                            'rollback_verified' if args.rollback else 'read_only_preflight')
        print(json.dumps(report, indent=2))
    db.dispose()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'stopped_reconcile_before_retry',
                          'reason': str(error) if isinstance(error, ValueError) else type(error).__name__,
                          'automatic_retry': False, 'records_changed_by_script': False,
                          'services_changed': False}))
        raise SystemExit(1)
