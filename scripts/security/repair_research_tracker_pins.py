#!/usr/bin/env python3
"""Owner-run, exact-two-file native dependency repair. No restart or activation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path('/srv/ch-webserver')


def main():
    if os.geteuid()!=0 or Path(__file__).resolve()!=ROOT/'scripts/security/repair_research_tracker_pins.py':
        raise RuntimeError('root_fixed_path_required')
    os.chdir(ROOT);sys.path.insert(0,str(ROOT))
    try:import django
    except ImportError:
        os.execv(str(ROOT/'chwebsiteprj/bin/python'),[str(ROOT/'chwebsiteprj/bin/python'),'-I',str(Path(__file__).resolve()),'--apply'])
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings');django.setup()
    from app.alfador_tracker.database import session
    from questlog_public_research import pin_repair
    with session() as db:prepared=pin_repair.candidates(db)
    if not any(p['changed_paths'] for p in prepared):return {'status':'already_verified','services_restarted':False}
    check=subprocess.run(['/usr/sbin/runuser','-u','fulldata','--',str(ROOT/'chwebsiteprj/bin/python'),'-B','manage.py','test',
        'app.alfador_tracker.test_enrollment','app.alfador_tracker.test_gameplay_stream','app.alfador_ai.test_research_pins','--verbosity','0'],
        cwd=ROOT,capture_output=True,timeout=120)
    if check.returncode:raise RuntimeError('focused_regressions_failed')
    for parent in (Path('/var/backups'),Path('/var')):
        if parent.is_symlink() or parent.stat().st_uid!=0 or parent.stat().st_mode&0o022:raise RuntimeError('backup_parent_permissions')
    backup=Path(tempfile.mkdtemp(prefix='questlog-native-pin-repair-',dir='/var/backups'));backup.chmod(0o700)
    with session() as db:pin_repair.apply(db,prepared,backup)
    return {'schema':'questlog.native-pin-repair.v1','status':'reviewed_tracker_dependencies_repinned',
        'games':[p['game'] for p in prepared],'changed_paths':sorted(pin_repair.REVIEWED),
        'native_data_or_release_version_changed':False,'research_registration_changed':False,
        'credentials_or_grants_changed':False,'services_restarted':False,'backup_directory':str(backup),
        'old_sessions_require_fresh_release_context':True,'public_autostart_activated':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply',required=True,action='store_true');parser.parse_args()
    try:result=main()
    except Exception as exc:
        reason=str(exc) if type(exc) is RuntimeError and __import__('re').fullmatch('[a-z0-9_]{1,100}',str(exc)) else 'repair_check_failed'
        print(json.dumps({'status':'repair_not_complete','reason':reason,'services_restarted':False}));raise SystemExit(1)
    print(json.dumps(result,indent=2))
