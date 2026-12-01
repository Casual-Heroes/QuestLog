"""Standalone, database-free decoder tests; real handoff tests are opt-in.

ERV_PARAM_TEST_ARCHIVE=/path/to/handoff.zip ERV_PARAM_TEST_SCHEMAS=/path/to/xmls \
  chwebsiteprj/bin/python -m unittest app.elden_ring_vins.test_param_decode
"""
import copy
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from app.elden_ring_vins import param_decode as decoder
from app.management.commands import install_erv_decoded as installer


TEST_XML = b'''<PARAMDEF><ParamType>TEST</ParamType><DataVersion>9</DataVersion>
<BigEndian>False</BigEndian><Fields>
<Field Def="u8 flag:1"/><Field Def="dummy8 reserved:7"/>
<Field Def="s8 signed:4"/><Field Def="u8 unsigned:4"/>
<Field Def="s16 negative"/><Field Def="u32 hp"/><Field Def="f32 rate"/>
<Field Def="dummy8 pad[2]"/></Fields></PARAMDEF>'''


def fixture():
    # One 14-byte row, long offsets, separate ASCII type and UTF16 row name.
    start, strings = 88, 102
    raw = bytearray(strings + 5 + 8)
    struct.pack_into('<IHhhH', raw, 0, strings, 0, 1, 9, 1)
    struct.pack_into('<Iq', raw, 12, 0, strings)
    raw[44:48] = b'\x00\x85\x07\x00'
    struct.pack_into('<qq', raw, 48, start, 0)
    struct.pack_into('<iiqq', raw, 64, 42, 0, start, strings + 5)
    struct.pack_into('<BBhIf2B', raw, start, 0b10101011, 0b00111110, -123, 123456, 1.25, 0, 255)
    raw[strings:] = b'TEST\0' + 'Raw\0'.encode('utf-16le')
    return raw


class DecoderTests(unittest.TestCase):
    def decode_fixture(self, raw=None):
        with patch.dict(decoder.SCHEMAS, {'NpcParam': decoder.sha256(TEST_XML)}):
            return decoder.decode_param('NpcParam', bytes(fixture() if raw is None else raw), TEST_XML)

    def test_scalar_array_signed_bits_and_raw_names(self):
        rows, schema = self.decode_fixture()
        self.assertEqual(schema['row_size'], 14)
        self.assertEqual(rows[0]['fields'], {'flag': 1, 'reserved': 85, 'signed': -2,
                         'unsigned': 3, 'negative': -123, 'hp': 123456, 'rate': 1.25, 'pad': [0, 255]})
        self.assertEqual(rows[0]['raw_name'], 'Raw')
        self.assertEqual(rows[0]['name_status'], 'raw_row_name')

    def test_unpinned_schemas_rejected(self):
        with self.assertRaisesRegex(ValueError, 'checksum'):
            decoder.compile_schema('NpcParam', TEST_XML)
        with self.assertRaises(ValueError):
            decoder.compile_schema('OtherTable', TEST_XML)

    def test_rejects_version_flags_offsets_type_and_nonfinite(self):
        for offset, fmt, value in [(8, '<h', 8), (44, '<B', 255), (45, '<B', 0),
                                   (46, '<B', 0), (48, '<q', 87), (0, '<I', 101),
                                   (72, '<q', 80), (80, '<q', 89), (12, '<I', 1),
                                   (96, '<f', float('nan'))]:
            with self.subTest(offset=offset):
                raw = fixture()
                struct.pack_into(fmt, raw, offset, value)
                with self.assertRaises(ValueError):
                    self.decode_fixture(raw)
        raw = fixture()
        raw[102] = ord('X')
        with self.assertRaises(ValueError):
            self.decode_fixture(raw)
        with self.assertRaises(ValueError):
            self.decode_fixture(fixture()[:60])

    def test_truncated_names_rejected(self):
        with self.assertRaises(ValueError):
            self.decode_fixture(fixture()[:-2])

    def test_classes_only_menu_entries_and_explicit_missing_joins(self):
        tables = {'CharaInitParam': [{'id': 3000}, {'id': 99999}],
                  'BaseChrSelectMenuParam': [{'id': 2000, 'raw_name': '', 'name_status': 'unresolved',
                       'fields': {'chrInitParam': 3000, 'originChrInitParam': 3001,
                                  'textId': 288100, 'disableParam_NT': 1}}]}
        rows = decoder.build_classes(tables)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['name_status'], 'unresolved')
        self.assertEqual(rows[0]['join_status'], 'unresolved')
        self.assertIsNone(rows[0]['origin_chr_init_record_id'])
        self.assertEqual(rows[0]['chr_init_record_id'], 'erv:param:CharaInitParam:3000')

    def test_bad_row_inputs_rejected_before_io(self):
        for table, row_id in [('Other', 1), ('NpcParam', True), ('NpcParam', '1')]:
            with self.assertRaises(ValueError):
                decoder.decoded_row(table, row_id, root='/does/not/exist')

    def test_reader_tampering_identity_bounds_and_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key = 'erv-decoded-v1-' + 'a' * 64
            target = root / 'derived' / key
            (target / 'records').mkdir(parents=True)
            row = {'id': 42, 'table': 'NpcParam', 'fields': {'hp': 1},
                   'source_sha256': 'b' * 64, 'schema_sha256': decoder.SCHEMAS['NpcParam']}
            raw_row = decoder.encoded(row)
            row_path = target / 'records' / (decoder.sha256(b'erv:param:NpcParam:42') + '.json.gz')
            row_path.write_bytes(raw_row)
            tables = {t: {'source_sha256': 'b' * 64, 'schema_sha256': h, 'rows': {}}
                      for t, h in decoder.SCHEMAS.items()}
            tables['NpcParam']['rows']['42'] = {'sha256': decoder.sha256(raw_row)}
            index = {'schema': decoder.SCHEMA_VERSION, 'game': 'erv', 'version': '1.9.1',
                     'release_id': key, 'archive_sha256': decoder.SOURCE_ARCHIVE_SHA256,
                     'paramdex_commit': decoder.PARAMDEX_COMMIT, 'tables': tables, 'classes': []}
            def publish(payload):
                raw = decoder.encoded(payload)
                (target / 'index.json.gz').write_bytes(raw)
                (root / 'derived-active.json').write_text(json.dumps({'release_id': key,
                    'archive_sha256': decoder.SOURCE_ARCHIVE_SHA256, 'index_sha256': decoder.sha256(raw)}))
            publish(index)
            self.assertEqual(decoder.decoded_row('NpcParam', 42, root=root), row)
            self.assertIsNone(decoder.decoded_row('NpcParam', -99, root=root))
            self.assertEqual(decoder.class_rows(root=root), [])
            row_path.write_bytes(raw_row + b'bad')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                decoder.decoded_row('NpcParam', 42, root=root)
            bad = copy.deepcopy(index)
            bad['game'] = 'err'
            publish(bad)
            with self.assertRaisesRegex(ValueError, 'identity'):
                decoder.derived_index(root=root)
            (root / 'derived-active.json').write_text(json.dumps({'release_id': '../bad'}))
            with self.assertRaises(ValueError):
                decoder.derived_index(root=root)
            bomb = decoder.encoded('x' * 10000)
            (root / 'bomb.gz').write_bytes(bomb)
            with self.assertRaisesRegex(ValueError, 'decompression'):
                decoder._read_pinned(root / 'bomb.gz', decoder.sha256(bomb), 200)

    def test_wrong_archive_refused_without_creating_output(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'bad.zip'
            archive.write_bytes(b'not the source archive')
            root = Path(directory) / 'output'
            with self.assertRaisesRegex(ValueError, 'Archive checksum'):
                installer.install_decoded(archive, directory, root=root)
            self.assertFalse(root.exists())

    def test_production_root_rejects_selected_base_archive_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(decoder, 'ROOT', root), patch(
                    'app.elden_ring_vins.release.release', return_value=(root, {'archive_sha256': 'f' * 64})):
                with self.assertRaisesRegex(ValueError, 'Derived/base archive mismatch'):
                    decoder.derived_index(root=root)


ARCHIVE = os.environ.get('ERV_PARAM_TEST_ARCHIVE')
SCHEMA_DIR = os.environ.get('ERV_PARAM_TEST_SCHEMAS')


@unittest.skipUnless(ARCHIVE and SCHEMA_DIR, 'Explicit pinned handoff and schema paths required')
class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = {}
        with ZipFile(ARCHIVE) as z:
            for table in decoder.SCHEMAS:
                raw = z.read(installer.PREFIX + 'source/regulation-bin-v.1.9.1/' + table + '.param')
                cls.tables[table], _ = decoder.decode_param(table, raw, (Path(SCHEMA_DIR) / (table + '.xml')).read_bytes())
            cls.evidence = json.loads(z.read(installer.PREFIX + 'evidence/boss_phase_contracts.json'))
            cls.items = json.loads(z.read(installer.PREFIX + 'data/items_catalog.json'))['records']

    def test_embedded_npc_fields_match_exactly(self):
        by_id = {r['id']: r for r in self.tables['NpcParam']}
        seen, checks = set(), []
        def scan(value):
            if isinstance(value, dict):
                embedded = value.get('npc_param')
                if isinstance(embedded, dict) and 'cells' in embedded:
                    row = by_id[embedded['row_id']]
                    seen.add(row['id'])
                    self.assertEqual(row['raw_name'], embedded['row_name'])
                    for key, expected in embedded['cells'].items():
                        actual = row['fields'][key]
                        if isinstance(actual, list) and isinstance(expected, str):
                            actual = bytes(actual).hex()
                        self.assertEqual(actual, expected, (row['id'], key))
                        checks.append(key)
                for child in value.values():
                    scan(child)
            elif isinstance(value, list):
                for child in value:
                    scan(child)
        scan(self.evidence)
        self.assertEqual(len(seen), 59)
        self.assertEqual(len(checks), 21420)

    def test_counts_and_menu_startup_joins(self):
        self.assertEqual({t: len(r) for t, r in self.tables.items()},
                         {'CharaInitParam': 3292, 'BaseChrSelectMenuParam': 20, 'NpcParam': 7154,
                          'EquipParamProtector': 878, 'EquipParamAccessory': 170,
                          'EquipParamCustomWeapon': 1723})
        classes = decoder.build_classes(self.tables)
        self.assertEqual(sum(r['join_status'] == 'resolved' for r in classes), 15)
        self.assertEqual([r['menu_id'] for r in classes if r['join_status'] == 'unresolved'], list(range(1000, 1005)))
        self.assertFalse(any(r['name_status'] == 'verified_localized' for r in classes))

    def test_armor_embedded_param_fields_match_exactly(self):
        by_id = {r['id']: r for r in self.tables['EquipParamProtector']}
        checked_rows = checks = 0
        for item in self.items:
            if item.get('category') != 'armor' or not item.get('param'):
                continue
            row = by_id[item['id']]
            checked_rows += 1
            for key, expected in item['param'].items():
                actual = row['fields'][key]
                if isinstance(actual, list) and isinstance(expected, str):
                    actual = bytes(actual).hex()
                self.assertEqual(actual, expected, (item['id'], key))
                checks += 1
        self.assertEqual((checked_rows, checks), (620, 155000))

    def test_accessory_exported_fields_match_exactly(self):
        # Unlike armor, the archive's accessory catalog has no embedded param
        # dict. Compare only explicit exported fields, not inferred effects.
        by_id = {r['id']: r for r in self.tables['EquipParamAccessory']}
        checks = 0
        for item in self.items:
            if item.get('category') != 'talisman':
                continue
            row = by_id[item['id']]
            for exported, field in [('weight', 'weight'), ('icon_id', 'iconId'), ('effect_ref_id', 'refId')]:
                self.assertEqual(row['fields'][field], item[exported], (item['id'], field))
                checks += 1
        self.assertEqual(checks, 381)

    def test_missing_catalog_class_equipment_is_in_raw_banks(self):
        for table, ids in [('EquipParamProtector', [5210200]),
                           ('EquipParamAccessory', [8230, 8050])]:
            by_id = {r['id']: r for r in self.tables[table]}
            for row_id in ids:
                row = by_id[row_id]
                self.assertEqual(row['name_status'], 'raw_row_name')
                self.assertTrue(row['raw_name'])
                self.assertIn('weight', row['fields'])

    def test_custom_weapon_startup_refs_and_explicit_values(self):
        by_id = {r['id']: r for r in self.tables['EquipParamCustomWeapon']}
        expected = {9800925: (4000000, 10000, 0), 9800926: (21000000, 70000, 0),
                    9800927: (14000000, 65000, 0), 9800928: (14520000, 65100, 0),
                    9800929: (15080000, 415000, 0), 9800931: (17510000, 11600, 0),
                    9800932: (61500000, 405000, 0)}
        for row_id, values in expected.items():
            fields = by_id[row_id]['fields']
            self.assertEqual(tuple(fields[k] for k in ('baseWepId', 'gemId', 'reinforceLv')), values)
        # Follow only explicit menu startup rows and their per-slot type flags.
        startup = {r['id']: r for r in self.tables['CharaInitParam']}
        slots = [('equip_Wep_Right', 'wepParamType_Right1'),
                 ('equip_Subwep_Right', 'wepParamType_Right2'),
                 ('equip_Subwep_Right3', 'wepParamType_Right3'),
                 ('equip_Wep_Left', 'wepParamType_Left1'),
                 ('equip_Subwep_Left', 'wepParamType_Left2'),
                 ('equip_Subwep_Left3', 'wepParamType_Left3')]
        referenced = set()
        for menu in decoder.build_classes(self.tables):
            if menu['join_status'] != 'resolved':
                continue
            for row_id in {menu['chr_init_id'], menu['origin_chr_init_id']}:
                fields = startup[row_id]['fields']
                for equipment, flag in slots:
                    if fields[equipment] in expected:
                        self.assertEqual(fields[flag], 1, (row_id, equipment))
                        referenced.add(fields[equipment])
                    if fields[flag] == 1 and fields[equipment] >= 0:
                        self.assertIn(fields[equipment], by_id, (row_id, equipment))
        self.assertEqual(referenced, set(expected))

    def test_install_activate_read_and_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sentinel = root / 'active.json'
            sentinel.write_text('original untouched')
            result = installer.install_decoded(ARCHIVE, SCHEMA_DIR, root=root)
            self.assertFalse((root / 'derived-active.json').exists())
            with self.assertRaisesRegex(ValueError, 'refusing overwrite'):
                installer.install_decoded(ARCHIVE, SCHEMA_DIR, root=root, activate=True)
            self.assertEqual(sentinel.read_text(), 'original untouched')
            # Activate through a separate fresh root; no reuse of immutable path.
            other = root / 'other'
            activated = installer.install_decoded(ARCHIVE, SCHEMA_DIR, root=other, activate=True)
            self.assertEqual(result['release_id'], activated['release_id'])
            self.assertEqual(decoder.decoded_row('NpcParam', 46900009, root=other)['fields']['hp'], 1823)
            for table, row_id in [('EquipParamProtector', 5210200),
                                  ('EquipParamAccessory', 8230), ('EquipParamAccessory', 8050),
                                  ('EquipParamCustomWeapon', 9800925)]:
                self.assertEqual(decoder.decoded_row(table, row_id, root=other),
                                 next(r for r in self.tables[table] if r['id'] == row_id))
            index = decoder.derived_index(root=other)
            self.assertGreater(index['entity_evidence']['unique_enemy_joins'], 0)
            self.assertTrue(index['entities'])
            self.assertEqual(len(decoder.class_rows(root=other)), 20)
            self.assertIsNone(decoder.decoded_row('NpcParam', -999, root=other))


if __name__ == '__main__':
    unittest.main()
