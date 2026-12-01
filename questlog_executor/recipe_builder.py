"""Produce literal file-only deployment recipes, not shell or service authority."""
import argparse,json,sys
from pathlib import Path
from .state import canonical,file_sha,regular,Halt,digest

def build(target,python):
    target=Path(target);runtime=Path(__file__).resolve().parents[1]
    if not target.is_absolute() or not target.is_dir():raise Halt('existing_literal_target_required')
    python=regular(Path(python).resolve());entry=regular(runtime/'questlog_executor/file_deploy_entry.py')
    def step(action):return {'argv':[str(python),'-I','-B',str(entry),action,'--artifact','{artifact}','--target',str(target)],
        'cwd':str(target),'pins':{str(python):file_sha(python),str(entry):file_sha(entry)},
        'read_roots':[str(runtime)],'timeout_seconds':120}
    return {'recipes':{name:{'action':action,'write_roots':[str(target)],'steps':[step(action)],
        'public_deployment':{'target':str(target),'changes':'Replace only hash-listed files; preserve prior bytes.',
            'restart':'No service or application restart included.','rollback':'Separate approved file rollback, preserving displaced files.'}}
        for name,action in (('verified-file-install','install'),('verified-file-rollback','rollback'))},
        'checks':{'installed_file_bytes':{'steps':[step('verify')]},'rolled_back_file_bytes':{'steps':[step('verify-rollback')]}},
        'required_checks':{'install':['installed_file_bytes'],'rollback':['rolled_back_file_bytes']}}

def build_product(product,target,storage,python):
    """Complete application folders, pinned target/recovery roots, no restart."""
    from .product_release import directory
    target=directory(target,exists=False);directory(target.parent);storage=directory(storage)
    if product not in ('desktop','ffxiv','wow-forever','wow-retail','core'):raise Halt('registered_product_required')
    if target==storage or target in storage.parents or storage in target.parents:raise Halt('separate_product_recovery_root_required')
    python=regular(Path(python).resolve());runtime=Path(__file__).resolve().parents[1]
    entry=regular(runtime/'questlog_executor/product_release_entry.py')
    pins={str(python):file_sha(python),str(entry):file_sha(entry),
        **{str(runtime/'questlog_executor'/name):file_sha(regular(runtime/'questlog_executor'/name))
           for name in ('product_release.py','state.py','file_deploy.py')}}
    def step(action):return {'argv':[str(python),'-I','-B',str(entry),action,'--artifact','{artifact}',
        '--product',product,'--target',str(target),'--storage',str(storage)],'cwd':str(target.parent),
        'pins':pins,'read_roots':[str(runtime)],'timeout_seconds':300,'public_result':'product-installation-v1'}
    return {'recipes':{product+'-'+action:{'action':action,
        **({'edition':'Forever' if product=='wow-forever' else 'Retail'} if product.startswith('wow-') else {}),
        'write_roots':[str(target.parent),str(storage)],'steps':[step(action)],
        'public_deployment':{'target':str(target),'changes':'Install only the complete hash-listed '+product+' program directory; preserve the entire prior program.',
            'restart':'No application/service start, stop, restart or reload. Owner handles restart separately.',
            'rollback':'Separate approved rollback of this exact archive; refuse changed/newer installed bytes and preserve both versions.'}}
        for action in ('install','rollback')},
        'checks':{product+'-installed-bytes':{'steps':[step('verify')]},product+'-rollback-bytes':{'steps':[step('verify-rollback')]}},
        'required_checks':{'install':[product+'-installed-bytes'],'rollback':[product+'-rollback-bytes']}}

def build_protected(product,socket_path,workspace,python):
    """Fixed IPC installer client; it never receives privileged argv or targets."""
    if product not in ('core','questlog-source'):raise Halt('registered_linux_installer_required')
    workspace=Path(workspace);python=regular(Path(python).resolve());runtime=Path(__file__).resolve().parents[1]
    if not workspace.is_absolute() or not workspace.is_dir():raise Halt('literal_installer_client_workspace_required')
    from .trusted_installer import ENDPOINTS,MODULES
    if str(socket_path)!=ENDPOINTS[product]:raise Halt('fixed_protected_installer_endpoint_required')
    pins={str(runtime/'questlog_executor'/name):file_sha(regular(runtime/'questlog_executor'/name)) for name in MODULES}
    def step(action):return {'transport':'protected-installer-v1','product':product,'socket':str(socket_path),
        'operation':action,'cwd':str(workspace),'pins':pins,'timeout_seconds':285,'public_result':'product-installation-v1'}
    target='/srv/alfador-core' if product=='core' else '/srv/ch-webserver'
    return {'recipes':{product+'-product-install':{'action':'install','write_roots':[str(workspace)],'steps':[step('install')],
        'public_deployment':{'target':target,'changes':'Install only the exact approved '+product+' package through its protected typed adapter.',
            'restart':'Owner-only production restart remains separate; this procedure cannot restart a service.',
            'rollback':'Preserve backups/previous release. Restore through a fresh exact approved restoration package; never replay an uncertain install.'}}},
        'checks':{product+'-installed-bytes':{'steps':[step('verify')]}},
        'required_checks':{'install':[product+'-installed-bytes']}}

def main():
    p=argparse.ArgumentParser();p.add_argument('--target',required=True);p.add_argument('--python',default=sys.executable)
    p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    if a.output.exists():raise Halt('new_recipe_output_required')
    value=build(a.target,a.python);a.output.write_bytes(canonical(value))
    print(json.dumps({'status':'file_recipes_prepared_not_registered','output':str(a.output),'sha256':file_sha(a.output),
        'recipe_sha256':{name:digest(recipe) for name,recipe in value['recipes'].items()},'services_changed':False}))

if __name__=='__main__':main()
