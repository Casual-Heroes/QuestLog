#!/usr/bin/env python3
"""One deduplicated read-only native acceptance task under existing policy.

No installation, new approval, permission change, key or worker is created.
If automatic development is disabled, the task waits for owner approval.
"""
import argparse,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django;django.setup()
from app.alfador_tracker.database import session
from questlog_dispatcher import state as s,service as d

INSTRUCTIONS=('CORE_NATIVE_REVIEW_20261116: Read-only execution acceptance. Do not call tools, change files, '
    'install, restart, inspect credentials or use the network. Return a short summary confirming this exact '
    'marker, with next_request null and artifact_path null. This checks the real registered-thread and result-delivery path only.')

def main():
    p=argparse.ArgumentParser();p.add_argument('--apply',required=True,action='store_true')
    p.add_argument('--case',choices=('initial','generation-fix','receipt-bridge-fix'),default='initial');args=p.parse_args()
    suffix={'initial':'','generation-fix':' New separate acceptance request for the corrected model schema; do not replay the earlier failed turn.',
        'receipt-bridge-fix':' New distinct acceptance request for signed HTTPS receipt delivery. Preserve the prior model/schema and SSH delivery failures; never replay them.'}[args.case]
    instructions=INSTRUCTIONS+suffix
    with session() as db:
        s.lock(db);policy=d.policy(db)
        old=[task for task in s.all_latest(db,'dispatcher_task') if task['worker_id']=='da6d9b9b-cf6d-4da4-82f3-fb5b63e19472'
             and task['instructions']==instructions]
        if old:task=old[0];created=False
        else:
            task=d.create(db,{'worker_id':'da6d9b9b-cf6d-4da4-82f3-fb5b63e19472','action':'review',
                'artifact_sha256':'061d97d15a66ebac52138753124aca93545f03d0c4328abaefa386887278ad0a',
                'instructions':instructions,'checks':['binding','artifact','terminal','result'],'dependencies':[],
                'timeout_seconds':600 if args.case=='receipt-bridge-fix' else 180,'recipe_id':None,'recipe_sha256':None,'deployment':None},policy['owner_id'])
            created=True
    print(json.dumps({'status':'core_readonly_acceptance_task_recorded','task_id':task['id'],'state':task['state'],
        'created':created,'chat_id':task['chat_id'],'existing_policy_used':True,'approval_fabricated':False,
        'install_or_restart_authorized':False}))

if __name__=='__main__':main()
