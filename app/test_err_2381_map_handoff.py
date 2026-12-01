"""Safety and isolation checks for the regulation-only map handoff."""

import gzip
import io
import json
from pathlib import Path
import unittest
import zipfile

from scripts.install_err_2381_map_handoff import _members, _manifest
from app.questlog_web.er_err_weapon_release import weapon_records


class Err2381HandoffTests(unittest.TestCase):
    def test_unsafe_archive_members_are_rejected(self):
        for name in ('../escape', '/escape', 'dir\\escape'):
            with self.subTest(name=name):
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, 'w') as bundle:
                    bundle.writestr(name, 'test')
                with zipfile.ZipFile(stream) as bundle:
                    with self.assertRaises(ValueError):
                        _members(bundle, 1024)

    def test_archive_symlinks_and_expansion_limits_are_rejected(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as bundle:
            entry = zipfile.ZipInfo('link')
            entry.external_attr = 0o120777 << 16
            bundle.writestr(entry, 'target')
        with zipfile.ZipFile(stream) as bundle:
            with self.assertRaises(ValueError):
                _members(bundle, 1024)
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as bundle:
            bundle.writestr('large', 'x' * 128)
        with zipfile.ZipFile(stream) as bundle:
            with self.assertRaises(ValueError):
                _members(bundle, 64)

    def test_manifest_rejects_unlisted_and_corrupt_members(self):
        for entries in ([], [{'path': 'payload', 'bytes': 4, 'sha256': '0' * 64}]):
            with self.subTest(entries=entries):
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, 'w') as bundle:
                    bundle.writestr('manifest.json', json.dumps({'files': entries}))
                    bundle.writestr('payload', 'test')
                with zipfile.ZipFile(stream) as bundle:
                    with self.assertRaises(ValueError):
                        _manifest(bundle)

    def test_catalog_changes_are_bounded_to_supplied_shield_evidence(self):
        previous = Path(__file__).parent / 'questlog_web/data/err_weapon_site_v2_3_7_1.json.gz'
        old = {r['stable_id']: r for r in json.loads(gzip.decompress(previous.read_bytes()))['records']}
        new = {r['stable_id']: r for r in weapon_records('err')}
        self.assertEqual(set(old), set(new))
        self.assertEqual({key for key in old if old[key] != new[key]}, {
            'err:weapon:30080000', 'err:weapon:30120000', 'err:weapon:31320000',
        })
        # The third record has a small supplied local-coordinate correction
        # inside acquisition provenance only; retain existing atlas geometry.
        for key in old:
            for field in ('weight', 'requirements', 'skill', 'lore_description', 'effect_description'):
                self.assertEqual(old[key][field], new[key][field], (key, field))

