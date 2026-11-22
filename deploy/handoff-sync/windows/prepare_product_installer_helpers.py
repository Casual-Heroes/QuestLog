"""Separate public installer code from denied worker state; never activate."""
import argparse,ctypes,hashlib,json,os,subprocess,sys,uuid,zipfile
from pathlib import Path
from prepare_product_installers import ROLES,PROBE,sha,VERIFY,powershell,scheduled_task_command,task_config,validate_old_action
from resume_product_installer_proofs import run,WRAPPER,VERIFY_PREPARED
from collect_native_worker_status import send,DESTINATIONS

CONFIGURE=r'''
import copy,hashlib,json,sys
from pathlib import Path
original=Path(sys.argv[1]);p=Path(sys.argv[2]);helper=Path(sys.argv[3]);state=Path(sys.argv[4])
c=json.loads(original.read_text());sys.path.insert(0,c['runtime_dir']);runtime=Path(c['runtime_dir'])
from questlog_executor.policy import check_config
from questlog_executor.state import canonical,digest
check_config(c,original)
assert not p.parent.exists() and not state.exists(),'existing_helper_preparation_preserved'
for spec in [*c['recipes'].values(),*[c['checks'][k] for names in c['required_checks'].values() for k in names]]:
 for step in spec.get('steps',[]):
  if step.get('public_result')!='product-installation-v1':continue
  entry=helper/'questlog_executor/product_release_entry.py'
  assert step['argv'][3]==str(runtime/'questlog_executor/product_release_entry.py'),'unexpected_installer_entry'
  step['argv'][3]=str(entry);step['read_roots']=[str(helper)]
  pins={}
  for name,pin in step['pins'].items():
   path=Path(name)
   if path.is_relative_to(runtime):
    relocated=helper/path.relative_to(runtime);assert relocated.is_file(),'complete_helper_required'
    pins[str(relocated)]=hashlib.sha256(relocated.read_bytes()).hexdigest()
   else:pins[name]=pin
  init=helper/'questlog_executor/__init__.py';pins[str(init)]=hashlib.sha256(init.read_bytes()).hexdigest();step['pins']=pins
c['profile']['recipes']={k:digest(v) for k,v in c['recipes'].items()};c['profile']['verification_sha256']=None
c['denied_paths']=list(dict.fromkeys([*c['denied_paths'],c['state_dir']]))
c['deployment_denied_paths']=list(dict.fromkeys([*c['deployment_denied_paths'],c['state_dir']]))
c['state_dir']=str(state);c['sandbox_proof']=str(state/'native-sandbox-proof.json');c['delivery']['spool']=str(state/'outbox')
check_config(c,p);p.parent.mkdir(mode=0o700);state.mkdir(mode=0o700)
p.write_bytes(canonical(c));(p.parent/'registration.proposed.json').write_bytes(canonical(c['profile']))
print(json.dumps({'configuration_sha256':hashlib.sha256(p.read_bytes()).hexdigest()}))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--helper-sha256',required=True);args=parser.parse_args()
 if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('normal_tom_windows_terminal_required')
 archive=Path(__file__).parent/'questlog-product-installer-helper01.zip'
 if sha(archive)!=args.helper_sha256:raise RuntimeError('exact_public_helper_bundle_required')
 base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261121-product-install03';codebase=Path(os.environ['LOCALAPPDATA'])/'QuestLogProductInstallers/20261121-helper01'
 report={'schema':'questlog.product-installers.native-preparation.v3','helper_sha256':args.helper_sha256,'roles':{},'product_files_changed':False,'registrations_changed':False,'tasks_changed':False};members={}
 for role,(worker,pin,product,target,storage) in ROLES.items():
  step='verify_existing_profile'
  try:
   action=json.loads(powershell(scheduled_task_command(worker)));oldpath,_,old=task_config(action,worker,{pin});validate_old_action(action,old,oldpath,pin)
   original=base/role/'config/config.json';python=Path(old['windowless_python']).with_name('python.exe')
   _,error=run([str(python),'-I','-B','-c',VERIFY_PREPARED,str(oldpath),str(original),product,target,storage])
   if error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,**error};continue
   helper=codebase/role;config=base/role/'config-helper01/config.json';state=base/role/'state-helper01'
   if helper.exists() or config.parent.exists() or state.exists():raise RuntimeError('existing_helper_preparation_preserved')
   step='stage_public_helper'
   with zipfile.ZipFile(archive) as z:
    names=z.namelist();assert len(names)==len(set(names))
    pins=dict((line.split('  ',1)[1],line.split('  ',1)[0]) for line in z.read('MANIFEST.sha256').decode().splitlines())
    expected={'questlog_executor/'+n for n in ('__init__.py','product_release.py','product_release_entry.py','state.py','file_deploy.py')}
    assert set(pins)==expected and set(names)==expected|{'MANIFEST.sha256'},'closed_public_helper_required'
    for name,p in pins.items():assert hashlib.sha256(z.read(name)).hexdigest()==p,'public_helper_changed'
    for name in expected:
     path=helper/name;path.parent.mkdir(parents=True,exist_ok=True)
     with path.open('xb') as out:out.write(z.read(name))
   step='prepare_separate_helper_recipe'
   value,error=run([str(python),'-I','-B','-c',CONFIGURE,str(original),str(config),str(helper),str(state)])
   if error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,**error};continue
   newpin=value['configuration_sha256'];c=json.loads(config.read_text())
   step='native_standard_sandbox_proof'
   _,error=run([str(python),'-I','-B',str(Path(c['runtime_dir'])/'scripts/run_questlog_executor.py'),'preflight','--config',str(config),'--sha256',newpin])
   if error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,**error};continue
   step='native_separate_helper_installation_proof'
   probe=PROBE.replace("fs[c['runtime_dir']]='read'","fs[sys.argv[4]]='read'").replace("str(Path(c['runtime_dir'])/'questlog_executor/product_release_entry.py')","str(Path(sys.argv[4])/'questlog_executor/product_release_entry.py')")
   proof,error=run([str(python),'-I','-B','-c',WRAPPER,str(config),str(Path(target).parent/('.questlog-native-install-proof-'+uuid.uuid4().hex)),probe,str(helper)],300)
   if error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,**error};continue
   step='durable_thread_resume';_,error=run([str(python),'-I','-B','-c',VERIFY,str(config),newpin])
   if error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,**error};continue
   for label,path in [('registration',config.parent/'registration.proposed.json'),('proof',state/'native-sandbox-proof.json')]:members[role+'/'+label+'.json']=path.read_bytes()
   report['roles'][role]={'state':'installer_prepared_not_activated','worker_id':worker,'product':product,'old_config_sha256':pin,'config_path':str(config),'config_sha256':newpin,'proof_sha256':sha(state/'native-sandbox-proof.json'),'helper_root':str(helper),'target':target,'recovery_storage':storage,'native_installation_probe':proof,'durable_thread_resume_verified':True,'recipes':c['profile']['recipes'],'required_checks':c['required_checks'],'scheduled_task_path':action['TaskPath'],'old_scheduled_executable':action['Execute'],'old_scheduled_executable_sha256':sha(Path(action['Execute'])),'old_scheduled_arguments_sha256':hashlib.sha256(action['Arguments'].encode()).hexdigest(),'ffxiv_automatic_loading_authorized':False if role=='ffxiv' else None}
  except Exception as error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,'reason':str(error) if isinstance(error,RuntimeError) else type(error).__name__}
 members['report.json']=(json.dumps(report,indent=2)+'\n').encode();bundle=base/('WINDOWS-PRODUCT-INSTALLER-PROOFS-20261121-'+uuid.uuid4().hex+'.zip')
 with zipfile.ZipFile(bundle,'x',zipfile.ZIP_DEFLATED) as z:
  for name,data in members.items():z.writestr(name,data)
 report['deliveries']={team:send(bundle,Path(os.environ['USERPROFILE'])/'.ssh/config',host,destination) for team,(host,destination) in DESTINATIONS.items()}
 print(json.dumps(report))
if __name__=='__main__':main()
