"""Narrow Linux installer boundary: exact live native task, never a command RPC.

Run only from a root-owned installed bundle/policy. The socket request contains
identities and a candidate path; it cannot supply code, argv, targets or services.
Worker approval, binding, recipe and candidate bytes are checked independently.
"""
import hashlib,json,os,re,shutil,socket,stat,struct,time,uuid
from pathlib import Path
from .state import Halt,canonical,file_sha,regular,Journal
from .install_authority import InstallerAuthority
from .transport import decode

def approved_task(policy,request,client):
    if set(request)!={'operation','task_id','dispatch_id','artifact_path'}:raise Halt('closed_install_request_required')
    if request['operation'] not in ('install','verify'):raise Halt('install_operation_not_registered')
    for name in ('task_id','dispatch_id'):
        try:uuid.UUID(request[name])
        except (ValueError,TypeError,AttributeError):raise Halt('install_identity_required') from None
    task=client.call(str(uuid.uuid4()),'status',{'task_id':request['task_id']})[0]['task'];client.task(task)
    if (task['id']!=request['task_id'] or task['dispatch_id']!=request['dispatch_id'] or task['state']!='running'
        or task['action']!='install' or task['recipe_id']!=policy['recipe_id']
        or task['recipe_sha256']!=policy['recipe_sha256']):raise Halt('exact_running_installation_required')
    client.live(task)
    return task

def snapshot(policy,request,task,root):
    source=regular(request['artifact_path']);roots=[Path(p).resolve() for p in policy['artifact_roots']]
    if not any(source==p or p in source.parents for p in roots):raise Halt('installer_candidate_outside_registered_inputs')
    if source.stat().st_size>policy['max_archive_bytes']:raise Halt('installer_candidate_size_limit')
    target=root/'approved-candidate.zip'
    if target.exists():
        if file_sha(regular(target))!=task['artifact_sha256']:raise Halt('immutable_installer_candidate_conflict')
        return target
    temporary=root/'candidate.prepared'
    # Hold every input parent by FD. A writable spool must not let a parent
    # symlink race redirect a privileged read outside the registered inputs.
    parent=os.open(source.anchor,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in source.parts[1:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent);os.close(parent);parent=child
        fd=os.open(source.name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=parent)
    finally:os.close(parent)
    try:
        with os.fdopen(fd,'rb') as inp,temporary.open('xb') as out:
            if not stat.S_ISREG(os.fstat(inp.fileno()).st_mode):raise Halt('regular_installer_candidate_required')
            h=hashlib.sha256();size=0
            while block:=inp.read(1048576):
                size+=len(block)
                if size>policy['max_archive_bytes']:raise Halt('installer_candidate_size_limit')
                h.update(block);out.write(block)
            out.flush();os.fsync(out.fileno());os.fchmod(out.fileno(),0o400)
        if h.hexdigest()!=task['artifact_sha256']:raise Halt('installer_candidate_hash_changed')
        os.link(temporary,target)
    finally:
        if temporary.exists():temporary.unlink()
    return target

def execute(policy,request,client,adapter):
    task=approved_task(policy,request,client)
    root=Path(policy['state_dir'])/task['id'];root.mkdir(mode=0o700,parents=True,exist_ok=True)
    journal=Journal(root/'installation.sqlite3')
    try:
        with journal.exclusive():
            before=journal.get('installation')
            identity={k:task[k] for k in ('id','dispatch_id','artifact_sha256','binding_digest','instructions_digest','recipe_sha256')}
            if before:
                if before['identity']!=identity:raise Halt('installer_task_identity_changed')
                if before['state']!='installed':raise Halt('uncertain_installation_preserved_no_replay')
                adapter.verify(before['plan'])
                return {'status':'installed_bytes_verified','task_id':task['id'],'product':policy.get('product','core'),
                    'archive_sha256':task['artifact_sha256'],'restart_performed':False,'replayed_without_install':True}
            if request['operation']=='verify':raise Halt('installation_receipt_missing')
            candidate=snapshot(policy,request,task,root);plan=adapter.prepare(candidate,root)
            client.live(task)
            intent={'identity':identity,'plan':plan,'state':'install_intent'};journal.put('installation',intent)
            # Adapter is fixed root-owned code selected by installed policy. It
            # must renew authority throughout a bounded operation and preserve
            # partial outcomes. It receives no command string from the caller.
            adapter.install(plan,lambda:client.live(task))
            adapter.verify(plan)
            journal.put('installation',{**intent,'state':'installed'})
            return {'status':'installed_bytes_verified','task_id':task['id'],'product':policy.get('product','core'),
                'archive_sha256':task['artifact_sha256'],'restart_performed':False,'replayed_without_install':False}
    finally:journal.close()

def protected_directory(path,group=None,private=False):
    """Existing root state/socket directories must not admit writable peers."""
    path=Path(path)
    if not path.is_absolute():raise Halt('protected_installer_directory_required')
    for part in (path,*path.parents):
        info=part.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o022:
            raise Halt('protected_installer_directory_required')
    info=path.stat()
    if private and info.st_mode & 0o077:raise Halt('private_installer_state_required')
    if group is not None and info.st_gid!=group:raise Halt('installer_socket_group_mismatch')
    return path

def main():
    import argparse
    from .operator_command import protected
    p=argparse.ArgumentParser();p.add_argument('--policy',required=True,type=Path);a=p.parse_args()
    if os.geteuid()!=0:raise Halt('protected_installer_service_required')
    protected(__file__);protected(a.policy)
    policy=decode(a.policy.read_bytes())
    for name,pin in policy['bundle_pins'].items():protected(name,pin)
    for name,pin in policy['protected_pins'].items():protected(name,pin)
    if policy['product'] not in ('core','questlog-source'):raise Halt('installer_product_not_registered')
    from .install_gate_adapters import adapter_for
    root=protected_directory(policy['state_dir'],private=True)
    auth=Journal(root/'signed-operations.sqlite3')
    client=InstallerAuthority(policy['worker_profile'],policy['signer'],auth)
    endpoint=Path(policy['socket']);protected_directory(endpoint.parent,group=policy['peer_gid'])
    if endpoint.exists():raise Halt('existing_installer_socket_requires_reconciliation')
    listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);listener.bind(str(endpoint));os.chown(endpoint,0,policy['peer_gid']);os.chmod(endpoint,0o660);listener.listen(4)
    try:
        while True:
            connection,_=listener.accept()
            with connection:
                connection.settimeout(5)
                _pid,uid,_gid=struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                try:
                    if uid!=policy['peer_uid']:raise Halt('installer_peer_identity_mismatch')
                    raw=b''
                    while len(raw)<=4096 and not raw.endswith(b'\n'):
                        block=connection.recv(1)
                        if not block:break
                        raw+=block
                    if len(raw)>4096 or not raw.endswith(b'\n'):raise Halt('bounded_install_request_required')
                    request=decode(raw)
                    if request=={'operation':'health'}:
                        result={'status':'protected_installer_ready','worker_id':policy['worker_profile']['worker_id'],
                            'product':policy['product'],'recipe_id':policy['recipe_id'],'recipe_sha256':policy['recipe_sha256'],
                            'execution_authorized':False,'restart_supported':False}
                    else:result=execute(policy,request,client,adapter_for(policy,connection))
                    connection.sendall(canonical({'ok':True,'result':result})+b'\n')
                except Exception as error:
                    reason=str(error) if isinstance(error,Halt) and re.fullmatch('[A-Za-z0-9_]{1,180}',str(error)) else type(error).__name__
                    try:connection.sendall(canonical({'ok':False,'reason':reason})+b'\n')
                    except OSError:pass
    finally:listener.close();auth.close()

if __name__=='__main__':main()
