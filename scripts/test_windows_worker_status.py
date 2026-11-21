import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('windows_worker_status',
    Path(__file__).resolve().parents[1] / 'deploy/handoff-sync/windows/collect_native_worker_status.py')
status = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(status)


class WindowsWorkerStatusTests(unittest.TestCase):
    def test_role_identity_proof_and_journal_are_selected_without_private_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); state = root / 'state'; state.mkdir()
            config = {'profile': {'worker_id': next(iter(status.ROLES)), 'allowed_actions': ['review'],
                                  'ignored': 'do-not-export-fixture'},
                      'state_dir': str(state), 'runtime_dir': str(root / 'runtime'),
                      'sandbox_proof': str(root / 'proof.json'), 'source_roots': [str(root / 'source')],
                      'checks': {'binding': {}}, 'required_checks': {'review': ['binding']},
                      'signer': {'path': 'do-not-export-fixture'}}
            path = root / 'config.json'; path.write_text(json.dumps(config))
            (state / 'supervisor-status.json').write_text(json.dumps({
                'state': 'blocked', 'reason': 'synthetic_error', 'ignored': 'do-not-export-fixture'}))
            with sqlite3.connect(state / 'execution.sqlite3') as db:
                db.execute('CREATE TABLE state(k TEXT PRIMARY KEY,v BLOB)')
                db.execute('INSERT INTO state VALUES (?,?)', ('active', json.dumps({
                    'phase': 'reserved', 'task': {'id': 'fixture-task', 'instructions': 'do-not-export-fixture'}})))
            (root / 'proof.json').write_text(json.dumps({'status': 'passed',
                'configuration_sha256': status.sha(path), 'checks': {'network_denied': True}}))
            result = status.inspect_config(path)
            self.assertEqual(result['role'], 'desktop')
            self.assertEqual(result['active'], {'task_id': 'fixture-task', 'phase': 'reserved'})
            self.assertTrue(result['proof']['configuration_matches'])
            self.assertNotIn('do-not-export-fixture', json.dumps(result))

    def test_unknown_worker_is_not_assigned_to_a_role_by_folder_name(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'desktop-config.json'
            path.write_text(json.dumps({'profile': {'worker_id': 'unknown'}}))
            self.assertIsNone(status.inspect_config(path))


if __name__ == '__main__':
    unittest.main()
