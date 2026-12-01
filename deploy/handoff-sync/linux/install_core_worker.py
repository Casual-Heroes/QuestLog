"""Explicit owner-run bootstrap for the Core developer controller, not Alfador Core."""
import argparse,hashlib,json,os,shutil,subprocess
from pathlib import Path

VERSION='20261115-worker-bootstrap01'
UNIT='questlog-core-dispatcher.service'

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--install',action='store_true',required=True);parser.parse_args()
    if os.getuid()!=1000 and Path.home()!=Path('/home/ryven'):raise RuntimeError('registered_ryven_user_required')
    if Path.home()!=Path('/home/ryven') or os.geteuid()==0:raise RuntimeError('run_as_ryven_not_root')
    source=Path(__file__).resolve().parent/'core'
    manifest=json.loads((source/'runtime-manifest.json').read_text())
    for relative,pin in manifest.items():
        item=Path(relative)
        if item.is_absolute() or '..' in item.parts:raise RuntimeError('invalid_source_path')
        path=source/item
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=pin:raise RuntimeError('source_pin_changed')
    subprocess.run(['/usr/bin/python3','-B','test_adapter.py'],cwd=source,check=True,timeout=120)
    profile=json.loads(Path('/home/ryven/.local/state/alfador-dispatcher-server-b/public-registration.json').read_text())
    if profile['worker_id']!='da6d9b9b-cf6d-4da4-82f3-fb5b63e19472' or profile['chat_id']!='01a1df7b-a138-7c80-8895-9404297fd20e':raise RuntimeError('exact_registered_worker_required')
    if profile['recipes']!={} or profile['verification_sha256'] is not None:raise RuntimeError('initial_review_profile_changed')
    destination=Path('/home/ryven/.local/lib/questlog-worker-runtime')/VERSION
    if destination.exists():
        for relative,pin in manifest.items():
            if hashlib.sha256((destination/relative).read_bytes()).hexdigest()!=pin:raise RuntimeError('installed_source_collision')
    else:
        destination.parent.mkdir(parents=True,exist_ok=True)
        staging=destination.with_name(destination.name+'.preparing')
        if staging.exists():raise RuntimeError('previous_partial_setup_requires_review')
        shutil.copytree(source,staging);staging.rename(destination)
    unit=Path('/home/ryven/.config/systemd/user')/UNIT
    unit.parent.mkdir(parents=True,exist_ok=True)
    definition='[Unit]\nDescription=QuestLog registered Core developer worker (review-only pilot)\nAfter=network-online.target\n\n[Service]\nType=simple\nUMask=0077\nWorkingDirectory='+str(destination)+'\nExecStart=/usr/bin/python3 -B '+str(destination/'supervise_questlog_worker.py')+'\nKillSignal=SIGINT\nTimeoutStopSec=30\nRestart=no\n\n[Install]\nWantedBy=default.target\n'
    if unit.exists() and unit.read_text()!=definition:raise RuntimeError('existing_worker_unit_preserved_review_before_replacement')
    if not unit.exists():unit.write_text(definition)
    env={**os.environ,'XDG_RUNTIME_DIR':'/run/user/'+str(os.getuid())}
    subprocess.run(['systemctl','--user','daemon-reload'],check=True,env=env,timeout=30)
    subprocess.run(['systemctl','--user','enable','--now',UNIT],check=True,env=env,timeout=30)
    subprocess.run(['systemctl','--user','is-active',UNIT],check=True,env=env,timeout=30)
    print(json.dumps({'status':'core_review_worker_service_started','unit':UNIT,'application_or_production_restart':False,
        'keys_or_registrations_changed':False,'full_development_harness_enabled':False}))

if __name__=='__main__':main()
