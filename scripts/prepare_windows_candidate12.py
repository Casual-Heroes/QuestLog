"""Prepare hash-bound Windows configurations/proofs only; no registration/start."""
import argparse,hashlib,json,os,subprocess,sys,uuid,zipfile
from pathlib import Path,PurePosixPath

ROLES={
 'ffxiv':'ccc98cce02927c1875aa44b37e372a9d78a02c47351803f9345bd6c4235e418a',
 'wow':'005cbeee6e0a83a3f04e8162f6a0ed600fca391bc46cf453701ee64fa2d20a47'}
PYTHON=r'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe'
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser();p.add_argument('--archive',required=True,type=Path);p.add_argument('--sha256',required=True);a=p.parse_args()
 if os.name!='nt' or Path(os.environ['LOCALAPPDATA'])!=Path(r'C:\Users\Tom\AppData\Local'):raise RuntimeError('Registered Windows PC / Tom required')
 import ctypes
 if ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('Use normal non-Administrator PowerShell')
 if sha(a.archive)!=a.sha256:raise RuntimeError('Archive changed')
 base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261117-candidate12'
 report={'schema':'questlog.windows-native.preparation.v1','installed':False,'runtime_sha256':a.sha256,'roles':{}}
 members={}
 with zipfile.ZipFile(a.archive) as z:
  names=z.namelist()
  if len(names)!=len(set(names)) or sum(i.file_size for i in z.infolist())>8*1024*1024:raise RuntimeError('Invalid archive')
  pins={}
  for line in z.read('MANIFEST.sha256').decode().splitlines():
   pin,name=line.split('  ',1);relative=PurePosixPath(name)
   if relative.is_absolute() or '..' in relative.parts or '\\' in name or ':' in name:raise RuntimeError('Unsafe archive path')
   if hashlib.sha256(z.read(name)).hexdigest()!=pin:raise RuntimeError('Member changed')
   pins[name]=pin
  for role,oldpin in ROLES.items():
   try:
    old=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261116-candidate11'/role/'config/config.json'
    if sha(old)!=oldpin:raise RuntimeError('Previous configuration changed')
    runtime=base/role/'runtime'
    for name,pin in pins.items():
     if not name.startswith('native-runtime/'):continue
     dest=runtime/name.removeprefix('native-runtime/')
     if any(v.is_symlink() or getattr(v,'is_junction',lambda:False)() for v in (dest,*dest.parents)):raise RuntimeError('Linked target')
     if dest.exists():
      if sha(dest)!=pin:raise RuntimeError('Existing runtime changed')
     else:
      dest.parent.mkdir(parents=True,exist_ok=True)
      with dest.open('xb') as stream:stream.write(z.read(name))
    output=base/role/'config';state=base/role/'state'
    entry=runtime/'scripts/run_questlog_executor.py'
    if not (output/'config.json').exists():
     command=[PYTHON,'-I','-B',str(entry),'upgrade-config','--old-config',str(old),'--old-sha256',oldpin,
       '--output',str(output),'--state',str(state),'--windows-root-read']
     r=subprocess.run(command,capture_output=True,text=True,timeout=180)
     if r.returncode:raise RuntimeError('Configuration preparation failed')
    config=output/'config.json';value=json.loads(config.read_text())
    if value.get('windows_root_read') is not True or Path(value['runtime_dir'])!=runtime:raise RuntimeError('Prepared profile mismatch')
    r=subprocess.run([PYTHON,'-I','-B',str(entry),'preflight','--config',str(config),'--sha256',sha(config)],capture_output=True,text=True,timeout=180)
    if r.returncode:
     reason='native_preflight_failed'
     for line in r.stdout.splitlines():
      try:
       candidate=json.loads(line).get('reason','')
       if __import__('re').fullmatch('[a-zA-Z0-9_,:-]{1,180}',candidate):reason=candidate
      except (ValueError,AttributeError):pass
     raise RuntimeError(reason)
    for label,path in [('registration',output/'registration.proposed.json'),('proof',state/'native-sandbox-proof.json')]:
     members[role+'/'+label+'.json']=path.read_bytes()
    report['roles'][role]={'state':'native_proof_prepared_not_installed','config_path':str(config),'config_sha256':sha(config),
      'registration_sha256':sha(output/'registration.proposed.json'),'proof_sha256':sha(state/'native-sandbox-proof.json'),
      'windows_root_read':True}
   except Exception as error:
    reason=str(error) if isinstance(error,RuntimeError) else type(error).__name__
    report['roles'][role]={'state':'blocked','reason':reason[:180]}
 members['report.json']=(json.dumps(report,sort_keys=True,indent=2)+'\n').encode()
 dest=base/'outbox';dest.mkdir(parents=True,exist_ok=True)
 name='WINDOWS-CANDIDATE12-PROOFS-'+uuid.uuid4().hex+'.zip';path=dest/name
 with zipfile.ZipFile(path,'x',zipfile.ZIP_DEFLATED) as out:
  for member,raw in members.items():out.writestr(member,raw)
  out.writestr('MANIFEST.sha256',''.join(hashlib.sha256(raw).hexdigest()+'  '+member+'\n' for member,raw in sorted(members.items())))
 subprocess.run(['scp','-F',r'C:\Users\Tom\.ssh\config',str(path),'chcmty:/home/fulldata/ServerHandoffs/inbox/'+name],check=True,timeout=60)
 result=subprocess.run(['ssh','-F',r'C:\Users\Tom\.ssh\config','chcmty','sha256sum -- /home/fulldata/ServerHandoffs/inbox/'+name],capture_output=True,text=True,check=True,timeout=30)
 if result.stdout.split()[0]!=sha(path):raise RuntimeError('Delivery not verified')
 print(json.dumps({'status':'candidate12_proofs_delivered','artifact':name,'sha256':sha(path),'roles':report['roles'],'installed':False}))
if __name__=='__main__':main()
