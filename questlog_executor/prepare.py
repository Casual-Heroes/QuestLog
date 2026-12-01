"""Prepare an exact local configuration/proposed registration; never install or grant."""
import argparse,json,os,sys
from pathlib import Path
from .state import Halt,canonical,file_sha,regular,digest
from .policy import check_config,DEVELOPMENT,DEPLOYMENT
from .transport import Signer,V1,WF,OP,RECEIPTS

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--role',choices=('core','desktop','ffxiv','wow'),required=True)
    parser.add_argument('--profile',type=Path,required=True)
    parser.add_argument('--binary',type=Path,required=True);parser.add_argument('--binary-sha256',required=True)
    parser.add_argument('--signer',type=Path,required=True);parser.add_argument('--key-format',choices=('pem','dpapi_raw','dpapi_pkcs8'),required=True)
    parser.add_argument('--checks',type=Path,required=True);parser.add_argument('--recipes',type=Path)
    parser.add_argument('--artifacts',type=Path,required=True);parser.add_argument('--state',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--ssh',type=Path,required=True);parser.add_argument('--scp',type=Path,required=True)
    parser.add_argument('--ssh-config',type=Path);parser.add_argument('--deny',action='append',default=[])
    parser.add_argument('--windowless-python',type=Path)
    parser.add_argument('--proposal-target',choices=('core','desktop','ffxiv','wow'),action='append',default=[])
    args=parser.parse_args()
    ids={'core':'da6d9b9b-cf6d-4da4-82f3-fb5b63e19472','desktop':'dc35a511-4fd2-44a8-bc44-982e1ac947ff',
        'ffxiv':'eae780be-d69d-49b8-91da-9d23d1a33e28','wow':'520cc8a3-2977-42c7-a9fe-0b65c044bc9d'}
    profile=json.loads(regular(args.profile).read_text())
    if profile['worker_id']!=ids[args.role]:raise Halt('exact_existing_worker_required')
    if file_sha(regular(args.binary))!=args.binary_sha256:raise Halt('reviewed_binary_changed')
    if args.output.exists():raise Halt('new_configuration_directory_required')
    checks=json.loads(regular(args.checks).read_text());recipes=json.loads(regular(args.recipes).read_text()) if args.recipes else {}
    artifacts=json.loads(regular(args.artifacts).read_text())
    roots=[profile['worktree']];editions=None
    if args.role=='wow':
        forever=Path(profile['worktree']);retail=forever.parent/'Retail'
        if forever.name!='Forever' or not retail.is_dir():raise Halt('verified_wow_worktrees_required')
        roots=[str(forever),str(retail)]
        editions={'Forever':[str(forever)],'Retail':[str(retail)],'Shared':roots}
    wanted=set(checks['required_checks'])|{recipe['action'] for recipe in recipes.values()}
    if not wanted<=DEVELOPMENT|DEPLOYMENT:raise Halt('unsupported_requested_action')
    proposed={**profile,'allowed_actions':sorted(wanted),'recipes':{name:digest(value) for name,value in recipes.items()},'verification_sha256':None}
    role={'core':('Server B / Core','server-b-core'),'desktop':('Windows Desktop','windows-desktop'),
        'ffxiv':('FFXIV add-on','ffxiv-addon'),'wow':('WoW add-on','wow-addon')}[args.role]
    runtime=Path(__file__).resolve().parents[1]
    state=args.state.resolve()
    config={'profile':proposed,'codex_binary':str(args.binary.resolve()),'codex_sha256':args.binary_sha256,
        'probe_python':str(Path(sys.executable).resolve()),'runtime_dir':str(runtime),'state_dir':str(state),
        'private_roots':[str(args.signer.resolve().parent)],'denied_paths':[str(args.signer.resolve().parent),*args.deny],
        'deployment_denied_paths':[str(args.signer.resolve().parent)],'source_roots':roots,'editions':editions,
        'checks':checks['checks'],'required_checks':checks['required_checks'],'recipes':recipes,'artifacts':artifacts,
        'proposal_targets':sorted({profile['worker_id'],*[ids[name] for name in args.proposal_target]}),
        'sandbox_proof':str(state/'native-sandbox-proof.json'),
        'runtime_manifest':{str(path):file_sha(path) for path in [
            *sorted((runtime/'questlog_executor').glob('*.py')),*sorted((runtime/'contracts').glob('*.json')),
            runtime/'scripts/run_questlog_executor.py',runtime/'scripts/supervise_questlog_executor.py']},
        'signer':{'path':str(args.signer.resolve()),'format':args.key_format},
        'contracts':{V1:str(runtime/'contracts/dispatcher.openapi.json'),WF:str(runtime/'contracts/workflow.openapi.json'),
            **({OP:str(runtime/'contracts/operator.openapi.json')} if (runtime/'contracts/operator.openapi.json').exists() else {}),
            **({RECEIPTS:str(runtime/'contracts/receipt.openapi.json')} if (runtime/'contracts/receipt.openapi.json').exists() else {})},
        'delivery':{'ssh':str(args.ssh.resolve()),'ssh_sha256':file_sha(regular(args.ssh.resolve())),
            'scp':str(args.scp.resolve()),'scp_sha256':file_sha(regular(args.scp.resolve())),
            'ssh_config':str(args.ssh_config.resolve()) if args.ssh_config else None,
            'spool':str(state/'outbox'),'host':'fulldata@192.168.1.154' if args.role=='core' else 'chcmty',
            'destination':'/home/fulldata/ServerHandoffs/inbox','publisher':role[0],'recipient':role[1]}}
    if args.role=='core':config['delivery']['peer_local_inbox']='/home/ryven/ServerHandoffs/inbox'
    if os.name=='nt':
        if not args.windowless_python:raise Halt('explicit_installed_pythonw_required_for_silent_worker')
        launcher=regular(args.windowless_python.resolve())
        if not launcher.name.lower().startswith('pythonw') or launcher.suffix.lower()!='.exe':raise Halt('windowless_python_binary_required')
        config['windowless_python']=str(launcher);config['windowless_python_sha256']=file_sha(launcher)
    check_config(config,args.output/'config.json')
    # Verify possession using only this local role's existing key. No export,
    # key generation, server request or registration change is performed.
    signer=Signer(config['signer'],profile['public_key']);signer.sign(b'questlog-native-executor-local-key-check.v1')
    args.output.mkdir(mode=0o700,parents=True,exist_ok=False)
    args.output.joinpath('config.json').write_bytes(canonical(config))
    args.output.joinpath('registration.proposed.json').write_bytes(canonical(proposed))
    print(json.dumps({'status':'configuration_prepared_no_permissions_changed','config':str(args.output/'config.json'),
        'config_sha256':file_sha(args.output/'config.json'),'worker_id':profile['worker_id'],
        'requested_actions':proposed['allowed_actions'],'next':'Run preflight; review actual native proof and exact registration before owner-approved activation.',
        'services_started':False,'registration_changed':False,'key_exported':False}))

if __name__=='__main__':main()
