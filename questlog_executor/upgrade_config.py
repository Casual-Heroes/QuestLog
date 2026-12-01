"""Carry an exact existing configuration into a new runtime; no grant/install."""
import argparse,copy,json,sqlite3,sys,subprocess
from pathlib import Path
from .state import Halt,regular,file_sha,canonical,digest
from .policy import check_config,within

def carry_artifacts(original,upgraded,previous,runtime):
    """Carry only hash-bound input data, never keys or an execution journal."""
    for pin,name in original.get('artifacts',{}).items():
        source=regular(name)
        if file_sha(source)!=pin:raise Halt('previous_input_artifact_changed')
        target=Path(upgraded['artifacts'][pin])
        if not within(source,[previous]):
            if target!=source:raise Halt('external_artifact_cannot_be_relocated')
            continue
        if not within(target,[runtime]) or within(target,[runtime/'questlog_executor',runtime/'scripts',runtime/'contracts']):
            raise Halt('input_artifact_cannot_overwrite_executor_code')
        if target.exists():
            if file_sha(regular(target))!=pin:raise Halt('new_input_artifact_collision')
            continue
        if any(path.is_symlink() for path in (target,*target.parents)):raise Halt('linked_input_artifact_target')
        target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write(source.read_bytes())
        if file_sha(regular(target))!=pin:raise Halt('input_artifact_copy_changed')

def carry_pinned_inputs(original,upgraded,previous,runtime):
    """Carry missing role-specific pinned check inputs, never runner code."""
    for group in ('checks','recipes'):
        for name,spec in original[group].items():
            old_steps=spec.get('steps',[]);new_steps=upgraded[group][name].get('steps',[])
            if len(old_steps)!=len(new_steps):raise Halt('upgrade_step_shape_changed')
            for old_step,new_step in zip(old_steps,new_steps):
                for old_name,pin in old_step['pins'].items():
                    source=regular(old_name)
                    if not within(source,[previous]):continue
                    target=runtime/source.relative_to(previous)
                    if str(target) not in new_step['pins']:raise Halt('upgrade_pin_remap_changed')
                    if target.exists():continue
                    if file_sha(source)!=pin:raise Halt('previous_pinned_input_changed')
                    if within(target,[runtime/'questlog_executor',runtime/'scripts',runtime/'contracts']):
                        raise Halt('pinned_input_cannot_overwrite_executor_code')
                    if any(path.is_symlink() for path in (target,*target.parents)):raise Halt('linked_pinned_input_target')
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with target.open('xb') as stream:stream.write(source.read_bytes())
                    if file_sha(regular(target))!=pin:raise Halt('pinned_input_copy_changed')

def refresh_runtime_pins(original,upgraded,previous,runtime):
    """Materialize legitimate role inputs before hashing remapped runtime pins."""
    carry_pinned_inputs(original,upgraded,previous,runtime)
    for group in ('checks','recipes'):
        for spec in upgraded[group].values():
            for step in spec.get('steps',[]):
                for name in step['pins']:
                    if within(name,[runtime]):step['pins'][name]=file_sha(regular(name))

def upgrade(old,old_pin,output,state,windows_root_read=False,document_review=None):
    old=regular(old)
    if file_sha(old)!=old_pin:raise Halt('original_configuration_changed')
    config=json.loads(old.read_text());previous=Path(config['runtime_dir']);runtime=Path(__file__).resolve().parents[1]
    if previous.resolve()==runtime:raise Halt('new_runtime_directory_required')
    if output.exists() or state.exists():raise Halt('new_config_and_state_directories_required')
    for name,pin in config.get('runtime_manifest',{}).items():
        if file_sha(regular(name))!=pin:raise Halt('previous_runtime_changed')
    journal=Path(config['state_dir'])/'execution.sqlite3'
    if journal.exists():
        connection=sqlite3.connect(journal.as_uri()+'?mode=ro',uri=True)
        try:
            row=connection.execute("SELECT v FROM state WHERE k='active'").fetchone()
            if row and json.loads(row[0]) is not None:raise Halt('original_execution_requires_reconciliation')
        finally:connection.close()
    def remap(value):
        if isinstance(value,dict):return {remap(k):remap(v) for k,v in value.items()}
        if isinstance(value,list):return [remap(v) for v in value]
        if isinstance(value,str) and (value==str(previous) or value.startswith(str(previous)+str(Path('/').anchor))):
            # Native platform separators are enforced by pathlib below.
            return str(runtime/Path(value).relative_to(previous))
        if isinstance(value,str) and value.startswith(str(previous)+__import__('os').sep):
            return str(runtime/Path(value).relative_to(previous))
        return value
    upgraded=remap(copy.deepcopy(config));upgraded.pop('_sha256',None)
    if windows_root_read:
        if __import__('os').name!='nt':raise Halt('windows_root_read_requires_windows')
        upgraded['windows_root_read']=True
    upgraded['runtime_dir']=str(runtime);upgraded['state_dir']=str(state.resolve())
    upgraded['sandbox_proof']=str(state.resolve()/'native-sandbox-proof.json')
    protected_installer = any(
        step.get('transport') == 'protected-installer-v1'
        for recipe in config['recipes'].values()
        for step in recipe.get('steps', [])
    )
    if protected_installer:
        # The root-owned installer pins this spool's inputs directory.
        upgraded['delivery']['spool'] = config['delivery']['spool']
    else:
        upgraded['delivery']['spool'] = str(state.resolve() / 'outbox')
    operator_contract=runtime/'contracts/operator.openapi.json'
    if operator_contract.exists():
        upgraded['contracts']['questlog.dispatcher.operator.v1']=str(operator_contract)
    receipt_contract=runtime/'contracts/receipt.openapi.json'
    if receipt_contract.exists():upgraded['contracts']['questlog.dispatcher.receipts.v1']=str(receipt_contract)
    if document_review:
        if (document_review not in ('document','worktree') or not receipt_contract.is_file()
                or 'review' not in upgraded['profile']['allowed_actions']):
            raise Halt('existing_review_and_signed_receipt_support_required')
        review_checks=['review_document','no_tools']
        if document_review=='worktree':review_checks.append('review_worktree')
        for check in review_checks:
            if check in upgraded['checks'] and upgraded['checks'][check]!={'type':'builtin','check':check}:
                raise Halt('document_review_builtin_check_conflict')
            upgraded['checks'][check]={'type':'builtin','check':check}
    for key in ('denied_paths','deployment_denied_paths'):
        upgraded[key]=list(dict.fromkeys([*upgraded.get(key,[]),config['state_dir']]))
    refresh_runtime_pins(config,upgraded,previous,runtime)
    if document_review:
        for group in ('checks','recipes'):
            for name,spec in config[group].items():
                for index,step in enumerate(spec.get('steps',[])):
                    if step.get('transport')=='protected-installer-v1':
                        upgraded['protected_transport_baseline_runtime']=config.get(
                            'protected_transport_baseline_runtime',str(previous))
                        upgraded[group][name]['steps'][index]=copy.deepcopy(step)
    upgraded['profile']['recipes']={name:digest(spec) for name,spec in upgraded['recipes'].items()}
    if document_review and upgraded['profile']['recipes']!=config['profile']['recipes']:
        raise Halt('document_review_upgrade_cannot_change_install_recipes')
    upgraded['profile']['verification_sha256']=None
    runtime_files={Path(path) for path in upgraded.get('runtime_manifest',{})} if document_review else set()
    runtime_files.update([*(runtime/'questlog_executor').glob('*.py'),*(runtime/'contracts').glob('*.json'),
        runtime/'scripts/run_questlog_executor.py',runtime/'scripts/supervise_questlog_executor.py'])
    if any(not within(path,[runtime]) for path in runtime_files):
        raise Halt('upgraded_runtime_inventory_outside_runtime')
    upgraded['runtime_manifest']={str(path):file_sha(regular(path)) for path in sorted(runtime_files)}
    if upgraded['signer']!=config['signer']:raise Halt('upgrade_cannot_relocate_signer')
    carry_artifacts(config,upgraded,previous,runtime)
    check_config(upgraded,output/'config.json')
    output.mkdir(mode=0o700,parents=True,exist_ok=False);state.mkdir(mode=0o700,parents=True,exist_ok=False)
    (output/'config.json').write_bytes(canonical(upgraded))
    (output/'registration.proposed.json').write_bytes(canonical(upgraded['profile']))
    return {'status':'new_configuration_prepared_old_evidence_preserved','config':str(output/'config.json'),
        'config_sha256':file_sha(output/'config.json'),'worker_id':upgraded['profile']['worker_id'],
        'services_changed':False,'registration_changed':False,'signer_unchanged':True}

def main():
    p=argparse.ArgumentParser();p.add_argument('--old-config',required=True,type=Path);p.add_argument('--old-sha256',required=True)
    p.add_argument('--output',required=True,type=Path);p.add_argument('--state',required=True,type=Path);p.add_argument('--preflight',action='store_true')
    p.add_argument('--windows-root-read',action='store_true',help='Explicitly approved Windows baseline read profile; retains all denies.')
    p.add_argument('--document-review',choices=('document','worktree'))
    a=p.parse_args();value=upgrade(a.old_config,a.old_sha256,a.output,a.state,a.windows_root_read,a.document_review);print(json.dumps(value),flush=True)
    if a.preflight:
        subprocess.run([sys.executable,'-I','-B',str(Path(__file__).resolve().parents[1]/'scripts/run_questlog_executor.py'),
            'preflight','--config',value['config'],'--sha256',value['config_sha256']],check=True)

if __name__=='__main__':main()
