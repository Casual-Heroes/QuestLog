"""Approved artifact file installer/verifier/rollback. No code execution or deletions.

The target is a literal root in the owner-reviewed local recipe, not task text.
New files are quarantined on rollback; prior files and receipts are retained.
"""
import argparse,hashlib,json,os,re,shutil,stat,uuid,zipfile
from pathlib import Path
from .state import Halt,Journal,canonical,file_sha,regular,linklike

def target(root,name):
    if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9._/-]{1,350}',name):raise Halt('unsafe_deployment_path')
    parts=name.split('/')
    if any(p in ('','..','.') or p.lower().startswith('.questlog') or p.split('.')[0].upper() in
        ('CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]) for p in parts):raise Halt('unsafe_deployment_path')
    path=root.joinpath(*parts)
    if any(linklike(p) for p in (path,*path.parents)):raise Halt('symlinked_deployment_path')
    return path

def save(path,value):
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.prepared')
    with temporary.open('xb') as stream:stream.write(canonical(value));stream.flush();os.fsync(stream.fileno())
    os.replace(temporary,path)

def load(artifact,root):
    artifact=regular(artifact);root=Path(root)
    if not root.is_absolute() or not root.is_dir() or any(linklike(p) for p in (root,*root.parents)):raise Halt('existing_literal_target_root_required')
    if artifact.stat().st_size>64*1024*1024:raise Halt('deployment_archive_limit')
    pin=file_sha(artifact)
    with zipfile.ZipFile(artifact) as z:
        members=z.infolist()
        if len(members)>10000 or sum(m.file_size for m in members)>256*1024*1024:raise Halt('deployment_archive_limit')
        if len({m.filename for m in members})!=len(members):raise Halt('duplicate_archive_member')
        if any(stat.S_ISLNK(m.external_attr>>16) for m in members):raise Halt('archive_symlink_forbidden')
        if z.getinfo('DEPLOYMENT.json').file_size>1048576:raise Halt('deployment_manifest_limit')
        manifest=json.loads(z.read('DEPLOYMENT.json'))
        if set(manifest)!={'schema','files'} or manifest['schema']!='questlog.file-deployment.v1' or not 1<=len(manifest['files'])<=5000:raise Halt('deployment_manifest_required')
        seen=set();files=[]
        for entry in manifest['files']:
            if set(entry)!={'path','sha256','expected_before','mode'}:raise Halt('closed_deployment_entry_required')
            dest=target(root,entry['path']);normalized=str(dest).casefold()
            if normalized in seen:raise Halt('duplicate_deployment_target')
            seen.add(normalized)
            for name in ('sha256','expected_before'):
                if name=='expected_before' and entry[name] is None:continue
                if not isinstance(entry[name],str) or not re.fullmatch('[a-f0-9]{64}',entry[name]):raise Halt('deployment_hash_required')
            if entry['mode'] not in (0o644,0o755):raise Halt('unsafe_deployment_mode')
            content=z.read('files/'+entry['path'])
            if hashlib.sha256(content).hexdigest()!=entry['sha256']:raise Halt('archive_file_hash_mismatch')
            files.append((entry,dest,content))
    return pin,root,files

def execute(action,artifact,root):
    pin,root,files=load(artifact,root)
    journal=Journal(root/'.questlog-install.sqlite3')
    try:
        with journal.exclusive():
            backup=root/'.questlog-backups'/pin;receipt=backup/'receipt.json'
            if any(linklike(p) for p in (receipt,backup,*backup.parents)):raise Halt('symlinked_backup_state')
            old=json.loads(regular(receipt).read_text()) if receipt.exists() else None
            if action=='verify-rollback':
                if not old or old['state']!='rolled_back':raise Halt('rollback_not_completed')
                for entry,dest,_ in files:
                    before=file_sha(regular(dest)) if dest.exists() else None
                    if before!=entry['expected_before']:raise Halt('rolled_back_bytes_changed')
                    if file_sha(regular(backup/'rolled-back'/entry['path']))!=entry['sha256']:raise Halt('rollback_quarantine_changed')
                return {'status':'rolled_back_bytes_verified','artifact_sha256':pin,'all_displaced_files_preserved':True}
            if action=='verify':
                if not old or old['state']!='completed':raise Halt('installation_not_completed')
                if any(not dest.is_file() or file_sha(regular(dest))!=entry['sha256'] for entry,dest,_ in files):raise Halt('installed_bytes_changed')
                return {'status':'installed_bytes_verified','artifact_sha256':pin,'files':len(files)}
            if action=='rollback':
                if not old or old['state'] not in ('completed','rollback_intent'):raise Halt('completed_installation_required')
                if old['state']=='rollback_intent':raise Halt('rollback_outcome_uncertain_review_do_not_repeat')
                for entry,dest,_ in files:
                    if file_sha(regular(dest))!=entry['sha256']:raise Halt('rollback_would_overwrite_newer_file')
                    prior=backup/'old'/entry['path']
                    if entry['expected_before'] is not None and file_sha(regular(prior))!=entry['expected_before']:raise Halt('prior_backup_changed')
                save(receipt,{**old,'state':'rollback_intent'})
                for entry,dest,_ in files:
                    # Preserve every current byte, including newly added files.
                    keep=backup/'rolled-back'/entry['path'];keep.parent.mkdir(parents=True,exist_ok=True)
                    if keep.exists():raise Halt('rollback_quarantine_collision')
                    os.replace(dest,keep)
                    if entry['expected_before'] is not None:
                        prepared=dest.with_name(dest.name+'.rollback-'+uuid.uuid4().hex)
                        shutil.copy2(backup/'old'/entry['path'],prepared);os.replace(prepared,dest)
                save(receipt,{**old,'state':'rolled_back'})
                return {'status':'rolled_back','artifact_sha256':pin,'all_displaced_files_preserved':True}
            if old:
                if old['state']=='completed':return execute_verify(files,pin)
                raise Halt('prior_installation_intent_requires_reconciliation')
            for entry,dest,_ in files:
                before=file_sha(regular(dest)) if dest.exists() else None
                if before!=entry['expected_before']:raise Halt('installation_baseline_conflict')
            backup.mkdir(parents=True,exist_ok=False)
            for entry,dest,content in files:
                if dest.exists():
                    prior=backup/'old'/entry['path'];prior.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dest,prior)
                    if file_sha(prior)!=entry['expected_before']:raise Halt('backup_verification_failed')
                staged=backup/'staged'/entry['path'];staged.parent.mkdir(parents=True,exist_ok=True)
                with staged.open('xb') as stream:stream.write(content);stream.flush();os.fsync(stream.fileno())
                os.chmod(staged,entry['mode'])
            state={'state':'install_intent','artifact_sha256':pin,'files':[e for e,_,_ in files],'completed_files':[]}
            save(receipt,state)
            for entry,dest,_ in files:
                target(root,entry['path']);dest.parent.mkdir(parents=True,exist_ok=True)
                # Recheck the baseline immediately before each replacement.
                if (file_sha(regular(dest)) if dest.exists() else None)!=entry['expected_before']:raise Halt('baseline_changed_during_install')
                os.replace(backup/'staged'/entry['path'],dest)
                state['completed_files'].append(entry['path']);save(receipt,state)
            save(receipt,{**state,'state':'completed'})
            return execute_verify(files,pin)
    finally:journal.close()

def execute_verify(files,pin):
    if any(file_sha(regular(dest))!=entry['sha256'] for entry,dest,_ in files):raise Halt('installed_bytes_changed')
    return {'status':'installed_bytes_verified','artifact_sha256':pin,'files':len(files),'previous_files_backed_up':True}

def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=('install','verify','rollback','verify-rollback'));p.add_argument('--artifact',required=True);p.add_argument('--target',required=True)
    a=p.parse_args();print(json.dumps(execute(a.action,a.artifact,a.target)))

if __name__=='__main__':main()
