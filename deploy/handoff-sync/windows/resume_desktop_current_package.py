"""Continue only Desktop's preserved candidate; never resnapshot or install."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import sys
import uuid

from collect_native_worker_status import DESTINATIONS,send
from prepare_current_product_packages import NativeReadFailure,prepare_one,sha


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--plan-sha256',required=True);args=parser.parse_args()
    if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('normal_tom_windows_terminal_required')
    home=Path(__file__).parent;p=home/'desktop-read-plan01.json'
    if sha(p)!=args.plan_sha256:raise RuntimeError('exact_desktop_continuation_plan_required')
    plan=json.loads(p.read_text())
    for name,pin in plan['files'].items():
        if sha(home/name)!=pin:raise RuntimeError('desktop_continuation_code_changed')
    sys.path.insert(0,str(home/'operator-runtime'))
    from questlog_executor.state import Halt
    folder=Path(os.environ['LOCALAPPDATA'])/'QuestLogProductCandidates/20261122-current01/desktop'
    archive=folder/'desktop-complete-current.zip'
    report={'schema':'questlog.desktop-current-package.continuation.v1','product_files_changed':False,
        'registrations_changed':False,'tasks_changed':False,'installed':False}
    try:
        result,files=prepare_one('desktop',plan['desktop'],folder,existing_archive=archive)
        result['deliveries']={team:[send(path,Path(os.environ['USERPROFILE'])/'.ssh/config',host,destination,transfer_timeout=300)
            for path in files] for team,(host,destination) in DESTINATIONS.items()}
        report['desktop']=result
    except Exception as error:
        report['desktop']={'state':'blocked_preserved','reason':str(error) if isinstance(error,(RuntimeError,Halt)) else type(error).__name__,'installed':False}
        if isinstance(error,NativeReadFailure):report['desktop']['native_read_diagnostic']=error.diagnostic
    path=folder/('WINDOWS-DESKTOP-CURRENT-PROBE-20261122-'+uuid.uuid4().hex+'.json')
    path.write_text(json.dumps(report,indent=2)+'\n')
    report['deliveries']={team:send(path,Path(os.environ['USERPROFILE'])/'.ssh/config',host,dest)
        for team,(host,dest) in DESTINATIONS.items()}
    print(json.dumps(report))


if __name__=='__main__':main()
