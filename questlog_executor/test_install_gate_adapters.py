import hashlib,json,tempfile,unittest,zipfile
from pathlib import Path
from .install_gate_adapters import release_inventory
from .state import Halt

class CompleteCoreArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
    def archive(self,extra=None,change=None):
        files={n:b'public fixture' for n in ['deploy/storage.env.example','deploy/secrets.env.example',
            'deploy/alfador-core.service','deploy/alfador-core.logrotate','module.py']}
        pins={n:hashlib.sha256(v).hexdigest() for n,v in files.items()}
        if change:change(pins)
        p=self.root/'release.zip'
        with zipfile.ZipFile(p,'w') as z:
            for n,v in files.items():z.writestr(n,v)
            z.writestr('deploy/release-content.sha256',''.join(v+'  '+n+'\n' for n,v in pins.items()))
            if extra:z.writestr(*extra)
        return p
    def test_all_release_members_must_have_verified_hashes(self):
        p=self.archive();self.assertIn('module.py',release_inventory(p))
        for extra in [('unlisted.py',b'not reviewed'),('../outside.py',b'bad')]:
            with self.assertRaises(Halt):release_inventory(self.archive(extra=extra))
    def test_changed_release_bytes_never_reach_promoter(self):
        with self.assertRaisesRegex(Halt,'hash_mismatch'):release_inventory(self.archive(change=lambda p:p.update({'module.py':'f'*64})))
    def test_missing_packaging_contract_or_source_pin_is_rejected(self):
        with self.assertRaisesRegex(Halt,'inventory_required'):release_inventory(self.archive(change=lambda p:p.pop('deploy/alfador-core.service')))
