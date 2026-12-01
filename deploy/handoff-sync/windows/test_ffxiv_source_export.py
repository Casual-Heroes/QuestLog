"""Check the bounded source export never traverses private or linked inputs."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from collect_ffxiv_public_source import collect
from prepare_current_product_packages import sha


class PublicSourceExportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.root=self.base/'source';self.root.mkdir()
        self.out=self.base/'reports';self.out.mkdir()
        self.config=self.base/'config.json'
        self.config.write_text(json.dumps({'profile':{'worker_id':'ffxiv-worker','worktree':str(self.root)},
            'required_checks':{'package':['candidate_tests']},'checks':{'candidate_tests':{'artifacts':[str(self.root/'artifacts/release.zip')]}}}))
        self.spec={'config_path':str(self.config),'config_sha256':sha(self.config),'worker_id':'ffxiv-worker','worktree':str(self.root)}

    def test_exports_actual_source_and_declared_output_without_building(self):
        (self.root/'AlfaXiv.csproj').write_text('<Project Sdk="Dalamud.NET.Sdk/1.0.0" />')
        (self.root/'Plugin.cs').write_text('public class Plugin {}')
        (self.root/'bin/Release').mkdir(parents=True);(self.root/'bin/Release/AlfaXiv.dll').write_bytes(b'public fixture DLL')
        package,report=collect(self.spec,self.out)
        self.assertEqual(len(report['source_files']),2)
        self.assertEqual(len(report['existing_release_files']),1)
        self.assertFalse(report['builds_run']);self.assertFalse(report['files_changed'])
        self.assertEqual(report['declared_candidate_outputs'],[str(self.root/'artifacts/release.zip')])
        with zipfile.ZipFile(package) as z:
            self.assertEqual(set(z.namelist()),{'source/AlfaXiv.csproj','source/Plugin.cs','report.json'})

    def test_private_folders_and_credential_like_contents_are_not_exported(self):
        (self.root/'.git').mkdir();(self.root/'.git/private.cs').write_text('not public')
        (self.root/'.env').write_text('not public')
        (self.root/'bad.cs').write_text('password = "'+('actualcredentialfixture'+'123')+'"')
        package,report=collect(self.spec,self.out)
        self.assertEqual(report['source_files'],{})
        self.assertEqual(report['withheld'],[{'path':'bad.cs','reason':'credential_like_source_withheld'}])
        with zipfile.ZipFile(package) as z:self.assertEqual(z.namelist(),['report.json'])

    def test_directory_link_cannot_escape_registered_source(self):
        other=self.base/'other';other.mkdir();(other/'private.cs').write_text('private content')
        (self.root/'linked').symlink_to(other,target_is_directory=True)
        _,report=collect(self.spec,self.out)
        self.assertEqual(report['source_files'],{})

    def test_changed_config_refuses_source_access(self):
        self.config.write_text('{}')
        with self.assertRaisesRegex(RuntimeError,'ffxiv_activated_configuration_changed'):collect(self.spec,self.out)
        self.assertEqual(list(self.out.iterdir()),[])

    def test_other_root_is_refused_without_the_exact_registered_repository(self):
        other=self.base/'repository';other.mkdir();(other/'Plugin.cs').write_text('public class Current {}')
        self.spec['repository']=str(other)
        with self.assertRaisesRegex(RuntimeError,'exact_named_ffxiv_repository_required'):
            collect(self.spec,self.out,'repository')
        config=json.loads(self.config.read_text());config['profile']['repository']=str(other)
        self.config.write_text(json.dumps(config));self.spec['config_sha256']=sha(self.config)
        _,report=collect(self.spec,self.out,'repository')
        self.assertEqual(report['source_root'],str(other))
        self.assertEqual(report['worktree'],str(self.root))
        self.assertEqual(report['source_kind'],'repository')

    def test_named_virtual_environment_cannot_consume_source_budget(self):
        env=self.root/'alfaxiv';(env/'Lib/site-packages/pip').mkdir(parents=True)
        (env/'pyvenv.cfg').write_text('home = local-python')
        for i in range(205):(env/f'Lib/site-packages/pip/module{i}.py').write_text('dependency')
        source=self.root/'src/Alfa.Ffxiv.Plugin';source.mkdir(parents=True)
        (source/'Plugin.cs').write_text('public class CurrentPlugin {}')
        package,report=collect(self.spec,self.out)
        self.assertEqual(report['withheld'],[])
        with zipfile.ZipFile(package) as z:
            self.assertEqual(set(z.namelist()),{'source/src/Alfa.Ffxiv.Plugin/Plugin.cs','report.json'})

    def test_environment_marker_alone_and_generated_directories_are_pruned(self):
        for name in ('custom-environment','artifacts','worker-results','captures','logs'):
            folder=self.root/name;folder.mkdir();(folder/'not-source.cs').write_text('do not export')
        (self.root/'custom-environment/pyvenv.cfg').write_text('home = local-python')
        _,report=collect(self.spec,self.out)
        self.assertEqual(report['source_files'],{})

    def test_only_code_json_manifest_contracts_and_synthetic_fixtures_are_exported(self):
        included=('src/Alfa.Ffxiv.Plugin/Alfa.Ffxiv.Plugin.json','contracts/local.json',
            'tests/Alfa.Ffxiv.Tests/fixtures/observation.json')
        excluded=('settings.json','src/Alfa.Ffxiv.Plugin/config.json','tests/accounts.json',
            'captures/player.json')
        for relative in included+excluded:
            path=self.root/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('{}')
        package,report=collect(self.spec,self.out)
        self.assertEqual(len(report['source_files']),3)
        with zipfile.ZipFile(package) as z:
            self.assertEqual(set(z.namelist()),{'source/'+p for p in included}|{'report.json'})

    def test_release_inventory_excludes_intermediate_reference_assemblies(self):
        for relative in ('artifacts/old/obj/ref/Alfa.dll','artifacts/old/obj/cache.json',
            'src/Alfa.Ffxiv.Plugin/bin/Release/net10.0-windows/Alfa.Ffxiv.Plugin.dll'):
            path=self.root/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'fixture')
        _,report=collect(self.spec,self.out)
        self.assertEqual([r['path'] for r in report['existing_release_files']],
            ['src/Alfa.Ffxiv.Plugin/bin/Release/net10.0-windows/Alfa.Ffxiv.Plugin.dll'])
