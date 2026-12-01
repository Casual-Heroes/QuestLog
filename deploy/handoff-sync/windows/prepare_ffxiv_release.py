"""Build the pinned FFXIV 0.2.2 source offline; package for separate site approval."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

from collect_native_worker_status import DESTINATIONS,send
from prepare_current_product_packages import sha,probe_native,register_artifact_lookup,NativeReadFailure

PRODUCTION_PIPE='public const string Name = "alfador.ffxiv.observations.v2";'


def isolate_test_pipe(source,identity):
    if not re.fullmatch('[a-f0-9]{32}',identity):raise RuntimeError('test_pipe_identity_required')
    if source.count(PRODUCTION_PIPE)!=1:raise RuntimeError('reviewed_test_transport_source_changed')
    return source.replace(PRODUCTION_PIPE,'public const string Name = "questlog.ffxiv.fixture.'+identity+'";')


def checked_source(home,plan):
    files=plan['source_files']
    for relative,pin in files.items():
        path=home/'source'/relative
        if path.is_symlink() or not path.is_file() or sha(path)!=pin:raise RuntimeError('reviewed_ffxiv_source_changed')
    return files


def dotnet_environment(base,sdk):
    # Do not inherit NuGet credentials, proxy settings, tokens or MSBuild overrides.
    # NuGet's ConfigurationDefaults initializes machine paths even with an
    # explicit feed-free NuGet.Config. These are OS directories, not secrets.
    env={k:os.environ[k] for k in ('SystemRoot','WINDIR','COMSPEC','SystemDrive',
        'ProgramFiles','ProgramFiles(x86)','ProgramW6432','ProgramData','ALLUSERSPROFILE',
        'CommonProgramFiles','CommonProgramFiles(x86)','CommonProgramW6432') if k in os.environ}
    for name in ('home','temp','packages'):(base/name).mkdir(exist_ok=True)
    env.update({'PATH':str(sdk.parent)+os.pathsep+str(Path(os.environ.get('SystemRoot','C:/Windows'))/'System32'),
        'USERPROFILE':str(base/'home'),'APPDATA':str(base/'home/AppData/Roaming'),
        'LOCALAPPDATA':str(base/'home/AppData/Local'),'TEMP':str(base/'temp'),'TMP':str(base/'temp'),
        'DOTNET_CLI_HOME':str(base/'home'),'DOTNET_ROOT':str(sdk.parent),
        'DOTNET_SKIP_FIRST_TIME_EXPERIENCE':'1','DOTNET_CLI_TELEMETRY_OPTOUT':'1','DOTNET_NOLOGO':'1',
        'DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE':'true','DOTNET_GENERATE_ASPNET_CERTIFICATE':'false',
        'DOTNET_ADD_GLOBAL_TOOLS_TO_PATH':'false','MSBUILDDISABLENODEREUSE':'1',
        'NUGET_PACKAGES':str(base/'packages'),'NUGET_XMLDOC_MODE':'skip'})
    return env


def run_dotnet(sdk,args,cwd,env,log,seconds=180):
    # Never invoke a shell, PowerShell expression, received script or solution hook.
    with log.open('xb') as output:
        value=subprocess.run([str(sdk),*args],cwd=cwd,env=env,stdin=subprocess.DEVNULL,
            stdout=output,stderr=subprocess.STDOUT,timeout=seconds)
    if value.returncode:raise RuntimeError('offline_dotnet_'+log.stem+'_failed_'+str(value.returncode))
    return log.read_text(encoding='utf-8-sig',errors='replace')


def prepare(home,plan,base):
    from questlog_executor.product_release import directory,inventory,tree_pin
    from questlog_executor.product_package import build
    from questlog_executor.state import regular,canonical
    from scripts.security.check_staged_secrets import scan_lines
    spec=plan['ffxiv'];path=regular(Path(spec['config_path']))
    if sha(path)!=spec['config_sha256']:raise RuntimeError('activated_ffxiv_configuration_changed')
    config=json.loads(path.read_text())
    if config['profile']['worker_id']!=spec['worker_id'] or config['profile']['recipes']!=spec['recipes']:
        raise RuntimeError('activated_ffxiv_identity_or_recipe_changed')
    if config['profile']['repository']!=plan['repository']:raise RuntimeError('exact_ffxiv_repository_required')
    target=directory(Path(spec['target']),exists=False)
    directory(target.parent)
    if target.exists():raise RuntimeError('unloaded_ffxiv_target_must_be_absent')
    source_files=checked_source(home,plan);original=directory(Path(plan['repository']))
    for relative,pin in source_files.items():
        if sha(regular(original/relative))!=pin:raise RuntimeError('current_ffxiv_source_drift')
    sdk=regular(Path(os.environ['ProgramFiles'])/'dotnet/dotnet.exe');sdk_pin=sha(sdk)
    libraries=directory(Path(os.environ['APPDATA'])/'XIVLauncher/addon/Hooks/dev')
    library_pins={name:sha(regular(libraries/name)) for name in
        ('Dalamud.dll','Dalamud.Bindings.ImGui.dll','Lumina.dll','Lumina.Excel.dll')}
    production=base/'production';tests=base/'tests';production.mkdir();tests.mkdir()
    for relative in source_files:
        for root in (production,tests):
            p=root/relative;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(home/'source'/relative,p)
    # These two non-code resources were not in the source-only export. Read only
    # their exact project paths; never use the existing output DLLs as a release.
    resource_pins={}
    for relative,limit in [('Alfa.Ffxiv.slnx',65536),('src/Alfa.Ffxiv.Plugin/images/icon.png',2*1024*1024)]:
        p=regular(original/relative)
        if p.stat().st_size>limit:raise RuntimeError('ffxiv_resource_size_limit')
        raw=p.read_bytes();resource_pins[relative]=hashlib.sha256(raw).hexdigest()
        if relative.endswith('.png'):
            if len(raw)<24 or raw[:8]!=b'\x89PNG\r\n\x1a\n':raise RuntimeError('plugin_icon_png_required')
            width=int.from_bytes(raw[16:20],'big');height=int.from_bytes(raw[20:24],'big')
            if width!=height or not 64<=width<=512:raise RuntimeError('plugin_icon_dimensions_invalid')
        elif scan_lines((relative,n,line) for n,line in enumerate(raw.decode('utf-8-sig').splitlines(),1)):
            raise RuntimeError('source_resource_secret_scan_failed')
        for root in (production,tests):
            p=root/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
    test_pipe=tests/'src/Alfa.Ffxiv.Observations/LocalObservationPipe.cs'
    test_pipe_before=sha(test_pipe)
    test_pipe.write_text(isolate_test_pipe(test_pipe.read_text(encoding='utf-8-sig'),uuid.uuid4().hex),encoding='utf-8')
    test_pipe_after=sha(test_pipe)
    nuget=base/'NuGet.Config';nuget.write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    env=dotnet_environment(base,sdk)
    version=run_dotnet(sdk,['--version'],base,env,base/'sdk-version.log').strip()
    if not re.fullmatch(r'10\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?',version):raise RuntimeError('existing_dotnet_10_sdk_required')
    for root,project,label in [(tests,'tests/Alfa.Ffxiv.Tests/Alfa.Ffxiv.Tests.csproj','synthetic'),
        (production,'src/Alfa.Ffxiv.Plugin/Alfa.Ffxiv.Plugin.csproj','plugin')]:
        run_dotnet(sdk,['restore',project,'--configfile',str(nuget)],root,env,base/(label+'-restore.log'))
        run_dotnet(sdk,['build',project,'--no-restore','--configuration','Release','--disable-build-servers',
            '-p:UseSharedCompilation=false','-p:ContinuousIntegrationBuild=true',
            '-p:DalamudLibPath='+str(libraries)+os.sep],root,env,base/(label+'-build.log'))
    test_dll=regular(tests/'tests/Alfa.Ffxiv.Tests/bin/Release/net10.0/Alfa.Ffxiv.Tests.dll')
    output=run_dotnet(sdk,[str(test_dll)],tests,env,base/'synthetic-execution.log',seconds=45)
    checks=re.search(r'FFXIV_CONTRACTS_OK: (\d+) total checks including (\d+) portable codec fixtures\.',output)
    if not checks or 'FFXIV_OBSERVATIONS_OK:' not in output:raise RuntimeError('synthetic_completion_evidence_missing')
    for relative,pin in {**source_files,**resource_pins}.items():
        if sha(production/relative)!=pin:raise RuntimeError('production_source_changed_during_build')
    if sha(sdk)!=sdk_pin or any(sha(libraries/n)!=pin for n,pin in library_pins.items()):
        raise RuntimeError('local_build_dependencies_changed')
    release=directory(production/'src/Alfa.Ffxiv.Plugin/bin/Release/net10.0-windows')
    files=inventory(release)
    required={'Alfa.Ffxiv.Plugin.dll','Alfa.Ffxiv.Plugin.json','Alfa.Ffxiv.Observations.dll','images/icon.png'}
    if not required<=set(files):raise RuntimeError('complete_ffxiv_plugin_output_required')
    if any(not (n.startswith(('Alfa.Ffxiv.Plugin.','Alfa.Ffxiv.Observations.')) or n=='images/icon.png') for n in files):
        raise RuntimeError('unexpected_or_host_dependency_output')
    manifest=json.loads((release/'Alfa.Ffxiv.Plugin.json').read_text())
    if manifest['AssemblyVersion']!='0.2.2.0' or manifest['DalamudApiLevel']!=15 or manifest['InternalName']!='Alfa.Ffxiv.Plugin':
        raise RuntimeError('reviewed_ffxiv_manifest_identity_changed')
    package=base/'ffxiv-complete-release.zip';prepared=build(release,target,'ffxiv','0.2.2-20261122-candidate01',package)
    if package.stat().st_size>config['delivery'].get('max_candidate_bytes',32*1024*1024):raise RuntimeError('native_delivery_limit')
    pin=prepared['artifact_sha256'];candidate=base/('executor-candidate-'+pin[:24]+'.zip');os.link(package,candidate)
    protected=[config['state_dir'],*config.get('private_roots',[]),*config.get('denied_paths',[]),*config.get('deployment_denied_paths',[])]
    if any(Path(p).resolve() in (candidate.resolve(),*candidate.resolve().parents) for p in protected):
        raise RuntimeError('candidate_must_remain_outside_private_worker_state')
    native=probe_native(spec,config,candidate);register_artifact_lookup(config,candidate,pin)
    description={'schema':'questlog.handoff-review-description.v1','artifact_sha256':pin,
        'handoff_id':'ffxiv-022-build-20261122-'+pin[:16],'title':'FFXIV 0.2.2 — install complete unloaded plugin release',
        'summary':'Fresh offline build of the reviewed current source. Synthetic checks use a unique fixture pipe; shipped production pipe/source are unchanged. Install only into the unloaded release directory; no plugin loading.',
        'publisher':'Windows owner / Tom; QuestLog FFXIV release preparation','recipients':['ffxiv-addon'],
        'kind':'action_request','requested_action':'install','target':'addon','install_location':str(target),
        'changes':['Install complete FFXIV 0.2.2 plugin, observation assembly, manifest and icon. No ACT or host/game DLLs.',
            'No plugin loading, observation consent, Desktop/Core changes, game actions or process control.'],
        'prerequisites':['Exact target remains absent.','Native configuration SHA256 '+spec['config_sha256']+'.',
            'Separate exact live site approval of this artifact and registered ffxiv-install procedure.'],
        'restart_impact':'None. Installing unloaded files does not load the plugin or restart anything.',
        'rollback':'Preserve installer journal and result. Separate exact approval for ffxiv-rollback. Never replay uncertain work or remove an unrelated target.',
        'reported_status':'offline_built_synthetic_tested_native_read_verified_not_installed','related':[],
        'proposed_command':'Install only artifact '+pin+' at '+str(target)+' using registered ffxiv-install, with ffxiv-installed-bytes. Validate the exact live site approval and absent baseline before writes; return signed results. No plugin loading, process stop/start, restart, game reload or other target.'}
    descriptor=candidate.with_name(candidate.name+'.review.json');descriptor.write_bytes(canonical(description))
    return {'state':'complete_ffxiv_release_prepared_not_installed',**spec,'version':prepared['version'],
        'artifact':candidate.name,'artifact_sha256':pin,'artifact_bytes':candidate.stat().st_size,'files':len(files),
        'expected_tree_sha256':None,'release_tree_sha256':tree_pin(files),'source_archive_sha256':plan['source_archive_sha256'],
        'source_files':source_files,'resource_sha256':resource_pins,'dotnet_sdk':version,'dotnet_executable_sha256':sdk_pin,
        'local_library_sha256':library_pins,'synthetic_checks':int(checks[1]),'portable_codec_fixtures':int(checks[2]),
        'test_pipe_isolated':True,'test_transport_source_sha256':{'reviewed':test_pipe_before,'fixture_only':test_pipe_after},
        'shipped_source_unchanged':True,'native_read_only_probe':native,
        'artifact_lookup_registered':True,'installed':False,'plugin_loaded':False},[descriptor,candidate]


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--plan-sha256',required=True)
    p.add_argument('--continue-report-sha256');args=p.parse_args()
    if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('normal_tom_windows_terminal_required')
    home=Path(__file__).resolve().parent;path=home/'ffxiv-release-plan01.json'
    if sha(path)!=args.plan_sha256:raise RuntimeError('exact_ffxiv_release_plan_required')
    plan=json.loads(path.read_text())
    for name,pin in plan['files'].items():
        if sha(home/name)!=pin:raise RuntimeError('pinned_build_packet_changed')
    sys.path.insert(0,str(home/'operator-runtime'))
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogProductCandidates/20261122-ffxiv022-build01'
    if args.continue_report_sha256:
        base=continuation_directory(base,plan,args.continue_report_sha256)
    if base.exists():raise RuntimeError('existing_build_preparation_preserved')
    base.mkdir(parents=True)
    report={'schema':'questlog.ffxiv-release.preparation.v1','product_files_changed':False,
        'registrations_changed':False,'tasks_changed':False,'installed':False}
    try:
        value,files=prepare(home,plan,base);report['ffxiv']=value
        report['candidate_deliveries']={team:[send(path,Path(os.environ['USERPROFILE'])/'.ssh/config',host,dest,transfer_timeout=300)
            for path in files] for team,(host,dest) in DESTINATIONS.items()}
    except Exception as error:
        from questlog_executor.state import Halt
        reason=str(error) if isinstance(error,(RuntimeError,Halt)) else type(error).__name__
        report['ffxiv']={'state':'blocked_preserved','reason':reason}
        if isinstance(error,NativeReadFailure):report['ffxiv']['native_diagnostic']=error.diagnostic
        # Compiler logs stay local. Export only bounded error codes, never raw
        # environment, paths, source diagnostics, credentials or build output.
        report['compiler_error_codes']=sorted({code for log in base.glob('*.log')
            for code in re.findall(r'\berror\s+([A-Z]+\d+)',log.read_text(errors='replace'))})[:30]
    result=base/('FFXIV-RELEASE-PREPARATION-20261122-'+uuid.uuid4().hex+'.json')
    result.write_text(json.dumps(report,indent=2)+'\n')
    report['deliveries']={team:send(result,Path(os.environ['USERPROFILE'])/'.ssh/config',host,dest)
        for team,(host,dest) in DESTINATIONS.items()}
    print(json.dumps(report))


def continuation_directory(base,plan,pin):
    """Resume only the exact reported pre-compilation failure, never live work."""
    from questlog_executor.product_release import directory
    from questlog_executor.state import regular
    directory(base)
    prior=plan.get('continuation_report',{})
    if pin!=prior.get('sha256'):raise RuntimeError('exact_failed_preparation_report_required')
    name=prior.get('artifact','')
    if not re.fullmatch(r'FFXIV-RELEASE-PREPARATION-20261122-[a-f0-9]{32}\.json',name):
        raise RuntimeError('exact_failed_preparation_report_required')
    path=regular(base/name)
    if sha(path)!=pin:raise RuntimeError('failed_preparation_report_changed')
    report=json.loads(path.read_text())
    if (report.get('schema')!='questlog.ffxiv-release.preparation.v1' or
        any(report.get(k) is not False for k in ('product_files_changed','registrations_changed','tasks_changed','installed')) or
        report.get('ffxiv')!={'state':'blocked_preserved','reason':'offline_dotnet_synthetic-restore_failed_1'}):
        raise RuntimeError('different_failure_requires_reconciliation')
    text=regular(base/'synthetic-restore.log').read_text(encoding='utf-8-sig',errors='replace')
    if not all(v in text for v in ('NuGet.Configuration.ConfigurationDefaults',"Parameter 'path1'")):
        raise RuntimeError('different_restore_error_preserved')
    if any((base/name).exists() for name in ('synthetic-build.log','plugin-build.log','ffxiv-complete-release.zip')):
        raise RuntimeError('unexpected_completed_build_preserved')
    return base/'restore-fix02'


if __name__=='__main__':main()
