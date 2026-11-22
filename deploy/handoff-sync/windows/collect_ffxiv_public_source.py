"""Bounded source-only export for the exact registered FFXIV worktree."""
import hashlib
import json
import os
from pathlib import Path
import uuid
import zipfile

from collect_native_worker_status import DESTINATIONS,send
from prepare_current_product_packages import sha

SKIP={'.git','.ssh','.aws','.codex','.vs','.idea','node_modules','packages','bin','obj','__pycache__',
    'artifacts','worker-results','data','logs','captures','recordings','serverhandoffs','site-packages',
    'ref','refint'}


def source_directory(path):
    """Prune environments before traversal, including arbitrarily named venvs."""
    return (not path.name.startswith('.') and path.name.lower() not in SKIP
        and not path.is_symlink() and not getattr(path,'is_junction',lambda:False)()
        and not (path/'pyvenv.cfg').exists()
        and not (path/'Lib/site-packages').is_dir())


def source_file(relative):
    path=Path(relative)
    if path.suffix.lower() in {'.cs','.csproj','.props','.targets','.md','.py','.ps1','.sh'}:return True
    # Export code contracts, synthetic fixtures and the plugin manifest, never
    # arbitrary JSON configuration, accounts, captured observations or saves.
    parts=tuple(p.lower() for p in path.parts)
    return (path.suffix.lower()=='.json' and
        ((parts[:2]==('src','alfa.ffxiv.plugin') and path.name=='Alfa.Ffxiv.Plugin.json')
         or parts[0]=='contracts' or (parts[0]=='tests' and 'fixtures' in parts)))


def collect(spec,output,root_field='worktree'):
    from questlog_executor.product_release import directory
    from questlog_executor.state import regular
    from scripts.security.check_staged_secrets import scan_lines
    config_path=regular(Path(spec['config_path']))
    if sha(config_path)!=spec['config_sha256']:raise RuntimeError('ffxiv_activated_configuration_changed')
    config=json.loads(config_path.read_text())
    if root_field not in ('worktree','repository') or root_field not in spec:
        raise RuntimeError('exact_named_ffxiv_source_root_required')
    if config['profile']['worktree']!=spec['worktree'] or config['profile']['worker_id']!=spec['worker_id']:
        raise RuntimeError('exact_ffxiv_source_identity_required')
    if root_field=='repository' and config['profile'].get('repository')!=spec['repository']:
        raise RuntimeError('exact_named_ffxiv_repository_required')
    root=directory(Path(spec[root_field]))
    report={'schema':'questlog.ffxiv-public-source.v1','worktree':spec['worktree'],'source_root':str(root),
        'source_kind':root_field,'worker_id':spec['worker_id'],
        'source_files':{},'withheld':[],'existing_release_files':[],'files_changed':False,'builds_run':False,'installed':False}
    report['required_package_checks']=config.get('required_checks',{}).get('package',[])
    report['declared_candidate_outputs']=[p for name in report['required_package_checks']
        for p in config.get('checks',{}).get(name,{}).get('artifacts',[])
        if root==Path(p).resolve() or root in Path(p).resolve().parents]
    members={};total=0;visited=0
    for parent,dirs,names in os.walk(root,followlinks=False):
        visited+=1
        if visited>300:raise RuntimeError('bounded_ffxiv_source_directory_limit')
        dirs[:]=sorted(n for n in dirs if source_directory(Path(parent)/n))
        for name in sorted(names):
            path=Path(parent)/name;relative=path.relative_to(root).as_posix()
            if not source_file(relative):continue
            if name.startswith('.') or any(v in name.lower() for v in ('credential','password','secret','private-key','private_key')):continue
            regular(path);before=path.stat()
            if before.st_size>512*1024 or len(members)>=200 or total+before.st_size>8*1024*1024:
                report['withheld'].append({'path':relative,'reason':'bounded_source_export_limit'});continue
            raw=path.read_bytes();after=path.stat()
            if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise RuntimeError('source_changed_during_export')
            try:text=raw.decode('utf-8-sig')
            except UnicodeError:
                report['withheld'].append({'path':relative,'reason':'non_utf8_source_withheld'});continue
            if scan_lines((relative,n,line) for n,line in enumerate(text.splitlines(),1)):
                report['withheld'].append({'path':relative,'reason':'credential_like_source_withheld'});continue
            members['source/'+relative]=raw;total+=len(raw)
            report['source_files'][str(path)]={'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw)}
    # Inventory only known build-output folders; do not execute a DLL or inspect
    # installed plugin locations, AppData configuration, keys, game files or saves.
    for release in (root/'bin/Release',root/'src/Alfa.Ffxiv.Plugin/bin/Release',root/'artifacts'):
        if not release.is_dir():continue
        directory(release);count=0
        for parent,dirs,names in os.walk(release,followlinks=False):
            count+=1
            if count>100:break
            dirs[:]=sorted(n for n in dirs if not n.startswith('.') and n.lower() not in {'obj','ref','refint','site-packages'} and not (Path(parent)/n).is_symlink()
                and not getattr(Path(parent)/n,'is_junction',lambda:False)())
            for name in sorted(names):
                path=Path(parent)/name
                if path.suffix.lower() not in ('.dll','.pdb','.zip','.json') or len(report['existing_release_files'])>=100:continue
                regular(path)
                report['existing_release_files'].append({'path':path.relative_to(root).as_posix(),'bytes':path.stat().st_size,'sha256':sha(path)})
    report['source_bytes']=total
    archive=output/('FFXIV-CURRENT-PUBLIC-SOURCE-20261122-'+uuid.uuid4().hex+'.zip')
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for name,data in members.items():z.writestr(name,data)
        z.writestr('report.json',json.dumps(report,indent=2)+'\n')
    return archive,report


def export(spec,output):
    from questlog_executor.state import Halt
    sources={}
    for field in ('worktree','repository'):
        if field not in spec:continue
        if field=='repository' and Path(spec[field])==Path(spec['worktree']):continue
        try:
            archive,report=collect(spec,output,field)
            deliveries={team:send(archive,Path(os.environ['USERPROFILE'])/'.ssh/config',host,dest)
                for team,(host,dest) in DESTINATIONS.items()}
            sources[field]={'source_files':len(report['source_files']),'withheld':report['withheld'],
                'existing_release_files':report['existing_release_files'],'artifact':archive.name,'sha256':sha(archive),
                'files_changed':False,'builds_run':False,'installed':False,'deliveries':deliveries}
        except (Halt,OSError) as error:
            sources[field]={'state':'blocked_preserved','reason':str(error) if isinstance(error,Halt) else type(error).__name__,'source_root':spec[field]}
    return {'sources':sources,'files_changed':False,'builds_run':False,'installed':False}
