#!/usr/bin/env python3
"""Create one explicit pending disposable install request; NEVER approve it."""
import argparse,hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django;django.setup()
from app.alfador_tracker.database import session
from questlog_dispatcher import state as s,service as d,wire as w
WORKER='da6d9b9b-cf6d-4da4-82f3-fb5b63e19472'

def main():
    p=argparse.ArgumentParser();p.add_argument('--apply',required=True,action='store_true')
    p.add_argument('--plan',type=Path,required=True);p.add_argument('--sha256',required=True);p.add_argument('--parent-task',required=True)
    a=p.parse_args();w.identifier(a.parent_task)
    if a.plan.is_symlink() or not a.plan.is_file() or a.plan.stat().st_size>16000 or hashlib.sha256(a.plan.read_bytes()).hexdigest()!=a.sha256:
        raise RuntimeError('Exact public acceptance plan missing or changed.')
    plan=json.loads(a.plan.read_text())
    if set(plan)!={'schema','fixture_root','task'} or plan['schema']!='questlog.native-acceptance-plan.v1' or plan['fixture_root']!='/home/ryven/alfador-migration/dispatcher-acceptance/20261116-candidate08':
        raise RuntimeError('Only the exact disposable acceptance directory is supported.')
    value=plan['task'];w.task(value)
    if value['worker_id']!=WORKER or value['action']!='install' or value['recipe_id']!='verified-file-install' or value['dependencies']:
        raise RuntimeError('Unexpected acceptance action or target.')
    with session() as db:
        s.lock(db);policy=d.policy(db);parent=s.latest(db,'dispatcher_task',a.parent_task)
        if parent['worker_id']!=WORKER or parent['state']!='completed':raise RuntimeError('Actual completed Core canary required first.')
        old=[item for item in s.all_latest(db,'dispatcher_task') if item['worker_id']==WORKER and item['action']=='install'
             and item['artifact_sha256']==value['artifact_sha256'] and item['instructions']==value['instructions']]
        if old:task=old[0];created=False
        else:
            task=d.create(db,{**value,'dependencies':[parent['id']]},policy['owner_id'],parent=parent['id'],require_approval=True)
            s.bump(db,'dispatcher_task',parent,follow_on_id=task['id']);created=True
    print(json.dumps({'status':'disposable_install_request_recorded','task_id':task['id'],'state':task['state'],'created':created,
        'approved':False,'executed':False,'fixture_only':True,'product_install_authorized':False,
        'admin_url':'https://questlog.casual-heroes.com/admin/?tab=handoff-reviews'}))

if __name__=='__main__':main()
