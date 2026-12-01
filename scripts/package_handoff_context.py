#!/usr/bin/env python3
"""Package only handoff review context; no deployment or service execution."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from questlog_handoff_reviews.context import FIELDS,SCHEMA,validate_descriptor
from scripts.security.check_staged_secrets import scan_lines

def encode(value):return (json.dumps(value,indent=2,sort_keys=True)+'\n').encode()
def sha(raw):return hashlib.sha256(raw).hexdigest()

def main():
    output=Path('/tmp/questlog-handoff-context-20261114-candidate03')
    output.mkdir(exist_ok=False)
    paths=list((ROOT/'questlog_handoff_reviews').glob('*.py'))+[
        ROOT/name for name in (
        'app/management/commands/manage_handoff_reviews.py',
        'app/admin_operations/templates/questlog_web/partials/handoff_reviews.html',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261114.js',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261114-context02.js',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261114-context03.js',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261114-context02.css',
        'scripts/collect_handoff_review_assets.py','scripts/verify_handoff_reviews_mysql.py',
        'scripts/package_handoff_context.py','deploy/handoff-sync/ADMIN-CONTEXT-20261114.md')]
    files={'source/'+str(path.relative_to(ROOT)):path.read_bytes() for path in paths}
    identities={name:sha(raw) for name,raw in files.items()}
    files['SOURCE-IDENTITY.json']=encode({'schema':'questlog.handoff-context.source.v1',
        'git_head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        'state':'uncommitted scoped source; unrelated work excluded','source_sha256':identities,
        'fingerprint':sha(encode(identities)),'schema_migration_required':False,
        'services_restarted':False,'automatic_execution':False})
    log=Path('/tmp/questlog-handoff-context03-combined-tests.log').read_text()
    assert 'Ran 161 tests' in log and '\nOK\n' in log
    files['TEST-RECEIPT.json']=encode({'status':'passed','combined_tests':161,
        'real_innodb_disposable_fixtures':'passed; concurrent approval, context binding and invalidation',
        'browser_regression':'Node VM DOM regression against actual versioned JS',
        'real_authenticated_browser_acceptance':False,'services_restarted':False})
    properties={field:{'type':'string'} for field in FIELDS}
    properties['schema']={'const':SCHEMA}
    properties['artifact_sha256']={'type':'string','pattern':'^[a-f0-9]{64}$'}
    for key in ('recipients','changes','prerequisites'):
        properties[key]={'type':'array','maxItems':12,'items':{'type':'string','maxLength':500}}
    properties['kind']={'enum':['action_request','receipt','report','documentation']}
    properties['requested_action']={'enum':['install','activate','restart','rollback','update','review_only','implement','test','package','acknowledge']}
    properties['target']={'enum':['server_a','server_b','desktop','addon','none']}
    properties['related']={'type':'array','maxItems':16,'items':{'type':'object','additionalProperties':False,
        'required':['artifact_sha256','label'],'properties':{'artifact_sha256':{'type':'string','pattern':'^[a-f0-9]{64}$'},'label':{'type':'string','maxLength':200}}}}
    for key,size in (('handoff_id',100),('title',200),('summary',1200),('publisher',100),('install_location',400),
        ('restart_impact',600),('rollback',1000),('reported_status',120),('proposed_command',4000)):
        properties[key]['maxLength']=size
    files['handoff-review-description.schema.json']=encode({'$schema':'https://json-schema.org/draft/2020-12/schema',
        'type':'object','additionalProperties':False,'required':sorted(FIELDS),'properties':properties})
    files['SERVER-A-HANDOFF-CONTEXT-20261114-candidate03-SETUP.md']=(ROOT/'deploy/handoff-sync/ADMIN-CONTEXT-20261114.md').read_bytes()
    for name,raw in files.items():
        assert not scan_lines((name,n,line) for n,line in enumerate(raw.decode().splitlines(),1)),name
    manifest=''.join(sha(raw)+'  '+name+'\n' for name,raw in sorted(files.items()))
    files['MANIFEST.sha256']=manifest.encode()
    archive=output/'questlog-handoff-context-20261114-candidate03.zip'
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for name,raw in sorted(files.items()):z.writestr(name,raw)
    digest=sha(archive.read_bytes())
    (output/(archive.name+'.sha256')).write_text(digest+'  '+archive.name+'\n')
    (output/'SERVER-A-HANDOFF-CONTEXT-20261114-candidate03-SETUP.md').write_bytes(files['SERVER-A-HANDOFF-CONTEXT-20261114-candidate03-SETUP.md'])
    (output/'handoff-review-description.schema.json').write_bytes(files['handoff-review-description.schema.json'])
    def describe(path,kind,title,summary,status,group):
        value={'schema':SCHEMA,'artifact_sha256':sha(path.read_bytes()),'handoff_id':group,
            'title':title,'summary':summary,'publisher':'Server A / QuestLog',
            'recipients':['Server A operator','Server B Core','Windows Desktop','FFXIV add-on'],
            'kind':kind,'requested_action':'review_only','target':'server_a','install_location':'/srv/ch-webserver',
            'changes':['Readable handoff context and evidence classification.'],
            'prerequisites':['Existing installed handoff review component.'],
            'restart_impact':'Owner restarts casualheroes only when deploying candidate02.',
            'rollback':'Disable context; restore the previous component snapshot if required.',
            'reported_status':status,'related':[],'proposed_command':''}
        validate_descriptor(value,value['artifact_sha256'])
        (output/(path.name+'.review.json')).write_bytes(encode(value))
    describe(archive,'documentation','Handoff review context update — Server A',
        'Automatic document summaries, routing metadata capture and bounded backlog recovery. Context capture is enabled and backfilled on Server A; owner restart loads the new UI. Other recipients must not install this on their hosts.',
        'source_tested_owner_restart_required','server-a-handoff-context-candidate03')
    old=Path('/home/fulldata/ServerHandoffs/outbox')
    for name,title in (
        ('questlog-handoff-admin-review-20261114-candidate01.zip','Original handoff review package — historical'),
        ('SERVER-A-HANDOFF-ADMIN-20261114-SETUP.md','Original handoff review setup — reference'),
        ('SERVER-A-HANDOFF-ADMIN-20261114-READINESS.json','Original handoff source-readiness report')):
        path=old/name
        if path.is_file():describe(path,'documentation',title,
            'Historical Server A handoff for the review component already in use. Read for context; this is not a fresh installation request.',
            'historical_reference','server-a-handoff-admin-candidate01')
    with zipfile.ZipFile(archive) as z:
        for line in manifest.splitlines():
            expected,name=line.split('  ',1);assert sha(z.read(name))==expected
    print(json.dumps({'archive':str(archive),'sha256':digest,'members_verified':len(files)-1,
        'output_directory':str(output),'services_restarted':False}))

if __name__=='__main__':main()
