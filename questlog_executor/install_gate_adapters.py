"""Fixed protected installers. No received command or service name is executed."""
import hashlib,json,os,re,selectors,signal,subprocess,time,zipfile
from pathlib import Path
from .state import Halt,file_sha,regular
from .operator_command import protected
from .transport import decode

def fixed_command(argv,connection,renew,seconds=120,uid=None):
    """Bounded own-child execution; live grant and client heartbeat stay required."""
    child=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        start_new_session=True,env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LANG':'C.UTF-8'},user=uid)
    selector=selectors.DefaultSelector();selector.register(connection,selectors.EVENT_READ,'heartbeat')
    selector.register(child.stdout,selectors.EVENT_READ,'stdout');selector.register(child.stderr,selectors.EVENT_READ,'stderr')
    started=last=time.monotonic();validated=0;buffer=b'';digests={k:hashlib.sha256() for k in ('stdout','stderr')}
    try:
        while True:
            now=time.monotonic()
            if now-started>seconds or now-last>5:raise Halt('installer_liveness_lost_reconcile')
            if now-validated>3:renew();validated=now
            for key,_ in selector.select(.1):
                block=os.read(key.fd,4096)
                if key.data=='heartbeat':
                    if not block:raise Halt('installer_client_disconnected_reconcile')
                    buffer+=block
                    if len(buffer)>128:raise Halt('invalid_installer_heartbeat')
                    while b'\n' in buffer:
                        line,buffer=buffer.split(b'\n',1)
                        if line!=b'live':raise Halt('invalid_installer_heartbeat')
                        last=time.monotonic()
                elif block:digests[key.data].update(block)
                else:selector.unregister(key.fileobj)
            if child.poll() is not None and len(selector.get_map())==1:break
        if child.returncode:raise Halt('fixed_installer_command_failed')
        return {k+'_sha256':v.hexdigest() for k,v in digests.items()}
    finally:
        try:os.killpg(child.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        child.wait(timeout=5);selector.close();child.stdout.close();child.stderr.close()

def member_name(name):
    if not isinstance(name,str) or not name or name.startswith(('/','\\')) or '\\' in name or ':' in name or any(v in ('','..','.') for v in name.split('/')):
        raise Halt('unsafe_complete_release_path')

def release_inventory(archive):
    with zipfile.ZipFile(regular(archive)) as z:
        infos=z.infolist();names=[i.filename for i in infos]
        if len(names)!=len(set(names)) or len(names)>20000 or sum(i.file_size for i in infos)>1024*1024*1024:raise Halt('bounded_complete_core_release_required')
        for info in infos:
            member_name(info.filename)
            if info.is_dir() or info.external_attr>>16&0o170000==0o120000 or info.flag_bits&1:raise Halt('core_release_member_type_forbidden')
        raw=z.read('deploy/release-content.sha256')
        if len(raw)>4*1024*1024:raise Halt('core_release_manifest_limit')
        pins={}
        for line in raw.decode().splitlines():
            parts=line.split('  ',1)
            if len(parts)!=2 or not re.fullmatch('[a-f0-9]{64}',parts[0]):raise Halt('core_release_hash_manifest_required')
            pin,name=parts;member_name(name)
            if name in pins:raise Halt('duplicate_core_release_pin')
            pins[name]=pin
        if set(names)!={*pins,'deploy/release-content.sha256'}:raise Halt('complete_core_release_inventory_required')
        for name,pin in pins.items():
            digest=hashlib.sha256()
            with z.open(name) as f:
                while block:=f.read(1048576):digest.update(block)
            if digest.hexdigest()!=pin:raise Halt('complete_core_release_hash_mismatch')
        for name in ('deploy/storage.env.example','deploy/secrets.env.example','deploy/alfador-core.service','deploy/alfador-core.logrotate'):
            if name not in pins:raise Halt('core_packaging_contract_missing')
        return pins

class CoreAdapter:
    def __init__(self,policy,connection):self.policy=policy;self.connection=connection
    def prepare(self,candidate,storage):
        root=Path('/srv/alfador-core');current=(root/'current').resolve()
        if current.parent!=root/'releases':raise Halt('core_baseline_outside_release_root')
        with zipfile.ZipFile(candidate) as z:
            if len(z.namelist())!=2 or set(z.namelist())!={'INSTALL.json','code.zip'}:raise Halt('closed_core_install_envelope_required')
            if z.getinfo('INSTALL.json').file_size>8192 or z.getinfo('code.zip').file_size>256*1024*1024:raise Halt('core_install_envelope_limit')
            plan=decode(z.read('INSTALL.json'))
            if set(plan)!={'schema','release_id','baseline_release','baseline_manifest_sha256','archive_sha256'} or plan['schema']!='questlog.core-installation.v1':raise Halt('closed_core_install_plan_required')
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}',plan['release_id']) or plan['baseline_release']!=current.name:raise Halt('exact_core_baseline_required')
            baseline=regular(current/'deploy/release-content.sha256')
            if file_sha(baseline)!=plan['baseline_manifest_sha256']:raise Halt('core_baseline_manifest_changed')
            for line in baseline.read_text().splitlines():
                parts=line.split('  ',1)
                if len(parts)!=2 or not re.fullmatch('[a-f0-9]{64}',parts[0]):raise Halt('core_baseline_manifest_invalid')
                member_name(parts[1])
                if file_sha(regular(current/parts[1]))!=parts[0]:raise Halt('core_baseline_source_changed')
            target=root/'releases'/plan['release_id']
            if target.exists() or target.is_symlink():raise Halt('existing_core_release_preserved')
            code=storage/'code.zip'
            with z.open('code.zip') as inp,code.open('xb') as out:
                while block:=inp.read(1048576):out.write(block)
            if file_sha(code)!=plan['archive_sha256']:raise Halt('core_inner_archive_hash_mismatch')
        pins=release_inventory(code)
        # A code installation cannot silently change the service identity,
        # executable, environment sources or log handling. Those need their own
        # owner-reviewed host contract update outside this installer recipe.
        for member,dest in [('deploy/alfador-core.service','/etc/systemd/system/alfador-core.service'),
            ('deploy/alfador-core.logrotate','/etc/logrotate.d/alfador-core')]:
            if pins[member]!=file_sha(regular(dest)):raise Halt('separate_core_runtime_contract_approval_required')
        # Existing private environment files must remain outside the artifact and
        # already exist. Never create or replace credentials through deployment.
        for name in ('storage.env','secrets.env'):regular(Path('/etc/alfador-core')/name)
        for name,pin in self.policy['protected_pins'].items():protected(name,pin)
        return {**plan,'code_archive':str(code),'target':str(target),'pins':pins,'baseline_path':str(current)}
    def install(self,plan,renew):
        import pwd
        current=Path('/srv/alfador-core/current').resolve()
        if str(current)!=plan['baseline_path']:raise Halt('core_baseline_changed_before_install')
        # Same fixed authentication/public-start preflights as the existing
        # owner rollout. They run as the service account, never as root.
        for script,args in [('preflight_ai_auth.py',[]),('preflight_public_start.py',['--require-enabled'])]:
            fixed_command(['/usr/sbin/runuser','-u','alfador','--','/srv/alfador-core/venv/bin/python','-I','-B',
                '-X','pycache_prefix=/proc/self/fd/questlog-disabled-pycache',
                str(current/'tools'/script),*args],self.connection,renew,seconds=90)
        # The legacy wrapper restores developer ACLs before copying its unit.
        # Fence traversal by developer identities at the existing release parent
        # during that window, while retaining the service account's read access.
        # Restore the exact original ACL afterward; do not weaken the wrapper or
        # let a writable extracted unit become privileged installation input.
        releases=Path('/srv/alfador-core/releases')
        if releases.stat().st_uid!=0:raise Halt('root_owned_core_release_parent_required')
        before=subprocess.check_output(['/usr/bin/getfacl','-p','-n',str(releases)],stderr=subprocess.DEVNULL)
        saved=Path(plan['code_archive']).parent/'release-parent-acl.before';saved.write_bytes(before)
        service=pwd.getpwnam('alfador');entries=['group::---','other::---','user:'+str(service.pw_uid)+':r-x',
            'user:'+str(self.policy['peer_uid'])+':---']
        import grp
        if grp.getgrnam('alfador-dev').gr_gid in os.getgrouplist('alfador',service.pw_gid):
            raise Halt('core_service_must_not_have_developer_write_group')
        for line in before.decode().splitlines():
            parts=line.split(':')
            if len(parts)>=3 and parts[0] in ('user','group') and parts[1].isdigit():
                if parts[0]=='user' and int(parts[1]) in (0,service.pw_uid,self.policy['peer_uid']):continue
                entries.append(parts[0]+':'+parts[1]+':---')
        subprocess.run(['/usr/bin/setfacl','-m',','.join(entries),str(releases)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            if Path(plan['target']).exists():raise Halt('late_existing_core_release_preserved')
            fixed_command(['/usr/local/sbin/alfador-promote-release',plan['code_archive'],plan['release_id']],
                self.connection,renew,seconds=180)
            self.verify(plan)
        finally:
            subprocess.run(['/usr/bin/setfacl','--restore='+str(saved)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def verify(self,plan):
        destination=Path('/srv/alfador-core/current').resolve()
        if str(destination)!=plan['target']:raise Halt('core_promoted_target_mismatch')
        for name,pin in plan['pins'].items():
            member_name(name)
            if file_sha(regular(destination/name))!=pin:raise Halt('installed_core_release_hash_mismatch')
        for member,dest in [('deploy/alfador-core.service','/etc/systemd/system/alfador-core.service'),
            ('deploy/alfador-core.logrotate','/etc/logrotate.d/alfador-core')]:
            if file_sha(regular(dest))!=plan['pins'][member]:raise Halt('core_installed_runtime_contract_mismatch')

def adapter_for(policy,connection):
    if policy['product']=='core':return CoreAdapter(policy,connection)
    # QuestLog's source + native-registry transaction has its own fixed adapter.
    from .questlog_source_install import SourceAdapter
    return SourceAdapter(policy,connection)
