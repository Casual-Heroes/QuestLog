"""Check fixture isolation, source pins and native fresh-target validation."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import prepare_ffxiv_release as release
import inspect_current_product_candidate as inspector
from questlog_executor.product_package import build


class FfxivReleasePreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_test_pipe_is_unique_and_only_the_endpoint_literal_changes(self):
        source='before\n'+release.PRODUCTION_PIPE+'\nafter'
        changed=release.isolate_test_pipe(source,'a'*32)
        self.assertNotIn('alfador.ffxiv.observations.v2',changed)
        self.assertIn('questlog.ffxiv.fixture.'+'a'*32,changed)
        self.assertEqual(changed.splitlines()[::2],['before','after'])
        with self.assertRaisesRegex(RuntimeError,'reviewed_test_transport_source_changed'):
            release.isolate_test_pipe(source+source,'a'*32)
        with self.assertRaisesRegex(RuntimeError,'test_pipe_identity_required'):
            release.isolate_test_pipe(source,'production')

    def test_changed_reviewed_source_is_refused_before_compiler_execution(self):
        p=self.root/'source/src/Plugin.cs';p.parent.mkdir(parents=True);p.write_text('reviewed source')
        plan={'source_files':{'src/Plugin.cs':hashlib.sha256(p.read_bytes()).hexdigest()}}
        self.assertEqual(release.checked_source(self.root,plan),plan['source_files'])
        p.write_text('new source')
        with self.assertRaisesRegex(RuntimeError,'reviewed_ffxiv_source_changed'):
            release.checked_source(self.root,plan)

    def test_compiler_environment_does_not_inherit_proxy_or_credentials(self):
        with patch.dict(os.environ,{'HTTP_PROXY':'do-not-inherit','NUGET_AUTH_TOKEN':'do-not-inherit',
            'MSBuildSDKsPath':'do-not-inherit'},clear=False):
            env=release.dotnet_environment(self.root,Path('/sdk/dotnet.exe'))
        for name in ('HTTP_PROXY','NUGET_AUTH_TOKEN','MSBuildSDKsPath'):self.assertNotIn(name,env)
        self.assertEqual(env['DOTNET_CLI_TELEMETRY_OPTOUT'],'1')
        self.assertEqual(env['NUGET_PACKAGES'],str(self.root/'packages'))

    def test_windows_nuget_machine_directory_inputs_survive_environment_filter(self):
        directories={'ProgramFiles':'C:/Program Files','ProgramFiles(x86)':'C:/Program Files (x86)',
            'ProgramData':'C:/ProgramData','ALLUSERSPROFILE':'C:/ProgramData'}
        with patch.dict(os.environ,directories,clear=True):
            env=release.dotnet_environment(self.root,Path('/sdk/dotnet.exe'))
        for name,value in directories.items():self.assertEqual(env[name],value)
        # Mirrors NuGetEnvironment's Windows machine-wide base-path inputs:
        # this raises TypeError if both ProgramFiles values were stripped.
        self.assertEqual(os.path.join(env.get('ProgramFiles(x86)') or env.get('ProgramFiles'),'NuGet').replace('\\','/'),
            'C:/Program Files (x86)/NuGet')

    def failed_preparation(self):
        report={'schema':'questlog.ffxiv-release.preparation.v1','product_files_changed':False,
            'registrations_changed':False,'tasks_changed':False,'installed':False,
            'ffxiv':{'state':'blocked_preserved','reason':'offline_dotnet_synthetic-restore_failed_1'}}
        path=self.root/('FFXIV-RELEASE-PREPARATION-20261122-'+'a'*32+'.json')
        path.write_text(json.dumps(report))
        log=self.root/'synthetic-restore.log'
        log.write_text("NuGet.Configuration.ConfigurationDefaults: Value cannot be null. (Parameter 'path1')")
        pin=release.sha(path)
        return {'continuation_report':{'artifact':path.name,'sha256':pin}},pin,log

    def test_exact_failed_preparation_continues_in_a_new_subfolder(self):
        plan,pin,log=self.failed_preparation();before=log.read_bytes()
        self.assertEqual(release.continuation_directory(self.root,plan,pin),self.root/'restore-fix02')
        self.assertEqual(log.read_bytes(),before);self.assertFalse((self.root/'restore-fix02').exists())

    def test_other_failure_or_previously_built_output_cannot_be_resumed(self):
        plan,pin,log=self.failed_preparation()
        log.write_text('different restore failure')
        with self.assertRaisesRegex(RuntimeError,'different_restore_error_preserved'):
            release.continuation_directory(self.root,plan,pin)
        log.write_text("NuGet.Configuration.ConfigurationDefaults (Parameter 'path1')")
        (self.root/'plugin-build.log').write_text('prior build preserved')
        with self.assertRaisesRegex(RuntimeError,'unexpected_completed_build_preserved'):
            release.continuation_directory(self.root,plan,pin)

    def candidate(self):
        source=self.root/'program';source.mkdir();(source/'Plugin.dll').write_bytes(b'fixture DLL')
        target=self.root/'unloaded';archive=self.root/'candidate.zip'
        build(source,target,'ffxiv','0.2.2-fixture',archive)
        return target,archive

    def inspect(self,target,archive):
        output=io.StringIO()
        with patch.object(sys,'argv',['inspector','--artifact',str(archive),'--target',str(target),'--product','ffxiv']),contextlib.redirect_stdout(output):
            try:inspector.main()
            except SystemExit as error:self.assertEqual(error.code,1)
        return json.loads(output.getvalue())

    def test_fresh_install_candidate_is_read_without_creating_target(self):
        target,archive=self.candidate();result=self.inspect(target,archive)
        self.assertTrue(result['native_candidate_and_baseline_read_verified'])
        self.assertTrue(result['baseline_absent']);self.assertFalse(target.exists())

    def test_existing_unapproved_target_is_preserved(self):
        target,archive=self.candidate();target.mkdir();(target/'original').write_text('preserve')
        self.assertEqual(self.inspect(target,archive)['reason'],'fresh_install_target_must_be_absent')
        self.assertEqual((target/'original').read_text(),'preserve')

    def test_changed_payload_is_detected_independently_of_manifest(self):
        target,archive=self.candidate()
        with zipfile.ZipFile(archive) as z:manifest=z.read('PRODUCT.json')
        with zipfile.ZipFile(archive,'w') as z:
            z.writestr('PRODUCT.json',manifest);z.writestr('files/Plugin.dll',b'changed bytes')
        self.assertEqual(self.inspect(target,archive)['reason'],'candidate_payload_changed')

    def test_sdk_failure_preserves_local_log_and_stops(self):
        log=self.root/'restore.log'
        with patch.object(release.subprocess,'run',return_value=subprocess.CompletedProcess([],1)) as run:
            with self.assertRaisesRegex(RuntimeError,'offline_dotnet_restore_failed_1'):
                release.run_dotnet(Path('/sdk/dotnet.exe'),['restore','known.csproj'],self.root,{},log)
        self.assertTrue(log.exists());self.assertNotIn('shell',run.call_args.kwargs)


if __name__=='__main__':unittest.main()
