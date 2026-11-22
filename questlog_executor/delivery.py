"""Immutable result delivery over the owner's existing SSH bridge, never a shell task."""
import hashlib,os,re,shlex,subprocess,uuid,io,json,zipfile,stat
from pathlib import Path
from .state import Halt,regular,file_sha

class AuthenticatedReceipts:
    """Use the existing own-worker signed channel for small execution receipts.

    Candidate archives keep their separate established file exchange. This is
    not an arbitrary upload API or an SSH/login authority fallback.
    """
    def __init__(self,client,files):self.client=client;self.files=files
    def __call__(self,name,raw):
        from .transport import RECEIPTS,decode
        from .state import canonical
        if len(raw)>12000:raise Halt('bounded_native_receipt_required')
        value=decode(raw)
        if not isinstance(value,dict) or canonical(value)!=raw:raise Halt('canonical_native_receipt_required')
        pin=hashlib.sha256(raw).hexdigest()
        reply,_=self.client.call('receipt:'+name+':'+pin,'deliver',
            {'task_id':value['task_id'],'name':name,'sha256':pin,'receipt':value},version=RECEIPTS)
        if reply.get('received') is not True or reply.get('execution_authorized') is not False or any(
            reply.get(key)!=expected for key,expected in (('name',name),('sha256',pin),('task_id',value['task_id']))):
            raise Halt('signed_receipt_delivery_not_confirmed')
        return pin
    def fetch_candidate(self,*args):return self.files.fetch_candidate(*args)
    def publish_candidate(self,*args):return self.files.publish_candidate(*args)

class Delivery:
    def __init__(self,config):self.config=config
    def candidate_limit(self):
        limit=self.config.get('max_candidate_bytes',32*1024*1024)
        if type(limit) is not int or not 1024*1024<=limit<=1024*1024*1024:raise Halt('bounded_registered_candidate_limit_required')
        return limit
    def __call__(self,name,raw):
        if not re.fullmatch(r'executor-(?:result|step)-[a-z0-9-]+\.json',name) or len(raw)>65536:raise Halt('bounded_result_name_required')
        return self.publish(name,raw)
    def publish_candidate(self,path,pin,candidate):
        raw=regular(path).read_bytes()
        if len(raw)>32*1024*1024 or hashlib.sha256(raw).hexdigest()!=pin:raise Halt('candidate_hash_or_size_changed')
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members=archive.infolist()
            if len(members)>5000 or sum(m.file_size for m in members)>128*1024*1024:raise Halt('bounded_candidate_archive_required')
            for member in members:
                parts=Path(member.filename).parts
                if member.filename.startswith(('/', '\\')) or '..' in parts or '\\' in member.filename or ':' in member.filename or stat.S_ISLNK(member.external_attr>>16):raise Halt('unsafe_candidate_member')
                if any(p.lower() in ('.git','.ssh','.codex','.aws') or p.lower().startswith('.env') for p in parts):raise Halt('private_candidate_member')
                data=archive.read(member)
                if re.search(rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|sk_live_[A-Za-z0-9]{16,}',data):raise Halt('candidate_secret_scan_failed')
        name='executor-candidate-'+pin[:24]+'.zip'
        deployment=candidate.get('deployment') or {}
        recipients={'da6d9b9b-cf6d-4da4-82f3-fb5b63e19472':'server-b-core',
            'dc35a511-4fd2-44a8-bc44-982e1ac947ff':'windows-desktop',
            'eae780be-d69d-49b8-91da-9d23d1a33e28':'ffxiv-addon',
            '520cc8a3-2977-42c7-a9fe-0b65c044bc9d':'wow-addon'}
        recipient=recipients.get(candidate['worker_id'])
        if not recipient:raise Halt('candidate_recipient_not_registered_in_local_delivery_policy')
        description={'schema':'questlog.handoff-review-description.v1','artifact_sha256':pin,'handoff_id':'candidate-'+pin[:24],
            'title':'Candidate for separate '+candidate['action']+' approval','summary':'Verified candidate artifact. Approve only its correlated work request; this file receipt grants no execution.',
            'publisher':self.config['publisher'],'recipients':[recipient],'kind':'report','requested_action':'acknowledge',
            'target':'none','install_location':'','changes':['Candidate data only; no execution on receipt.'],
            'prerequisites':[],'restart_impact':'None on receipt.','rollback':'No runtime changed on receipt.',
            'reported_status':'candidate_bytes_delivered_not_installed','related':[],
            'proposed_command':'Review the separate native work request for artifact SHA256 '+pin+'. No action is authorized by acknowledging this file.'}
        metadata=(json.dumps(description,sort_keys=True,indent=2)+'\n').encode()
        self.publish(name+'.review.json',metadata)
        self.publish(name,raw)
        # Reuse the established B exchange for device-to-device artifact intake.
        # SSH moves bytes only; the receiver still validates its live task grant.
        self.peer_publish(name+'.review.json',metadata);self.peer_publish(name,raw)
    def peer_publish(self,name,raw):
        c=self.config;pin=hashlib.sha256(raw).hexdigest()
        if c.get('peer_local_inbox'):
            root=Path(c['peer_local_inbox'])
            if str(root)!='/home/ryven/ServerHandoffs/inbox' or any(p.is_symlink() for p in (root,*root.parents)):raise Halt('unsafe_peer_inbox')
            target=root/name
            if target.exists():
                if file_sha(regular(target))!=pin:raise Halt('peer_artifact_collision')
            else:
                temporary=root/('.executor-'+uuid.uuid4().hex+'.partial')
                with temporary.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
                try:os.link(temporary,target)
                finally:temporary.unlink()
            return pin
        peer={**c,'host':'ryven@192.168.2.154','destination':'/home/ryven/ServerHandoffs/inbox'}
        return Delivery(peer).publish(name,raw,peer=True)
    def fetch_candidate(self,pin):
        if not re.fullmatch('[a-f0-9]{64}',pin):raise Halt('artifact_hash_required')
        c=self.config;limit=self.candidate_limit();root=Path(c['spool'])/'inputs';root.mkdir(parents=True,exist_ok=True)
        name='executor-candidate-'+pin[:24]+'.zip';target=root/name
        if target.exists():
            if regular(target).stat().st_size>limit or file_sha(target)!=pin:raise Halt('downloaded_artifact_changed')
            return target
        temporary=root/('.download-'+uuid.uuid4().hex+'.partial')
        if c.get('peer_local_inbox'):
            source=regular(Path('/home/ryven/ServerHandoffs/inbox')/name)
            if source.stat().st_size>limit:raise Halt('candidate_size_limit')
            import shutil
            shutil.copyfile(source,temporary)
        else:
            if file_sha(regular(c['scp']))!=c['scp_sha256']:raise Halt('transfer_binary_changed')
            command=[c['scp'],'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ForwardAgent=no',
                '-o','ConnectTimeout=10','-P','2222']
            if c.get('ssh_config'):command+=['-F',c['ssh_config']]
            subprocess.run([*command,'ryven@192.168.2.154:/home/ryven/ServerHandoffs/inbox/'+name,str(temporary)],
                capture_output=True,check=True,timeout=60)
        if temporary.stat().st_size>limit or file_sha(regular(temporary))!=pin:raise Halt('downloaded_artifact_hash_or_size_mismatch')
        with zipfile.ZipFile(temporary) as archive:
            if archive.testzip() is not None:raise Halt('downloaded_archive_corrupt')
        os.link(temporary,target);temporary.unlink()
        return target
    def publish(self,name,raw,peer=False):
        if not re.fullmatch(r'executor-[A-Za-z0-9._-]{1,180}',name):raise Halt('unsafe_delivery_name')
        c=self.config;root=Path(c['spool']);root.mkdir(parents=True,exist_ok=True);path=root/name
        if path.exists():
            if path.read_bytes()!=raw:raise Halt('immutable_result_conflict')
        else:
            with path.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        # Core already has an approved local shared-exchange mirror. Candidate
        # bytes go there for the existing A->B intake and Windows SSH readers;
        # this is not a substitute for result-byte acknowledgement on Server A.
        if self.config.get('peer_local_inbox')=='/home/ryven/ServerHandoffs/inbox' and re.fullmatch(
            r'executor-candidate-[a-f0-9]{24}\.zip(?:\.review\.json)?',name):
            return self.publish_local_candidate(name,raw)
        for key in ('ssh','scp'):
            if file_sha(regular(c[key]))!=c[key+'_sha256']:raise Halt('transfer_binary_changed')
        normal=c['host'] in ('chcmty','fulldata@192.168.1.154') and c['destination']=='/home/fulldata/ServerHandoffs/inbox'
        secondary=peer and c['host']=='ryven@192.168.2.154' and c['destination']=='/home/ryven/ServerHandoffs/inbox'
        if not (normal or secondary):raise Halt('fixed_result_destination_required')
        options=['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ForwardAgent=no','-o','ClearAllForwardings=yes','-o','ConnectTimeout=10']
        ssh=[c['ssh'],*options,'-p','2222'];scp=[c['scp'],*options,'-P','2222']
        if c.get('ssh_config'):
            regular(c['ssh_config']);ssh+=['-F',c['ssh_config']];scp+=['-F',c['ssh_config']]
        target=c['destination']+'/'+name;pin=hashlib.sha256(raw).hexdigest()
        def remote(command,check=True):
            return subprocess.run([*ssh,c['host'],command],capture_output=True,text=True,timeout=30,check=check)
        prior=remote('test -f '+shlex.quote(target),False)
        if prior.returncode==0:
            found=remote('sha256sum -- '+shlex.quote(target)).stdout.split()
            if not found or found[0]!=pin:raise Halt('remote_result_collision')
            return pin
        temporary=c['destination']+'/.executor-'+uuid.uuid4().hex+'.partial'
        subprocess.run([*scp,str(path),c['host']+':'+temporary],capture_output=True,check=True,timeout=60)
        found=remote('sha256sum -- '+shlex.quote(temporary)).stdout.split()
        if not found or found[0]!=pin:raise Halt('remote_result_hash_mismatch')
        # The temporary exact name is generated here, never supplied by a task.
        result=remote('ln -- '+shlex.quote(temporary)+' '+shlex.quote(target),False)
        if result.returncode!=0:
            found=remote('sha256sum -- '+shlex.quote(target)).stdout.split()
            if not found or found[0]!=pin:raise Halt('remote_publication_conflict')
        remote('unlink -- '+shlex.quote(temporary))
        found=remote('sha256sum -- '+shlex.quote(target)).stdout.split()
        if not found or found[0]!=pin:raise Halt('final_result_verification_failed')
        return pin

    def publish_local_candidate(self,name,raw):
        from .state import linklike
        if not re.fullmatch(r'executor-candidate-[a-f0-9]{24}\.zip(?:\.review\.json)?',name):
            raise Halt('local_mirror_is_candidate_only')
        pin=hashlib.sha256(raw).hexdigest()
        for directory in (Path('/home/ryven/ServerHandoffs/outbox'),Path('/home/ryven/ServerHandoffs/inbox')):
            if any(linklike(p) for p in (directory,*directory.parents)):raise Halt('linked_exchange_directory')
            directory.mkdir(parents=True,exist_ok=True);target=directory/name
            if target.exists():
                if file_sha(regular(target))!=pin:raise Halt('local_exchange_candidate_collision')
                continue
            temporary=directory/('.native-candidate-'+uuid.uuid4().hex+'.partial')
            with temporary.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
            try:
                try:os.link(temporary,target)
                except FileExistsError:
                    if file_sha(regular(target))!=pin:raise Halt('local_exchange_candidate_collision')
                if file_sha(regular(target))!=pin:raise Halt('local_exchange_candidate_hash_mismatch')
            finally:temporary.unlink()
        return pin
