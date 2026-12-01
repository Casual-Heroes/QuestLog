"""Operator-only disabled installation and receipt-bound transport rollback."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from sqlalchemy import select,insert,update
from . import broker_schema as s,release

ROOT=Path('/srv/ch-webserver')
PREFIX='questlog-ffxiv-world'
INCLUDE='include /etc/nginx/snippets/questlog-ffxiv-world.conf;'
FILES={
    '/etc/systemd/system/questlog-ffxiv-world.service':'world-reference.service',
    '/etc/systemd/system/questlog-ffxiv-world-control.service':'world-reference-control.service',
    '/etc/systemd/system/questlog-ffxiv-world-prune.service':'world-reference-prune.service',
    '/etc/systemd/system/questlog-ffxiv-world-prune.timer':'world-reference-prune.timer',
    '/etc/nginx/snippets/questlog-ffxiv-world.conf':'world-reference.nginx.conf',
    '/etc/nginx/snippets/questlog-ffxiv-world-proxy.conf':'world-reference-proxy.conf',
}
BUNDLE_FILES={'world-reference-records.jsonl','quest-work-binding-evidence.json','target-binding-evidence.json',
    'gathering-reference-evidence.json','catalog.sqlite','mappings.sqlite','release.json','SOURCE-RECEIPT.json','BUNDLE-RECEIPT.json'}


def require(value,code):
    if not value:raise RuntimeError(code)


def read(path,maximum=64*1024*1024):
    path=Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size<=maximum,'invalid_install_source')
    with path.open('rb') as stream:value=stream.read(maximum+1)
    require(len(value)<=maximum,'install_source_too_large')
    return value


def render_vhost(value):
    require('location = /api/v1/alfador-ai/research/ffxiv-world/' not in value,'existing_world_route_requires_review')
    marker='include /etc/nginx/snippets/questlog-alfador-ai-research.conf;'
    require(value.count(marker)==1 and value.count(INCLUDE)<=1,'existing_research_transport_required')
    from scripts.security import install_alfador_ai_research as previous
    require(previous.render(value)==value,'existing_mtls_vhost_requires_review')
    if INCLUDE in value:return value
    return value.replace(marker,marker+'\n    '+INCLUDE)


def validate_sources():
    content={Path(target):read(ROOT/'deploy/ffxiv-journeys'/source) for target,source in FILES.items()}
    snippet=content[Path('/etc/nginx/snippets/questlog-ffxiv-world.conf')].decode()
    locations=re.findall(r'location = /api/v1/alfador-ai/research/ffxiv-world/([a-z]+)/ \{(.*?)\n\}',snippet,re.S)
    require({name for name,_ in locations}=={'start','status','end','execute','manifest','openapi'} and len(locations)==6,'invalid_transport_candidate')
    for name,body in locations:
        expected='/run/questlog-ffxiv-world/reference.sock' if name=='execute' else '/run/questlog-ffxiv-world-control/control.sock'
        require('proxy_pass http://unix:'+expected+';' in body and 'include /etc/nginx/snippets/questlog-ffxiv-world-proxy.conf;' in body,'invalid_transport_candidate')
    proxy=content[Path('/etc/nginx/snippets/questlog-ffxiv-world-proxy.conf')].decode()
    for setting in ('if ($ssl_client_verify != SUCCESS) { return 403; }','proxy_pass_request_headers off;',
        'include /etc/nginx/questlog-error-logging.conf;','proxy_cache off;','proxy_next_upstream off;'):
        require(proxy.count(setting)==1,'invalid_transport_candidate')
    return content


def stage_bundle(source,expected):
    source=Path(source)
    require(source.is_dir() and not any(p.is_symlink() for p in (source,*source.parents)),'invalid_bundle_directory')
    manifest=read(source/'MANIFEST.sha256',8192)
    require(hashlib.sha256(manifest).hexdigest()==expected,'bundle_manifest_hash_mismatch')
    rows={}
    for line in manifest.decode().splitlines():
        digest,name=line.split('  ',1)
        require(name in BUNDLE_FILES and name not in rows and re.fullmatch('[a-f0-9]{64}',digest),'invalid_bundle_manifest')
        value=read(source/name)
        require(hashlib.sha256(value).hexdigest()==digest,'bundle_hash_mismatch');rows[name]=value
    require(set(rows)==BUNDLE_FILES,'incomplete_bundle')
    document=json.loads(rows['release.json']);receipt=json.loads(rows['BUNDLE-RECEIPT.json'])
    name=receipt.get('name')
    require(isinstance(name,str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,79}',name),'invalid_bundle_name')
    for key in ('catalog','mappings'):
        require(document[key]['path']==release.DATA_ROOT+name+'/'+key+'.sqlite'
            and document[key]['sha256']==hashlib.sha256(rows[key+'.sqlite']).hexdigest(),'invalid_bundle_release')
    require(set(document['code'])==set(release.CODE),'invalid_bundle_code_inventory')
    for path,expected_code in document['code'].items():
        require(release.digest(release.path(path))==expected_code,'reviewed_source_changed')
    base=ROOT/release.DATA_ROOT
    require(not any(p.is_symlink() for p in (base,*base.parents)),'unsafe_release_directory')
    base.mkdir(mode=0o755,parents=True,exist_ok=True)
    target=base/name;require(not target.is_symlink(),'unsafe_release_directory')
    if not target.exists():target.mkdir(mode=0o755)
    for filename,value in {**rows,'MANIFEST.sha256':manifest}.items():
        destination=target/filename
        if destination.exists():require(read(destination)==value,'immutable_bundle_collision')
        else:
            fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644)
            with os.fdopen(fd,'wb') as stream:stream.write(value);stream.flush();os.fsync(stream.fileno())
    release.check(document)
    return document


def install(bundle,manifest_sha256,owners):
    require(owners and len(owners)<=100 and all(type(v) is int and v>0 for v in owners),'explicit_owner_allowlist_required')
    from scripts.security import install_alfador_ai_research as previous
    from app.alfador_tracker.database import engine,session
    from app.alfador_tracker.operations import backup_database
    old=previous.transport();helper=old.helpers()
    helper.run(['/usr/sbin/nginx','-t']);old.validate_pki(helper);helper.receiver_probe()
    identity=helper.run(['/usr/bin/systemctl','show','casualheroes.service','--property=User','--property=Group']).splitlines()
    require(set(identity)=={'User=www-data','Group=www-data'},'existing_service_identity_requires_review')
    for relative in ('.env','questlog_ffxiv_world/broker_wsgi.py','chwebsiteprj/bin/gunicorn'):
        helper.run(['/usr/sbin/runuser','-u','www-data','--','/usr/bin/test','-r',str(ROOT/relative)])
    document=stage_bundle(bundle,manifest_sha256)
    database_backup=backup_database()
    from sqlalchemy import inspect
    inspector=inspect(engine())
    existing=[table.name for table in s.metadata.sorted_tables if inspector.has_table(table.name)]
    if existing:
        with session() as db:require(s.ready(db),'existing_world_schema_requires_review')
    else:s.metadata.create_all(engine())
    with session() as db:
        require(s.ready(db),'world_schema_install_failed')
        row=db.execute(select(s.policy).where(s.policy.c.id=='reference').with_for_update()).mappings().first()
        if row:
            require(json.loads(row['owner_ids'])==sorted(set(owners)) and json.loads(row['release_json'])==document,'existing_registration_preserved_requires_review')
        else:db.execute(insert(s.policy).values(id='reference',enabled=False,owner_ids=json.dumps(sorted(set(owners))),
            release_json=json.dumps(document,sort_keys=True),updated_at=int(time.time())))
    content=validate_sources();links=previous.vhosts(helper)
    states={};observed={}
    for path in content:
        states[path]=previous.snapshot(path,helper);observed[path]=path.read_bytes() if states[path] else None
        require(observed[path] in (None,content[path]),'existing_transport_differs_requires_review')
    for path in map(Path,set(links.values())):
        states[path]=previous.snapshot(path,helper);observed[path]=path.read_bytes()
        content[path]=render_vhost(observed[path].decode()).encode()
    previous.secure(Path('/var/backups'),helper,directory=True)
    backup=Path(tempfile.mkdtemp(prefix='questlog-ffxiv-world-',dir='/var/backups'));backup.chmod(0o700)
    receipt={'schema':'questlog.ffxiv-world-install.v1','status':'prepared','files':[],
        'database_backup':str(database_backup),'release_digest':release.fingerprint(document),'vhost_links':links,
        'services_started_or_reloaded':False,'existing_grants_changed':False}
    previous.write_receipt(backup,receipt)
    try:
        for index,(path,value) in enumerate(content.items()):
            require(previous.snapshot(path,helper)==states[path],'concurrent_configuration_edit')
            if observed[path]==value:continue
            saved=None
            if observed[path] is not None and observed[path]!=value:
                saved=backup/('original-'+str(index));shutil.copy2(path,saved)
                stat=path.stat();os.chown(saved,stat.st_uid,stat.st_gid)
            if observed[path]!=value:helper.atomic_write(path,value,path if observed[path] is not None else None,expected=observed[path])
            receipt['files'].append({'path':str(path),'backup':saved.name if saved else None,
                'backup_state':previous.snapshot(saved,helper) if saved else None,'installed_state':previous.snapshot(path,helper)})
            previous.write_receipt(backup,receipt)
        helper.run(['/usr/sbin/nginx','-t'])
        helper.run(['/usr/bin/systemd-analyze','verify',*[path for path in FILES if path.endswith(('.service','.timer'))]])
    except Exception:
        receipt['status']='installation_incomplete_not_reloaded'
        digest=previous.write_receipt(backup,receipt)
        failure=RuntimeError('installation_incomplete_review_receipt')
        failure.operator_receipt=str(backup/'receipt.json');failure.operator_receipt_sha256=digest
        raise failure from None
    receipt['status']='installed_not_reloaded'
    digest=previous.write_receipt(backup,receipt)
    return {'status':receipt['status'],'receipt':str(backup/'receipt.json'),'receipt_sha256':digest,
        'world_reference_enabled':bool(row and row['enabled']),'release_digest':release.fingerprint(document),
        'services_started_or_reloaded':False,'existing_grants_changed':False,
        'rollback_command':'sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/manage_ffxiv_world_reference.py --rollback '+str(backup/'receipt.json')+' --receipt-sha256 '+digest}


def rollback(path,expected):
    from scripts.security import install_alfador_ai_research as previous
    path=Path(path)
    require(path.parent.parent==Path('/var/backups') and path.parent.name.startswith('questlog-ffxiv-world-')
        and path.name=='receipt.json','invalid_rollback_path')
    helper=previous.transport().helpers()
    previous.secure(path.parent,helper,private=True,directory=True);previous.secure(path,helper,private=True)
    value=read(path,65536);require(hashlib.sha256(value).hexdigest()==expected,'receipt_hash_mismatch')
    receipt=json.loads(value);require(receipt['schema']=='questlog.ffxiv-world-install.v1','invalid_rollback_receipt')
    allowed=set(FILES)|set(previous.vhosts(helper).values())
    require(all(item['path'] in allowed for item in receipt['files']),'invalid_rollback_targets')
    for item in receipt['files']:
        if item['backup'] is not None:require(re.fullmatch('original-[0-9]+',item['backup']) is not None,'invalid_backup_name')
    disable()
    previous.restore(helper,path.parent,receipt)
    return {'status':'transport_restored_not_reloaded','world_reference_enabled':False,'services_reloaded':False,
        'history_deleted':False,'immutable_data_retained':True}


def disable():
    from app.alfador_tracker.database import session
    with session() as db:
        if s.ready(db):db.execute(update(s.policy).where(s.policy.c.id=='reference').values(enabled=False,updated_at=int(time.time())))
    return {'status':'world_reference_disabled','existing_grants_changed':False,'services_reloaded':False}


def compatibility_schema():
    from .contracts import closed
    digest={'type':'string','pattern':'^[a-f0-9]{64}$'}
    return closed({'schema':{'const':'alfador.ffxiv-world-broker.compatibility.v1'},'status':{'const':'passed'},
        'installed':{'const':True},'core_release':{'type':'string','minLength':1,'maxLength':128},
        'openapi_sha256':digest,'release_digest':digest,
        **{key:{'const':True} for key in ('v3_research_grant','actor_bound_replies','static_evidence_labels',
            'cancel_and_revoke_guards','no_tracker_or_legacy_fallback','transport_probe_passed')}})


def enable(compatibility,expected_sha256,transport_confirmed):
    require(transport_confirmed,'explicit_transport_verification_required')
    from app.alfador_tracker.database import session
    from app.alfador_ai import service as identity
    from .broker_wire import document
    raw=read(compatibility,16384);require(hashlib.sha256(raw).hexdigest()==expected_sha256,'compatibility_hash_mismatch')
    peer=json.loads(raw)
    from jsonschema import Draft202012Validator
    require(Draft202012Validator(compatibility_schema()).is_valid(peer),'installed_core_compatibility_required')
    require(peer.get('schema')=='alfador.ffxiv-world-broker.compatibility.v1' and peer.get('status')=='passed'
        and peer.get('installed') is True and peer.get('openapi_sha256')==release.fingerprint(document())
        and all(peer.get(key) is True for key in ('v3_research_grant','actor_bound_replies','static_evidence_labels',
            'cancel_and_revoke_guards','no_tracker_or_legacy_fallback','transport_probe_passed')),'installed_core_compatibility_required')
    from scripts.security.verify_ffxiv_world_reference import verify
    transport=verify()
    require(transport.get('status')=='world_reference_transport_verified','effective_transport_verification_required')
    with session() as db:
        require(s.ready(db),'world_schema_not_installed')
        row=db.execute(select(s.policy).where(s.policy.c.id=='reference').with_for_update()).mappings().one()
        descriptor=json.loads(row['release_json']);release.check(descriptor)
        require(peer.get('release_digest')==release.fingerprint(descriptor),'compatibility_release_mismatch')
        require(json.loads(row['owner_ids']),'explicit_owner_allowlist_required')
        db.execute(update(s.policy).where(s.policy.c.id=='reference').values(enabled=True,updated_at=int(time.time())))
        identity.audit(db,'operator_world_reference_enabled',now=int(time.time()))
    return {'status':'world_reference_owner_pilot_enabled','release_digest':release.fingerprint(descriptor),
        'existing_grants_elevated':False,'other_ffxiv_features_enabled':False,'services_reloaded':False,'real_user_acceptance':False}
