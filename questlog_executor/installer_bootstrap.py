"""One-time owner/root setup for fixed local product installer services.

This does not promote worker registrations, install a product, or restart a
product. Owner approval pins the plan and all helper bytes before this runs.
"""
import argparse,grp,hashlib,json,os,pwd,stat,subprocess,sys,time,zipfile
from pathlib import Path
from .state import Halt,canonical,file_sha,regular,digest
from .transport import decode

MODULES=('__init__.py','state.py','transport.py','operator_command.py','install_authority.py',
         'install_gate.py','install_gate_entry.py','install_gate_adapters.py','questlog_source_install.py')
ROLES={'questlog-source':('server-a','fulldata'),'core':('core','ryven')}
VERSION='20261121-install01'

def paths(product):
    if product not in ROLES:raise Halt('fixed_installer_product_required')
    role,_=ROLES[product];name='questlog-installer-'+role
    return {'name':name,'code':Path('/usr/local/lib/questlog-installer')/VERSION/product,
        'policy':Path('/etc/questlog-installer')/(product+'-'+VERSION+'.json'),
        'state':Path('/var/lib')/name,'socket':Path('/run')/name/'installer.sock',
        'unit':Path('/etc/systemd/system')/(name+'.service')}

def service(product,python,group):
    p=paths(product)
    writes=[str(p['state']),str(p['socket'].parent)]
    if product=='core':writes+=['/srv/alfador-core','/etc/systemd/system','/etc/logrotate.d']
    else:writes+=['/srv/ch-webserver/'+n for n in ('app/questlog_web','app/alfador_ai','app/corvus_gateway',
        'app/admin_operations','questlog_dispatcher','questlog_handoff_reviews','app/runtime_data/ai_research_pins')]
    return ('[Unit]\nDescription=QuestLog exact approved '+product+' installer\nAfter=network-online.target\nWants=network-online.target\n'
        '[Service]\nType=simple\nUser=root\nGroup='+group+'\nUMask=0077\n'
        'ExecStart='+python+' -I -B '+str(p['code']/'questlog_executor/install_gate_entry.py')+' --policy '+str(p['policy'])+'\n'
        'StateDirectory='+p['name']+'\nStateDirectoryMode=0700\nRuntimeDirectory='+p['name']+'\nRuntimeDirectoryMode=0750\n'
        'Restart=no\nNoNewPrivileges=yes\nPrivateTmp=yes\nProtectHome=read-only\nProtectSystem=strict\n'
        +'ReadWritePaths='+' '.join(writes)+'\n[Install]\nWantedBy=multi-user.target\n')

def archive_files(archive,pin):
    archive=regular(archive)
    if archive.stat().st_size>4*1024*1024 or file_sha(archive)!=pin:raise Halt('exact_installer_bundle_required')
    expected={'questlog_executor/'+n for n in MODULES}
    with zipfile.ZipFile(archive) as z:
        names=z.namelist()
        if len(names)!=len(set(names)) or set(names)!=expected|{'MANIFEST.sha256'}:raise Halt('closed_installer_bundle_required')
        if any(i.flag_bits&1 or stat.S_ISLNK(i.external_attr>>16) for i in z.infolist()):raise Halt('regular_installer_modules_required')
        pins={}
        for line in z.read('MANIFEST.sha256').decode().splitlines():
            h,n=line.split('  ',1)
            if n in pins:raise Halt('duplicate_installer_bundle_pin')
            pins[n]=h
        if set(pins)!=expected:raise Halt('complete_installer_module_pins_required')
        files={n:z.read(n) for n in expected}
        for n,raw in files.items():
            if len(raw)>1024*1024 or hashlib.sha256(raw).hexdigest()!=pins[n]:raise Halt('installer_module_hash_mismatch')
            compile(raw,n,'exec')
        return files

def validate_plan(plan,config):
    required={'schema','product','owner_uid','owner_gid','native_config','native_config_sha256','bundle_sha256','python','protected_pins'}
    if set(plan)!=required or plan['schema']!='questlog.product-installer.bootstrap.v1':raise Halt('closed_installer_bootstrap_plan_required')
    product=plan['product'];p=paths(product);owner=pwd.getpwnam(ROLES[product][1])
    if (owner.pw_uid!=plan['owner_uid'] or owner.pw_gid!=plan['owner_gid'] or config['profile']['team'] not in
        ({'server_a'} if product=='questlog-source' else {'core','server_b'})):raise Halt('exact_installer_owner_required')
    recipe=product+'-product-install';spec=config['recipes'].get(recipe)
    if not spec or spec['action']!='install' or len(spec['steps'])!=1:raise Halt('exact_installer_native_recipe_required')
    step=spec['steps'][0]
    if (step.get('transport')!='protected-installer-v1' or step.get('socket')!=str(p['socket'])
        or step.get('product')!=product or step.get('operation')!='install'):raise Halt('exact_installer_transport_required')
    if config['profile']['recipes'].get(recipe)!=digest(spec):raise Halt('installer_recipe_digest_changed')
    required={'/usr/bin/python3.11','/usr/bin/systemctl','/usr/bin/systemd-analyze','/usr/sbin/runuser'}
    if product=='core':required|={'/usr/bin/getfacl','/usr/bin/setfacl','/usr/local/sbin/alfador-promote-release'}
    if plan['python']!='/usr/bin/python3.11' or set(plan['protected_pins'])!=required:raise Halt('complete_fixed_installer_dependencies_required')
    from .operator_command import protected
    protected(plan['python'])
    for name,pin in plan['protected_pins'].items():protected(name,pin)
    return p,owner,recipe

def safe_directory(path,mode=0o755):
    path=Path(path)
    if path.exists():
        from .install_gate import protected_directory
        return protected_directory(path)
    safe_directory(path.parent)
    path.mkdir(mode=mode);os.chown(path,0,0);os.chmod(path,mode)
    return path

def wait_for_socket(path,seconds=15):
    """Type=simple process activation is not socket readiness."""
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        try:info=Path(path).lstat()
        except FileNotFoundError:time.sleep(.1);continue
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o007:
            raise Halt('protected_installer_socket_identity_mismatch')
        return
    raise Halt('protected_installer_startup_timeout')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--plan',required=True,type=Path);parser.add_argument('--plan-sha256',required=True)
    parser.add_argument('--bundle',required=True,type=Path);parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    if file_sha(regular(args.plan))!=args.plan_sha256:raise Halt('owner_pinned_bootstrap_plan_required')
    plan=decode(args.plan.read_bytes());configpath=regular(plan['native_config'])
    if file_sha(configpath)!=plan['native_config_sha256']:raise Halt('prepared_native_configuration_changed')
    config=decode(configpath.read_bytes());files=archive_files(args.bundle,plan['bundle_sha256']);p,owner,recipe=validate_plan(plan,config)
    if any(p[n].exists() or p[n].is_symlink() for n in ('code','policy','unit','state')):raise Halt('existing_installer_setup_preserved')
    if not args.apply:print(json.dumps({'status':'bootstrap_preflight_passed','product':plan['product'],'changes_performed':False}));return
    if os.geteuid()!=0:raise Halt('owner_root_setup_required')
    group=grp.getgrgid(owner.pw_gid).gr_name
    for n,raw in files.items():
        destination=p['code']/n;safe_directory(destination.parent)
        with destination.open('xb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
        os.chown(destination,0,0);os.chmod(destination,0o644)
    policy={'product':plan['product'],'peer_uid':owner.pw_uid,'peer_gid':owner.pw_gid,
        'state_dir':str(p['state']),'socket':str(p['socket']),'worker_profile':config['profile'],'signer':config['signer'],
        'recipe_id':recipe,'recipe_sha256':config['profile']['recipes'][recipe],
        'artifact_roots':[str(Path(config['delivery']['spool'])/'inputs')],'max_archive_bytes':256*1024*1024,
        'protected_pins':plan['protected_pins'],'bundle_pins':{str(p['code']/n):hashlib.sha256(raw).hexdigest() for n,raw in files.items()}}
    safe_directory(p['policy'].parent)
    for destination,raw,mode in [(p['policy'],canonical(policy),0o600),(p['unit'],service(plan['product'],plan['python'],group).encode(),0o644)]:
        with destination.open('xb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
        os.chown(destination,0,0);os.chmod(destination,mode)
    subprocess.run(['/usr/bin/systemd-analyze','verify',str(p['unit'])],check=True)
    subprocess.run(['/usr/bin/systemctl','daemon-reload'],check=True)
    subprocess.run(['/usr/bin/systemctl','enable','--now',p['unit'].name],check=True)
    subprocess.run(['/usr/bin/systemctl','is-active',p['unit'].name],check=True)
    wait_for_socket(p['socket'])
    print(json.dumps({'status':'protected_installer_service_started_native_activation_still_pending','product':plan['product'],
        'plan_sha256':args.plan_sha256,'product_installed':False,'production_services_restarted':False,'tasks_approved':False}))

if __name__=='__main__':main()
