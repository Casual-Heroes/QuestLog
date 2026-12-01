#!/usr/bin/env python3
"""Local team receiver: capture addressed decisions and report receipt, never execute."""
import argparse
import hashlib
import json
from pathlib import Path
try:from scripts.handoff_team_reply import load,write_reply
except ModuleNotFoundError:from handoff_team_reply import load,write_reply

def scan(inbox,output,state,recipient,not_before=0):
    for directory in (inbox,output,state):
        if directory.is_symlink() or not directory.is_dir():raise ValueError('existing_local_directories_required')
    received=0;rejected=0;ignored=0
    for path in sorted(inbox.glob('QUESTLOG-DECISION-*.json'))[:5000]:
        if received>=200:break
        try:
            value,digest=load(path)
            if not isinstance(value,dict) or recipient not in value.get('recipients',[]):ignored+=1;continue
            decided = value.get('decided_at')
            if not_before and (type(decided) is not int or decided < not_before):continue
            marker=state/(path.name+'.'+recipient+'.received')
            if marker.exists():
                if marker.is_symlink() or marker.read_text()!=digest:raise ValueError('changed_decision')
                continue
            write_reply(path,recipient,'received',1,
                'Local team receiver captured the owner decision. No work, installation or restart has been executed.',[],output)
            with marker.open('x') as stream:stream.write(digest)
            received+=1
        except (OSError,ValueError,TypeError,KeyError):rejected+=1
    return {'received':received,'rejected':rejected,'not_addressed_to_this_team':ignored,'execution_performed':False}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inbox',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--state',type=Path,required=True);parser.add_argument('--recipient',choices=('server_a','server_b','desktop','addon'),required=True)
    parser.add_argument('--not-before',type=int,default=0,help='Ignore decisions older than this Unix timestamp.')
    args=parser.parse_args()
    print(json.dumps(scan(args.inbox,args.output,args.state,args.recipient,args.not_before)))
