#!/usr/bin/env python3
"""Owner-run additive schema installation only; does not enable or restart."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path('/srv/ch-webserver')


def install(owners):
    if os.geteuid() != 0 or Path(__file__).resolve() != ROOT/'scripts/security/install_ffxiv_journeys.py':
        raise RuntimeError('root_fixed_path_required')
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    try:
        import django
    except ImportError:
        os.execv(str(ROOT/'chwebsiteprj/bin/python'), [str(ROOT/'chwebsiteprj/bin/python'), '-I', str(Path(__file__).resolve()), *sys.argv[1:]])
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    django.setup()
    from sqlalchemy import inspect, insert, select
    from app.alfador_tracker.database import engine, session
    from app.alfador_tracker.operations import backup_database
    from questlog_ffxiv_journeys import schema as s
    if not owners or len(owners) > 100 or any(type(x) is not int or x <= 0 for x in owners):
        raise RuntimeError('explicit_owner_allowlist_required')
    actual = inspect(engine())
    existing = [table.name for table in s.metadata.sorted_tables if actual.has_table(table.name)]
    if existing:
        with session() as db:
            if not s.ready(db):
                raise RuntimeError('existing_schema_mismatch_no_alter')
            row = db.execute(select(s.policy).where(s.policy.c.id == 'ffxiv')).mappings().first()
            if not row or json.loads(row['owner_ids']) != sorted(set(owners)):
                raise RuntimeError('existing_owner_policy_requires_review')
            return {'status': 'already_installed', 'enabled': bool(row['enabled']), 'services_restarted': False}
    backup = backup_database()
    s.metadata.create_all(engine())
    with session() as db:
        if not s.ready(db):
            raise RuntimeError('schema_validation_failed_left_disabled')
        db.execute(insert(s.policy).values(id='ffxiv', enabled=False, owner_ids=json.dumps(sorted(set(owners)))))
    return {'schema': 'questlog.ffxiv-journeys-install.v1', 'status': 'schema_installed_disabled',
            'backup_directory': str(backup), 'enabled': False, 'owner_ids': sorted(set(owners)),
            'tables_added': len(s.metadata.tables), 'existing_grants_changed': False,
            'ai_authorization_changed': False, 'services_restarted': False,
            'producer_compatibility_verified': False, 'real_user_acceptance': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install-schema', action='store_true', required=True)
    parser.add_argument('--owner-user-id', action='append', required=True, type=int)
    args = parser.parse_args()
    try:
        result = install(args.owner_user_id)
    except Exception as exc:
        import re
        reason = str(exc) if type(exc) is RuntimeError and re.fullmatch(r'[a-z0-9_]{1,100}', str(exc)) else 'schema_installation_failed_review_backup'
        print(json.dumps({'status': 'installation_not_complete', 'reason': reason, 'services_restarted': False}))
        raise SystemExit(1)
    print(json.dumps(result, indent=2))
