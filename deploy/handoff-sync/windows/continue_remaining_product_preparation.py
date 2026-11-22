"""Desktop preserved-candidate check and bounded FFXIV source export only."""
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
    home=Path(__file__).parent;p=home/'remaining-product-plan02.json'
    if sha(p)!=args.plan_sha256:raise RuntimeError('exact_remaining_product_plan_required')
    plan=json.loads(p.read_text())
    for name,pin in plan['files'].items():
        if sha(home/name)!=pin:raise RuntimeError('remaining_product_code_changed')
    sys.path.insert(0,str(home/'operator-runtime'))
    from questlog_executor.state import Halt
    folder=Path(os.environ['LOCALAPPDATA'])/'QuestLogProductCandidates/20261122-current01/desktop'
    if not folder.is_dir():raise RuntimeError('existing_desktop_candidate_required')
    report={'schema':'questlog.remaining-products.preparation.v2','files_changed':False,
        'registrations_changed':False,'tasks_changed':False,'installed':False}
    print('Checking the preserved Desktop candidate with the registered installer permissions; no installation.',flush=True)
    try:
        value,files=prepare_one('desktop',plan['desktop'],folder,existing_archive=folder/'desktop-complete-current.zip')
        value['deliveries']={team:[send(path,Path(os.environ['USERPROFILE'])/'.ssh/config',host,dest,transfer_timeout=300)
            for path in files] for team,(host,dest) in DESTINATIONS.items()}
        report['desktop']=value
    except Exception as error:
        report['desktop']={'state':'blocked_preserved','reason':str(error) if isinstance(error,(RuntimeError,Halt)) else type(error).__name__}
        if isinstance(error,NativeReadFailure):report['desktop']['native_read_diagnostic']=error.diagnostic
    print('Exporting bounded public FFXIV source from the registered worktree; no build or installation.',flush=True)
    try:
        from collect_ffxiv_public_source import export
        report['ffxiv']=export(plan['ffxiv_source'],folder)
    except Exception as error:report['ffxiv']={'state':'blocked_preserved','reason':str(error) if isinstance(error,(RuntimeError,Halt)) else type(error).__name__}
    path=folder/('WINDOWS-REMAINING-PREPARATION-20261122-'+uuid.uuid4().hex+'.json');path.write_text(json.dumps(report,indent=2)+'\n')
    report['deliveries']={team:send(path,Path(os.environ['USERPROFILE'])/'.ssh/config',host,dest)
        for team,(host,dest) in DESTINATIONS.items()}
    print(json.dumps(report))


if __name__=='__main__':main()
