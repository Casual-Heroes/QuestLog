#!/usr/bin/env python3
"""Return a correlated team report. Standard library only; never runs instructions."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from uuid import UUID

def load(path):
    if path.is_symlink():raise ValueError('symlink_not_allowed')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW if hasattr(os,'O_NOFOLLOW') else os.O_RDONLY)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>12000:raise ValueError('bounded_regular_decision_required')
        raw=stream.read(12001)
    def pairs(items):
        value={}
        for key,item in items:
            if key in value:raise ValueError('duplicate_field')
            value[key]=item
        return value
    return json.loads(raw,object_pairs_hook=pairs),hashlib.sha256(raw).hexdigest()

def write_reply(decision_path,recipient,status,sequence,summary,results,output):
    value,digest=load(decision_path)
    fields={'schema','sender','decision_id','review_id','review_revision','artifact_sha256','artifact_path','title','recipients',
        'decision','decided_at','actor_id','plan_digest','approved_plan','approval_expires_at','instructions','admin_url',
        'execution_authorized','live_approval_revalidation_required','meaning'}
    if (not isinstance(value,dict) or set(value) not in (fields,fields-{'sender'})
            or value['schema']!='questlog.handoff-decision.v1'
            or value.get('sender','server_a_questlog')!='server_a_questlog'):raise ValueError('invalid_decision')
    for key in ('decision_id','review_id'):
        if str(UUID(value[key]))!=value[key]:raise ValueError('invalid_decision_identity')
    if value['execution_authorized'] is not False or value['live_approval_revalidation_required'] is not True:raise ValueError('invalid_authority_boundary')
    if recipient not in ('server_a','server_b','desktop','addon') or recipient not in value['recipients']:raise ValueError('wrong_recipient')
    if status not in ('received','in_progress','blocked','completed') or type(sequence) is not int or not 1<=sequence<=1000000:raise ValueError('invalid_status_or_sequence')
    if not isinstance(summary,str) or not 1<=len(summary)<=1200 or any(ord(c)<32 and c not in '\n\t' for c in summary):raise ValueError('bounded_summary_required')
    if not re.fullmatch('[a-f0-9]{64}',value['artifact_sha256']):raise ValueError('invalid_artifact_hash')
    evidence=[]
    for path in results:
        if path.is_symlink() or not path.is_file() or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,199}',path.name):raise ValueError('invalid_result_file')
        hasher=hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda:stream.read(65536),b''):hasher.update(chunk)
        evidence.append({'name':path.name,'sha256':hasher.hexdigest()})
    if len(evidence)>8 or (status=='completed' and not evidence):raise ValueError('completion_requires_evidence')
    reply={'schema':'questlog.handoff-team-response.v1','decision_id':value['decision_id'],'decision_sha256':digest,
        'review_id':value['review_id'],'review_revision':value['review_revision'],'artifact_sha256':value['artifact_sha256'],
        'recipient':recipient,'sequence':sequence,'status':status,'summary':summary,'result_artifacts':evidence}
    raw=(json.dumps(reply,sort_keys=True,separators=(',',':'))+'\n').encode()
    name='QUESTLOG-RESPONSE-'+value['decision_id']+'-'+recipient+'-'+str(sequence)+'.json'
    if not output.is_dir() or output.is_symlink():raise ValueError('existing_non_symlink_output_directory_required')
    destination=output/name
    try:
        with destination.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
    except FileExistsError:
        if destination.is_symlink() or destination.read_bytes()!=raw:raise ValueError('immutable_response_collision')
    return {'file':str(destination),'sha256':hashlib.sha256(raw).hexdigest(),'status':status,'execution_performed':False}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--decision',type=Path,required=True);parser.add_argument('--recipient',required=True)
    parser.add_argument('--status',required=True);parser.add_argument('--sequence',type=int,required=True)
    parser.add_argument('--summary',required=True);parser.add_argument('--result',type=Path,action='append',default=[])
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    try:print(json.dumps(write_reply(args.decision,args.recipient,args.status,args.sequence,args.summary,args.result,args.output)))
    except Exception:parser.exit(1,'Response not published: review decision identity, recipient, sequence, summary and evidence. No instruction executed.\n')

if __name__=='__main__':main()
