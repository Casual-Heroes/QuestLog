#!/usr/bin/env python3
"""Operator setup/rollback for reference-only reads; never issues tokens or reloads services."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path('/srv/ch-webserver')


def main(arguments):
    if Path(__file__).resolve()!=ROOT/'scripts/security/manage_ffxiv_world_reference.py':raise RuntimeError('fixed_path_required')
    if not arguments.prune and os.geteuid()!=0:raise RuntimeError('root_operator_required')
    os.chdir(ROOT);sys.path.insert(0,str(ROOT))
    if Path(sys.prefix).resolve()!=ROOT/'chwebsiteprj':
        executable=str(ROOT/'chwebsiteprj/bin/python')
        os.execv(executable,[executable,'-I',str(Path(__file__).resolve()),*sys.argv[1:]])
    import django
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings');django.setup()
    from questlog_ffxiv_world import deployment as d,broker as b
    if arguments.install:return d.install(arguments.bundle,arguments.manifest_sha256,arguments.owner_user_id)
    if arguments.rollback:return d.rollback(arguments.rollback,arguments.receipt_sha256)
    if arguments.disable:return d.disable()
    if arguments.enable_pilot:return d.enable(arguments.core_compatibility,arguments.compatibility_sha256,arguments.confirm_transport_verified)
    from app.alfador_tracker.database import session
    with session() as db:
        if arguments.prune:return b.prune(db)
        from questlog_ffxiv_world.broker_wsgi import descriptor
        return descriptor(db)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--install',action='store_true');mode.add_argument('--status',action='store_true')
    mode.add_argument('--prune',action='store_true');mode.add_argument('--disable',action='store_true')
    mode.add_argument('--enable-pilot',action='store_true');mode.add_argument('--rollback',type=Path)
    parser.add_argument('--bundle',type=Path);parser.add_argument('--manifest-sha256')
    parser.add_argument('--owner-user-id',type=int,action='append')
    parser.add_argument('--receipt-sha256');parser.add_argument('--core-compatibility',type=Path)
    parser.add_argument('--compatibility-sha256');parser.add_argument('--confirm-transport-verified',action='store_true')
    args=parser.parse_args()
    try:print(json.dumps(main(args),indent=2))
    except Exception as exc:
        import re
        reason=str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_]{1,100}',str(exc)) else 'operator_check_failed_review_private_backups'
        value={'status':'not_complete','reason':reason,'services_restarted':False,'credentials_issued':False}
        receipt=getattr(exc,'operator_receipt',None);digest=getattr(exc,'operator_receipt_sha256',None)
        if (isinstance(receipt,str) and re.fullmatch('/var/backups/questlog-ffxiv-world-[A-Za-z0-9_-]+/receipt.json',receipt)
                and isinstance(digest,str) and re.fullmatch('[a-f0-9]{64}',digest)):
            value.update(receipt=receipt,receipt_sha256=digest,
                rollback_command='sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/manage_ffxiv_world_reference.py --rollback '+receipt+' --receipt-sha256 '+digest)
        print(json.dumps(value));sys.exit(1)
