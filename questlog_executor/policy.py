"""Hash-pinned trusted configuration outside all model-writable roots."""
import os
from pathlib import Path
from .state import Halt,digest,file_sha,regular,linklike

DEVELOPMENT={'review','implement','test','package'}
DEPLOYMENT={'install','activate','restart','rollback'}

def within(path,roots):
    path=Path(path).resolve()
    return any(path==Path(root).resolve() or Path(root).resolve() in path.parents for root in roots)

def protected_transport_step(config,step):
    """Preserve a registered install recipe while proving the new transport bytes match."""
    baseline=config.get('protected_transport_baseline_runtime')
    if baseline is None:return step
    from .trusted_installer import MODULES
    paths={str(Path(baseline)/'questlog_executor'/name):name for name in MODULES}
    if not set(step['pins']) & set(paths):return step
    if set(step['pins'])!=set(paths):raise Halt('complete_previous_protected_transport_pins_required')
    translated={}
    for original,name in paths.items():
        current=str(Path(config['runtime_dir'])/'questlog_executor'/name)
        pin=step['pins'][original]
        if file_sha(regular(original))!=pin or file_sha(regular(current))!=pin:
            raise Halt('protected_transport_upgrade_must_preserve_bytes')
        translated[current]=pin
    return {**step,'pins':translated}

def check_config(config,path):
    roots=config['source_roots'];state=Path(config['state_dir']);runtime=Path(path).parent
    if not roots or any(not Path(p).is_absolute() or not Path(p).is_dir() or any(linklike(x) for x in (Path(p),*Path(p).parents)) for p in roots):
        raise Halt('unsafe_source_roots')
    if within(path,roots) or within(state,roots):raise Halt('trusted_state_must_be_outside_source')
    if within(Path(__file__).resolve().parent,roots) or not within(Path(__file__).resolve().parent,[config['runtime_dir']]):
        raise Halt('executor_code_must_be_outside_model_write_roots')
    if within(state,[config['runtime_dir']]) or within(config['runtime_dir'],[state]):raise Halt('runtime_and_private_state_must_be_separate')
    for name,pin in config.get('runtime_manifest',{}).items():
        if not within(name,[config['runtime_dir']]) or file_sha(regular(name))!=pin:raise Halt('executor_runtime_changed')
    if Path(config['profile']['worktree']).resolve() not in [Path(p).resolve() for p in roots]:raise Halt('registered_worktree_not_allowed')
    for group in ('checks','recipes'):
        for name,procedure in config[group].items():
            if group=='recipes':
                for root in procedure['write_roots']:
                    pathroot=Path(root)
                    home=Path(os.environ.get('USERPROFILE') or os.environ.get('HOME',''))
                    if not pathroot.is_absolute() or pathroot.resolve() in (Path(pathroot.anchor),home.resolve()):
                        raise Halt('broad_installation_root_forbidden')
            if group=='checks' and procedure.get('type')=='builtin':
                if procedure.get('check') not in ('binding','artifact','no_tools','terminal_turn','nonempty_final',
                                                   'review_document','review_worktree'):raise Halt('unknown_builtin_check')
                if procedure['check'] in ('review_document','review_worktree') and name!=procedure['check']:
                    raise Halt('review_check_name_mismatch')
                continue
            if not name or not procedure['steps']:raise Halt('empty_procedure')
            for step in procedure['steps']:
                if step.get('transport')=='desktop-reforged-lookup-v1':
                    from .desktop_lookup import CHECK, REQUIRED, validate
                    if group!='checks' or name!=CHECK or len(procedure['steps'])!=1 or set(
                        config['required_checks'].get('test', ()))!=REQUIRED:
                        raise Halt('fixed_desktop_lookup_check_required')
                    validate(config,step)
                    continue
                if step.get('transport')=='protected-installer-v1':
                    from .trusted_installer import validate
                    validate(protected_transport_step(config,step),config['runtime_dir'],recipe=group=='recipes')
                    if group=='recipes' and procedure['action']!='install':raise Halt('protected_recipe_install_only')
                    continue
                if 'transport' in step:raise Halt('unknown_procedure_transport')
                if step.get('public_result') not in (None,'product-installation-v1'):
                    raise Halt('unknown_public_step_result_contract')
                if 'operator' in step:
                    if group!='recipes' or step['operator'] not in ('sudo','terminal'):
                        raise Halt('operator_gate_only_for_registered_deployment')
                    if step['operator']=='sudo':
                        if os.name=='nt' or '{artifact}' in step['argv'] or '{worktree}' in step['argv']:
                            raise Halt('elevated_code_must_be_fixed_not_artifact')
                        # Root executes only reviewed root-owned, non-writable
                        # code. A user-writable pinned hash is not root trust.
                        for name in step['pins']:
                            trusted=regular(name)
                            for parent in (trusted,*trusted.parents):
                                st=parent.stat()
                                if st.st_uid!=0 or st.st_mode & 0o022:
                                    raise Halt('elevated_code_requires_root_protected_paths')
                        helper=config.get('operator_helper',{})
                        if set(helper)!={'path','sha256'} or file_sha(regular(helper['path']))!=helper['sha256']:
                            raise Halt('pinned_root_operator_helper_required')
                if not isinstance(step['argv'],list) or not step['argv'] or any(not isinstance(a,str) for a in step['argv']):raise Halt('argv_required')
                exe=regular(step['argv'][0])
                if within(exe,roots) or str(exe) not in step['pins']:raise Halt('trusted_executable_pin_required')
                if not 1<=step['timeout_seconds']<=300:raise Halt('bounded_step_required')
                for pinned,pin in step['pins'].items():
                    if within(pinned,roots) or file_sha(regular(pinned))!=pin:raise Halt('trusted_step_pin_changed')
                # Scripts run by Python/PowerShell must themselves be pinned,
                # not supplied by a writable checkout or an artifact's text.
                executable_name=exe.name.lower()
                if executable_name in ('sh','bash','cmd.exe','powershell.exe','pwsh.exe'):
                    raise Halt('generic_shell_recipe_forbidden')
                if executable_name.startswith(('python','node')):
                    args=[a for a in step['argv'][1:] if a not in ('-B','-I','-S','-u','--no-warnings')]
                    if not args or args[0] not in step['pins'] and not (group=='recipes' and args[0]=='{artifact}'):
                        raise Halt('pinned_interpreter_script_required')
    if not config.get('required_checks'):raise Halt('required_check_policy_missing')
    for action,names in config['required_checks'].items():
        if not names or any(name not in config['checks'] for name in names):raise Halt('unknown_required_check')
        if action in ('implement','test','package') and not any(config['checks'][name].get('type')!='builtin' for name in names):
            raise Halt('development_requires_independent_commands')
    return config

def permissions(config,roots,write,deployment=False):
    result={':minimal':'read',str(Path(config['codex_binary']).parent):'read'}
    if config.get('windows_root_read'):
        if os.name!='nt':raise Halt('windows_root_read_requires_windows')
        result[':root']='read'
    for root in roots:result[str(Path(root).resolve())]='write' if write else 'read'
    for root in config['source_roots']:
        for name in ('.git','.env','.env.local','.env.production','.aws','.ssh','.codex'):
            protected=Path(root).resolve()/name
            # Codex's Linux backend cannot mask a nonexistent directory as a
            # file. Deny every actual protected entry; do not invent absent
            # paths. Existing keys/state remain denied independently below.
            if protected.exists() or protected.is_symlink():result[str(protected)]='deny'
    home=Path(os.environ.get('USERPROFILE') or os.environ.get('HOME',''))
    denied=[config['state_dir'],config['runtime_dir'],str(home/'.ssh'),str(home/'.codex'),
        *config.get('deployment_denied_paths' if deployment else 'denied_paths',[])]
    for path in denied:
        if any(within(root,[path]) for root in roots):raise Halt('allowed_root_intersects_denied_tree')
        result[str(Path(path).resolve())]='deny'
    return result

def edition_roots(config,task):
    scopes=config.get('editions')
    if not scopes:return config['source_roots']
    prefix=task['instructions'].split('\n',1)[0]
    edition=prefix.removeprefix('Edition: ')
    if prefix!='Edition: '+edition or edition not in scopes:raise Halt('explicit_registered_edition_required')
    roots=scopes[edition]
    if not roots or any(root not in config['source_roots'] for root in roots):raise Halt('foreign_edition_root')
    return roots

def procedure(config,task):
    recipe=config['recipes'].get(task.get('recipe_id'))
    if recipe is None or recipe['action']!=task['action'] or digest(recipe)!=task['recipe_sha256']:
        raise Halt('local_recipe_not_registered_or_changed')
    if config['profile']['recipes'].get(task['recipe_id'])!=task['recipe_sha256']:raise Halt('server_profile_recipe_mismatch')
    if recipe.get('edition') and task['instructions'].split('\n',1)[0]!='Edition: '+recipe['edition']:
        raise Halt('deployment_recipe_edition_mismatch')
    return recipe
