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
