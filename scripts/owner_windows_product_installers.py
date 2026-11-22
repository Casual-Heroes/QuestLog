"""Fixed owner-terminal bridge for the pinned Windows installer bootstrap."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path('/srv/ch-webserver')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan-sha256',required=True)
    parser.add_argument('--phase',choices=('check','suspend','promote'),required=True)
    args=parser.parse_args()
    if not re.fullmatch('[a-f0-9]{64}',args.plan_sha256):raise RuntimeError('exact_plan_hash_required')
    if args.phase!='check' and (os.geteuid()==0 or not sys.stdin.isatty()):
        raise RuntimeError('owner_terminal_authentication_required')
    sys.path.insert(0,str(ROOT))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
    import django
    django.setup()
    from scripts.promote_windows_product_installers import load_plan,run
    load_plan(args.plan_sha256)
    if args.phase=='check':
        import json
        import urllib.request
        request=urllib.request.Request(
            'https://questlog.casual-heroes.com/api/v1/questlog-dispatcher/receipt-openapi/',
            headers={'User-Agent':'Mozilla/5.0 QuestLog owner preflight'})
        with urllib.request.urlopen(request,timeout=20) as reply:
            if (reply.headers.get('X-QuestLog-Findings-Receipts')!='signed-native-v1' or
                'findings' not in json.load(reply)['components']['schemas']['NativeResultReceipt']['properties']):
                raise RuntimeError('matched_signed_results_receiver_required')
        run(args.plan_sha256,'check');return
    subprocess.run(['sudo','-v'],check=True)
    code=('from scripts.promote_windows_product_installers import run; run('
        +repr(args.plan_sha256)+','+repr(args.phase)+')')
    subprocess.run(['sudo','-n',str(ROOT/'chwebsiteprj/bin/python'),'-B',str(ROOT/'manage.py'),
        'shell','-c',code],cwd=ROOT,check=True,timeout=90)


if __name__=='__main__':main()
