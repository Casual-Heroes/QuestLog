#!/usr/bin/env python3
"""Publish a reproducible component snapshot; no deployment, activation or Git mutation."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from questlog_ffxiv_world import release,broker_wire as wire,deployment
from questlog_ffxiv_world.index import Catalog,digest
from questlog_ffxiv_world.mappings import MappedCatalog
from jsonschema import Draft202012Validator
from scripts.security.check_staged_secrets import scan_lines


def package(bundle,output):
    bundle,output=Path(bundle),Path(output)
    if output.exists():raise RuntimeError('new_output_required')
    output.mkdir(parents=True)
    files={}
    def add(name,value):
        if name in files:raise RuntimeError('duplicate_member')
        files[name]=value if isinstance(value,bytes) else value.encode()
    def document(name,value):add(name,json.dumps(value,indent=2,sort_keys=True)+'\n')
    paths=list((ROOT/'questlog_ffxiv_world').glob('*.py'))+list((ROOT/'deploy/ffxiv-journeys').glob('world-reference*'))
    paths+=[ROOT/'deploy/ffxiv-journeys/WORLD-REFERENCE-BROKER-20261114.md']
    paths+=[ROOT/'scripts'/name for name in ('build_ffxiv_world_bundle.py','verify_ffxiv_world_innodb.py',
        'preflight_ffxiv_world_reference.py','package_ffxiv_world_broker.py')]
    paths+=[ROOT/'scripts/security'/name for name in ('manage_ffxiv_world_reference.py','verify_ffxiv_world_reference.py')]
    # Reviewed runtime dependencies are snapshots for Core review, NOT automatic overlays.
    dependencies=[ROOT/name for name in release.CODE if not name.startswith('questlog_ffxiv_world/')]
    dependencies += [ROOT/'scripts/security'/name for name in ('install_alfador_ai_research.py',
        'install_alfador_ai_transport.py','verify_alfador_ai_research.py','install_tracker_logging.py','verify_tracker_logging.py')]
    dependencies += [ROOT/'app/alfador_tracker/operations.py',ROOT/'app/gunicorn_logging.py',ROOT/'app/security_logging.py']
    source={}
    for path in sorted(set(paths)):
        name=str(path.relative_to(ROOT));raw=path.read_bytes();add('source/'+name,raw);source[name]=hashlib.sha256(raw).hexdigest()
    for path in dependencies:add('runtime-dependency-snapshot/'+str(path.relative_to(ROOT)),path.read_bytes())
    for path in sorted(bundle.iterdir()):
        if path.is_file():add('data-bundle/'+path.name,path.read_bytes())
    pinned=json.loads((bundle/'release.json').read_text())
    for name,expected in pinned['code'].items():
        if digest(ROOT/name)!=expected:raise RuntimeError('bundle_source_pin_changed')
    api=wire.document();document('contracts/world-reference-broker.openapi.json',api)
    document('contracts/core-installed-compatibility.schema.json',deployment.compatibility_schema())
    props=api['components']['schemas']['Manifest']['properties']
    descriptor={name:value['const'] for name,value in props.items() if 'const' in value}
    catalog=Catalog(bundle/'catalog.sqlite',pinned['catalog']['sha256'],game_version=pinned['game_version'],language=pinned['language'])
    mapped=MappedCatalog(catalog,bundle/'mappings.sqlite',pinned['mappings']['sha256'])
    info={'game':'ffxiv','game_version':pinned['game_version'],'language':pinned['language'],
        'release_digest':release.fingerprint(pinned),'catalog_sha256':pinned['catalog']['sha256'],
        'mappings_sha256':pinned['mappings']['sha256'],'source_export_sha256':catalog.metadata['source_sha256'],
        'mapping_evidence_level':mapped.metadata['evidence_level'],'native_live_mapping_verified':False}
    descriptor.update(schema_installed=False,enabled=False,release=None,
        limits={k:v['const'] for k,v in props['limits']['properties'].items()},
        operations=['record','search','quest-work-reference','target-reference','next-start'])
    document('contracts/discovery-uninstalled.json',descriptor)
    document('contracts/discovery-installed-disabled.json',{**descriptor,'schema_installed':True,'release':info})
    with sqlite3.connect('file:'+str(bundle/'mappings.sqlite')+'?mode=ro',uri=True) as db:
        work=db.execute("SELECT key_id FROM mappings WHERE kind='quest' ORDER BY key_id LIMIT 1").fetchone()[0]
        ambiguous=db.execute("SELECT key_id FROM mappings WHERE kind='gathering_point' AND key_id>0 GROUP BY key_id HAVING count(*)>1 ORDER BY key_id LIMIT 1").fetchone()[0]
    from questlog_ffxiv_world.service import execute
    examples=[{'operation':'quest-work-reference','work_id':work},
        {'operation':'target-reference','kind':'gathering_point','base_id':ambiguous},
        {'operation':'target-reference','kind':'battle_npc','base_id':1},
        {'operation':'record','kind':'quest','row_id':4294967295},
        {'operation':'next-start','utc_milliseconds':1794614400000,'hhmm':65535},
        {'operation':'search','kind':'area','query':'','limit':2,'offset':0}]
    fixtures=[]
    for index,query in enumerate(examples):
        value=execute(mapped,query)
        reply={'schema':'questlog.ffxiv-world-reply.v1','session_id':'S'*43,
            'request_key':'00000000-0000-0000-0000-'+str(index+1).zfill(12),'subject_id':'U'*43,
            'grant_id':'G'*43,'device_id':'synthetic-fixture','release_digest':info['release_digest'],
            'computed_at':1794614400,'expires_at':1794614460,'evidence_kind':'static_reference',
            'native_live_mapping_verified':False,'data':value}
        Draft202012Validator({**api,'$ref':'#/components/schemas/Reply'}).validate(reply)
        fixtures.append({'query':query,'response':reply})
    document('tests/positive-and-unknown-fixtures.json',{'synthetic_envelope':True,'source_records':'actual static export',
        'live_user_acceptance':False,'cases':fixtures})
    negatives=[{'name':name,'status':status,'error':code} for name,status,code in (
        ('forged/missing workload verification at WSGI',403,'workload_authentication_required'),('conversation-only grant',403,'insufficient_scope'),
        ('foreign session',404,'not_found'),('wrong device or audience',401,'invalid_token'),
        ('revoked grant',401,'invalid_token'),('expired session',403,'session_expired'),
        ('release changed',409,'release_changed'),('replayed key with changed request',409,'idempotency_conflict'),
        ('busy session',429,'session_busy'),('body over 8192 bytes',413,'request_too_large'),
        ('private journal/URL/owner override field',400,'invalid_request'))]
    # Authentication failures use the exact safe existing authorization code; no token fixtures.
    document('tests/negative-operation-matrix.json',{'cases':negatives,
        'nginx_no_certificate':{'status':403,'body':'gateway response; not a broker JSON receipt'},
        'authority':'exact current service error codes; tests exercise actual grant code; transport no-cert checked separately'})
    for label,path in (('innodb',Path('/tmp/ffxiv-world-innodb-receipt.json')),
        ('bundle-result',Path('/tmp/ffxiv-world-bundle-result.json'))):document('receipts/'+label+'.json',json.loads(path.read_text()))
    testlog=Path('/tmp/ffxiv-world-final-tests.log').read_text()
    if 'Ran 100 tests' not in testlog or '\nOK\n' not in testlog:raise RuntimeError('final_tests_not_passed')
    document('receipts/source-tests.json',{'status':'passed','tests':100,
        'command':'chwebsiteprj/bin/python manage.py test questlog_ffxiv_world app.alfador_ai.test_research_authorization --noinput',
        'existing_warning':'admin_tools template loader system check','production_acceptance':False})
    document('SOURCE-IDENTITY.json',{'schema':'questlog.ffxiv-world-source-snapshot.v1',
        'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        'component_state':'uncommitted working-tree candidate; unrelated changes excluded',
        'source_sha256':source,'component_fingerprint':release.fingerprint(source),
        'release_digest':info['release_digest'],'openapi_sha256':release.fingerprint(api),
        'production_installed':False,'production_activated':False,'native_live_mapping_verified':False})
    add('SERVER-A-FFXIV-WORLD-20261114-RESPONSE03.md',(ROOT/'deploy/ffxiv-journeys/WORLD-REFERENCE-BROKER-20261114.md').read_bytes())
    findings=[]
    for name,value in files.items():
        if name.endswith(('.py','.json','.jsonl','.md','.conf','.service','.timer','.sha256')):
            findings.extend(scan_lines((name,n,line) for n,line in enumerate(value.decode().splitlines(),1)))
    if findings:
        # Report only filenames/line/rule, never detected text.
        print(json.dumps({'secret_scan_findings':[list(row) for row in findings]}));raise RuntimeError('secret_scan_failed')
    document('receipts/secret-scan.json',{'status':'passed','text_members':sum(name.endswith(('.py','.json','.jsonl','.md','.conf','.service','.timer')) for name in files),
        'rule_source':'scripts/security/check_staged_secrets.py','exceptions_added':False})
    manifest=''.join(hashlib.sha256(raw).hexdigest()+'  '+name+'\n' for name,raw in sorted(files.items()))
    add('MANIFEST.sha256',manifest)
    target=output/'questlog-ffxiv-world-broker-20261114-candidate01.zip'
    with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for name,raw in sorted(files.items()):archive.writestr(name,raw)
    value=digest(target)
    (output/(target.name+'.sha256')).write_text(value+'  '+target.name+'\n')
    (output/'SERVER-A-FFXIV-WORLD-20261114-RESPONSE03.md').write_bytes(files['SERVER-A-FFXIV-WORLD-20261114-RESPONSE03.md'])
    receipt={'schema':'questlog.ffxiv-world-delivery.v1','status':'source_complete_candidate',
        'artifact':target.name,'sha256':value,'manifest_members':len(files)-1,
        'openapi_sha256':release.fingerprint(api),'release_digest':info['release_digest'],
        'production_installed':False,'production_activated':False,'real_user_acceptance':False,
        'recipients':['core-server-b','desktop','ffxiv-addon'],'next_owner':'Server A operator disabled installation; Core matched adapter'}
    (output/'SERVER-A-FFXIV-WORLD-READINESS-20261114.json').write_text(json.dumps(receipt,indent=2)+'\n')
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();print(json.dumps(package(args.bundle,args.output),indent=2))
