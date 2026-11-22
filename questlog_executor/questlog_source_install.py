"""Fixed QuestLog source/native-pin installer; Django never imports as root.

The protected parent copies only approved files. A separate process, dropped to
the existing website owner, holds the established research admission/DB lock.
No package hooks, migrations, services, configuration or credentials are changed.
"""
import errno,hashlib,json,os,re,selectors,shutil,subprocess,sys,tempfile,time,zipfile
from pathlib import Path
if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from questlog_executor.state import Halt,file_sha,regular,canonical
from questlog_executor.transport import decode

ROOT=Path('/srv/ch-webserver')

def sha(value):return hashlib.sha256(value).hexdigest()

def source_path(name):
    from questlog_executor.install_gate_adapters import member_name
    member_name(name)
    prefixes=('app/questlog_web/','app/alfador_ai/','app/corvus_gateway/','app/admin_operations/',
        'questlog_dispatcher/','questlog_handoff_reviews/')
    if not name.startswith(prefixes) or Path(name).suffix not in ('.py','.html','.js','.css'):
        raise Halt('source_path_outside_registered_application')

def pin_path(name):
    if not re.fullmatch(r'app/runtime_data/ai_research_pins/[A-Za-z0-9._-]+\.json',name):
        raise Halt('native_pin_path_outside_registered_application')

def validate_dependencies(plans,documents,files,source_paths):
    if len(plans)>3 or len({p['game'] for p in plans})!=len(plans):raise Halt('unique_game_pin_plans_required')
    for plan in plans:
        game=plan['game']
        if game not in ('elden_ring','err','ffxiv') or plan.get('version_and_data_unchanged') is not True:raise Halt('source_only_native_pin_plan_required')
        old_name=plan['native_manifest'];pin_path(old_name)
        old=json.loads(regular(ROOT/old_name).read_text());new=json.loads(Path(files[old_name]['candidate']).read_text())
        if file_sha(ROOT/old_name)!=plan['old_manifest_sha256'] or files[old_name]['after']!=plan['new_manifest_sha256']:raise Halt('native_manifest_baseline_changed')
        old_entries={x['path']:x for x in old['files']};new_entries={x['path']:x for x in new['files']}
        if set(new_entries)!=set(old_entries)|source_paths:raise Halt('native_inventory_drift')
        if {p for p in new_entries if new_entries[p]!=old_entries.get(p)}!=source_paths:raise Halt('native_source_delta_mismatch')
        for name in source_paths:
            if new_entries[name]!={'path':name,'bytes':files[name]['bytes'],'sha256':files[name]['after']}:raise Halt('native_source_pin_mismatch')
        if game in ('elden_ring','err'):
            lookup=plan.get('lookup_manifest');pin_path(lookup)
            if file_sha(regular(ROOT/lookup))!=plan['old_lookup_manifest_sha256'] or files[lookup]['after']!=plan['new_lookup_manifest_sha256']:raise Halt('native_lookup_baseline_changed')
            scope=json.loads(Path(files[lookup]['candidate']).read_text())
            # Preserve the exact non-Python lookup data scope while refreshing
            # its Python dependencies. Never guess a release's data file paths.
            previous=json.loads((ROOT/lookup).read_text());data=[e for e in previous['files'] if not e['path'].endswith('.py')]
            expected=[e for e in new['files'] if e['path'].endswith('.py') or e in data]
            if scope!={**new,'files':expected}:raise Halt('native_lookup_projection_mismatch')
        doc=documents[game];py=[e for e in new['files'] if e['path'].endswith('.py')];data=[e for e in new['files'] if not e['path'].endswith('.py')]
        if doc['calculator_digest']!=sha(canonical(py)) or doc['data_digest']!=sha(canonical(data)) or sha(canonical(doc))!=plan['new_binding_digest']:
            raise Halt('native_release_document_digest_mismatch')

def require_affected_game_plans(documents,plans,source_paths):
    """Every live game depending on changed source needs its matched pin plan."""
    supplied={p['game'] for p in plans};changed=set(source_paths)
    for game,document in documents.items():
        if game not in ('elden_ring','err','ffxiv'):continue
        dependencies=set()
        for entry in document.get('files',[]):
            name=entry['path']
            if name.endswith('.py'):dependencies.add(name)
            elif name.startswith('app/runtime_data/ai_research_pins/research-native-'):
                pin_path(name);value=decode(regular(ROOT/name).read_bytes())
                dependencies.update(item['path'] for item in value['files'])
        if changed & dependencies and game not in supplied:raise Halt('affected_game_pin_plan_missing')

class Database:
    """The root parent only sends public plan data to this fixed owner process."""
    def __init__(self,policy,body,mode='transaction'):
        self.child=subprocess.Popen(['/usr/sbin/runuser','-u','fulldata','--',str(ROOT/'chwebsiteprj/bin/python'),
            '-I','-B',str(Path(__file__).resolve()),'--database-'+mode],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,start_new_session=True,env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LANG':'C.UTF-8'})
        self.child.stdin.write(canonical(body)+b'\n');self.child.stdin.flush()
    def read(self,connection,renew,seconds=30):
        start=last=time.monotonic();raw=b'';validated=0;beats=b''
        selector=selectors.DefaultSelector();selector.register(self.child.stdout,selectors.EVENT_READ,'child')
        if connection:selector.register(connection,selectors.EVENT_READ,'heartbeat')
        try:
            while time.monotonic()-start<seconds:
                if connection and time.monotonic()-last>5:raise Halt('source_installer_client_disconnected')
                if time.monotonic()-validated>3:renew();validated=time.monotonic()
                for key,_ in selector.select(.1):
                    block=os.read(key.fd,65536 if key.data=='child' else 128)
                    if key.data=='heartbeat':
                        if not block:raise Halt('source_installer_client_disconnected')
                        beats+=block
                        if len(beats)>256:raise Halt('invalid_installer_heartbeat')
                        while b'\n' in beats:
                            line,beats=beats.split(b'\n',1)
                            if line!=b'live':raise Halt('invalid_installer_heartbeat')
                            last=time.monotonic()
                    else:
                        if not block:raise Halt('database_helper_ended_without_result')
                        raw+=block
                        if len(raw)>16*1024*1024:raise Halt('bounded_database_result_required')
                        if raw.endswith(b'\n'):return json.loads(raw)
            raise Halt('database_helper_timeout')
        finally:selector.close()
    def commit(self):self.child.stdin.write(b'commit\n');self.child.stdin.flush()
    def close(self):
        import signal
        if self.child.poll() is None:
            try:
                try:self.child.stdin.close()
                except OSError:pass
                self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:os.killpg(self.child.pid,signal.SIGKILL);self.child.wait(timeout=3)
        self.child.stdout.close()

def replace_file(relative,data,metadata):
    """Walk parent directories without following links; replace via directory FD."""
    parts=relative.split('/');fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            nextfd=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=nextfd
        name='.questlog-install-'+os.urandom(12).hex()
        outfd=os.open(name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=fd)
        try:
            with os.fdopen(outfd,'wb') as out:
                out.write(data);out.flush();os.fsync(out.fileno());os.fchown(out.fileno(),metadata['uid'],metadata['gid']);os.fchmod(out.fileno(),metadata['mode'])
                if metadata.get('preserve_acl'):
                    if metadata.get('acl_xattr') is not None:os.setxattr(out.fileno(),'system.posix_acl_access',bytes.fromhex(metadata['acl_xattr']))
                    else:
                        try:os.removexattr(out.fileno(),'system.posix_acl_access')
                        except OSError as error:
                            if error.errno not in (errno.ENODATA,errno.EOPNOTSUPP):raise
            # Timestamp pyc caches include source size and whole seconds. A
            # same-size change in the same second must invalidate that cache
            # before the owner's eventual restart, without deleting caches.
            if relative.endswith('.py') and metadata.get('previous_mtime_ns') is not None:
                now=time.time_ns();prior=metadata['previous_mtime_ns']
                if now//1_000_000_000==prior//1_000_000_000:now+=1_000_000_000
                os.utime(name,ns=(now,now),dir_fd=fd,follow_symlinks=False)
            os.replace(name,parts[-1],src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
        finally:
            try:os.unlink(name,dir_fd=fd)
            except FileNotFoundError:pass
    finally:os.close(fd)

class SourceAdapter:
    def __init__(self,policy,connection):self.policy=policy;self.connection=connection
    def prepare(self,candidate,storage):
        files={};documents={};expected={'source-manifest.json','pin-plan.json'}
        with zipfile.ZipFile(candidate) as z:
            if len(z.infolist())>5000 or sum(i.file_size for i in z.infolist())>256*1024*1024:raise Halt('source_install_archive_limit')
            manifest=decode(z.read('source-manifest.json'));plans=decode(z.read('pin-plan.json'))
            if manifest['schema']!='questlog.source-change.v1' or not 1<=len(manifest['changes'])<=100:raise Halt('source_change_manifest_required')
            sources=set()
            def add(relative,member,before,after):
                if relative in files:raise Halt('duplicate_source_or_pin_target')
                expected.add(member);raw=z.read(member)
                if sha(raw)!=after:raise Halt('source_candidate_hash_mismatch')
                path=ROOT/relative
                if path.exists():
                    regular(path)
                    if file_sha(path)!=before:raise Halt('source_install_baseline_changed')
                    st=path.stat()
                else:
                    if before is not None:raise Halt('source_install_baseline_missing')
                    st=path.parent.stat()
                stage=storage/'source-candidates'/relative;stage.parent.mkdir(parents=True,exist_ok=True)
                with stage.open('xb') as f:f.write(raw)
                files[relative]={'candidate':str(stage),'before':before,'after':after,'bytes':len(raw),
                    'uid':st.st_uid,'gid':st.st_gid,'mode':st.st_mode&0o777 if path.exists() else 0o644,'previous_mtime_ns':st.st_mtime_ns if path.exists() else None}
                files[relative]['preserve_acl']=path.exists()
                if path.exists():
                    try:files[relative]['acl_xattr']=os.getxattr(path,'system.posix_acl_access').hex()
                    except OSError as error:
                        if error.errno not in (errno.ENODATA,errno.EOPNOTSUPP):raise
                        files[relative]['acl_xattr']=None
            for change in manifest['changes']:
                name=change['path'];source_path(name)
                if name in sources:raise Halt('duplicate_source_change')
                sources.add(name);raw=z.read('source/'+name)
                if name.endswith('.py'):compile(raw,name,'exec')
                add(name,'source/'+name,change['before_sha256'],change['after_sha256'])
            for plan in plans:
                game=plan['game'];name=plan['native_manifest'];pin_path(name)
                add(name,'pins/'+name,plan['old_manifest_sha256'],plan['new_manifest_sha256'])
                if plan.get('lookup_manifest'):
                    name=plan['lookup_manifest'];pin_path(name);add(name,'pins/'+name,plan['old_lookup_manifest_sha256'],plan['new_lookup_manifest_sha256'])
                member='pins/'+game+'-release-document.json';expected.add(member);documents[game]=json.loads(z.read(member))
            if len(z.namelist())!=len(set(z.namelist())) or set(z.namelist())!=expected:raise Halt('closed_source_install_archive_required')
        validate_dependencies(plans,documents,files,sources)
        return {'files':files,'source_paths':sorted(sources),'plans':plans,'documents':documents,'storage':str(storage)}
    def install(self,plan,renew):
        database=Database(self.policy,plan);changed=[]
        try:
            reply=database.read(self.connection,renew)
            if reply.get('status')!='ready':raise Halt('source_registry_preflight_not_ready')
            previous=reply.get('previous_documents')
            if not isinstance(previous,dict) or any(sha(canonical(previous.get(p['game'])))!=p['old_binding_digest'] for p in plan['plans']):
                raise Halt('previous_registry_backup_mismatch')
            with (Path(plan['storage'])/'previous-release-documents.json').open('xb') as backup:
                backup.write(canonical(previous));backup.flush();os.fsync(backup.fileno())
            for name,item in plan['files'].items():
                renew();path=ROOT/name;before=file_sha(regular(path)) if path.exists() else None
                if before!=item['before']:raise Halt('source_changed_before_install')
                if before is not None:
                    backup=Path(plan['storage'])/'before'/name;backup.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,backup)
                    if file_sha(backup)!=before:raise Halt('source_backup_hash_mismatch')
                replace_file(name,regular(item['candidate']).read_bytes(),item);changed.append(name)
            database.commit();reply=database.read(self.connection,renew)
            if reply.get('status')!='committed':raise Halt('source_registry_commit_not_confirmed')
        except BaseException:
            # Establish the DB outcome before any recovery. Unknown/mixed state
            # preserves all bytes and backups instead of guessing rollback.
            database.close();probe=Database(self.policy,plan,mode='state')
            try:state=probe.read(None,lambda:None).get('state')
            finally:probe.close()
            if state=='old':
                for name in reversed(changed):
                    item=plan['files'][name]
                    if item['before'] is None:continue # New bytes remain quarantined by unresolved receipt; never delete.
                    replace_file(name,(Path(plan['storage'])/'before'/name).read_bytes(),item)
            raise
        finally:database.close()
    def verify(self,plan):
        for name,item in plan['files'].items():
            if file_sha(regular(ROOT/name))!=item['after']:raise Halt('installed_source_pin_mismatch')
        probe=Database(self.policy,plan,mode='state')
        try:
            if probe.read(None,lambda:None).get('state')!='new':raise Halt('installed_registry_pin_mismatch')
        finally:probe.close()

def database_main(mode):
    if os.geteuid()==0:raise Halt('website_database_helper_must_not_run_as_root')
    raw=sys.stdin.buffer.readline(16*1024*1024+1)
    if len(raw)>16*1024*1024:raise Halt('source_database_plan_limit')
    body=json.loads(raw);os.chdir(ROOT);sys.path.insert(0,str(ROOT));os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
    import django
    from django.conf import settings
    settings.CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache','LOCATION':'approved-source-installer'}}
    django.setup()
    from app.alfador_tracker.database import session
    from app.alfador_ai import research_adapters as adapters,research_schema,research_sessions_schema as schema
    from sqlalchemy import select,update,func
    with session() as db:
        if mode=='transaction':
            db.execute(select(research_schema.policy.c.id).where(research_schema.policy.c.id=='research').with_for_update()).one()
            if db.execute(select(func.count()).select_from(schema.workers).where(schema.workers.c.expires_at>int(time.time()))).scalar_one():raise Halt('research_work_in_flight')
        if mode=='transaction':
            documents={game:decode(raw) for game,raw in db.execute(select(schema.releases.c.game,schema.releases.c.document_json)).all()}
            require_affected_game_plans(documents,body['plans'],body['source_paths'])
        old={p['game']:json.loads(db.execute(select(schema.releases.c.document_json).where(schema.releases.c.game==p['game']).with_for_update() if mode=='transaction' else select(schema.releases.c.document_json).where(schema.releases.c.game==p['game'])).scalar_one()) for p in body['plans']}
        current={g:adapters.digest(v) for g,v in old.items()}
        if mode=='state':
            before=all(current[p['game']]==p['old_binding_digest'] for p in body['plans']);after=all(current[p['game']]==p['new_binding_digest'] for p in body['plans'])
            print(json.dumps({'state':'new' if after else 'old' if before else 'unknown'}),flush=True);return
        for p in body['plans']:
            g=p['game'];doc=body['documents'][g]
            if current[g]!=p['old_binding_digest'] or doc['version']!=old[g]['version'] or doc['data_digest']!=old[g]['data_digest']:raise Halt('source_registry_baseline_changed')
            adapters.release(db,g)
        print(json.dumps({'status':'ready','previous_documents':old},sort_keys=True,separators=(',',':')),flush=True)
        if sys.stdin.buffer.readline(32)!=b'commit\n':raise Halt('source_install_commit_not_requested')
        for p in body['plans']:
            g=p['game'];db.execute(update(schema.releases).where(schema.releases.c.game==g).values(document_json=json.dumps(body['documents'][g],sort_keys=True,separators=(',',':'))))
            adapters.release(db,g)
    print(json.dumps({'status':'committed'}),flush=True)

if __name__=='__main__':
    if sys.argv[1:] not in (['--database-transaction'],['--database-state']):raise SystemExit('Fixed database helper mode required')
    database_main(sys.argv[1].removeprefix('--database-'))
