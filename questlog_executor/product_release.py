"""Complete code-directory installation. Literal recipe targets, no commands.

The archive is data: only closed, hash-listed program files are installed.
Settings/saves live outside this target. Old programs and rollback bytes remain.
No service, process, shell, package manager or application is started/stopped.
"""
import hashlib,json,os,stat,zipfile
from pathlib import Path
from .state import Halt,canonical,file_sha,regular,linklike,Journal
from .file_deploy import target,save

SCHEMA='questlog.product-release.v1'
MAX_ARCHIVE=1024*1024*1024
MAX_EXPANDED=4*1024*1024*1024

def public_path(name):
    if not isinstance(name,str) or not 1<=len(name)<=350 or not name.isprintable() or any(c in name for c in '\\:*?"<>|'):
        raise Halt('unsafe_product_path')
    parts=name.split('/')
    if any(p in ('','..','.') or p.strip()!=p or p.endswith('.') or p.lower().startswith('.questlog') or
           p.split('.')[0].upper() in ('CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]) for p in parts):
        raise Halt('unsafe_product_path')
    for part in name.split('/'):
        p=part.lower()
        if p in ('.git','.ssh','.aws','.codex') or p.startswith('.env') or p.endswith(('.pem','.key','.pfx','.p12')) or p.endswith('.env'):
            raise Halt('private_product_member_forbidden')

def directory(path,exists=True):
    path=Path(path)
    if not path.is_absolute() or any(linklike(p) for p in (path,*path.parents)):
        raise Halt('literal_regular_product_directory_required')
    if exists and not path.is_dir():raise Halt('product_directory_missing')
    return path

def inventory(root):
    root=directory(root);files={}
    for parent,dirs,names in os.walk(root,followlinks=False):
        for name in dirs:
            if linklike(Path(parent)/name):raise Halt('linked_product_directory')
        for name in names:
            path=regular(Path(parent)/name);relative=path.relative_to(root).as_posix()
            public_path(relative)
            files[relative]=file_sha(path)
            if len(files)>30000:raise Halt('product_file_count_limit')
    return files

def tree_pin(files):return hashlib.sha256(canonical(files)).hexdigest()

def describe(archive,product):
    archive=regular(archive)
    if archive.stat().st_size>MAX_ARCHIVE:raise Halt('product_archive_limit')
    with zipfile.ZipFile(archive) as z:
        infos=z.infolist();names=[i.filename for i in infos]
        if len(names)!=len(set(names)) or len(names)>30001:raise Halt('duplicate_or_excess_product_members')
        if sum(i.file_size for i in infos)>MAX_EXPANDED:raise Halt('expanded_product_limit')
        if any(stat.S_ISLNK(i.external_attr>>16) or i.is_dir() or i.flag_bits&1 for i in infos):raise Halt('product_archive_member_type')
        if z.getinfo('PRODUCT.json').file_size>8*1024*1024:raise Halt('product_manifest_limit')
        def unique(items):
            d={}
            for k,v in items:
                if k in d:raise Halt('duplicate_product_manifest_field')
                d[k]=v
            return d
        manifest=json.loads(z.read('PRODUCT.json'),object_pairs_hook=unique)
        if set(manifest)!={'schema','product','version','expected_tree_sha256','files'} or manifest['schema']!=SCHEMA:
            raise Halt('closed_product_manifest_required')
        import re
        if manifest['product']!=product or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}',manifest['version']):raise Halt('product_identity_mismatch')
        before=manifest['expected_tree_sha256']
        if before is not None and not re.fullmatch('[a-f0-9]{64}',before):raise Halt('product_baseline_pin_required')
        if not isinstance(manifest['files'],list) or not 1<=len(manifest['files'])<=30000:raise Halt('product_file_count_limit')
        expected={};case=set()
        for item in manifest['files']:
            if set(item)!={'path','sha256','mode'}:raise Halt('closed_product_file_required')
            path=item['path'];public_path(path)
            if path.casefold() in case:raise Halt('product_case_collision')
            case.add(path.casefold())
            if not re.fullmatch('[a-f0-9]{64}',item['sha256']) or item['mode'] not in (0o644,0o755):raise Halt('invalid_product_file_pin_or_mode')
            expected['files/'+path]=item
        if set(names)!={'PRODUCT.json',*expected}:raise Halt('unlisted_product_payload')
    return manifest,expected

def execute(action,archive,product,destination,storage):
    if product not in ('desktop','ffxiv','wow-forever','wow-retail','core'):
        raise Halt('registered_product_required')
    destination=directory(destination,exists=False);directory(destination.parent)
    storage=directory(storage);archive=regular(archive);pin=file_sha(archive)
    if destination==storage or destination in storage.parents or storage in destination.parents:
        raise Halt('product_and_recovery_storage_must_be_separate')
    manifest,entries=describe(archive,product);desired={i['path']:i['sha256'] for i in entries.values()}
    record=storage/(pin+'.json');backup=storage/(pin+'.before');staged=destination.with_name('.questlog-stage-'+product)
    # The recipe grants these two exact directories plus its recovery storage;
    # archive data cannot choose another path, executable, service or command.
    journal=Journal(storage/'installation.sqlite3')
    try:
        with journal.exclusive():
            old=json.loads(regular(record).read_text()) if record.exists() else None
            if action=='verify':
                if not old or old['state']!='installed' or inventory(destination)!=desired:raise Halt('installed_product_not_verified')
                return {'status':'installed_product_verified','product':product,'version':manifest['version'],'archive_sha256':pin,'files':len(desired),'restart_performed':False}
            if action=='rollback':
                if not old or old['state']!='installed' or inventory(destination)!=desired:raise Halt('rollback_would_replace_changed_product')
                if old['before'] is not None and tree_pin(inventory(backup))!=old['before']:raise Halt('rollback_backup_changed')
                quarantine=storage/(pin+'.rolled-back')
                if quarantine.exists():raise Halt('existing_rollback_preserved')
                save(record,{**old,'state':'rollback_intent'})
                os.replace(destination,quarantine)
                if old['before'] is not None:os.replace(backup,destination)
                save(record,{**old,'state':'rolled_back'})
                return {'status':'product_rolled_back','product':product,'archive_sha256':pin,'displaced_files_preserved':True,'restart_performed':False}
            if action=='verify-rollback':
                if not old or old['state']!='rolled_back':raise Halt('product_rollback_not_recorded')
                current=tree_pin(inventory(destination)) if destination.exists() else None
                if current!=old['before'] or inventory(storage/(pin+'.rolled-back'))!=desired:raise Halt('product_rollback_verification_failed')
                return {'status':'product_rollback_verified','product':product,'archive_sha256':pin,'restart_performed':False}
            if action!='install':raise Halt('unsupported_product_install_action')
            if old:
                if old['state']=='installed' and inventory(destination)==desired:
                    return {'status':'installed_product_verified','product':product,'archive_sha256':pin,'replayed_without_writes':True,'restart_performed':False}
                raise Halt('existing_product_outcome_requires_reconciliation')
            before=tree_pin(inventory(destination)) if destination.exists() else None
            if before!=manifest['expected_tree_sha256']:raise Halt('product_baseline_changed')
            if staged.exists() or backup.exists():raise Halt('existing_product_staging_preserved')
            intent={'schema':'questlog.product-installation.local.v1','product':product,'version':manifest['version'],
                'target':str(destination),'archive_sha256':pin,'before':before,'after':tree_pin(desired),'state':'staging'}
            save(record,intent);staged.mkdir()
            with zipfile.ZipFile(archive) as z:
                for member,item in entries.items():
                    public_path(item['path']);path=staged.joinpath(*item['path'].split('/'));path.parent.mkdir(parents=True,exist_ok=True);h=hashlib.sha256()
                    with z.open(member) as source,path.open('xb') as out:
                        while block:=source.read(1048576):out.write(block);h.update(block)
                        out.flush();os.fsync(out.fileno())
                    if h.hexdigest()!=item['sha256']:raise Halt('staged_product_file_hash_mismatch')
                    os.chmod(path,item['mode'])
            if inventory(staged)!=desired:raise Halt('staged_product_manifest_mismatch')
            current=tree_pin(inventory(destination)) if destination.exists() else None
            if current!=before:raise Halt('product_changed_during_staging')
            save(record,{**intent,'state':'promotion_intent'})
            if destination.exists():os.replace(destination,backup)
            os.replace(staged,destination)
            if inventory(destination)!=desired:raise Halt('installed_product_bytes_mismatch')
            save(record,{**intent,'state':'installed'})
            return {'status':'installed_product_verified','product':product,'version':manifest['version'],
                'archive_sha256':pin,'files':len(desired),'previous_program_preserved':before is not None,'restart_performed':False}
    finally:journal.close()
