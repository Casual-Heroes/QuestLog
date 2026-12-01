"""Localization integrity, activation gate and text-only overlays."""
import json
import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile
from django.test import SimpleTestCase
from . import localization as loc
from .knowledge import class_rows, starting_item_rows
from .calculator import analyze_weapon

ARCHIVE = Path('/mnt/gamestoreage1/modding/EldenRingMods/erv/erv_1_9_1_localization_supplement.zip')


class LocalizationTests(SimpleTestCase):
    def setUp(self):
        with ZipFile(ARCHIVE) as archive:
            self.raw = archive.read(loc.PAYLOAD)
        self.data = loc.checked_payload(self.raw)
        self.addCleanup(class_rows.cache_clear)
        self.addCleanup(starting_item_rows.cache_clear)

    def test_supplied_payload_and_exact_joins(self):
        loc.validate_joins(self.data)
        self.assertEqual(self.data['classes'][0]['name'], 'Sword Dancer')
        self.assertEqual(next(r for r in self.data['promoted_starting_equipment']
                              if r['id'] == 43510000)['localized_name'], "Hunter's Shotgun")
        with self.assertRaises(ValueError):
            loc.checked_payload(self.raw + b' ')

    def test_missing_banks_stage_only_and_cannot_activate(self):
        with tempfile.TemporaryDirectory() as directory:
            result = loc.install(ARCHIVE, root=directory)
            self.assertEqual(result['status'], 'staged')
            self.assertEqual(len(result['missing_source_banks']), 2)
            self.assertIsNone(loc.active(directory))
            with self.assertRaisesMessage(ValueError, 'Activation requires verified source banks'):
                loc.install(ARCHIVE, root=directory, activate=True)
            self.assertFalse((Path(directory) / 'localization-active.json').exists())

    def test_activation_receipt_and_payload_tampering_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            loc.install(ARCHIVE, root=directory)
            pointer = Path(directory) / 'localization-active.json'
            # Synthetic receipt tests the reader, not real source verification.
            pointer.write_text(json.dumps({'payload_sha256': loc.PAYLOAD_SHA256, 'verified_banks': loc.BANKS}))
            self.assertEqual(len(loc.active(directory)['classes']), 15)
            pointer.write_text('{}')
            with self.assertRaises(ValueError):
                loc.active(directory)

    def test_bad_bank_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'item_dlc02.msgbnd.dcx').write_bytes(b'wrong-bank')
            with self.assertRaisesMessage(ValueError, 'Source bank checksum mismatch'):
                loc.install(ARCHIVE, root=Path(directory) / 'stage', bank_dir=directory, activate=True)

    def test_activation_requires_both_matching_banks(self):
        # Synthetic bank checksums never change the production pins.
        with tempfile.TemporaryDirectory() as directory:
            banks = {name: hashlib.sha256(name.encode()).hexdigest() for name in loc.BANKS}
            for name in banks:
                (Path(directory) / name).write_bytes(name.encode())
            with patch.object(loc, 'BANKS', banks), patch.object(loc, 'item_text', return_value=None):
                result = loc.install(ARCHIVE, root=Path(directory) / 'stage', bank_dir=directory, activate=True)
                self.assertEqual(result['status'], 'activated')
                self.assertEqual(len(loc.active(Path(directory) / 'stage')['classes']), 15)

    def test_complete_archive_verifies_embedded_banks_before_activation(self):
        complete = ARCHIVE.with_name('erv_1_9_1_complete_handoff.zip')
        with tempfile.TemporaryDirectory() as directory:
            result = loc.install(complete, root=directory, activate=True)
            self.assertEqual(result['status'], 'activated')
            self.assertEqual(result['missing_source_banks'], [])
            self.assertEqual(len(loc.active(directory)['classes']), 15)

    def test_join_changes_cannot_select_another_item_or_startup(self):
        changed = json.loads(self.raw)
        changed['classes'][0]['startup_id'] += 1
        with self.assertRaisesMessage(ValueError, 'class source join mismatch'):
            loc.validate_joins(changed)
        changed = json.loads(self.raw)
        changed['promoted_starting_equipment'][0]['category'] = 'goods'
        with self.assertRaisesMessage(ValueError, 'equipment set mismatch'):
            loc.validate_joins(changed)

    def test_projection_updates_text_only_and_calculator_uses_same_name(self):
        class_rows.cache_clear();starting_item_rows.cache_clear()
        with patch.object(loc, 'active', return_value=None):
            before = class_rows()[0]
            weapon_before = analyze_weapon(43510000, 0, {})
        class_rows.cache_clear();starting_item_rows.cache_clear()
        with patch.object(loc, 'active', return_value=self.data):
            after = class_rows()[0]
            weapon_after = analyze_weapon(43510000, 0, {})
            item = next(r for r in starting_item_rows('weapons') if r['id'] == 43510000)
        self.assertEqual(after['name'], 'Sword Dancer')
        for field in ('level', 'minimum_stats', 'source_rows', 'stable_id', 'vigor', 'dexterity'):
            self.assertEqual(before[field], after[field])
        self.assertEqual(item['name'], "Hunter's Shotgun")
        self.assertEqual(weapon_after['name'], item['name'])
        self.assertEqual({k:v for k,v in weapon_before.items() if k != 'name'},
                         {k:v for k,v in weapon_after.items() if k != 'name'})
        self.assertEqual(item['acquisitions'], [])
