"""Snapshot current program bytes for separate site approval; never install."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import zipfile

from collect_native_worker_status import DESTINATIONS,send


def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


NATIVE_READ_PROBE=r'''
import hashlib,json,sys
from pathlib import Path
probe_step='validate_activated_configuration'
p=Path(sys.argv[1]);assert hashlib.sha256(p.read_bytes()).hexdigest()==sys.argv[2]
c=json.loads(p.read_text());sys.path.insert(0,c['runtime_dir'])
from questlog_executor.policy import check_config
from questlog_executor.engine import Engine
probe_step='check_frozen_runtime_and_recipe_pins'
check_config(c,p)
step=c['recipes'][sys.argv[3]]['steps'][0];roots=c['recipes'][sys.argv[3]]['write_roots']
inspector=Path(sys.argv[5]);public_runtime=inspector.parent/'operator-runtime'
probe_step='initialize_registered_installer_permissions'
# Match the registered installer's permissions; the inspector itself only reads.
r=Engine(c,None,None).rpc(roots,True,[*step['pins'],sys.argv[4],*step.get('read_roots',[]),str(inspector),str(public_runtime)],deployment=True)
try:
 probe_step='execute_read_only_inspector'
 result=r.command([sys.executable,'-I','-B',str(inspector),'--artifact',sys.argv[4],'--target',sys.argv[6],'--product',sys.argv[7]],step['cwd'],seconds=120)
 if result['exitCode']!=0:
  try:
   value=json.loads(result['stdout'])
   if value.get('status')=='blocked':print(json.dumps(value));raise SystemExit(1)
  except (ValueError,AttributeError):pass
  raise RuntimeError('native_inspector_nonzero_exit')
 value=json.loads(result['stdout']);assert value['native_candidate_and_baseline_read_verified'] is True
 print(json.dumps(value))
finally:r.close()
'''


READ_PROBE_WRAPPER=r'''
import json,re,sys
code=sys.argv.pop(1);scope={}
try:exec(compile(code,'questlog-read-only-candidate-probe','exec'),scope)
except Exception as error:
 detail=getattr(error,'detail','')
 reason=str(error) if re.fullmatch('[A-Za-z0-9_-]{1,180}',str(error)) else type(error).__name__
 value={'status':'blocked','reason':reason,'probe_step':scope.get('probe_step','probe_initialization'),'exception_type':type(error).__name__}
 if hasattr(error,'code'):value['rpc_code']=error.code
 value['rpc_categories']=[name for name,text in [('deny_acl','apply deny-read ACLs'),('root_read','requires effective `:root` read access'),('permission_denied','Permission denied'),('access_denied','Access is denied'),('sandbox_exec_failure','sandbox denied exec error')] if text in detail]
 if detail:
  summary=detail.splitlines()[0][:320]
  if any(word in summary.lower() for word in ('authorization','bearer','password','secret','api_key','"filesystem"','filesystem=','"environment"','environment=','"headers"','headers=')):
   summary='SDK detail withheld; structured categories retained'
  else:
   summary=re.sub(r'[A-Za-z]:[\\/][^\s\"\x27]+','<path>',summary)
   summary=re.sub(r'https?://\S+','<url>',summary)
   summary=re.sub(r'[A-Za-z0-9_-]{32,}','<identifier>',summary)
  value['rpc_summary']=summary
 print(json.dumps(value));raise SystemExit(1)
'''


class NativeReadFailure(RuntimeError):
    def __init__(self,diagnostic):
        super().__init__('native_read_only_candidate_probe_failed')
        self.diagnostic=diagnostic


def probe_native(spec,config,candidate):
    inspector=Path(__file__).parent/'inspect_current_product_candidate.py'
    command=[str(Path(config['windowless_python']).with_name('python.exe')),'-I','-B','-c',READ_PROBE_WRAPPER,NATIVE_READ_PROBE,
        spec['config_path'],spec['config_sha256'],spec['product']+'-install',str(candidate),
        str(inspector),spec['target'],spec['product']]
    result=subprocess.run(command,capture_output=True,text=True,timeout=150)
    if result.returncode:
        for line in reversed(result.stdout.splitlines()):
            try:value=json.loads(line)
            except ValueError:continue
            if isinstance(value,dict) and value.get('status')=='blocked':raise NativeReadFailure(value)
        raise NativeReadFailure({'status':'blocked','reason':'native_subprocess_failed_'+str(result.returncode)})
    value=json.loads(result.stdout.strip().splitlines()[-1])
    if value.get('native_candidate_and_baseline_read_verified') is not True:
        raise RuntimeError('native_read_only_candidate_probe_unverified')
    return value


def register_artifact_lookup(config,candidate,pin):
    from questlog_executor.state import Halt,Journal,regular
    path=regular(Path(config['state_dir'])/'execution.sqlite3')
    journal=Journal(path)
    try:
        deadline=time.monotonic()+20
        while True:
            try:
                with journal.exclusive():
                    if journal.get('active') is not None:raise RuntimeError('active_worker_journal_preserved')
                    key='artifact:'+pin;prior=journal.get(key)
                    if prior not in (None,str(candidate)):raise RuntimeError('existing_artifact_lookup_preserved')
                    if pin in config.get('artifacts',{}):raise RuntimeError('existing_configured_artifact_preserved')
                    journal.put(key,str(candidate))
                return
            except Halt as error:
                if str(error)!='worker_journal_busy' or time.monotonic()>=deadline:raise
                time.sleep(.25)
    finally:journal.close()


def prepare_one(role,spec,output,existing_archive=None):
    from questlog_executor.product_package import build
    from questlog_executor.product_release import directory,inventory,tree_pin,describe
    from questlog_executor.state import canonical
    config_path=Path(spec['config_path'])
    if sha(config_path)!=spec['config_sha256']:raise RuntimeError('activated_configuration_changed')
    config=json.loads(config_path.read_text())
    if config['profile']['worker_id']!=spec['worker_id'] or config['profile']['recipes']!=spec['recipes']:
        raise RuntimeError('activated_worker_or_recipes_changed')
    target=directory(Path(spec['target']),exists=False)
    if not target.exists():
        return {'state':'no_installed_program_at_registered_target','product':spec['product'],
            'target':str(target),'source_worktree':config['profile']['worktree'],
            'reason':'A complete tested release is required; no existing installation is available to snapshot.',
            'installed':False},[]
    version='current-'+role+'-20261122-acceptance01'
    if existing_archive is None:
        files=inventory(target)
        total=sum((target/name).stat().st_size for name in files)
        if shutil.disk_usage(output).free<total+256*1024*1024:
            raise RuntimeError('insufficient_candidate_disk_space')
        temporary=output/(role+'-complete-current.zip')
        result=build(target,target,spec['product'],version,temporary)
    else:
        from questlog_executor.state import regular
        temporary=regular(Path(existing_archive))
        if temporary!=output/(role+'-complete-current.zip'):raise RuntimeError('exact_preserved_candidate_required')
        result={'artifact_sha256':sha(temporary)}
    manifest,_=describe(temporary,spec['product'])
    if manifest['version']!=version:raise RuntimeError('preserved_candidate_version_changed')
    expected={v['path']:v['sha256'] for v in manifest['files']}
    if existing_archive is not None:
        with zipfile.ZipFile(temporary) as z:
            for name,expected_pin in expected.items():
                with z.open('files/'+name) as stream:
                    digest=hashlib.sha256()
                    while block:=stream.read(1048576):digest.update(block)
                if digest.hexdigest()!=expected_pin:raise RuntimeError('preserved_candidate_payload_changed')
    if tree_pin(expected)!=manifest['expected_tree_sha256'] or inventory(target)!=expected:
        raise RuntimeError('current_program_changed_during_snapshot')
    if temporary.stat().st_size>config['delivery'].get('max_candidate_bytes',32*1024*1024):
        raise RuntimeError('candidate_exceeds_activated_delivery_limit')
    pin=result['artifact_sha256'];name='executor-candidate-'+pin[:24]+'.zip';candidate=output/name
    if candidate.exists():
        if candidate.is_symlink() or sha(candidate)!=pin:raise RuntimeError('existing_candidate_preserved')
    else:os.link(temporary,candidate)
    # Sandbox inputs cannot live inside denied private worker state. Prove the
    # real Engine can read this exact public candidate and baseline before
    # registering only its existing artifact lookup key (never execution state).
    protected=[config['state_dir'],*config.get('private_roots',[]),*config.get('denied_paths',[]),*config.get('deployment_denied_paths',[])]
    if any(Path(p).resolve()==candidate.resolve() or Path(p).resolve() in candidate.resolve().parents for p in protected):
        raise RuntimeError('candidate_must_remain_outside_private_worker_state')
    native_read=probe_native(spec,config,candidate)
    register_artifact_lookup(config,candidate,pin)
    description={'schema':'questlog.handoff-review-description.v1','artifact_sha256':pin,
        'handoff_id':'windows-current-'+role+'-20261122-'+pin[:16],
        'title':role+' installer acceptance — exact current program bytes',
        'summary':'Complete snapshot of the current '+role+' program for a separate exact site-approved installation acceptance. Candidate bytes match the observed complete installed tree. No feature changes and no automatic application restart.',
        'publisher':'Windows owner / Tom; QuestLog native package preparation',
        'recipients':[{'desktop':'windows-desktop','ffxiv':'ffxiv-addon','wow':'wow-addon'}[role]],
        'kind':'action_request','requested_action':'install','target':{'desktop':'desktop','ffxiv':'addon','wow':'addon'}[role],
        'install_location':str(target),'changes':['Reinstall the complete hash-listed program with byte-identical current files. Preserve the old directory for rollback.','Separate site approval and matching registered procedure required. No execution on receipt.'],
        'prerequisites':['Current installed tree SHA256 '+manifest['expected_tree_sha256']+'.',
            'Exact installer configuration SHA256 '+spec['config_sha256']+'.',
            'Owner closes Desktop before installation; installer must never kill or restart an application.' if role=='desktop' else 'No game settings, saves, observation controls or automatic game reload.'],
        'restart_impact':'Owner-only application restart or game reload remains separate. Installer starts/stops no applications.',
        'rollback':'Preserve the complete prior program and task journals. A changed baseline or uncertain result stops execution. Separate exact site approval is required for rollback; never replay an uncertain installation.',
        'reported_status':'complete_current_bytes_packaged_not_installed','related':[],
        'proposed_command':('Edition: Forever\n' if role=='wow' else '')+
            'Install only artifact '+pin+' at '+str(target)+' using registered '+spec['product']+'-install, with '+spec['product']+'-installed-bytes. Validate the exact live site approval and complete baseline before writes; preserve prior program and return signed results. No process stop/start, restart, game reload or other target.'}
    descriptor=output/(name+'.review.json');body=canonical(description)
    if descriptor.exists():
        if descriptor.read_bytes()!=body:raise RuntimeError('existing_candidate_description_preserved')
    else:
        with descriptor.open('xb') as stream:stream.write(body)
    return {'state':'complete_current_program_packaged_not_installed','worker_id':spec['worker_id'],
        'product':spec['product'],'target':str(target),'version':version,'artifact':name,'artifact_sha256':pin,
        'artifact_bytes':candidate.stat().st_size,'files':len(expected),'expected_tree_sha256':manifest['expected_tree_sha256'],
        'config_sha256':spec['config_sha256'],'proof_sha256':spec['proof_sha256'],'recipes':spec['recipes'],
        'installed':False,'candidate_cached_locally':True,'native_read_only_probe':native_read,
        'artifact_lookup_registered':True,'execution_state_changed':False},[descriptor,candidate]


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--plan-sha256',required=True);args=parser.parse_args()
    if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('normal_tom_windows_terminal_required')
    home=Path(__file__).parent;planfile=home/'current-program-plan01.json'
    if sha(planfile)!=args.plan_sha256:raise RuntimeError('exact_current_program_plan_required')
    plan=json.loads(planfile.read_text())
    if set(plan['roles'])!={'desktop','ffxiv','wow'}:raise RuntimeError('exact_three_registered_roles_required')
    for name,pin in plan['files'].items():
        if sha(home/name)!=pin:raise RuntimeError('operator_package_changed')
    sys.path.insert(0,str(home/'operator-runtime'))
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogProductCandidates/20261122-current01'
    if base.exists():raise RuntimeError('existing_current_program_preparation_preserved')
    base.mkdir(parents=True)
    report={'schema':'questlog.current-product-packages.v1','roles':{},'product_files_changed':False,
        'registrations_changed':False,'tasks_changed':False,'installed':False}
    for role,spec in plan['roles'].items():
        print('Packaging current '+role+' program; applications and worker configuration stay untouched.',flush=True)
        try:
            folder=base/role;folder.mkdir()
            result,files=prepare_one(role,spec,folder)
            result['deliveries']={}
            for team,(host,dest) in DESTINATIONS.items():
                result['deliveries'][team]=[send(p,Path(os.environ['USERPROFILE'])/'.ssh/config',host,dest,transfer_timeout=300) for p in files]
            report['roles'][role]=result
        except Exception as error:
            from questlog_executor.state import Halt
            report['roles'][role]={'state':'blocked_preserved','reason':str(error) if isinstance(error,(RuntimeError,Halt)) else type(error).__name__,'installed':False}
            if isinstance(error,NativeReadFailure):report['roles'][role]['native_read_diagnostic']=error.diagnostic
    path=base/('WINDOWS-CURRENT-PRODUCT-PACKAGES-20261122-'+uuid.uuid4().hex+'.json')
    path.write_text(json.dumps(report,indent=2)+'\n')
    report['deliveries']={team:send(path,Path(os.environ['USERPROFILE'])/'.ssh/config',host,dest) for team,(host,dest) in DESTINATIONS.items()}
    print(json.dumps(report))


if __name__=='__main__':main()
