#!/usr/bin/env python3
"""Core-side credential-free-to-users mTLS discovery and rejected-dummy probe.

Uses only the existing Core workload certificate/key, never a user credential.
The key remains on Server B. TLS server verification is mandatory.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HOST='questlog.casual-heroes.com'
ROOT='/api/v1/alfador-ai/research/ffxiv-world/'


def probe(certificate,key,contract,origin):
    expected=json.loads(Path(contract).read_text())
    def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)
    def request(path,body=None,cert=True):
        arguments=['curl','--noproxy','*','--silent','--show-error','--max-time','8','--max-filesize','65536',
            '--proto','=https','--resolve',HOST+':443:'+origin,'--write-out','\n%{http_code}']
        if cert:arguments+=['--cert',str(certificate),'--key',str(key)]
        if body is not None:arguments+=['--header','Content-Type: application/json','--data-binary','@-']
        arguments+=['https://'+HOST+ROOT+path+'/']
        result=subprocess.run(arguments,input=None if body is None else canonical(body),capture_output=True,text=True,timeout=10)
        if result.returncode:raise RuntimeError('tls_or_transport_probe_failed')
        raw,code=result.stdout.rsplit('\n',1)
        return int(code),raw
    status,raw=request('manifest');manifest=json.loads(raw)
    if status!=200 or manifest.get('implemented') is not True:raise RuntimeError('manifest_unavailable')
    status,raw=request('openapi');actual=json.loads(raw)
    if status!=200 or canonical(actual)!=canonical(expected):raise RuntimeError('openapi_mismatch')
    if request('manifest',cert=False)[0]!=403:raise RuntimeError('no_certificate_not_denied')
    status,raw=request('start',{'authorization':{'token':''.join(['A']*43),'device_id':'connection-probe','audience':'alfador.core.ai.v1'},
        'request':{'request_key':'00000000-0000-0000-0000-000000000001','expected_release':'0'*64}})
    if status not in (401,403) or 'session_id' in json.loads(raw):raise RuntimeError('dummy_grant_not_denied')
    return {'schema':'alfador.ffxiv-world-transport-preflight.v1','status':'passed',
        'metadata_enabled':manifest['enabled'],'release_digest':(manifest.get('release') or {}).get('release_digest'),
        'openapi_sha256':hashlib.sha256(canonical(actual).encode()).hexdigest(),
        'mtls_discovery_verified':True,'no_certificate_denied':True,'dummy_grant_rejected':True,
        'real_user_acceptance':False,'credentials_issued':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--certificate',type=Path,required=True);parser.add_argument('--key',type=Path,required=True)
    parser.add_argument('--openapi',type=Path,required=True);parser.add_argument('--origin',choices=('192.168.1.154','127.0.0.1'),default='192.168.1.154')
    args=parser.parse_args()
    try:print(json.dumps(probe(args.certificate,args.key,args.openapi,args.origin),indent=2))
    except Exception:
        print(json.dumps({'status':'preflight_failed','reason':'review_fixed_transport_and_contract','credentials_issued':False}));sys.exit(1)
