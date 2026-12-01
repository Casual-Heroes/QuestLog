"""Prepare exact real-product installer profiles; never activate or install apps."""
import argparse,ctypes,hashlib,json,os,re,sqlite3,subprocess,sys,uuid,zipfile
from pathlib import Path
from collect_native_worker_status import send,DESTINATIONS
from prepare_worker_runtime_update import scheduled_task_command,task_config,stage
from activate_worker_runtime_update import powershell,validate_old_action,VERIFY

ROLES={
 'desktop':('dc35a511-4fd2-44a8-bc44-982e1ac947ff','7577ffe94870b62a4ea8c87bafb48898ce1e8dda4797227af85105669ca17883','desktop',r'G:\Alfa-Releases\windows-portable\Alfador Desktop-win32-x64',r'G:\Alfa-Releases\.questlog-product-backups\desktop'),
 'ffxiv':('eae780be-d69d-49b8-91da-9d23d1a33e28','7e128cca44ca98626c1d36b75b84f77e24a03527ea30731f288fe41bba55c2f7','ffxiv',r'G:\Alfa-Releases\ffxiv\AlfaXiv',r'G:\Alfa-Releases\.questlog-product-backups\ffxiv'),
 'wow':('520cc8a3-2977-42c7-a9fe-0b65c044bc9d','4b2bf246b05d0d3736e8ff58bcb12e5a9a628743dc18186d1907b377d5dcdf06','wow-forever',r'E:\Program FIles\World of Warcraft\_forever_\Interface\AddOns\Alfador-wow',r'E:\Program FIles\World of Warcraft\_forever_\Interface\.questlog-product-backups\wow-forever')}

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

CONFIGURE=r'''
import json,sys,hashlib
from pathlib import Path
p=Path(sys.argv[1]);product=sys.argv[2];target=Path(sys.argv[3]);storage=Path(sys.argv[4]);c=json.loads(p.read_text());sys.path.insert(0,c['runtime_dir'])
from questlog_executor.recipe_builder import build_product
from questlog_executor.policy import check_config
from questlog_executor.state import canonical,digest
blueprint=build_product(product,target,storage,sys.executable)
c['recipes']=blueprint['recipes'];c['checks'].update(blueprint['checks']);c['required_checks'].update(blueprint['required_checks'])
c['profile']['allowed_actions']=sorted(set(c['profile']['allowed_actions'])|{'install','rollback'})
c['profile']['recipes']={name:digest(spec) for name,spec in c['recipes'].items()};c['profile']['verification_sha256']=None
c['delivery']['max_candidate_bytes']=1024*1024*1024 if product=='desktop' else 256*1024*1024
check_config(c,p);p.write_bytes(canonical(c));(p.parent/'registration.proposed.json').write_bytes(canonical(c['profile']))
'''

PROBE=r'''
import hashlib,json,sys,zipfile
from pathlib import Path
p=Path(sys.argv[1]);c=json.loads(p.read_text());sys.path.insert(0,c['runtime_dir'])
from questlog_executor.rpc import RPC
from questlog_executor.policy import permissions
probe_step='create_inert_fixture';root=Path(sys.argv[2]);root.mkdir(exist_ok=False);target=root/'program';target.mkdir();(target/'old.txt').write_text('public old fixture')
storage=root/'recovery';storage.mkdir();archive=root/'public-install-probe.zip'
from questlog_executor.product_release import inventory,tree_pin
data=b'public inert new program data; never executed'
manifest={'schema':'questlog.product-release.v1','product':'desktop','version':'native-proof-1','expected_tree_sha256':tree_pin(inventory(target)),
 'files':[{'path':'program.txt','sha256':hashlib.sha256(data).hexdigest(),'mode':420}]}
with zipfile.ZipFile(archive,'x') as z:z.writestr('PRODUCT.json',json.dumps(manifest));z.writestr('files/program.txt',data)
probe_step='build_deployment_permissions';fs=permissions(c,[str(root)],True,deployment=True);fs[c['runtime_dir']]='read'
probe_step='initialize_deployment_sandbox';r=RPC(c['codex_binary'],c['codex_sha256'],fs)
try:
 results=[]
 for action in ['install','verify','rollback','verify-rollback']:
  probe_step='command_'+action
  result=r.command([sys.executable,'-I','-B',str(Path(c['runtime_dir'])/'questlog_executor/product_release_entry.py'),action,
    '--artifact',str(archive),'--product','desktop','--target',str(target),'--storage',str(storage)],str(root),seconds=120)
  if result['exitCode']!=0:
   try:reason=json.loads(result['stdout']).get('reason','command_failed')
   except (ValueError,AttributeError):reason='command_failed'
   import re
   if not re.fullmatch('[A-Za-z0-9_-]{1,160}',reason):reason='command_failed'
   raise RuntimeError('native_product_'+action+'_probe_'+reason)
  value=json.loads(result['stdout']);assert value['restart_performed'] is False;results.append({'action':action,'status':value['status']})
 assert (target/'old.txt').read_text()=='public old fixture' and not (target/'program.txt').exists()
finally:r.close()
print(json.dumps({'native_install_verify_rollback_passed':True,'results':results,'live_product_files_changed':False}))
'''

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--runtime-sha256',required=True);args=parser.parse_args()
    if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('normal_tom_windows_terminal_required')
    home=Path(__file__).parent;archive=home/'questlog-worker-runtime-product-install04.zip'
    if sha(archive)!=args.runtime_sha256:raise RuntimeError('exact_installer_runtime_required')
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261121-product-install03';members={};report={'schema':'questlog.product-installers.native-preparation.v1','runtime_sha256':args.runtime_sha256,'roles':{},'product_files_changed':False,'registrations_changed':False,'tasks_changed':False}
    for role,(worker,oldpin,product,targetname,storagename) in ROLES.items():
        step='read_existing_scheduled_worker'
        try:
            action=json.loads(powershell(scheduled_task_command(worker)));oldpath,_,old=task_config(action,worker,{oldpin})
            validate_old_action(action,old,oldpath,oldpin)
            journal=Path(old['state_dir'])/'execution.sqlite3'
            if journal.exists():
                with sqlite3.connect(journal.as_uri()+'?mode=ro',uri=True) as db:
                    row=db.execute("SELECT v FROM state WHERE k='active'").fetchone()
                    if row and json.loads(row[0]) is not None:raise RuntimeError('active_execution_preserved')
            runtime=base/role/'runtime';output=base/role/'config';state=base/role/'state'
            if runtime.exists():raise RuntimeError('existing_installer_preparation_preserved')
            step='stage_inert_runtime';stage(archive,runtime)
            for required in ('scripts/run_questlog_executor.py','contracts/dispatcher.openapi.json',
                             'contracts/receipt.openapi.json','contracts/workflow.openapi.json','contracts/operator.openapi.json'):
                if not (runtime/required).is_file():raise RuntimeError('staged_runtime_incomplete')
            python=Path(old['windowless_python']).with_name('python.exe');target=Path(targetname);storage=Path(storagename)
            # Create only empty parent/recovery directories for the proposed
            # installer. No live program file, launcher, plugin setting or task
            # is modified. The FFXIV fallback is an unloaded release directory.
            target.parent.mkdir(parents=True,exist_ok=True);storage.mkdir(parents=True,exist_ok=True)
            step='prepare_new_profile'
            def run(argv,seconds=180):
                result=subprocess.run(argv,capture_output=True,text=True,timeout=seconds)
                if result.returncode:
                    reason=None
                    for line in result.stdout.splitlines():
                        try:value=json.loads(line)
                        except ValueError:continue
                        if isinstance(value,dict) and re.fullmatch('[A-Za-z0-9_-]{1,160}',str(value.get('reason',''))):reason=value['reason']
                    match=re.search(r'(?m)(?:Halt|RuntimeError|AssertionError): ([A-Za-z0-9_-]{1,180})$',result.stderr)
                    if not reason and match:reason=match[1]
                    raise RuntimeError(reason or 'native_preparation_subprocess_failed_'+str(result.returncode))
                return result
            run([str(python),'-I','-B',str(runtime/'scripts/run_questlog_executor.py'),'upgrade-config',
                '--old-config',str(oldpath),'--old-sha256',oldpin,'--output',str(output),'--state',str(state)])
            run([str(python),'-I','-B','-c',CONFIGURE,str(output/'config.json'),product,str(target),str(storage)])
            newpin=sha(output/'config.json');step='native_standard_sandbox_proof'
            run([str(python),'-I','-B',str(runtime/'scripts/run_questlog_executor.py'),'preflight','--config',str(output/'config.json'),'--sha256',newpin])
            step='native_product_install_and_rollback_probe'
            probe=run([str(python),'-I','-B','-c',PROBE,str(output/'config.json'),str(target.parent/('.questlog-native-install-proof-'+uuid.uuid4().hex))],seconds=300)
            proof=json.loads(probe.stdout);step='durable_thread_resume'
            run([str(python),'-I','-B','-c',VERIFY,str(output/'config.json'),newpin])
            new=json.loads((output/'config.json').read_text())
            for label,path in [('registration',output/'registration.proposed.json'),('proof',state/'native-sandbox-proof.json')]:members[role+'/'+label+'.json']=path.read_bytes()
            report['roles'][role]={'state':'installer_prepared_not_activated','worker_id':worker,'product':product,
                'old_config_sha256':oldpin,'config_path':str(output/'config.json'),'config_sha256':newpin,
                'proof_sha256':sha(state/'native-sandbox-proof.json'),'target':str(target),'recovery_storage':str(storage),
                'native_installation_probe':proof,'durable_thread_resume_verified':True,'recipes':new['profile']['recipes'],
                'required_checks':new['required_checks'],'scheduled_task_path':action['TaskPath'],
                'old_scheduled_executable':action['Execute'],'old_scheduled_executable_sha256':sha(Path(action['Execute'])),
                'old_scheduled_arguments_sha256':hashlib.sha256(action['Arguments'].encode()).hexdigest(),
                'ffxiv_automatic_loading_authorized':False if role=='ffxiv' else None}
        except Exception as error:
            report['roles'][role]={'state':'blocked_preserved','failed_step':step,'reason':str(error) if isinstance(error,RuntimeError) else type(error).__name__}
    members['report.json']=(json.dumps(report,indent=2)+'\n').encode();base.mkdir(parents=True,exist_ok=True)
    bundle=base/('WINDOWS-PRODUCT-INSTALLER-PROOFS-20261121-'+uuid.uuid4().hex+'.zip')
    with zipfile.ZipFile(bundle,'x',zipfile.ZIP_DEFLATED) as z:
        for name,data in members.items():z.writestr(name,data)
    deliveries={team:send(bundle,Path(os.environ['USERPROFILE'])/'.ssh/config',host,destination)
        for team,(host,destination) in DESTINATIONS.items()}
    print(json.dumps({'status':'native_product_installers_prepared','roles':report['roles'],'deliveries':deliveries,'product_files_changed':False,'workers_activated':False}))

if __name__=='__main__':main()
