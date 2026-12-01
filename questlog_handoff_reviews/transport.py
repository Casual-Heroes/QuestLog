"""Fixed SSH polling of the existing Server B arrival queue. Never runs artifacts."""
import json
import shlex
import subprocess
import selectors
import os
import time

# The remote program reads one fixed metadata queue only. No caller-selected path.
REMOTE=r'''
import os,stat,json,sys
p='/home/ryven/.local/state/alfador-handoff-watch/review-queue.jsonl'
parts=p.strip('/').split('/');directory=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
try:
 for part in parts[:-1]:
  child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
  os.close(directory);directory=child
 fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
finally:os.close(directory)
with os.fdopen(fd,'rb') as f:
 s=os.fstat(f.fileno())
 if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid():raise SystemExit(2)
 generation=str(s.st_dev)+':'+str(s.st_ino)
 offset=int(sys.argv[2]) if generation==sys.argv[1] else 0
 if offset<0 or offset>s.st_size:raise SystemExit(2)
 f.seek(offset);raw=f.read(262144);end=raw.rfind(b'\n')+1
 if len(raw)==262144 and not end:raise SystemExit(2)
 lines=raw[:end].splitlines(keepends=True)[:100];complete=b''.join(lines)
 print(json.dumps({'generation':generation,'position':offset+len(complete),'lines':complete.decode().splitlines()}))
'''


def _request(remote,timeout=15):
    process=subprocess.Popen(['ssh','-p','2222','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
        '-o','ConnectTimeout=5','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=1','ryven@192.168.2.154',remote],
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    try:
        raw=bytearray();deadline=time.monotonic()+timeout
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout,selectors.EVENT_READ)
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0 or not selector.select(remaining):raise ValueError('handoff_source_timeout')
                part=os.read(process.stdout.fileno(),65536)
                if not part:break
                raw.extend(part)
                if len(raw)>600000:raise ValueError('handoff_source_too_large')
        process.wait(timeout=max(.1,deadline-time.monotonic()))
        if process.returncode:raise ValueError('handoff_source_unavailable')
        return json.loads(raw)
    finally:
        if process.poll() is None:process.kill();process.wait()
        if process.stdout:process.stdout.close()


def fetch(generation,position):
    if not isinstance(generation,str) or not isinstance(position,int) or not 0<=position<2**63:raise ValueError('invalid_cursor')
    remote='python3 -I -c '+shlex.quote(REMOTE)+' '+shlex.quote(generation)+' '+str(position)
    value=_request(remote)
    if (not isinstance(value,dict) or set(value)!={'generation','position','lines'} or not isinstance(value['lines'],list)
            or len(value['lines'])>100 or not all(isinstance(line,str) and len(line)<=8192 for line in value['lines'])):
        raise ValueError('invalid_handoff_source')
    return value


DOCUMENT=r'''
import os,stat,json,sys,hashlib
root='/home/ryven/ServerHandoffs/inbox';name=sys.argv[1];expected=sys.argv[2]
def read(relative,limit):
 parts=(root+'/'+relative).strip('/').split('/');directory=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
 try:
  for part in parts[:-1]:
   child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory);os.close(directory);directory=child
  fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
 finally:os.close(directory)
 with os.fdopen(fd,'rb') as stream:
  info=os.fstat(stream.fileno())
  if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0,os.getuid()) or info.st_mode&2:raise ValueError()
  if info.st_size>limit:return {'state':'too_large','text':None,'sha256':None}
  raw=stream.read(limit+1)
  after=os.fstat(stream.fileno())
  if (info.st_ino,info.st_size,info.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns) or len(raw)!=info.st_size:raise ValueError()
  return {'state':'available','text':raw.decode('utf-8'),'sha256':hashlib.sha256(raw).hexdigest()}
result={'document':{'state':'not_text','text':None,'sha256':None},'descriptor':None,'publication':None,'intent':None,'support':None,'support_proof':None}
if name.lower().endswith(('.md','.json','.txt')):
 try:
  result['document']=read(name,24576)
  if result['document']['sha256'] not in (None,expected):result['document']={'state':'changed','text':None,'sha256':None}
 except (OSError,ValueError,UnicodeError):result['document']={'state':'unavailable','text':None,'sha256':None}
else:
 try:read(name,0)
 except (OSError,ValueError,UnicodeError):result['document']={'state':'unavailable','text':None,'sha256':None}
try:result['descriptor']=read(name+'.review.json',12288)
except (OSError,ValueError,UnicodeError):pass
try:result['publication']=read(name+'.handoff.json',12288)
except (OSError,ValueError,UnicodeError):pass
try:result['intent']=read(name+'.intent.json',12288)
except (OSError,ValueError,UnicodeError):pass
if name.endswith('.json') and not name.endswith(('.intent.json','.handoff.json','.review.json')):
 try:
  sibling=name[:-5]+'.md';proof=name[:-5]+'.sha256'
  result['support']={**read(sibling,24576),'name':sibling.rsplit('/',1)[-1]}
  result['support_proof']={**read(proof,12288),'name':name.rsplit('/',1)[-1]}
 except (OSError,ValueError,UnicodeError):result['support']=None;result['support_proof']=None
print(json.dumps(result))
'''


def fetch_context(path,sha256):
    import re
    if (not isinstance(path,str) or len(path)>1000 or not all(re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,199}',p)
            and p not in ('.','..') for p in path.split('/')) or not re.fullmatch('[a-f0-9]{64}',sha256)):
        raise ValueError('invalid_artifact_context_identity')
    remote='python3 -I -c '+shlex.quote(DOCUMENT)+' '+shlex.quote(path)+' '+sha256
    return _request(remote,timeout=6)


PUBLISH_DECISIONS=r'''
import os,stat,json,sys,hashlib,base64,uuid
root='/home/ryven/ServerHandoffs/outbox'
parts=root.strip('/').split('/');directory=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
try:
 for part in parts:
  child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory);os.close(directory);directory=child
 info=os.fstat(directory)
 if info.st_uid!=os.getuid() or info.st_mode&2:raise SystemExit(2)
 values=json.loads(base64.b64decode(sys.argv[1],validate=True));result={}
 if not isinstance(values,list) or not 1<=len(values)<=8:raise SystemExit(2)
 for value in values:
  decision=uuid.UUID(value['decision_id'])
  if str(decision)!=value['decision_id'] or value.get('schema')!='questlog.handoff-decision.v1' or value.get('execution_authorized') is not False:raise SystemExit(2)
  raw=(json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode()
  if len(raw)>10000:raise SystemExit(2)
  name='QUESTLOG-DECISION-'+str(decision)+'.json';temp='.'+str(uuid.uuid4())+'.partial'
  fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
  try:
   with os.fdopen(fd,'wb') as stream:stream.write(raw);stream.flush();os.fchmod(stream.fileno(),0o644);os.fsync(stream.fileno())
   try:os.link(temp,name,src_dir_fd=directory,dst_dir_fd=directory,follow_symlinks=False)
   except FileExistsError:pass
  finally:os.unlink(temp,dir_fd=directory)
  fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
  with os.fdopen(fd,'rb') as stream:
   info=os.fstat(stream.fileno())
   if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_size>10000:raise SystemExit(2)
   actual=stream.read(10001)
  if actual!=raw:raise SystemExit(2)
  result[name]=hashlib.sha256(actual).hexdigest()
 print(json.dumps(result))
finally:os.close(directory)
'''


def publish_decisions(packets):
    import base64
    raw=json.dumps(packets,separators=(',',':')).encode()
    if not isinstance(packets,list) or not 1<=len(packets)<=8 or len(raw)>80000:raise ValueError('decision_batch_too_large')
    remote='python3 -I -c '+shlex.quote(PUBLISH_DECISIONS)+' '+shlex.quote(base64.b64encode(raw).decode())
    return _request(remote,timeout=8)
