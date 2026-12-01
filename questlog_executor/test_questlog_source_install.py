import hashlib,json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import Mock,patch
from . import questlog_source_install as module
from .state import canonical,Halt,file_sha

class SourceInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.web=self.root/'web';self.web.mkdir();self.source='app/questlog_web/feature.py';self.native='app/runtime_data/ai_research_pins/ffxiv.json'
        for name in [self.source,self.native]:(self.web/name).parent.mkdir(parents=True,exist_ok=True)
        self.before=b'before = True\n';self.after=b'after = True\n';(self.web/self.source).write_bytes(self.before)
        entry=lambda data:{'path':self.source,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
        old={'schema':'public-test','files':[entry(self.before)]};new={'schema':'public-test','files':[entry(self.after)]}
        (self.web/self.native).write_bytes(canonical(old));self.new_native=canonical(new)
        digest=lambda value:hashlib.sha256(canonical(value)).hexdigest()
        self.doc={'version':'1','calculator_digest':digest(new['files']),'data_digest':digest([])}
        self.old_doc={**self.doc,'calculator_digest':digest(old['files'])}
        self.pins=[{'game':'ffxiv','version_and_data_unchanged':True,'native_manifest':self.native,
            'old_manifest_sha256':file_sha(self.web/self.native),'new_manifest_sha256':hashlib.sha256(self.new_native).hexdigest(),
            'old_binding_digest':digest(self.old_doc),'new_binding_digest':digest(self.doc)}]
        self.storage=self.root/'private';self.storage.mkdir();self.patch=patch.object(module,'ROOT',self.web);self.patch.start();self.addCleanup(self.patch.stop)
    def package(self,change=None):
        manifest={'schema':'questlog.source-change.v1','changes':[{'path':self.source,
            'before_sha256':hashlib.sha256(self.before).hexdigest(),'after_sha256':hashlib.sha256(self.after).hexdigest()}]}
        if change:change(manifest)
        archive=self.root/'candidate.zip'
        with zipfile.ZipFile(archive,'w') as z:
            z.writestr('source-manifest.json',json.dumps(manifest));z.writestr('pin-plan.json',json.dumps(self.pins))
            z.writestr('source/'+self.source,self.after);z.writestr('pins/'+self.native,self.new_native)
            z.writestr('pins/ffxiv-release-document.json',json.dumps(self.doc))
        return archive
    def test_source_and_native_pins_are_staged_without_touching_production(self):
        plan=module.SourceAdapter({},None).prepare(self.package(),self.storage)
        self.assertEqual(set(plan['files']),{self.source,self.native})
        self.assertEqual((self.web/self.source).read_bytes(),self.before)
    def test_approved_files_and_native_manifests_share_one_database_commit_gate(self):
        adapter=module.SourceAdapter({},None);plan=adapter.prepare(self.package(),self.storage)
        transaction=Mock();transaction.read.side_effect=[{'status':'ready','previous_documents':{'ffxiv':self.old_doc}},{'status':'committed'}]
        with patch.object(module,'Database',return_value=transaction):adapter.install(plan,lambda:None)
        transaction.commit.assert_called_once();self.assertEqual((self.web/self.source).read_bytes(),self.after)
        self.assertEqual(file_sha(self.web/self.native),self.pins[0]['new_manifest_sha256'])
        self.assertEqual((self.storage/'before'/self.source).read_bytes(),self.before)
    def test_missing_database_commit_never_claims_success_and_restores_proven_old_state(self):
        adapter=module.SourceAdapter({},None);plan=adapter.prepare(self.package(),self.storage)
        transaction=Mock();transaction.read.side_effect=[{'status':'ready','previous_documents':{'ffxiv':self.old_doc}},Halt('lost_commit_reply')]
        probe=Mock();probe.read.return_value={'state':'old'}
        with patch.object(module,'Database',side_effect=[transaction,probe]):
            with self.assertRaisesRegex(Halt,'lost_commit_reply'):adapter.install(plan,lambda:None)
        self.assertEqual((self.web/self.source).read_bytes(),self.before)
    def test_unknown_database_outcome_preserves_both_versions_without_guessing_rollback(self):
        adapter=module.SourceAdapter({},None);plan=adapter.prepare(self.package(),self.storage)
        transaction=Mock();transaction.read.side_effect=[{'status':'ready','previous_documents':{'ffxiv':self.old_doc}},Halt('unknown_commit')]
        probe=Mock();probe.read.return_value={'state':'unknown'}
        with patch.object(module,'Database',side_effect=[transaction,probe]):
            with self.assertRaisesRegex(Halt,'unknown_commit'):adapter.install(plan,lambda:None)
        self.assertEqual((self.web/self.source).read_bytes(),self.after)
        self.assertEqual((self.storage/'before'/self.source).read_bytes(),self.before)
    def test_conflicting_source_and_foreign_target_are_rejected(self):
        archive=self.package();(self.web/self.source).write_bytes(b'concurrent change')
        with self.assertRaisesRegex(Halt,'baseline_changed'):module.SourceAdapter({},None).prepare(archive,self.storage)
        for path in ['/etc/passwd','app/../../etc/passwd','app/casualsite/settings.py']:
            with self.assertRaises(Halt):module.source_path(path)

    def test_every_live_game_depending_on_source_requires_its_own_pin_plan(self):
        documents={'ffxiv':{'files':[{'path':self.source}]},'err':{'files':[{'path':self.source}]}}
        with self.assertRaisesRegex(Halt,'affected_game_pin_plan_missing'):
            module.require_affected_game_plans(documents,self.pins,[self.source])
        module.require_affected_game_plans(documents,[*self.pins,{'game':'err'}],[self.source])
        module.require_affected_game_plans(documents,[],['app/questlog_web/unrelated.html'])

    def test_same_size_same_second_source_change_invalidates_existing_bytecode(self):
        import os,py_compile,subprocess,sys,time
        path=self.web/self.source;path.write_bytes(b'value = "old"\n');before=path.stat()
        py_compile.compile(str(path),doraise=True)
        metadata={'uid':before.st_uid,'gid':before.st_gid,'mode':0o644,'previous_mtime_ns':before.st_mtime_ns}
        with patch.object(module.time,'time_ns',return_value=before.st_mtime_ns):
            module.replace_file(self.source,b'value = "new"\n',metadata)
        self.assertNotEqual(int(before.st_mtime),int(path.stat().st_mtime))
        code='import sys;sys.path.insert(0,'+repr(str(path.parent))+');import feature;print(feature.value)'
        result=subprocess.run([sys.executable,'-I','-B','-c',code],capture_output=True,text=True,check=True)
        self.assertEqual(result.stdout.strip(),'new')

    @unittest.skipUnless(Path('/usr/bin/setfacl').exists(),'POSIX ACL tooling not installed')
    def test_named_acl_is_preserved_when_source_inode_is_replaced(self):
        import os,subprocess
        subprocess.run(['/usr/bin/setfacl','-m','u:65534:r--',str(self.web/self.source)],check=True)
        before=os.getxattr(self.web/self.source,'system.posix_acl_access')
        adapter=module.SourceAdapter({},None);plan=adapter.prepare(self.package(),self.storage)
        transaction=Mock();transaction.read.side_effect=[{'status':'ready','previous_documents':{'ffxiv':self.old_doc}},{'status':'committed'}]
        with patch.object(module,'Database',return_value=transaction):adapter.install(plan,lambda:None)
        self.assertEqual(os.getxattr(self.web/self.source,'system.posix_acl_access'),before)
