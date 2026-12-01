"""Exercise the same ZIP staging path used on the Windows device."""
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from prepare_worker_runtime_update import stage

class RuntimeLayoutTests(unittest.TestCase):
    def bundle(self,root,prefix):
        files={prefix+name:b'public fixture' for name in (
            'scripts/run_questlog_executor.py','scripts/supervise_questlog_executor.py',
            'questlog_executor/__init__.py',*[f'contracts/{n}.openapi.json' for n in ('dispatcher','workflow','operator','receipt')])}
        archive=root/'runtime.zip'
        with zipfile.ZipFile(archive,'x') as z:
            for name,data in files.items():z.writestr(name,data)
            z.writestr('MANIFEST.sha256',''.join(hashlib.sha256(v).hexdigest()+'  '+k+'\n' for k,v in files.items()))
        return archive

    def test_unprefixed_package_stops_before_creating_runtime(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);runtime=root/'runtime'
            with self.assertRaisesRegex(RuntimeError,'complete_native_runtime_layout_required'):
                stage(self.bundle(root,''),runtime)
            self.assertFalse(runtime.exists())

    def test_expected_layout_extracts_entrypoint_and_all_contracts(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);runtime=root/'runtime';stage(self.bundle(root,'native-runtime/'),runtime)
            self.assertTrue((runtime/'scripts/run_questlog_executor.py').is_file())
            self.assertEqual(len(list((runtime/'contracts').glob('*.json'))),4)
