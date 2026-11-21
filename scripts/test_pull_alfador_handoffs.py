import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import pull_alfador_handoffs as sync


class ReturnSyncTests(unittest.TestCase):
    def run_remote(self, root, mode, names):
        program = sync.PROGRAM.replace(sync.SOURCE, str(root))
        return subprocess.run([sys.executable, '-I', '-B', '-c', program, mode, json.dumps(names)], capture_output=True)

    def test_real_remote_program_filters_names_hashes_and_streams_exact_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'CORE-result.json'
            source.write_bytes(b'{"test":"bounded-source"}')
            (root / '.hidden').write_text('excluded fixture')
            (root / 'private-key.txt').write_text('excluded fixture')
            (root / 'linked.json').symlink_to(source)
            result = self.run_remote(root, 'inventory', [])
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual([r['name'] for r in json.loads(result.stdout)], [source.name])
            result = self.run_remote(root, 'hash', [source.name])
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            items = json.loads(result.stdout)
            self.assertEqual(items[0]['sha256'], hashlib.sha256(source.read_bytes()).hexdigest())
            result = self.run_remote(root, 'download', items)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stdout, source.read_bytes())

    def test_changed_source_and_symlink_swap_cannot_export_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'result.json'
            source.write_text('original')
            item = json.loads(self.run_remote(root, 'hash', [source.name]).stdout)
            source.write_text('modified')
            result = self.run_remote(root, 'download', item)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b'')
            source.unlink()
            outside = root / 'replacement.txt'
            outside.write_text('replacement')
            source.symlink_to(outside)
            result = self.run_remote(root, 'download', item)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b'')

    def test_atomic_publish_verifies_hash_and_preserves_collisions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            staged = root / 'staged'; staged.write_text('candidate')
            target = root / 'target'
            digest = sync.digest(staged)
            self.assertEqual(sync.publish(staged, target, digest), 'downloaded')
            self.assertEqual(sync.publish(staged, target, digest), 'already_present')
            staged.unlink(); staged.write_text('changed candidate')
            with self.assertRaisesRegex(ValueError, 'immutable_destination_collision'):
                sync.publish(staged, target, sync.digest(staged))
            self.assertEqual(target.read_text(), 'candidate')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                sync.publish(staged, root / 'never-published', '0' * 64)
            self.assertFalse((root / 'never-published').exists())

    def test_batch_prioritizes_newest_missing_and_respects_count_and_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            items = [{'name': 'older.json', 'bytes': 4, 'mtime_ns': 1},
                     {'name': 'newer.json', 'bytes': 4, 'mtime_ns': 2},
                     {'name': 'large.zip', 'bytes': 100, 'mtime_ns': 3}]
            batch, pending = sync.select_batch(items, {}, root, 1, 8)
            self.assertEqual([r['name'] for r in batch], ['newer.json'])
            self.assertEqual(pending, 3)
            (root / 'newer.json').write_text('data')
            cache = {'newer.json': {**items[1], 'local_mtime_ns': (root / 'newer.json').stat().st_mtime_ns}}
            batch, pending = sync.select_batch(items, cache, root, 5, 8)
            self.assertEqual([r['name'] for r in batch], ['older.json'])
            self.assertEqual(pending, 2)

    def test_unsafe_names_and_linked_destinations_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('../escape', 'file with spaces', 'x;command', 'private_key.json'):
                with self.assertRaises(ValueError):
                    sync.select_batch([{'name': name, 'bytes': 1, 'mtime_ns': 1}], {}, root, 1, 5)
            (root / 'linked.json').symlink_to(root / 'missing')
            with self.assertRaisesRegex(ValueError, 'linked_destination'):
                sync.select_batch([{'name': 'linked.json', 'bytes': 1, 'mtime_ns': 1}], {}, root, 1, 5)

    def test_low_disk_defers_bulk_but_keeps_small_control_packets_moving(self):
        with tempfile.TemporaryDirectory() as directory:
            items = [{'name': 'current-request.json', 'bytes': 4096, 'mtime_ns': 1},
                     {'name': 'large-history.zip', 'bytes': 2 * sync.CONTROL_LIMIT, 'mtime_ns': 2}]
            batch, pending = sync.select_batch(items, {}, Path(directory), 10, 128 * 1024 * 1024,
                                               sync.CONTROL_RESERVE + 1024 * 1024)
            self.assertEqual([r['name'] for r in batch], ['current-request.json'])
            self.assertEqual(pending, 2)
            batch, _ = sync.select_batch(items, {}, Path(directory), 10, 128 * 1024 * 1024,
                                          sync.CONTROL_RESERVE)
            self.assertEqual(batch, [])


if __name__ == '__main__':
    unittest.main()
