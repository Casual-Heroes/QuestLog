import hashlib,json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from . import product_release as release
from .state import Halt,file_sha

class ProductReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.target=self.root/'program';self.target.mkdir()
        (self.target/'old-module.py').write_bytes(b'old');(self.target/'removed-module.py').write_bytes(b'obsolete')
        self.storage=self.root/'recovery';self.storage.mkdir()

    def archive(self,change=None,extra=None):
        files={'program.exe':b'new program','resources/app.asar':b'complete new application'}
        value={'schema':release.SCHEMA,'product':'desktop','version':'1.0.90',
            'expected_tree_sha256':release.tree_pin(release.inventory(self.target)),
            'files':[{'path':n,'sha256':hashlib.sha256(v).hexdigest(),'mode':0o644} for n,v in files.items()]}
        if change:change(value)
        p=self.root/'candidate.zip'
        with zipfile.ZipFile(p,'w') as z:
            z.writestr('PRODUCT.json',json.dumps(value))
            for n,v in files.items():z.writestr('files/'+n,v)
            if extra:z.writestr(*extra)
        return p

    def run_action(self,action,archive):return release.execute(action,archive,'desktop',self.target,self.storage)

    def test_whole_program_replaced_without_merging_and_rollback_preserves_both(self):
        archive=self.archive();original=release.inventory(self.target)
        result=self.run_action('install',archive);self.assertFalse(result['restart_performed'])
        self.assertFalse((self.target/'removed-module.py').exists());self.assertEqual((self.target/'program.exe').read_bytes(),b'new program')
        self.assertEqual(release.inventory(self.storage/(file_sha(archive)+'.before')),original)
        self.assertEqual(self.run_action('verify',archive)['status'],'installed_product_verified')
        self.assertEqual(self.run_action('rollback',archive)['status'],'product_rolled_back')
        self.assertEqual(release.inventory(self.target),original)
        self.assertEqual(self.run_action('verify-rollback',archive)['status'],'product_rollback_verified')
        self.assertTrue((self.storage/(file_sha(archive)+'.rolled-back')/'program.exe').exists())

    def test_real_desktop_executable_names_with_spaces_are_installable(self):
        from .product_package import build
        source=self.root/'tested-release';source.mkdir();(source/'Alfador Desktop.exe').write_bytes(b'public executable fixture')
        archive=self.root/'complete-space-name.zip';build(source,self.target,'desktop','1.0.91',archive)
        self.run_action('install',archive)
        self.assertEqual((self.target/'Alfador Desktop.exe').read_bytes(),b'public executable fixture')
        with patch.object(release,'linklike',side_effect=AssertionError('lexical validation must not probe unrelated filesystem paths')):
            release.public_path('resources/Alfador Desktop.js')
        for bad in ['../escape','/absolute','folder\\escape','name:stream','trailing.',' trailing','name*']:
            with self.assertRaises(Halt):release.public_path(bad)

    def test_stale_baseline_leaves_program_untouched(self):
        archive=self.archive();(self.target/'old-module.py').write_bytes(b'concurrent update')
        before=release.inventory(self.target)
        with self.assertRaisesRegex(Halt,'baseline_changed'):self.run_action('install',archive)
        self.assertEqual(release.inventory(self.target),before)

    def test_unlisted_payload_wrong_product_and_case_collision_are_rejected(self):
        cases=[({},('files/unreviewed.exe',b'bad')),
            ({'product':'ffxiv'},None)]
        for change,extra in cases:
            with self.subTest(change=change):
                archive=self.archive(lambda m:m.update(change),extra)
                with self.assertRaises(Halt):self.run_action('install',archive)
        archive=self.archive(lambda m:m['files'].append({**m['files'][0],'path':'PROGRAM.EXE'}))
        with self.assertRaisesRegex(Halt,'case_collision'):self.run_action('install',archive)
        self.assertTrue((self.target/'old-module.py').exists())

    def test_failed_staging_keeps_original_and_blocks_automatic_replay(self):
        archive=self.archive(lambda m:m['files'][0].update(sha256='f'*64));before=release.inventory(self.target)
        with self.assertRaisesRegex(Halt,'staged_product_file_hash_mismatch'):self.run_action('install',archive)
        self.assertEqual(release.inventory(self.target),before)
        with self.assertRaisesRegex(Halt,'outcome_requires_reconciliation'):self.run_action('install',archive)

    def test_changed_installed_program_cannot_be_overwritten_by_retry_or_rollback(self):
        archive=self.archive();self.run_action('install',archive)
        self.assertTrue(self.run_action('install',archive)['replayed_without_writes'])
        (self.target/'program.exe').write_bytes(b'newer version')
        with self.assertRaises(Halt):self.run_action('install',archive)
        with self.assertRaisesRegex(Halt,'rollback_would_replace_changed_product'):self.run_action('rollback',archive)
        self.assertEqual((self.target/'program.exe').read_bytes(),b'newer version')

    def test_uncertain_promotion_preserves_old_and_new_without_retry(self):
        archive=self.archive();replace=release.os.replace
        def fail_promotion(source,dest):
            if Path(source).name=='.questlog-stage-desktop':raise OSError('simulated failed promotion')
            return replace(source,dest)
        with patch.object(release.os,'replace',side_effect=fail_promotion):
            with self.assertRaises(OSError):self.run_action('install',archive)
        self.assertTrue((self.storage/(file_sha(archive)+'.before')/'old-module.py').exists())
        self.assertTrue((self.root/'.questlog-stage-desktop'/'program.exe').exists())
        with self.assertRaisesRegex(Halt,'outcome_requires_reconciliation'):self.run_action('install',archive)

    def test_links_and_traversal_are_not_installation_targets(self):
        archive=self.archive(lambda m:m['files'][0].update(path='../escape'))
        with self.assertRaises(Halt):self.run_action('install',archive)
        archive=self.archive();link=self.root/'linked';link.symlink_to(self.target,target_is_directory=True)
        with self.assertRaises(Halt):release.execute('install',archive,'desktop',link,self.storage)

    def test_package_builder_uses_real_baseline_and_complete_program_tree(self):
        from .product_package import build
        source=self.root/'tested-release';source.mkdir();(source/'program.exe').write_bytes(b'tested code')
        archive=self.root/'complete.zip';result=build(source,self.target,'desktop','1.0.91',archive)
        self.assertFalse(result['installed']);self.assertFalse(result['release_acceptance_inferred'])
        self.run_action('install',archive)
        self.assertEqual(release.inventory(self.target),release.inventory(source))
        with self.assertRaisesRegex(Halt,'existing_product_package_preserved'):build(source,self.target,'desktop','1.0.91',archive)

    def test_private_program_files_are_rejected_before_archive_creation(self):
        from .product_package import build
        source=self.root/'bad-release';source.mkdir();(source/'.env').write_text('synthetic non-secret fixture')
        archive=self.root/'refused.zip'
        with self.assertRaisesRegex(Halt,'private_product_member'):build(source,self.target,'desktop','1.0.91',archive)
        self.assertFalse(archive.exists())

    def test_large_candidate_limit_is_explicit_per_registered_delivery(self):
        from .delivery import Delivery
        self.assertEqual(Delivery({}).candidate_limit(),32*1024*1024)
        self.assertEqual(Delivery({'max_candidate_bytes':512*1024*1024}).candidate_limit(),512*1024*1024)
        for value in [True,0,2**40,'unlimited']:
            with self.assertRaises(Halt):Delivery({'max_candidate_bytes':value}).candidate_limit()
