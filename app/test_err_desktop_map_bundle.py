"""ERR desktop atlas content, provenance, HTTP integrity and release isolation."""

from copy import deepcopy
import hashlib
import json
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web import views_soulslike_data as data
from app.questlog_web import er_err_site_release as site
from app.questlog_web.er_err_regulation_release import VERSIONS
from app.questlog_web.er_err_weapon_release import weapon_release
from app.questlog_web.er_err_armor_release import armor_release
from app.questlog_web.er_err_talisman_release import talisman_release


@override_settings(CACHES={
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
})
class ErrDesktopMapBundleTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.artifact = data._dataset_artifact('err_maps')

    def setUp(self):
        self.factory = RequestFactory()

    def test_normalized_schema_is_explicit_and_not_relabelled_msb_graph(self):
        payload, content, digest = self.artifact
        self.assertEqual(payload['schema_version'], 2)
        self.assertEqual(payload['dataset'], 'err_maps')
        self.assertEqual(payload['game'], 'err')
        self.assertEqual(payload['regulation_version'], VERSIONS['err'])
        self.assertNotIn('maps', payload)
        self.assertEqual(payload['markers'], site.map_payload('err')['markers'])
        self.assertEqual(payload['layers'], site.map_payload('err')['layers'])
        self.assertGreater(len(payload['markers']), 3903)
        self.assertEqual(hashlib.sha256(content).hexdigest(), digest)
        self.assertEqual(json.loads(content), payload)
        self.assertEqual(data._dataset_artifact('err_maps')[2], digest)

    def test_acquisition_records_are_the_validated_installed_sources(self):
        payload = self.artifact[0]
        for category, loader, count, version in (
            ('weapons', weapon_release, 602, '2.3.8.1'),
            ('armor', armor_release, 771, '2.3.7.1'),
            ('talismans', talisman_release, 168, '2.3.7.1'),
        ):
            with self.subTest(category=category):
                self.assertEqual(payload['records'][category], loader('err')['records'])
                self.assertEqual(len(payload['records'][category]), count)
                provenance = payload['provenance']['acquisition_sources'][category]
                self.assertEqual(provenance['version'], version)
                self.assertEqual(len(provenance['source_archive_sha256']), 64)
        self.assertEqual(payload['provenance']['atlas_regulation_version'], '2.3.6.3')
        self.assertIn('2.3.5.3', payload['provenance']['geometry_source'])
        self.assertFalse(payload['provenance']['coordinates_changed'])

    def test_map_and_calculation_versions_agree_without_changing_vanilla(self):
        self.assertEqual(
            self.artifact[0]['regulation_version'],
            data._dataset_payload('err_calculations')['regulation_version'],
        )
        self.assertEqual(
            data._dataset_payload('vanilla_calculations')['regulation_version'],
            '1.17.3',
        )

    def test_shield_swap_and_existing_merchant_anchor_are_actual_content(self):
        payload = self.artifact[0]
        weapons = {row['stable_id']: row for row in payload['records']['weapons']}
        scripture = weapons['err:weapon:30080000']
        iron = weapons['err:weapon:30120000']
        self.assertTrue(any(a.get('shop_row_id') == 100588 for a in scripture['acquisitions']))
        self.assertFalse(any(a.get('shop_row_id') == 100588 for a in iron['acquisitions']))
        lots = {351000001, 351087001, 560000001}
        self.assertTrue(lots.issubset({a.get('lot_id') for a in iron['acquisitions']}))
        self.assertFalse(lots.intersection({a.get('lot_id') for a in scripture['acquisitions']}))
        self.assertTrue(iron['exact_locations'])
        markers = {m['id']: m for m in payload['markers']}
        merchant = markers['err:dungeon:81413600']
        shield = markers['err:weapon:30080000:shop:100588']
        self.assertEqual(shield['loot'][0]['id'], scripture['stable_id'])
        self.assertEqual(shield['shop_row_id'], 100588)
        for key in ('layer', 'x', 'y'):
            self.assertEqual(shield[key], merchant[key])
        self.assertEqual(shield['source'], 'err_2_3_8_1_map_delta')

    def test_no_database_access_and_no_mutation_of_other_releases(self):
        vanilla_before = deepcopy(site.map_payload('elden_ring'))
        err_before = deepcopy(site.map_payload('err'))
        equipment_before = deepcopy(weapon_release('elden_ring'))
        with patch.object(data, 'get_db_session', side_effect=AssertionError('DB access')):
            payload = data._err_maps_payload()
        self.assertEqual(payload['game'], 'err')
        self.assertTrue(all(r['stable_id'].startswith('err:') for r in payload['records']['weapons']))
        self.assertEqual(site.map_payload('elden_ring'), vanilla_before)
        self.assertEqual(site.map_payload('err'), err_before)
        self.assertEqual(weapon_release('elden_ring'), equipment_before)

    def test_manifest_download_hash_and_conditional_http_contract(self):
        artifact = self.artifact
        fixtures = {'err_maps': artifact}
        version = {'regulation_version': VERSIONS['err']}
        for name in ('err_calculations', 'boss_combat', 'aow_regulation'):
            payload = {'schema_version': 1, 'dataset': name}
            if name == 'err_calculations':
                payload.update(version)
            else:
                payload['games'] = {'err': version}
            body = data._canonical_json(payload)
            fixtures[name] = payload, body, hashlib.sha256(body).hexdigest()
        with patch.object(data, '_dataset_artifact', side_effect=fixtures.get):
            response = data.api_sl_data_manifest(self.factory.get('/api/soulslike/data/manifest/'))
        self.assertEqual(response.status_code, 200)
        manifest = json.loads(response.content)
        metadata = manifest['datasets']['err_maps']
        self.assertEqual(manifest['schema_version'], 1)
        self.assertEqual(manifest['calculation_contract_version'], 1)
        self.assertEqual(metadata['schema_version'], 2)
        self.assertEqual(metadata['regulation_version'], VERSIONS['err'])
        self.assertEqual(metadata['source_archive_sha256'], artifact[0]['source_archive_sha256'])
        self.assertEqual(metadata['sha256'], artifact[2])
        self.assertEqual(metadata['bytes'], len(artifact[1]))
        with patch.object(data, '_dataset_artifact', return_value=artifact):
            downloaded = data.api_sl_data_download(self.factory.get(metadata['url']), 'err_maps', metadata['revision'])
            conditional = data.api_sl_data_download(self.factory.get(metadata['url'], HTTP_IF_NONE_MATCH=downloaded['ETag']), 'err_maps', metadata['revision'])
            stale = data.api_sl_data_download(self.factory.get(metadata['url']), 'err_maps', 'af2d5bd83b99e89e000a6ea4cd74c90de3f395fa887441230acc687b4be7dfd0')
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.content, artifact[1])
        self.assertEqual(downloaded['Access-Control-Allow-Origin'], '*')
        self.assertIn('immutable', downloaded['Cache-Control'])
        self.assertEqual(conditional.status_code, 304)
        self.assertEqual(stale.status_code, 404)
        self.assertEqual(stale['Cache-Control'], 'no-store')

    def test_invalid_or_missing_current_release_never_falls_back_to_old_graph(self):
        for replacement in ({}, {'game': 'elden_ring'}, {'game': 'err', 'layers': [], 'markers': []}):
            with self.subTest(replacement=replacement), patch.object(site, 'map_payload', return_value=replacement):
                self.assertIsNone(data._dataset_artifact('err_maps'))
        with patch.object(site, 'release_manifest', return_value={}):
            self.assertIsNone(data._dataset_artifact('err_maps'))
        with patch('pathlib.Path.read_bytes', return_value=b'corrupted atlas'):
            self.assertIsNone(data._dataset_artifact('err_maps'))
        with patch('pathlib.Path.read_bytes', side_effect=FileNotFoundError):
            self.assertIsNone(data._dataset_artifact('err_maps'))
        with patch('app.questlog_web.er_err_weapon_release.weapon_release', side_effect=RuntimeError('checksum mismatch')):
            self.assertIsNone(data._dataset_artifact('err_maps'))
        with patch('app.questlog_web.er_err_weapon_release.weapon_release', return_value={'version': '2.3.7.1'}):
            self.assertIsNone(data._dataset_artifact('err_maps'))
