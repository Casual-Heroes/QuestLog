"""Preserve prepared profiles and retry only a fresh inert proof, never a job."""
import argparse,ctypes,hashlib,json,os,re,sqlite3,subprocess,sys,uuid,zipfile
from pathlib import Path
from prepare_product_installers import ROLES,PROBE,sha,VERIFY,powershell,scheduled_task_command,task_config,validate_old_action
from collect_native_worker_status import send,DESTINATIONS

VERIFY_PREPARED=r'''
import sys,json,hashlib
from pathlib import Path
old=json.loads(Path(sys.argv[1]).read_text());p=Path(sys.argv[2]);c=json.loads(p.read_text());sys.path.insert(0,c['runtime_dir'])
from questlog_executor.policy import check_config
from questlog_executor.recipe_builder import build_product
from questlog_executor.state import digest
check_config(c,p)
assert c['source_roots']==old['source_roots'] and c['signer']==old['signer'],'prepared_identity_changed'
for key in ('worker_id','device_id','chat_id','repository','worktree','lock_id','public_key','team'):
 assert c['profile'][key]==old['profile'][key],'prepared_binding_changed'
assert c['profile']['allowed_actions']==sorted(set(old['profile']['allowed_actions'])|{'install','rollback'}),'prepared_actions_changed'
expected=build_product(sys.argv[3],Path(sys.argv[4]),Path(sys.argv[5]),sys.executable)
assert c['recipes']==expected['recipes'],'prepared_recipes_changed'
for k,v in expected['checks'].items():assert c['checks'][k]==v,'prepared_checks_changed'
assert c['profile']['recipes']=={k:digest(v) for k,v in expected['recipes'].items()},'prepared_recipe_pins_changed'
proof=json.loads(Path(c['sandbox_proof']).read_text())
assert proof['status']=='passed' and proof['configuration_sha256']==hashlib.sha256(p.read_bytes()).hexdigest(),'matched_proof_required'
assert proof['command_cancellation_verified'] is True and all(proof['checks'].values()),'native_denial_and_cancellation_required'
print(json.dumps({'configuration_sha256':hashlib.sha256(p.read_bytes()).hexdigest()}))
'''

# The error is a closed code, not raw subprocess stderr or sandbox command output.
WRAPPER=r'''
import json,re,sys
scope={}
try:exec(compile(sys.argv[3],'native-product-probe','exec'),scope)
except Exception as error:
 reason=str(error) if re.fullmatch('[A-Za-z0-9_-]{1,180}',str(error)) else type(error).__name__
 value={'status':'blocked','reason':reason,'probe_step':scope.get('probe_step','probe_initialization'),'exception_type':type(error).__name__}
 if hasattr(error,'code'):value['rpc_code']=error.code
 detail=getattr(error,'detail','')
 value['rpc_categories']=[name for name,text in [('deny_acl','apply deny-read ACLs'),('root_read','requires effective `:root` read access'),('permission_denied','Permission denied'),('access_denied','Access is denied'),('sandbox_exec_failure','sandbox denied exec error')] if text in detail]
 print(json.dumps(value));raise SystemExit(1)
'''

def run(argv,seconds=180):
    result=subprocess.run(argv,capture_output=True,text=True,timeout=seconds)
    values=[]
    for line in result.stdout.splitlines():
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict):values.append(value)
    if result.returncode:
        for value in reversed(values):
            if value.get('status')=='blocked':return None,value
        return None,{'reason':'native_subprocess_failed_'+str(result.returncode)}
    return values[-1] if values else {},None

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--runtime-sha256',required=True);args=parser.parse_args()
    if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('normal_tom_windows_terminal_required')
    archive=Path(__file__).parent/'questlog-worker-runtime-product-install04.zip'
    if sha(archive)!=args.runtime_sha256:raise RuntimeError('exact_prepared_runtime_required')
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261121-product-install03'
    report={'schema':'questlog.product-installers.native-preparation.v2','runtime_sha256':args.runtime_sha256,'roles':{},'product_files_changed':False,'registrations_changed':False,'tasks_changed':False};members={}
    for role,(worker,oldpin,product,target,storage) in ROLES.items():
        step='verify_preserved_profile'
        try:
            action=json.loads(powershell(scheduled_task_command(worker)));oldpath,_,old=task_config(action,worker,{oldpin});validate_old_action(action,old,oldpath,oldpin)
            runtime=base/role/'runtime';config=base/role/'config/config.json';state=base/role/'state'
            for journal in [Path(old['state_dir'])/'execution.sqlite3',state/'execution.sqlite3']:
                if journal.exists():
                    with sqlite3.connect(journal.as_uri()+'?mode=ro',uri=True) as db:
                        row=db.execute("SELECT v FROM state WHERE k='active'").fetchone()
                        if row and json.loads(row[0]) is not None:raise RuntimeError('active_execution_preserved')
            with zipfile.ZipFile(archive) as z:
                for name in z.namelist():
                    if name.startswith('native-runtime/') and (runtime/name.removeprefix('native-runtime/')).read_bytes()!=z.read(name):raise RuntimeError('prepared_runtime_changed')
            python=Path(old['windowless_python']).with_name('python.exe')
            verified,error=run([str(python),'-I','-B','-c',VERIFY_PREPARED,str(oldpath),str(config),product,target,storage])
            if error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,**error};continue
            step='fresh_inert_installation_probe'
            proof,error=run([str(python),'-I','-B','-c',WRAPPER,str(config),str(Path(target).parent/('.questlog-native-install-proof-'+uuid.uuid4().hex)),PROBE],300)
            if error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,**error};continue
            step='durable_thread_resume'
            _,error=run([str(python),'-I','-B','-c',VERIFY,str(config),sha(config)])
            if error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,**error};continue
            c=json.loads(config.read_text())
            for label,path in [('registration',config.parent/'registration.proposed.json'),('proof',state/'native-sandbox-proof.json')]:members[role+'/'+label+'.json']=path.read_bytes()
            report['roles'][role]={'state':'installer_prepared_not_activated','worker_id':worker,'product':product,'old_config_sha256':oldpin,'config_path':str(config),'config_sha256':sha(config),'proof_sha256':sha(state/'native-sandbox-proof.json'),'target':target,'recovery_storage':storage,'native_installation_probe':proof,'durable_thread_resume_verified':True,'recipes':c['profile']['recipes'],'required_checks':c['required_checks'],'scheduled_task_path':action['TaskPath'],'old_scheduled_executable':action['Execute'],'old_scheduled_executable_sha256':sha(Path(action['Execute'])),'old_scheduled_arguments_sha256':hashlib.sha256(action['Arguments'].encode()).hexdigest(),'ffxiv_automatic_loading_authorized':False if role=='ffxiv' else None}
        except Exception as error:report['roles'][role]={'state':'blocked_preserved','failed_step':step,'reason':str(error) if isinstance(error,RuntimeError) else type(error).__name__}
    members['report.json']=(json.dumps(report,indent=2)+'\n').encode();bundle=base/('WINDOWS-PRODUCT-INSTALLER-PROOFS-20261121-'+uuid.uuid4().hex+'.zip')
    with zipfile.ZipFile(bundle,'x',zipfile.ZIP_DEFLATED) as z:
        for name,data in members.items():z.writestr(name,data)
    deliveries={team:send(bundle,Path(os.environ['USERPROFILE'])/'.ssh/config',host,destination) for team,(host,destination) in DESTINATIONS.items()}
    print(json.dumps({**report,'deliveries':deliveries}))

if __name__=='__main__':main()
