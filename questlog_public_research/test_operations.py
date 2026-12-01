"""Read-only installer/repair logic checks with isolated filesystem fixtures."""
from copy import deepcopy
import hashlib
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.alfador_ai import research_pins as pins
from . import pin_repair

ROOT=Path('/srv/ch-webserver')


def load(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'scripts/security'/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


class TransportTests(TestCase):
    def test_only_new_exact_routes_keep_existing_transport(self):
        installer=load('install_public_research_start')
        base=(ROOT/'deploy/alfador-ai/research.nginx.conf').read_bytes()
        values=installer.candidates(base,[1]);snippet=values[installer.SNIPPET]
        self.assertTrue(snippet.startswith(base))
        for name in ('public-start','public-manifest','public-openapi'):
            self.assertEqual(snippet.count(('/research/'+name+'/').encode()),1)
        extra=snippet[len(base):]
        self.assertEqual(extra.count(b'if ($ssl_client_verify != SUCCESS) { return 403; }'),3)
        self.assertEqual(extra.count(b'proxy_pass_request_headers off;'),3)
        self.assertNotIn(b'research.sock;',extra)
        self.assertEqual(set(values),installer.ALLOWED)

    def test_dropin_keeps_existing_control_resource_limits(self):
        installer=load('install_public_research_start')
        content=installer.candidates((ROOT/'deploy/alfador-ai/research.nginx.conf').read_bytes(),[1])
        self.assertIn(b'questlog_public_research.wsgi:control_application',content[installer.DROPIN])
        self.assertIn(b'"enabled": false',content[installer.CONFIG])
        self.assertNotIn(b'User=root',content[installer.DROPIN])

    def test_bad_transport_is_not_repaired_implicitly(self):
        installer=load('install_public_research_start')
        with self.assertRaises(RuntimeError):installer.transport_bytes(b'not an approved snippet')


class CompatibilityTests(TestCase):
    def receipt(self):
        return {'schema':'alfador.public-start.compatibility.v1','status':'passed','public_start_version':'1.0.0',
            'public_start_openapi_sha256':'a'*64,'installed_verified':True,'initial_active_public_supported':True,
            'resources_empty_enforced':True,'selected_review_preserved':True,'legacy_pending_preserved':True,
            'failed_start_not_review':True,'mtls_public_start_probe_passed':True,'existing_grants_changed':False,
            'credentials_changed':False,'installed_release':'synthetic-public-start-release'}

    def test_complete_exact_compatibility(self):load('enable_public_research_start').validate_receipt(self.receipt(),'a'*64)

    def test_missing_false_or_wrong_contract_never_enables(self):
        module=load('enable_public_research_start')
        for key in ('installed_verified','resources_empty_enforced','selected_review_preserved',
                'legacy_pending_preserved','failed_start_not_review','mtls_public_start_probe_passed'):
            receipt=self.receipt();receipt[key]=False
            with self.subTest(key=key),self.assertRaises(RuntimeError):module.validate_receipt(receipt,'a'*64)
        with self.assertRaises(RuntimeError):module.validate_receipt(self.receipt(),'b'*64)


class PinRepairTests(TestCase):
    def scenario(self,root):
        paths=['app/alfador_tracker/enrollment.py','app/alfador_tracker/gameplay_stream.py',
            'app/other.py','app/questlog_web/data/fixture.json']
        for path in paths:
            file=root/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(b'old')
        document={'schema':pins.SCHEMA,'game':'err','version':'fixture','files':[pins.entry('err',p) for p in paths]}
        expected={}
        for path in paths[:2]:
            (root/path).write_bytes(b'reviewed-new');expected[path]=hashlib.sha256(b'reviewed-new').hexdigest()
        return document,expected

    def test_only_exact_reviewed_sources_updated_no_data_or_inventory_change(self):
        with TemporaryDirectory() as directory,patch.object(pins,'ROOT',Path(directory)):
            document,expected=self.scenario(Path(directory));original=deepcopy(document)
            with patch.object(pin_repair,'REVIEWED',expected):updated,changes=pin_repair.rebuild(document)
            self.assertEqual(document,original)
            self.assertEqual(set(changes),set(expected))
            self.assertEqual(updated['files'][2:],document['files'][2:])
            self.assertEqual(updated['version'],document['version'])

    def test_any_unreviewed_source_or_data_change_fails_closed(self):
        for changed in ('app/other.py','app/questlog_web/data/fixture.json'):
            with TemporaryDirectory() as directory,patch.object(pins,'ROOT',Path(directory)):
                root=Path(directory);document,expected=self.scenario(root);(root/changed).write_bytes(b'not-reviewed')
                with patch.object(pin_repair,'REVIEWED',expected),self.assertRaises(RuntimeError):pin_repair.rebuild(document)

    def test_reviewed_source_changing_again_is_not_blessed(self):
        with TemporaryDirectory() as directory,patch.object(pins,'ROOT',Path(directory)):
            root=Path(directory);document,expected=self.scenario(root)
            (root/'app/alfador_tracker/enrollment.py').write_bytes(b'another-change')
            with patch.object(pin_repair,'REVIEWED',expected),self.assertRaises(RuntimeError):pin_repair.rebuild(document)
